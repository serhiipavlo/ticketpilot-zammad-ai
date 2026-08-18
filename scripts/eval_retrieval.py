"""Measures KB retrieval quality on its own, separately from classification accuracy.

Why this file exists: triage.py --eval scores category/subcategory/priority/action
against gold, and citations ride along inside "act_ok" without ever being checked on
their own. That hid the fact that the old retrieve_kb() was not retrieval at all — an
oracle keyed off the gold subcategory cannot be wrong, so there was nothing to measure.
This script scores the retriever directly: given a ticket's text, does the ranked list
of KB articles contain the gold article, at what rank, and does the retriever ever
surface one of the three deliberately-seeded stale-but-active articles (KB-003, KB-009,
KB-012) that contradict the current KB-002/KB-008/KB-011.

_sim.outdated is read HERE, and only here. Production code (retriever.py, triage.py)
must never look at it — it does not exist in a real system. An eval harness is exactly
the place hidden ground truth belongs: it is how you find out the retriever needs a
"prefer newer version" tie-break or a freshness signal, without baking that knowledge
into the retriever itself as a cheat.

Metrics, over gold rows with a non-empty kb_article_ids (2857 of 3080 pilot rows):
  recall@1 / @3 / @5    gold article present in the top-k ranked results
  MRR                   mean reciprocal rank of the gold article (0 if absent from top-10)
  same four, for the OLD oracle (KB_COVERAGE[gold_subcategory]), side by side

Plus, over ALL sampled rows (empty gold included):
  how often nothing clears the score threshold, split into "correctly refused nothing to
  cite" (gold was empty) vs "missed" (gold had an article, threshold ate it)
  how often a stale article appears in top-1 / top-3 of the unfiltered ranking
  the worst confusions: (gold article -> what was actually retrieved instead)

  python scripts/eval_retrieval.py --limit 300
  python scripts/eval_retrieval.py --limit 2857 --backend qdrant
"""

import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from datagen.catalog import KB_COVERAGE                              # noqa: E402
from kb_index import EMBED_MODEL, OLLAMA_HOST, embed_texts           # noqa: E402
from retriever import (LocalIndex, Pipeline, QdrantIndex, Retriever,  # noqa: E402
                       SCORE_THRESHOLD, parse_stages)
from triage_llm import Llm                                            # noqa: E402

DATA = os.path.join(ROOT, "data")
EMBED_BATCH = 64     # one HTTP call per batch, not per ticket


def load_jsonl(path):
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def query_text(t):
    """Same shape of text triage.py builds for classification: subject + body. Retrieval
    should see what the model sees, not a cleaner version of it."""
    return ((t.get("subject") or "") + "\n" + t["body"]).strip()


def embed_all(texts, host, model, batch=EMBED_BATCH):
    out = []
    for i in range(0, len(texts), batch):
        chunk = texts[i:i + batch]
        out.extend(embed_texts(chunk, host=host, model=model))
        done = min(i + batch, len(texts))
        print(f"  ...ембедимо {done}/{len(texts)}", end="\r", flush=True)
    print()
    return out


def rr(ranked_ids, gold_id, top=10):
    """Reciprocal rank of gold_id within the first `top` entries of ranked_ids, else 0."""
    for i, kid in enumerate(ranked_ids[:top]):
        if kid == gold_id:
            return 1.0 / (i + 1)
    return 0.0


def recall_at(ranked_ids, gold_id, k):
    return gold_id in ranked_ids[:k]


def oracle_rank(subcat):
    """The old behaviour: a single id or nothing, no real ranking. Modelled as a ranked
    list of length <=1 so it can be scored with the same recall_at/rr helpers."""
    return list(KB_COVERAGE.get(subcat, []))


# --- --ablate: the six-way stage comparison table --------------------------------

ABLATE_CONFIGS = [
    ("off", set()),
    ("hybrid", {"hybrid"}),
    ("rewrite", {"rewrite"}),
    ("rerank", {"rerank"}),
    ("hybrid,rerank", {"hybrid", "rerank"}),
    ("hybrid,rewrite,rerank", {"hybrid", "rewrite", "rerank"}),
]


class _CachingBackend:
    """Wraps a search backend so every config in the ablation sweep that embeds the
    IDENTICAL query text (off / hybrid / rerank all embed the raw ticket -- same
    string) pays for that embedding once, while a config that runs the rewrite stage --
    whose query text is, by construction, different -- always gets a fresh embedding.
    Keying the cache on the literal query string is what makes this fall out for free
    instead of needing separate "which configs share a query" bookkeeping; it also means
    the two rewrite-using configs (rewrite / hybrid,rewrite,rerank) end up sharing an
    embedding too, on the tickets where the LLM rewrites them identically."""

    def __init__(self, backend, cache):
        self._backend = backend
        self._cache = cache

    def embed_query(self, query):
        if query not in self._cache:
            self._cache[query] = self._backend.embed_query(query)
        return self._cache[query]

    def search_vectors(self, *a, **kw):
        return self._backend.search_vectors(*a, **kw)


def _fmt_pct(x, best):
    s = f"{x:.1%}"
    return (s + " *") if abs(x - best) < 1e-9 else s


def _fmt_num(x, best, digits=3):
    s = f"{x:.{digits}f}"
    return (s + " *") if abs(x - best) < 1e-9 else s


def run_ablate(args):
    tickets = load_jsonl(os.path.join(args.data, "pilot", "tickets.jsonl"))[:args.limit]
    golds = {g["ticket_id"]: g for g in load_jsonl(os.path.join(args.data, "pilot", "gold_labels.jsonl"))}
    kb = load_jsonl(os.path.join(args.data, "reference", "kb_articles.jsonl"))
    outdated_ids = {a["kb_id"] for a in kb if a.get("_sim", {}).get("outdated")}

    rows = []
    for t in tickets:
        g = golds.get(t["ticket_id"])
        if g is None:
            continue
        rows.append((t, g))
    gold_n = sum(1 for t, g in rows if g["kb_article_ids"])
    print(f"Ablation на {len(rows)} тікетах (з ліміту {args.limit}), "
         f"з непорожнім gold: {gold_n}, backend={args.backend}")
    print(f"Конфігурації: {', '.join(name for name, _ in ABLATE_CONFIGS)}")
    print()

    raw_backend = QdrantIndex() if args.backend == "qdrant" else LocalIndex()
    if args.backend != "qdrant":
        raw_backend._load()
    emb_cache = {}
    cached_backend = _CachingBackend(raw_backend, emb_cache)
    threshold = Retriever(raw_backend, kb=kb).threshold
    llm = Llm(host=args.host)   # one client reused across configs/tickets

    results = {}          # config name -> metric dict
    latencies = {}         # config name -> {ticket_id: seconds}

    for name, stages in ABLATE_CONFIGS:
        pipeline = Pipeline(cached_backend, llm=llm, kb=kb, threshold=threshold, stages=stages)
        r1 = r3 = r5 = 0
        mrr = 0.0
        stale1 = 0
        nothing = 0
        n = 0
        tlat = {}
        print(f"[{name}]", flush=True)
        for t, g in rows:
            n += 1
            gold_ids = g["kb_article_ids"]
            gold_id = gold_ids[0] if gold_ids else None

            t0 = time.time()
            ranked_ids, gate_passed, _ = pipeline.rank_all(query_text(t))
            tlat[t["ticket_id"]] = time.time() - t0

            if ranked_ids[:1] and ranked_ids[0] in outdated_ids:
                stale1 += 1
            if not gate_passed:
                nothing += 1
            if gold_id is not None:
                r1 += recall_at(ranked_ids, gold_id, 1)
                r3 += recall_at(ranked_ids, gold_id, 3)
                r5 += recall_at(ranked_ids, gold_id, 5)
                mrr += rr(ranked_ids, gold_id)
            if n % 20 == 0:
                print(f"  ...{n}/{len(rows)}", end="\r", flush=True)
        print(f"  ...{n}/{len(rows)} готово")

        results[name] = {
            "recall1": r1 / gold_n, "recall3": r3 / gold_n, "recall5": r5 / gold_n,
            "mrr": mrr / gold_n, "stale1": stale1 / n, "nothing": nothing / n,
        }
        latencies[name] = tlat

    off_lat = latencies["off"]
    for name in results:
        cfg_lat = latencies[name]
        # added latency vs the off baseline, per ticket, then averaged -- not the
        # config's own absolute latency (which is dominated by the embedding cost every
        # config pays, cached or not the first time it is seen)
        added = [cfg_lat[tid] - off_lat[tid] for tid in cfg_lat if tid in off_lat]
        results[name]["added_latency"] = sum(added) / len(added) if added else 0.0

    print()
    best_r1 = max(v["recall1"] for v in results.values())
    best_r3 = max(v["recall3"] for v in results.values())
    best_r5 = max(v["recall5"] for v in results.values())
    best_mrr = max(v["mrr"] for v in results.values())
    best_stale = min(v["stale1"] for v in results.values())
    best_nothing = min(v["nothing"] for v in results.values())
    best_lat = min(v["added_latency"] for v in results.values())

    header = (f"{'конфігурація':<24}{'recall@1':<12}{'recall@3':<12}{'recall@5':<12}"
             f"{'MRR':<10}{'stale@1':<12}{'нічого':<12}{'+лат, с':<10}")
    print(header)
    print("-" * len(header))
    for name, _ in ABLATE_CONFIGS:
        v = results[name]
        print(f"{name:<24}"
             f"{_fmt_pct(v['recall1'], best_r1):<12}"
             f"{_fmt_pct(v['recall3'], best_r3):<12}"
             f"{_fmt_pct(v['recall5'], best_r5):<12}"
             f"{_fmt_num(v['mrr'], best_mrr):<10}"
             f"{_fmt_pct(v['stale1'], best_stale):<12}"
             f"{_fmt_pct(v['nothing'], best_nothing):<12}"
             f"{_fmt_num(v['added_latency'], best_lat, 2):<10}")
    print("(* = найкраще значення в стовпці)")
    print()

    # plain-language conclusion: did the extra latency of each LLM-touching stage
    # actually buy recall@1, which is what matters in practice (see rerank_candidates'
    # docstring -- triage_llm.py grounds the draft on citations[0] alone)
    off_r1 = results["off"]["recall1"]
    lines = []
    for name, stages in ABLATE_CONFIGS:
        if name == "off" or not stages:
            continue
        gain = (results[name]["recall1"] - off_r1) * 100
        cost = results[name]["added_latency"]
        verdict = "earned its cost" if gain > 1.0 and cost > 0 else \
                  ("free win" if gain > 1.0 and cost <= 0 else "did NOT earn its cost")
        lines.append(f"  {name:<24} recall@1 {gain:+.1f} pts for +{cost:.2f}s/ticket -> {verdict}")
    print("Висновок:")
    for line in lines:
        print(line)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--limit", type=int, default=None,
                    help="default 300 normally, 120 with --ablate (rerank/rewrite each "
                         "add an LLM call per ticket, per config)")
    ap.add_argument("--backend", choices=["local", "qdrant"], default="local")
    ap.add_argument("--k", type=int, default=5, help="max rank considered (recall@5, top confusions)")
    ap.add_argument("--host", default=OLLAMA_HOST)
    ap.add_argument("--model", default=EMBED_MODEL)
    ap.add_argument("--stages", default=None,
                    help="comma-separated rewrite,hybrid,rerank (see retriever.Pipeline). "
                         "Empty/omitted = TP_RAG_STAGES env var, or no stages at all "
                         "(today's exact behaviour -- this is what --ablate's 'off' row is)")
    ap.add_argument("--ablate", action="store_true",
                    help="run the full stage ablation table instead of a single config")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if args.limit is None:
        args.limit = 120 if args.ablate else 300

    if args.ablate:
        run_ablate(args)
        return

    tickets = load_jsonl(os.path.join(args.data, "pilot", "tickets.jsonl"))[:args.limit]
    golds = {g["ticket_id"]: g for g in load_jsonl(os.path.join(args.data, "pilot", "gold_labels.jsonl"))}
    kb = load_jsonl(os.path.join(args.data, "reference", "kb_articles.jsonl"))
    outdated_ids = {a["kb_id"] for a in kb if a.get("_sim", {}).get("outdated")}

    # LocalIndex and QdrantIndex both expose search_vectors(query_vec, k) -> [(score,
    # kb_id), ...] descending, so the ranking metrics below genuinely go through
    # whichever backend was asked for (requesting k=len(kb), i.e. the full ranking, not
    # just the operational top-k) -- this is what lets --backend qdrant be a real parity
    # check against --backend local instead of a flag that only picks a display label.
    if args.backend == "qdrant":
        backend = QdrantIndex()
    else:
        backend = LocalIndex()
        backend._load()
    retriever = Retriever(backend, kb=kb)   # for the score threshold

    rows = []
    for t in tickets:
        g = golds.get(t["ticket_id"])
        if g is None:
            continue
        rows.append((t, g))

    print(f"Оцінка retrieval на {len(rows)} тікетах (з ліміту {args.limit}), backend={args.backend}")

    # stages: empty (default) keeps the exact code path this script has always used --
    # batch-embed once, then a plain backend.search_vectors() ranking per ticket. Any
    # non-empty stage set goes through retriever.Pipeline instead, per-ticket (rewrite
    # needs the raw ticket text before it can even be embedded, so the upfront batch
    # embed no longer applies once "rewrite" is in play).
    stages = parse_stages(args.stages)
    pipeline = None
    vecs = None
    if stages:
        llm = Llm(host=args.host) if ("rewrite" in stages or "rerank" in stages) else None
        pipeline = Pipeline(backend, llm=llm, kb=kb, threshold=retriever.threshold, stages=stages)
        print(f"Стадії: {', '.join(sorted(stages))}")
    else:
        texts = [query_text(t) for t, g in rows]
        print(f"Ембедимо {len(texts)} запитів моделлю {args.model}...")
        vecs = embed_all(texts, args.host, args.model)

    kb_size = len(kb)
    n = 0
    real_r1 = real_r3 = real_r5 = 0
    real_mrr = 0.0
    orc_r1 = orc_r3 = orc_r5 = 0
    orc_mrr = 0.0
    stale_top1 = stale_top3 = 0
    nothing_total = nothing_correct = nothing_miss = 0
    confusions = {}

    iterable = zip(rows, vecs) if vecs is not None else ((row, None) for row in rows)
    for (t, g), qvec in iterable:
        n += 1
        gold_ids = g["kb_article_ids"]
        gold_id = gold_ids[0] if gold_ids else None
        subcat = g["subcategory"]

        if pipeline is not None:
            ranked_ids, gate_passed, _ = pipeline.rank_all(query_text(t))
        else:
            ranked = backend.search_vectors(qvec, k=kb_size)   # full ranking, via the backend
            ranked_ids = [kid for _, kid in ranked]
            gate_passed = bool(ranked) and ranked[0][0] >= retriever.threshold

        if ranked_ids[:1] and ranked_ids[0] in outdated_ids:
            stale_top1 += 1
        if any(kid in outdated_ids for kid in ranked_ids[:3]):
            stale_top3 += 1

        # thresholded operational result (what triage.py would actually get)
        if not gate_passed:
            nothing_total += 1
            if gold_id is None:
                nothing_correct += 1
            else:
                nothing_miss += 1

        if gold_id is not None:
            real_r1 += recall_at(ranked_ids, gold_id, 1)
            real_r3 += recall_at(ranked_ids, gold_id, 3)
            real_r5 += recall_at(ranked_ids, gold_id, 5)
            real_mrr += rr(ranked_ids, gold_id)

            orc_ids = oracle_rank(subcat)
            orc_r1 += recall_at(orc_ids, gold_id, 1)
            orc_r3 += recall_at(orc_ids, gold_id, 3)
            orc_r5 += recall_at(orc_ids, gold_id, 5)
            orc_mrr += rr(orc_ids, gold_id, top=1)

            top1 = ranked_ids[0] if ranked_ids else None
            if top1 != gold_id:
                key = f"{gold_id} → {top1}"
                confusions[key] = confusions.get(key, 0) + 1

        if n % 50 == 0:
            print(f"  ...{n}/{len(rows)}", end="\r", flush=True)

    gold_n = sum(1 for t, g in rows if g["kb_article_ids"])
    print()
    print(f"Тікетів усього: {n}   з непорожнім gold kb_article_ids: {gold_n}   поріг={retriever.threshold}")
    print()
    print(f"{'метрика':<12}{'РЕАЛЬНИЙ (embedding)':<24}{'ОРАКУЛ (стара версія)':<24}")
    print(f"{'recall@1':<12}{real_r1 / gold_n:<24.1%}{orc_r1 / gold_n:<24.1%}")
    print(f"{'recall@3':<12}{real_r3 / gold_n:<24.1%}{orc_r3 / gold_n:<24.1%}")
    print(f"{'recall@5':<12}{real_r5 / gold_n:<24.1%}{orc_r5 / gold_n:<24.1%}")
    print(f"{'MRR':<12}{real_mrr / gold_n:<24.3f}{orc_mrr / gold_n:<24.3f}")
    print()
    print("Застарілі статті (KB-003/KB-009/KB-012), реальний ретрівер, без порогу:")
    print(f"  у top-1: {stale_top1}/{n} ({stale_top1 / n:.1%})")
    print(f"  у top-3: {stale_top3}/{n} ({stale_top3 / n:.1%})")
    print("  (оракул НІКОЛИ не повертає застарілі статті — вони не в KB_COVERAGE)")
    print()
    print(f"Нічого не знайдено вище порогу: {nothing_total}/{n} ({nothing_total / n:.1%})")
    print(f"  правильно (gold теж порожній): {nothing_correct}")
    print(f"  помилково (gold мав статтю, поріг її відсік): {nothing_miss}")
    print()
    top_conf = sorted(confusions.items(), key=lambda kv: -kv[1])[:10]
    if top_conf:
        print("Топ плутанин (gold → top-1 реального ретрівера):")
        for k, v in top_conf:
            print(f"  {k}  ×{v}")


if __name__ == "__main__":
    main()

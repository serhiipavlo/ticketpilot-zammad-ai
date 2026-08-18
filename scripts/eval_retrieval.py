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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from datagen.catalog import KB_COVERAGE                              # noqa: E402
from kb_index import EMBED_MODEL, OLLAMA_HOST, embed_texts           # noqa: E402
from retriever import LocalIndex, QdrantIndex, Retriever                       # noqa: E402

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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--limit", type=int, default=300)
    ap.add_argument("--backend", choices=["local", "qdrant"], default="local")
    ap.add_argument("--k", type=int, default=5, help="max rank considered (recall@5, top confusions)")
    ap.add_argument("--host", default=OLLAMA_HOST)
    ap.add_argument("--model", default=EMBED_MODEL)
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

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

    for (t, g), qvec in zip(rows, vecs):
        n += 1
        gold_ids = g["kb_article_ids"]
        gold_id = gold_ids[0] if gold_ids else None
        subcat = g["subcategory"]

        ranked = backend.search_vectors(qvec, k=kb_size)   # full ranking, via the backend
        ranked_ids = [kid for _, kid in ranked]

        if ranked_ids[:1] and ranked_ids[0] in outdated_ids:
            stale_top1 += 1
        if any(kid in outdated_ids for kid in ranked_ids[:3]):
            stale_top3 += 1

        # thresholded operational result (what triage.py would actually get)
        hits = [{"kb_id": kid, "score": score} for score, kid in ranked
                if score >= retriever.threshold][:5]
        if not hits:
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

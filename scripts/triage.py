"""Baseline triage engine — the v0 the LLM pipeline has to beat.

Pure heuristics: keyword scoring for FR-1, regex for FR-2, the brief's rubric for
FR-3, KB lookup + templates for FR-5, thresholds for FR-6. No model calls.

Its output is the SAME contract as data/pilot/drafts.jsonl, so the frontend, the
metrics report and the eval harness work against it unchanged.

  python scripts/triage.py --eval --data data --limit 500   # accuracy vs gold
  python scripts/triage.py --text "Where is order ORD-123456?"
"""

import argparse
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from datagen import textbank as tb                                    # noqa: E402
from datagen.catalog import (CHANNEL_TEXT, GROUPS, KB_COVERAGE,       # noqa: E402
                             PRODUCTS, SUBCAT_TO_CAT)
from datagen.tickets import compute_priority                          # noqa: E402
from retriever import (RetrieverUnavailable, build_backend,           # noqa: E402
                       build_pipeline, parse_stages)

MODEL_VERSION = "tp-baseline-v1"

# TP_RETRIEVER selects the retrieval engine used by retrieve_kb():
#   "embedding" (default)  real, embedding-based retrieval (see retriever.py)
#   "oracle"                the old subcategory -> article hardcoded map, kept only so
#                            the two can be compared side by side (see eval_retrieval.py)
# TP_RETRIEVER_BACKEND further picks the index backend for "embedding": "local" (default,
# reads data/reference/kb_index.json) or "qdrant" (Qdrant REST).
RETRIEVER_MODE = os.environ.get("TP_RETRIEVER", "embedding")
RETRIEVER_BACKEND = os.environ.get("TP_RETRIEVER_BACKEND", "local")

# TP_RAG_STAGES selects which of the three optional RAG stages (rewrite/hybrid/rerank,
# see retriever.py) wrap the embedding backend. Empty/unset -- the default -- means the
# plain Retriever, i.e. today's exact behaviour; retrieve_kb() only ever constructs a
# Pipeline when this is non-empty, so "off" is never "Pipeline with nothing enabled".
RAG_STAGES = parse_stages()

_retriever = None            # lazy singleton: one embedding backend per process, not
                             # rebuilt per ticket -- see _get_retriever()

# --- FR-1: keyword tables. (phrase, weight); weight 2 = strong signal. ---
KEYWORDS = {
    "double_charge": [("twice", 2), ("double charge", 3), ("two charges", 3),
                      ("two identical", 2), ("two payments", 2), ("charged two", 2)],
    "wrong_amount": [("charged more", 2), ("wrong amount", 3), ("checkout total", 2),
                     ("where does the difference", 2), ("product page showed", 2),
                     ("difference come from", 2)],
    "refund_status": [("cancelled order", 3), ("where is my refund", 3),
                      ("refund for the cancelled", 3), ("i cancelled", 2),
                      ("refund status", 2), ("where is my money", 2)],
    "invoice_needed": [("invoice", 3), ("accounting", 2), ("receipt", 2),
                       ("company details", 2), ("for my company", 2)],
    "subscription_cancel": [("subscription", 3), ("auto-renewal", 3),
                            ("technova plus", 2), ("recurring", 2),
                            ("disable the paid", 2)],
    "login_issue": [("log into my account", 3), ("wrong password", 3),
                    ("account got locked", 3), ("login", 2), ("can't get into", 2)],
    "app_crash": [("app crashes", 3), ("app closes", 3), ("crashes at the payment", 3),
                  ("endless spinner", 2), ("reinstalling", 2), ("won't open in the app", 2)],
    "device_not_working": [("stopped turning on", 3), ("doesn't work properly", 3),
                           ("shutting down on its own", 3), ("won't charge", 3),
                           ("doesn't work", 1)],
    "order_site_error": [("500 error", 3), ("error at checkout", 2), ("on the site", 2),
                         ("cart clears", 3), ("greyed out", 2), ("throws a 500", 3)],
    "password_reset": [("password reset", 3), ("reset email", 3), ("reset link", 3),
                       ("forgot password", 2)],
    "where_is_order": [("where is my order", 3), ("being packed", 3),
                       ("when will it ship", 3), ("no tracking number", 2),
                       ("status of", 2), ("nothing has changed", 2)],
    "delivery_delay": [("hasn't updated", 3), ("day five and nothing", 3),
                       ("stuck at a sorting", 3), ("tracking is silent", 2),
                       ("delivery in 2 days", 2), ("parcel not moving", 3)],
    "damaged_package": [("damaged", 3), ("crushed", 3), ("has a crack", 3),
                        ("broken item", 3), ("dented", 2), ("damage report", 2)],
    "change_address": [("change the delivery", 3), ("change delivery", 3),
                       ("redirect a parcel", 3), ("by mistake and need a different", 3),
                       ("change the pickup", 3), ("new pickup point", 2)],
    "marked_delivered_not_received": [("marked as", 2), ("never received it", 3),
                                      ("says “delivered”", 3),
                                      ("locker is empty", 3), ("no parcel", 2),
                                      ("but there's no parcel", 3)],
    "how_to_return": [("start a return", 3), ("return procedure", 3),
                      ("like to return", 3), ("want to return", 3),
                      ("who pays for shipping", 2), ("can i return", 3)],
    "refund_after_return": [("returned the item", 3), ("received my return", 3),
                            ("returned two weeks ago", 3), ("for the returned", 3),
                            ("return received", 3), ("still hasn't arrived", 2)],
    "exchange_item": [("exchange", 3), ("swap", 2), ("different colour", 2),
                      ("different color", 2), ("wrong size", 2)],
    "warranty_claim": [("warranty", 3), ("service centre", 2), ("service center", 2),
                       ("broke after", 2), ("warranty card", 3)],
    "partnership": [("partnership", 3), ("b2b", 3), ("bulk purchasing", 3),
                    ("discuss a partnership", 3), ("we manufacture", 2)],
    "vacancy": [("open support agent positions", 3), ("vacanc", 3), ("send my cv", 3),
                ("careers page", 3), ("years of experience", 2)],
    "praise": [("wanted to thank you", 3), ("big thanks", 3), ("keep it up", 3),
               ("everything's perfect", 3), ("great packaging", 2)],
    "loyalty_balance": [("rewards balance", 3), ("points", 3), ("bonus", 2),
                        ("didn't get the points", 3)],
}

# --- FR-3: signal detection ---
CHURN_RE = re.compile(r"switching to a competitor|shop elsewhere|closing my account|"
                      r"last order with you", re.I)
LEGAL_RE = re.compile(r"consumer protection|lawyer|to court|complaint to the", re.I)
ANGER_RE = re.compile(r"ridiculous|worst service|shocked by this|run out of patience|"
                      r"HOW MANY TIMES", re.I)

# --- FR-2: entity patterns ---
ENT_RE = {
    "order_id": re.compile(r"\bORD-\d{5,6}\b"),
    "amount": re.compile(r"\$(\d[\d,]*)"),
    "email": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]{2,}\b"),
    "phone": re.compile(r"\+\d[\d\-\s]{7,}\d"),
    "customer_ref": re.compile(r"\bC-\d{5}\b"),
    "incident_date": re.compile(
        r"\b(?:\d{1,2}/\d{1,2}(?:/\d{4})?|(?:January|February|March|April|May|June|July|"
        r"August|September|October|November|December)\s+\d{1,2})\b"),
}

AMBIGUOUS_RE = re.compile(r"and one more question|also, in parallel|by the way, one more", re.I)
CONF_FLOOR = 0.55          # below this -> refuse (cheap error, see cost matrix 1.5)
NO_KB_SUBCATS = {"partnership", "vacancy"}
NO_DATA_SUBCATS = {"loyalty_balance"}


def _shout_ratio(text):
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 20:
        return 0.0
    return sum(1 for c in letters if c.isupper()) / len(letters)


def detect_signals(text, vip=False, repeat=False):
    sig = []
    if CHURN_RE.search(text):
        sig.append("churn_threat")
    if LEGAL_RE.search(text):
        sig.append("legal_threat")
    if repeat:
        sig.append("repeat_contact")
    if vip:
        sig.append("vip")
    return sig


def is_emotional(text):
    return bool(ANGER_RE.search(text)) or _shout_ratio(text) > 0.35 or "!!!" in text


def classify(text):
    """Returns (category, subcategory, confidence, scores)."""
    low = text.lower()
    scores = {}
    for sub, kws in KEYWORDS.items():
        s = sum(w for phrase, w in kws if phrase.lower() in low)
        if s:
            scores[sub] = s
    if not scores:
        return "other", "unclear", 0.30, scores
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    best, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0
    margin = (best_score - second_score) / float(best_score)
    conf = min(0.97, 0.45 + 0.30 * margin + 0.06 * min(best_score, 4))
    return SUBCAT_TO_CAT[best], best, round(conf, 3), scores


def extract_entities(text, orders_by_id=None):
    out = []
    for etype, rx in ENT_RE.items():
        for m in rx.finditer(text):
            # amount: the span covers the digits, the "$" stays in the surrounding text
            grp = 1 if etype == "amount" else 0
            raw, start, end = m.group(grp), m.start(grp), m.end(grp)
            norm, conf = raw, 0.9
            if etype == "order_id" and orders_by_id is not None and raw not in orders_by_id:
                conf, norm = 0.45, None      # looks like an id but resolves to nothing
            out.append({"type": etype, "text": raw, "norm": norm,
                        "start": start, "end": end, "confidence": conf})

    # dictionary lookups: the product catalog and the purchase-channel phrasebook
    low = text.lower()
    for sku, name, _price, _w in PRODUCTS:
        i = low.find(name.lower())
        if i >= 0:
            out.append({"type": "product", "text": text[i:i + len(name)], "norm": sku,
                        "start": i, "end": i + len(name), "confidence": 0.92})
    for code, phrase in CHANNEL_TEXT.items():
        i = low.find(phrase.lower())
        if i >= 0:
            out.append({"type": "purchase_channel", "text": text[i:i + len(phrase)],
                        "norm": code, "start": i, "end": i + len(phrase),
                        "confidence": 0.85})
    return sorted(out, key=lambda e: e["start"])


def _retrieve_kb_oracle(subcat, text, kb):
    """The pre-embedding behaviour: subcategory coverage first, then term overlap as a
    tiebreak/fallback. This is an ORACLE, not retrieval -- it is keyed off the gold
    subcategory the generator itself assigned, so it can never miss, never rank a wrong
    article first, and (because KB_COVERAGE only lists the fresh articles) never surface
    a stale one. Kept for TP_RETRIEVER=oracle, so eval_retrieval.py can print real
    retrieval numbers next to this one, and as the fallback when the embedding backend
    is unreachable (see retrieve_kb below) -- degraded-but-alive beats a crash."""
    ids = list(KB_COVERAGE.get(subcat, []))
    if ids:
        return ids
    terms = {w for w in re.findall(r"[a-z]{4,}", text.lower())}
    scored = []
    for a in kb:
        if a.get("_sim", {}).get("outdated"):
            continue
        overlap = len(terms & {w for w in re.findall(r"[a-z]{4,}", a["body"].lower())})
        scored.append((overlap, a["kb_id"]))
    scored.sort(reverse=True)
    return [kid for score, kid in scored[:1] if score >= 6]


def _get_retriever(kb):
    global _retriever
    if _retriever is None:
        if RAG_STAGES:
            _retriever = build_pipeline(RETRIEVER_BACKEND, RAG_STAGES, kb=kb)
        else:
            _retriever = build_backend(RETRIEVER_BACKEND, kb=kb)
    return _retriever


def retrieve_kb(subcat, text, kb):
    """Real, embedding-based KB retrieval (see retriever.py): embeds `text` (the actual
    ticket, not the subcategory) and ranks it against the KB, returning kb_ids above the
    score threshold, best first. Unlike the old oracle this can legitimately return
    nothing -- which is what makes the FR-6 'no_kb_article' refusal a real signal -- and
    it can surface a stale article (KB-003/KB-009/KB-012), which is a finding to measure
    (see eval_retrieval.py), not a bug to hide by peeking at the hidden _sim field.

    Degrades to the oracle lookup if the embedding backend or index is unavailable, so a
    missing Ollama/Qdrant service degrades triage rather than crashing it (same contract
    triage_llm.py already has for the chat model)."""
    if RETRIEVER_MODE == "oracle":
        return _retrieve_kb_oracle(subcat, text, kb)
    try:
        hits = _get_retriever(kb).search(text, k=3)
        return [h["kb_id"] for h in hits]
    except RetrieverUnavailable:
        return _retrieve_kb_oracle(subcat, text, kb)


def build_draft(subcat, values):
    tmpl = tb.DRAFT_BODY.get(subcat)
    if not tmpl:
        return None
    merged = {**tb.FACTS, **values}
    greet = tb.DRAFT_GREET[0].format(**values)
    body = tmpl.format(**merged)
    cites = ", ".join(f"[{c}]" for c in values.get("_citations", []))
    return "\n\n".join([greet, body, f"Sources: {cites}", tb.DRAFT_CLOSE[0]])


def triage(text, customer=None, orders_by_id=None, kb=None, repeat=False):
    """Full FR-1..FR-6 pass. Returns a drafts.jsonl-shaped dict (minus ids/costs)."""
    kb = kb or []
    customer = customer or {}
    cat, sub, conf, _ = classify(text)
    ents = extract_entities(text, orders_by_id)
    signals = detect_signals(text, vip=customer.get("segment") == "vip", repeat=repeat)
    priority = compute_priority(signals, sub)
    citations = retrieve_kb(sub, text, kb)

    action, reason = "draft", None
    if is_emotional(text):
        action, reason = "route_human", "emotional_escalation"
    elif AMBIGUOUS_RE.search(text) or sub == "unclear":
        action, reason = "refuse", "ambiguous_request"
    elif sub in NO_KB_SUBCATS:
        action, reason = "refuse", "no_kb_article"
    elif sub in NO_DATA_SUBCATS:
        action, reason = "refuse", "missing_data_access"
    elif conf < CONF_FLOOR:
        action, reason = "refuse", "low_confidence"
    elif not citations or sub not in tb.DRAFT_BODY:
        action, reason = "refuse", "no_kb_article"

    text_out = None
    if action == "draft":
        oid = next((e["norm"] for e in ents if e["type"] == "order_id" and e["norm"]), None)
        order = (orders_by_id or {}).get(oid) if oid else None
        vals = {
            "first_name": customer.get("first_name", "there"),
            "order_id": oid or "(we'll confirm the number)",
            "product": order["product"] if order else "the device",
            "warranty_months": str(order["warranty_months"]) if order else "12–24",
            "_citations": citations,
        }
        text_out = build_draft(sub, vals)
        if text_out is None:
            action, reason = "refuse", "no_kb_article"

    return {
        "model_version": MODEL_VERSION,
        "action": action,
        "refuse_reason": reason,
        "refuse_reason_text": tb.REFUSE_TEXT.get(reason) if reason else None,
        "predicted": {"category": cat, "subcategory": sub, "confidence": conf,
                      "priority": priority, "route_group": GROUPS[cat],
                      "routing_confidence": conf},
        "signals": signals,
        "entities": ents,
        "text": text_out,
        "citations": citations if action == "draft" else [],
    }


# ---------------------------------------------------------------- offline eval
def run_eval(data_dir, limit, fn=None, label=None):
    """fn lets another engine (see triage_llm.py) be scored on the same gold labels."""
    fn = fn or triage

    def load(p):
        with open(os.path.join(data_dir, p), "r", encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    tickets = load("pilot/tickets.jsonl")[:limit]
    golds = {g["ticket_id"]: g for g in load("pilot/gold_labels.jsonl")}
    customers = {c["customer_id"]: c for c in load("reference/customers.jsonl")}
    orders = {o["order_id"]: o for o in load("reference/orders.jsonl")}
    kb = load("reference/kb_articles.jsonl")

    n = cat_ok = sub_ok = route_ok = act_ok = prio_ok = 0
    ent_tp = ent_fp = ent_fn = 0
    confusion = {}
    for t in tickets:
        g = golds[t["ticket_id"]]
        text = ((t.get("subject") or "") + "\n" + t["body"]).strip()
        r = fn(text, customers.get(t["customer_id"]), orders, kb,
               repeat=bool(t["prior_ticket_ids"]))
        n += 1
        if label and n % 10 == 0:
            print(f"  ...{n}/{len(tickets)}", end="\r", flush=True)
        p = r["predicted"]
        cat_ok += p["category"] == g["category"]
        sub_ok += p["subcategory"] == g["subcategory"]
        route_ok += p["route_group"] == g["route_group"]
        act_ok += r["action"] == g["expected_action"]
        prio_ok += p["priority"] == g["priority"]
        if p["category"] != g["category"]:
            key = f"{g['category']} → {p['category']}"
            confusion[key] = confusion.get(key, 0) + 1
        gold_ents = {(e["type"], e["text"]) for e in g["entities"] if e["field"] == "body"}
        pred_ents = {(e["type"], e["text"]) for e in r["entities"]}
        ent_tp += len(gold_ents & pred_ents)
        ent_fp += len(pred_ents - gold_ents)
        ent_fn += len(gold_ents - pred_ents)

    prec = ent_tp / (ent_tp + ent_fp) if ent_tp + ent_fp else 0
    rec = ent_tp / (ent_tp + ent_fn) if ent_tp + ent_fn else 0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0
    print(f"Двигун {label or MODEL_VERSION} на {n} тікетах (голд-мітки з {data_dir})")
    print(f"  Категорія (FR-1)        {cat_ok / n:6.1%}")
    print(f"  Підкатегорія            {sub_ok / n:6.1%}")
    print(f"  Маршрут (FR-4)          {route_ok / n:6.1%}   ціль ≥ 94%")
    print(f"  Пріоритет (FR-3)        {prio_ok / n:6.1%}")
    print(f"  Рішення draft/refuse    {act_ok / n:6.1%}")
    print(f"  Сутності (FR-2) F1      {f1:6.1%}   (P {prec:.1%} / R {rec:.1%})")
    top = sorted(confusion.items(), key=lambda kv: -kv[1])[:5]
    if top:
        print("  Топ помилок класифікації: " + ", ".join(f"{k} ×{v}" for k, v in top))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", action="store_true")
    ap.add_argument("--data", default="data")
    ap.add_argument("--limit", type=int, default=500)
    ap.add_argument("--text")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if args.eval:
        run_eval(args.data, args.limit)
    elif args.text:
        print(json.dumps(triage(args.text), ensure_ascii=False, indent=2))
    else:
        ap.error("вкажіть --eval або --text")


if __name__ == "__main__":
    main()

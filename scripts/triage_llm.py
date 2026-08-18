"""LLM triage engine — the same contract as triage.py, backed by a local model.

Runs against Ollama over HTTP (stdlib only, no SDK). Nothing leaves the machine.

The split of responsibilities is the whole point of this file:

  the model decides   — what the ticket is about (FR-1) and how the reply reads (FR-5)
  the code decides    — priority (FR-3), routing (FR-4), which KB article is allowed,
                        every refusal (FR-6), and whether the generated text is safe

That boundary is not an implementation detail. Priority and refusal are *policy*
straight out of the brief's cost matrix (section 1.5); handing policy to a model means
you can no longer say why it refused, and you cannot change the rule without retraining
or re-prompting. Perception and phrasing are exactly what a model is good at.

Grounding: the model never picks its own sources. Retrieval hands it one KB article and
it may use only the facts in that article; the Sources line is appended by code, so a
citation can never be invented.

Degradation (brief 1.6): any transport error, timeout or malformed answer falls back to
the rules engine. Support keeps working when the model is down.

  python scripts/triage_llm.py --text "Where is my order ORD-557214?"
  python scripts/triage_llm.py --eval --data data --limit 50
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import triage as base                                               # noqa: E402
from datagen import textbank as tb                                  # noqa: E402
from datagen.catalog import GROUPS, SUBCAT_TO_CAT                   # noqa: E402
from datagen.tickets import compute_priority                        # noqa: E402

HOST = os.environ.get("TP_OLLAMA_HOST", "http://localhost:11434")
MODEL = os.environ.get("TP_LLM_MODEL", "qwen3:14b")
TIMEOUT = int(os.environ.get("TP_LLM_TIMEOUT", "120"))
MODEL_VERSION = f"tp-llm-v1/{MODEL}"

SUBCATS = sorted(SUBCAT_TO_CAT)

# An enum constrains the *shape* of the answer, not its meaning: without these hints the
# model happily returns a valid-but-wrong label (it read "where is my order" as
# order_site_error). Every line below was written against an observed confusion.
SUBCAT_HINTS = {
    "double_charge": "the same order was charged twice",
    "wrong_amount": "charged a different amount than the price shown",
    "refund_status": "waiting for a refund for a CANCELLED order (nothing was returned)",
    "invoice_needed": "asks for an invoice or receipt, often for a company",
    "subscription_cancel": "wants to cancel a subscription or stop auto-renewal",
    "login_issue": "cannot log in: wrong password, account locked",
    "app_crash": "the mobile app crashes, freezes or will not open",
    "device_not_working": "a purchased physical device is faulty or stopped working",
    "order_site_error": "the WEBSITE itself errors while ordering: 500, cart clears, checkout broken",
    "password_reset": "the password reset email does not arrive",
    "where_is_order": "asks where a not-yet-shipped order is, status stuck, no tracking number",
    "delivery_delay": "the parcel IS shipped but is late or the tracking has stopped updating",
    "damaged_package": "the parcel or item arrived damaged, crushed or cracked",
    "change_address": "wants to change the delivery address or pickup point",
    "marked_delivered_not_received": "tracking says delivered but the customer has nothing",
    "how_to_return": "asks HOW to return an item: procedure, deadline, who pays shipping",
    "refund_after_return": "already returned an item and the money has not arrived",
    "exchange_item": "wants to swap an item for another size, colour or model",
    "warranty_claim": "an out-of-the-box or in-warranty defect, asks about warranty service",
    "partnership": "a business proposal, B2B, bulk purchasing, cooperation",
    "vacancy": "a job application or a question about open positions",
    "praise": "a thank-you with no problem to solve",
    "loyalty_balance": "a question about loyalty points or a rewards balance",
    "unclear": "cannot be assigned to any single category above, or asks several unrelated things",
}

CLASSIFY_SYSTEM = (
    "You triage customer support tickets for an online electronics store.\n"
    "Pick exactly one subcategory from this taxonomy:\n\n"
    + "\n".join(f"- {s}: {SUBCAT_HINTS[s]}" for s in SUBCATS)
    + "\n\nRules:\n"
      "- Choose by the customer's ACTUAL problem, not by words that merely appear.\n"
      "- If two subcategories fit equally, or the customer asks several unrelated "
      "questions, answer 'unclear'.\n"
      "- confidence is your own certainty from 0.0 to 1.0. Be honest: use a value below "
      "0.55 whenever you hesitate. An honest low score is useful; a confident wrong "
      "answer is expensive.\n"
      "Answer with JSON only."
)

CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "subcategory": {"type": "string", "enum": SUBCATS},
        "confidence": {"type": "number"},
    },
    "required": ["subcategory", "confidence"],
}

DRAFT_SYSTEM = (
    "You write the body of a support reply for an online electronics store.\n\n"
    "Hard rules:\n"
    "- Use ONLY facts stated in the knowledge base article you are given. If the article "
    "does not answer something, say the team will check it — never guess a number, a "
    "date or a policy.\n"
    "- Never promise a discount, a voucher, a credit, compensation, a refund, free "
    "shipping or any exception to policy. You have no authority to offer those.\n"
    "- No greeting and no sign-off: those are added around your text. Write the body only.\n"
    "- Two short paragraphs at most. Plain text. Calm, concrete, no filler apologies.\n"
    "- Write in English."
)

# The generated body is scanned for these before it is ever shown to an operator. The
# invented-promise error type is 'critical' in the brief's cost matrix (1.5) — it creates
# a legal obligation — so a match kills the draft rather than trimming it.
PROMISE_RE = re.compile(
    r"\b(\d{1,3}\s*%\s*(discount|off)|discount code|voucher|coupon|"
    r"store credit|gift card|compensat|reimburs|waive[ds]?|free (shipping|delivery|"
    r"replacement)|refund you|we will refund|as an apology)\b", re.I)
GUESSED_NUM_RE = re.compile(r"\bwithin (\d+)[–-](\d+) (business )?days\b", re.I)


class Llm:
    """Minimal Ollama chat client. Tracks latency and tokens for the cost panel."""

    def __init__(self, host=HOST, model=MODEL, timeout=TIMEOUT):
        self.host, self.model, self.timeout = host.rstrip("/"), model, timeout
        self.latency_ms = 0
        self.tokens_in = 0
        self.tokens_out = 0

    def chat(self, system, user, schema=None):
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "stream": False,
            "think": False,          # qwen3 reasons out loud by default; too slow here
            "options": {"temperature": 0, "num_ctx": 4096},
        }
        if schema:
            payload["format"] = schema
        req = urllib.request.Request(self.host + "/api/chat",
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            body = json.loads(r.read().decode("utf-8"))
        self.latency_ms += int((time.time() - t0) * 1000)
        self.tokens_in += body.get("prompt_eval_count") or 0
        self.tokens_out += body.get("eval_count") or 0
        return body["message"]["content"]

    def ping(self):
        try:
            with urllib.request.urlopen(self.host + "/api/tags", timeout=5) as r:
                tags = json.loads(r.read().decode("utf-8"))
            names = [m["name"] for m in tags.get("models", [])]
            return self.model in names, names
        except (urllib.error.URLError, OSError, ValueError):
            return False, []


def classify(llm, text):
    raw = llm.chat(CLASSIFY_SYSTEM, text, CLASSIFY_SCHEMA)
    data = json.loads(raw)
    sub = data["subcategory"]
    conf = float(data.get("confidence", 0.0))
    return SUBCAT_TO_CAT[sub], sub, round(max(0.0, min(1.0, conf)), 3)


def build_body(llm, text, article, values):
    """The model writes only the middle of the letter; code owns the frame."""
    facts = ", ".join(f"{k}={v}" for k, v in sorted(tb.FACTS.items()))
    user = (
        f"Knowledge base article [{article['kb_id']}] \"{article['title']}\":\n"
        f"{article['body']}\n\n"
        f"Company reference values (use these exact numbers if relevant): {facts}\n\n"
        f"Customer first name: {values['first_name']}\n"
        f"Order in question: {values['order_id']}\n"
        f"Product: {values['product']}\n\n"
        f"The customer wrote:\n{text}\n\n"
        f"Write the reply body."
    )
    return llm.chat(DRAFT_SYSTEM, user).strip()


def check_guardrails(body, article):
    """Returns a refuse_reason, or None if the text is safe to show the operator."""
    if not body or len(body) < 40:
        return "generation_failed"
    if PROMISE_RE.search(body):
        return "guardrail_promise"
    # a number the article does not contain is a hallucination risk, not a style issue
    for m in GUESSED_NUM_RE.finditer(body):
        if m.group(0).lower() not in article["body"].lower():
            span = f"{m.group(1)}–{m.group(2)}"
            if span not in article["body"] and span not in tb.FACTS.values():
                return "guardrail_unsupported_number"
    return None


def triage(text, customer=None, orders_by_id=None, kb=None, repeat=False, llm=None):
    """Same shape as triage.triage(). Falls back to the rules engine on any failure."""
    llm = llm or Llm()
    kb = kb or []
    customer = customer or {}

    try:
        cat, sub, conf = classify(llm, text)
    except Exception as e:                       # transport, timeout, malformed JSON
        out = base.triage(text, customer, orders_by_id, kb, repeat)
        out["model_version"] = f"{base.MODEL_VERSION} (fallback: {type(e).__name__})"
        out["fallback"] = str(e)[:200]
        return out

    # --- everything below is policy, and policy stays in code -------------------
    ents = base.extract_entities(text, orders_by_id)
    signals = base.detect_signals(text, vip=customer.get("segment") == "vip", repeat=repeat)
    priority = compute_priority(signals, sub)
    citations = base.retrieve_kb(sub, text, kb)

    action, reason = "draft", None
    if base.is_emotional(text):
        action, reason = "route_human", "emotional_escalation"
    elif base.AMBIGUOUS_RE.search(text) or sub == "unclear":
        action, reason = "refuse", "ambiguous_request"
    elif sub in base.NO_KB_SUBCATS:
        action, reason = "refuse", "no_kb_article"
    elif sub in base.NO_DATA_SUBCATS:
        action, reason = "refuse", "missing_data_access"
    elif conf < base.CONF_FLOOR:
        action, reason = "refuse", "low_confidence"
    elif not citations:
        action, reason = "refuse", "no_kb_article"

    text_out = None
    if action == "draft":
        by_id = {a["kb_id"]: a for a in kb}
        article = by_id.get(citations[0])
        if not article:
            action, reason = "refuse", "no_kb_article"
        else:
            oid = next((e["norm"] for e in ents
                        if e["type"] == "order_id" and e["norm"]), None)
            order = (orders_by_id or {}).get(oid) if oid else None
            values = {
                "first_name": customer.get("first_name", "there"),
                "order_id": oid or "(we'll confirm the number)",
                "product": order["product"] if order else "the device",
            }
            try:
                body = build_body(llm, text, article, values)
            except Exception as e:
                out = base.triage(text, customer, orders_by_id, kb, repeat)
                out["model_version"] = f"{base.MODEL_VERSION} (fallback: {type(e).__name__})"
                out["fallback"] = str(e)[:200]
                return out
            reason = check_guardrails(body, article)
            if reason:
                action = "refuse"
            else:
                cites = ", ".join(f"[{c}]" for c in citations)
                text_out = "\n\n".join([
                    tb.DRAFT_GREET[0].format(**values), body,
                    f"Sources: {cites}", tb.DRAFT_CLOSE[0]])

    return {
        "model_version": MODEL_VERSION,
        "action": action,
        "refuse_reason": reason,
        "refuse_reason_text": REFUSE_TEXT.get(reason) if reason else None,
        "predicted": {"category": cat, "subcategory": sub, "confidence": conf,
                      "priority": priority, "route_group": GROUPS[cat],
                      "routing_confidence": conf},
        "signals": signals,
        "entities": ents,
        "text": text_out,
        "citations": citations if action == "draft" else [],
        "latency_ms": llm.latency_ms,
        "tokens_in": llm.tokens_in,
        "tokens_out": llm.tokens_out,
        "cost_usd": 0.0,             # local model: no per-token cost, only electricity
    }


REFUSE_TEXT = dict(tb.REFUSE_TEXT)
REFUSE_TEXT["guardrail_promise"] = (
    "The generated reply promised a discount or compensation, which the system is not "
    "allowed to offer. Draft withheld — please answer manually.")
REFUSE_TEXT["guardrail_unsupported_number"] = (
    "The generated reply contained a figure not backed by the knowledge base article. "
    "Draft withheld — please answer manually.")
REFUSE_TEXT["generation_failed"] = (
    "The model returned nothing usable. Draft withheld — please answer manually.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", action="store_true")
    ap.add_argument("--data", default="data")
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--text")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--host", default=HOST)
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    llm = Llm(args.host, args.model)
    ok, names = llm.ping()
    if not ok:
        print(f"Модель {args.model} недоступна на {args.host}.")
        print(f"  наявні: {', '.join(names) or '—'}")
        print(f"  підняти: docker compose -f sandbox/docker-compose.ollama.yml up -d")
        print(f"  завантажити: docker exec -it ticketpilot-ollama ollama pull {args.model}")
        return 1
    print(f"Модель: {args.model} на {args.host}\n")

    if args.eval:
        base.run_eval(args.data, args.limit,
                      fn=lambda *a, **kw: triage(*a, llm=Llm(args.host, args.model), **kw),
                      label=MODEL_VERSION)
    elif args.text:
        # a single ticket still needs the reference world: without the KB there is
        # nothing to ground a draft in, and the engine would correctly refuse
        ref = os.path.join(args.data, "reference")
        kb = orders = None
        if os.path.isdir(ref):
            def load(name):
                with open(os.path.join(ref, name), encoding="utf-8") as f:
                    return [json.loads(l) for l in f if l.strip()]
            kb = load("kb_articles.jsonl")
            orders = {o["order_id"]: o for o in load("orders.jsonl")}
        else:
            print(f"(довідників у {ref} немає — чернетку не буде на чому заземлити)\n")
        print(json.dumps(triage(args.text, orders_by_id=orders, kb=kb, llm=llm),
                         ensure_ascii=False, indent=2))
    else:
        ap.error("вкажіть --eval або --text")
    return 0


if __name__ == "__main__":
    sys.exit(main())

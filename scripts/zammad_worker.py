"""The add-on skeleton: triage Zammad tickets and collect operator feedback.

Two passes, both idempotent:

  triage    — every ticket without the `tp:triaged` tag gets classified, routed,
              tagged and an internal note with the draft (FR-1..FR-6).
              Records are appended to data/live/drafts.jsonl.
  feedback  — every triaged ticket that already has an outgoing agent reply is
              compared against the draft -> accepted / edited / rejected (FR-7).
              Records are appended to data/live/operator_actions.jsonl.

  python scripts/zammad_worker.py --login admin@technova.test --password ... --pass both
"""

import argparse
import difflib
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import triage as rules_engine                       # noqa: E402
from zammad_seed import Api, load_jsonl             # noqa: E402

# Which engine does the triage. Set once in main(); pass_triage only knows the contract,
# which is the point — swapping the engine changes nothing downstream.
ENGINE = rules_engine.triage
MODEL_VERSION = rules_engine.MODEL_VERSION


def use_engine(name, host=None, model=None):
    """'rules' or 'llm'. Returns the human-readable version string."""
    global ENGINE, MODEL_VERSION
    if name == "rules":
        ENGINE, MODEL_VERSION = rules_engine.triage, rules_engine.MODEL_VERSION
        return MODEL_VERSION
    import triage_llm                                # noqa: E402  (optional dependency)
    llm = triage_llm.Llm(host or triage_llm.HOST, model or triage_llm.MODEL)
    ok, names = llm.ping()
    if not ok:
        raise SystemExit(f"Модель {llm.model} недоступна на {llm.host}. "
                         f"Наявні: {', '.join(names) or '—'}")
    # a fresh client per ticket, so latency and tokens are per-ticket, not cumulative
    ENGINE = lambda *a, **kw: triage_llm.triage(          # noqa: E731
        *a, llm=triage_llm.Llm(llm.host, llm.model), **kw)
    MODEL_VERSION = triage_llm.MODEL_VERSION
    return MODEL_VERSION

TRIAGED_TAG = "tp:triaged"
DRAFT_SUBJECT = "AI draft — review before sending"
META_SEP = "\n\n---\n"
PRIORITY_ID = {"P1": 3, "P2": 2, "P3": 1}
LIVE_DIR = os.path.join(ROOT, "data", "live")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append_jsonl(name, row):
    os.makedirs(LIVE_DIR, exist_ok=True)
    with open(os.path.join(LIVE_DIR, name), "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


class Helpdesk:
    """Everything the add-on needs from the ticket system — the port to reimplement
    for another helpdesk."""

    def __init__(self, api):
        self.api = api
        self.groups = {g["name"]: g["id"] for g in api.call("GET", "/api/v1/groups")}

    def open_tickets(self, limit=100):
        return self.api.call("GET", f"/api/v1/tickets?per_page={limit}&page=1") or []

    def tags(self, tid):
        r = self.api.call("GET", f"/api/v1/tags?object=Ticket&o_id={tid}") or {}
        return set(r.get("tags") or [])

    def add_tag(self, tid, tag):
        self.api.call("POST", f"/api/v1/tags/add?object=Ticket&o_id={tid}&item={tag}")

    def articles(self, tid):
        return self.api.call("GET", f"/api/v1/ticket_articles/by_ticket/{tid}") or []

    def customer(self, uid):
        return self.api.call("GET", f"/api/v1/users/{uid}", ok404=True) or {}

    def set_routing(self, tid, group, priority):
        self.api.call("PUT", f"/api/v1/tickets/{tid}",
                      {"group_id": self.groups[group], "priority_id": PRIORITY_ID[priority]})

    def post_note(self, tid, subject, body):
        self.api.call("POST", "/api/v1/ticket_articles",
                      {"ticket_id": tid, "subject": subject, "body": body, "type": "note",
                       "internal": True, "content_type": "text/plain"})

    def send_reply(self, tid, to, subject, body):
        return self.api.call("POST", "/api/v1/ticket_articles",
                             {"ticket_id": tid, "to": to, "subject": subject, "body": body,
                              "type": "email", "internal": False,
                              "content_type": "text/plain"})


def load_reference(data_dir):
    ref = os.path.join(data_dir, "reference")
    customers = {c["email"].lower(): c for c in load_jsonl(os.path.join(ref, "customers.jsonl"))}
    orders = {o["order_id"]: o for o in load_jsonl(os.path.join(ref, "orders.jsonl"))}
    kb = load_jsonl(os.path.join(ref, "kb_articles.jsonl"))
    return customers, orders, kb


BLOCK_END_RE = re.compile(r"(?i)</(div|p|li|tr|h[1-6]|blockquote)>")
BR_RE = re.compile(r"(?i)<br\s*/?>")
TAG_RE = re.compile(r"<[^>]+>")
BLANKS_RE = re.compile(r"\n{3,}")


def to_text(body, content_type=None):
    """Zammad stores what the agent typed in the UI as HTML, while our draft note is
    plain text. Without this the diff counts every <div> as an operator edit and a
    verbatim send shows up as ~16% rewritten."""
    if not body:
        return ""
    s = body
    if "html" in (content_type or "").lower() or "<" in s:
        s = BR_RE.sub("\n", s)
        s = BLOCK_END_RE.sub("\n", s)
        s = TAG_RE.sub("", s)
        s = html.unescape(s)
    s = "\n".join(line.rstrip() for line in s.replace("\r\n", "\n").split("\n"))
    return BLANKS_RE.sub("\n\n", s).strip()


def norm_ws(s):
    return re.sub(r"\s+", " ", s).strip()


def first_customer_text(articles):
    for a in articles:
        if a.get("sender") == "Customer":
            return ((a.get("subject") or "") + "\n" + (a.get("body") or "")).strip()
    return None


def note_body(result):
    p = result["predicted"]
    meta = (f"category: {p['category']}/{p['subcategory']} (conf {p['confidence']})\n"
            f"routing: {p['route_group']} (conf {p['routing_confidence']}) · "
            f"priority: {p['priority']} · signals: {', '.join(result['signals']) or '—'} · "
            f"model: {result['model_version']}")
    if result["action"] == "draft":
        return DRAFT_SUBJECT, result["text"] + META_SEP + meta
    if result["action"] == "refuse":
        return (f"AI refused to draft ({result['refuse_reason']})",
                f"{result['refuse_reason_text']}\nОператор відповідає вручну."
                + META_SEP + meta)
    return ("AI: emotionally charged — routed to a human",
            "Чернетка не генерується за політикою." + META_SEP + meta)


def pass_triage(hd, data_dir, verbose=True):
    customers, orders, kb = load_reference(data_dir)
    done = []
    for t in hd.open_tickets():
        if TRIAGED_TAG in hd.tags(t["id"]):
            continue
        arts = hd.articles(t["id"])
        text = first_customer_text(arts)
        if not text:
            continue
        cust_rec = hd.customer(t["customer_id"])
        cust = customers.get((cust_rec.get("email") or "").lower(), {})
        if not cust:
            cust = {"first_name": cust_rec.get("firstname") or "there",
                    "segment": "regular"}
        r = ENGINE(text, cust, orders, kb, repeat=False)

        p = r["predicted"]
        hd.set_routing(t["id"], p["route_group"], p["priority"])
        for tag in [f"cat:{p['category']}", f"sub:{p['subcategory']}", TRIAGED_TAG]:
            hd.add_tag(t["id"], tag)
        subject, body = note_body(r)
        hd.post_note(t["id"], subject, body)

        append_jsonl("drafts.jsonl", {
            "ticket_number": t["number"], "zammad_id": t["id"], "created_at": now_iso(),
            "title": t.get("title"), "customer_email": cust_rec.get("email"),
            "customer_name": cust.get("name") or cust_rec.get("firstname"),
            "refuse_reason_text": r["refuse_reason_text"],
            **{k: r[k] for k in ("model_version", "action", "refuse_reason",
                                 "predicted", "entities", "text", "citations")},
        })
        done.append((t["number"], r["action"], p["category"], p["subcategory"]))
        if verbose:
            print(f"  #{t['number']}  {r['action']:<11} {p['category']}/{p['subcategory']}"
                  f"  → {p['route_group']} {p['priority']}")
    return done


def pass_feedback(hd, verbose=True):
    seen = set()
    path = os.path.join(LIVE_DIR, "operator_actions.jsonl")
    if os.path.exists(path):
        seen = {r["zammad_id"] for r in load_jsonl(path)}
    out = []
    for t in hd.open_tickets():
        if t["id"] in seen or TRIAGED_TAG not in hd.tags(t["id"]):
            continue
        arts = hd.articles(t["id"])
        draft = next((a for a in arts
                      if a.get("internal") and (a.get("subject") or "").startswith("AI draft")), None)
        if not draft:
            continue
        sent = next((a for a in arts
                     if a.get("type") == "email" and not a.get("internal")
                     and a.get("sender") == "Agent" and a["id"] > draft["id"]), None)
        if not sent:
            continue
        draft_text = to_text(draft.get("body"), draft.get("content_type")).split(META_SEP)[0].strip()
        sent_text = to_text(sent.get("body"), sent.get("content_type"))
        ratio = 1 - difflib.SequenceMatcher(None, norm_ws(draft_text),
                                            norm_ws(sent_text)).ratio()
        if ratio < 0.02:
            action = "accepted"
        elif ratio < 0.60:
            action = "edited"
        else:
            action = "rejected"
        row = {"zammad_id": t["id"], "ticket_number": t["number"], "action": action,
               "edit_ratio": round(ratio, 3), "accepted_by_rule": ratio < 0.20,
               "decided_at": sent.get("created_at"), "operator": sent.get("created_by_id"),
               "draft_text": draft_text, "sent_text": (sent.get("body") or "").strip(),
               "diff": "\n".join(difflib.unified_diff(
                   draft_text.splitlines(), sent_text.splitlines(),
                   fromfile="draft", tofile="sent", lineterm=""))}
        append_jsonl("operator_actions.jsonl", row)
        out.append(row)
        if verbose:
            print(f"  #{t['number']}  {action:<9} правок {ratio:.0%}"
                  f"  {'(рахується прийнятою)' if row['accepted_by_rule'] else ''}")
    return out


def run_once(hd, data_dir, phase, verbose=True):
    """One sweep. Returns (triaged, feedback) counts."""
    triaged = feedback = 0
    if phase in ("triage", "both"):
        if verbose:
            print(f"Тріаж ({MODEL_VERSION}):")
        triaged = len(pass_triage(hd, data_dir, verbose=verbose))
        if verbose:
            print(f"  оброблено: {triaged}")
    if phase in ("feedback", "both"):
        if verbose:
            print("Зворотний звʼязок операторів (FR-7):")
        feedback = len(pass_feedback(hd, verbose=verbose))
        if verbose:
            print(f"  нових подій: {feedback}")
    return triaged, feedback


def watch(hd, data_dir, phase, every):
    """Poll forever so the operator can just work in the Zammad UI.

    Both passes are idempotent (tag check / already-seen check), so re-running them
    every few seconds costs nothing and never double-writes.
    """
    print(f"Нагляд за {hd.api.base}: кожні {every} с, фази: {phase}. Ctrl+C — зупинити.\n")
    try:
        while True:
            t, f = run_once(hd, data_dir, phase, verbose=False)
            if t or f:
                stamp = now_iso()[11:19]
                if t:
                    print(f"  [{stamp}] нових чернеток: {t}")
                if f:
                    print(f"  [{stamp}] нових дій оператора: {f}")
            time.sleep(every)
    except KeyboardInterrupt:
        print("\nЗупинено.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--login", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--data", default="data")
    ap.add_argument("--pass", dest="phase", default="both",
                    choices=["triage", "feedback", "both"])
    ap.add_argument("--engine", default="rules", choices=["rules", "llm"],
                    help="rules = triage.py (без моделі), llm = triage_llm.py (Ollama)")
    ap.add_argument("--model", help="назва моделі для --engine llm")
    ap.add_argument("--llm-host", dest="llm_host", help="адреса Ollama")
    ap.add_argument("--watch", action="store_true",
                    help="не виходити, а опитувати Zammad по колу")
    ap.add_argument("--every", type=int, default=5, help="інтервал нагляду, секунд")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    version = use_engine(args.engine, args.llm_host, args.model)
    print(f"Двигун: {version}\n")

    hd = Helpdesk(Api(args.url, args.login, args.password))
    if args.watch:
        watch(hd, args.data, args.phase, args.every)
    else:
        run_once(hd, args.data, args.phase)


if __name__ == "__main__":
    main()

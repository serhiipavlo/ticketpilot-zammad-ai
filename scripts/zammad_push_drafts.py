"""Attach TicketPilot AI results to seeded Zammad tickets as internal notes.

For every seeded ticket (matched via the 'Synthetic ticket TCK-...' note marker)
looks up the simulated system output in data/pilot/drafts.jsonl and posts:
  - draft        -> internal note with the reply draft + sources
  - refuse       -> internal note with the refusal reason (FR-6)
  - route_human  -> internal note "escalated to human, no draft"

  python scripts/zammad_push_drafts.py --login admin@technova.test --password ...
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
from zammad_seed import Api, load_jsonl  # noqa: E402

MARKER = re.compile(r"Synthetic ticket (TCK-\d{8}-\d{5})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--login", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--data", default="data")
    args = ap.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    api = Api(args.url, args.login, args.password)

    drafts = {d["ticket_id"]: d
              for d in load_jsonl(os.path.join(args.data, "pilot", "drafts.jsonl"))}

    zt = api.call("GET", "/api/v1/tickets?per_page=100&page=1") or []
    matched = 0
    noted = []
    for z in zt:
        m = MARKER.search(z.get("note") or "")
        if not m:
            continue
        matched += 1
        src = m.group(1)
        d = drafts.get(src)
        if not d:
            continue  # ctrl/none arm — AI не застосовувався
        p = d["predicted"]
        meta = (f"category: {p['category']}/{p['subcategory']} (conf {p['confidence']})\n"
                f"routing: {p['route_group']} (conf {p['routing_confidence']}) · "
                f"priority: {p['priority']} · latency: {d['latency_ms']} ms · "
                f"model: {d['model_version']}")
        if d["action"] == "draft":
            subject = "AI draft — review before sending"
            body = d["text"] + "\n\n---\n" + meta
        elif d["action"] == "refuse":
            subject = f"AI refused to draft ({d['refuse_reason']})"
            body = (f"{d['refuse_reason_text'] or d['refuse_reason']}\n"
                    f"Оператор відповідає вручну.\n\n---\n{meta}")
        else:
            subject = "AI: emotionally charged — routed to human"
            body = f"Чернетка не генерується за політикою.\n\n---\n{meta}"
        api.call("POST", "/api/v1/ticket_articles", {
            "ticket_id": z["id"],
            "subject": subject,
            "body": body,
            "type": "note",
            "internal": True,
            "content_type": "text/plain",
        })
        noted.append((z["number"], d["action"], src))
        print(f"  #{z['number']}  {d['action']:<11} {src}")

    print(f"\nЗнайдено засіяних тікетів: {matched}, додано нотаток: {len(noted)}")
    if noted:
        print("Відкрий у Zammad будь-який із цих номерів — нотатка в стрічці тікета.")


if __name__ == "__main__":
    main()

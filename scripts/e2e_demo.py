"""End-to-end walkthrough: customer email -> ticket -> triage -> draft -> reply -> metrics.

Every step runs against the real local stack (Zammad + Mailpit); nothing is faked
except the customer, who is a script sending SMTP into the local mail trap.

  python scripts/e2e_demo.py --login admin@technova.test --password ...
"""

import argparse
import json
import os
import smtplib
import subprocess
import sys
import time
import urllib.request
from email.mime.text import MIMEText

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zammad_seed import Api                                          # noqa: E402
from zammad_worker import (DRAFT_SUBJECT, Helpdesk, META_SEP,        # noqa: E402
                           pass_feedback, pass_triage)

RAILS = "zammad-docker-compose-zammad-railsserver-1"
SCENARIO = {
    "from_name": "Nina Carter",
    "from_addr": "nina.carter@customer.test",
    "subject": "Parcel says delivered but I have nothing",
    "body": ("Hello,\n\nMy order ORD-{oid} is marked as \"delivered\" since 07/22, "
             "but I never received it. The pickup point says they don't see it either. "
             "I paid $129 on the website.\n\nCould you check what happened?\n\nNina"),
}


def step(n, title):
    print(f"\n{'=' * 74}\n{n}. {title}\n{'-' * 74}")


def wait_for(fn, seconds, what):
    for _ in range(seconds):
        v = fn()
        if v:
            return v
        time.sleep(1)
    print(f"  ! {what} не дочекалися за {seconds} с")
    return None


def mailpit(path):
    with urllib.request.urlopen("http://localhost:8025" + path, timeout=10) as r:
        return json.loads(r.read().decode())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--login", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--data", default="data")
    ap.add_argument("--order", default=None, help="реальний ORD-… з reference/orders.jsonl")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    hd = Helpdesk(Api(args.url, args.login, args.password))

    # pick a real order so entity resolution has something to hit
    order_id = args.order
    if not order_id:
        with open(os.path.join(args.data, "reference", "orders.jsonl"), encoding="utf-8") as f:
            order_id = json.loads(f.readline())["order_id"]
    subject = SCENARIO["subject"]
    body = SCENARIO["body"].format(oid=order_id.split("-")[1])

    # ---------------------------------------------------------------- 1
    step(1, "Клієнт пише листа (SMTP → локальна пастка на :2525)")
    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = f"{SCENARIO['from_name']} <{SCENARIO['from_addr']}>"
    msg["To"] = "support@technova.test"
    s = smtplib.SMTP("localhost", 2525, timeout=15)
    s.send_message(msg)
    s.quit()
    print(f"  від: {SCENARIO['from_addr']}\n  тема: {subject}\n  замовлення в тексті: {order_id}")

    # ---------------------------------------------------------------- 2
    step(2, "Zammad забирає пошту і створює тікет")
    subprocess.run(["docker", "exec", RAILS, "bundle", "exec", "rails", "runner",
                    "Channel.where(area: 'Email::Account').each { |c| c.fetch(true) }"],
                   capture_output=True, timeout=300)

    def find_ticket():
        for t in hd.open_tickets():
            if t["title"] == subject:
                return t
        return None

    ticket = wait_for(find_ticket, 60, "тікет")
    if not ticket:
        return 1
    print(f"  тікет #{ticket['number']} (id={ticket['id']}), група: "
          f"{[k for k, v in hd.groups.items() if v == ticket['group_id']][0]}, "
          f"клієнт створений автоматично")

    # ---------------------------------------------------------------- 3
    step(3, "Надбудова: тріаж, маршрутизація, чернетка (FR-1..FR-6)")
    t0 = time.time()
    pass_triage(hd, args.data)
    print(f"  час обробки: {time.time() - t0:.1f} с")

    arts = hd.articles(ticket["id"])
    note = next((a for a in arts if a.get("internal")
                 and (a.get("subject") or "").startswith("AI")), None)
    if not note:
        print("  ! нотатки немає")
        return 1
    fresh = hd.api.call("GET", f"/api/v1/tickets/{ticket['id']}")
    gname = [k for k, v in hd.groups.items() if v == fresh["group_id"]][0]
    print(f"  тікет перемарштутизовано: {gname}, пріоритет id={fresh['priority_id']}")
    print(f"  теги: {', '.join(sorted(hd.tags(ticket['id'])))}")
    print(f"\n  ── внутрішня нотатка «{note['subject']}» ──")
    for line in (note["body"] or "").splitlines():
        print("  | " + line)

    # ---------------------------------------------------------------- 4
    step(4, "Оператор редагує чернетку і відправляє відповідь")
    draft_text = (note["body"] or "").split(META_SEP)[0].strip()
    edited = draft_text.replace(
        "Hi ", "Hi ", 1) + "\n\nP.S. I have opened the trace request already — " \
                           "you will hear from us within 3 business days."
    sent = hd.send_reply(ticket["id"], SCENARIO["from_addr"], "Re: " + subject, edited)
    print(f"  відправлено статтю id={sent['id']} на {SCENARIO['from_addr']}")

    def delivered():
        a = hd.api.call("GET", f"/api/v1/ticket_articles/{sent['id']}")
        return (a.get("preferences") or {}).get("delivery_status")

    print(f"  статус доставки: {wait_for(delivered, 90, 'delivery_status')}")

    # ---------------------------------------------------------------- 5
    step(5, "Лист лежить у поштовій скриньці клієнта (Mailpit :8025)")

    def in_mailpit():
        for m in mailpit("/api/v1/messages").get("messages", []):
            if SCENARIO["from_addr"] in [x["Address"] for x in m.get("To", [])]:
                return m
        return None

    m = wait_for(in_mailpit, 60, "лист у Mailpit")
    if m:
        print(f"  «{m['Subject']}» → {m['To'][0]['Address']}")

    # ---------------------------------------------------------------- 6
    step(6, "Збір зворотного звʼязку: чернетка vs відправлене (FR-7)")
    fb = pass_feedback(hd)
    mine = [r for r in fb if r["zammad_id"] == ticket["id"]]
    if not mine:
        print("  подію вже було зафіксовано раніше")

    # ---------------------------------------------------------------- 7
    step(7, "Що записано у власне сховище надбудови")
    for name in ("drafts.jsonl", "operator_actions.jsonl"):
        p = os.path.join(ROOT, "data", "live", name)
        n = sum(1 for _ in open(p, encoding="utf-8")) if os.path.exists(p) else 0
        print(f"  data/live/{name:<24} {n} рядків")
    print(f"\n  Zammad:  {args.url}/#ticket/zoom/{ticket['id']}")
    print("  Mailpit: http://localhost:8025")
    print("  Панель:  http://127.0.0.1:8765")
    return 0


if __name__ == "__main__":
    sys.exit(main())

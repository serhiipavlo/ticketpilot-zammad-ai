"""Inject a handful of customer emails into the sandbox — the start of the manual flow.

Each scenario is a real SMTP message sent to the inbound mail trap (:2525). Zammad
polls that mailbox and turns every message into a ticket, creating the customer on
the fly — exactly what happens with a real support mailbox.

The four scenarios are chosen so that the triage engine takes a different branch on
each one, which is what makes the board worth looking at:

  1. where_is_order  -> draft      (для сценарію «прийняв без змін»)
  2. how_to_return   -> draft      (для сценарію «відредагував»)
  3. vacancy         -> refuse     (немає статті в базі знань, FR-6)
  4. delivery_delay  -> route_human (емоційне звернення, чернетка не генерується)

  python scripts/demo_inbox.py --login admin@technova.test --password ...
"""

import argparse
import os
import smtplib
import subprocess
import sys
import time
from email.mime.text import MIMEText

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zammad_seed import Api                                          # noqa: E402
from zammad_worker import Helpdesk                                   # noqa: E402

RAILS = "zammad-docker-compose-zammad-railsserver-1"
SUPPORT = "support@technova.test"
SMTP_PORT = 2525

# Addresses and order numbers are real rows from data/reference — entity resolution
# and the customer lookup in the worker only work if they resolve to something.
SCENARIOS = [
    {
        "key": "accept",
        "hint": "чернетка буде згенерована — відправ її БЕЗ ЗМІН",
        "name": "Kevin Davis",
        "addr": "k.davis80@gmail.com",
        "subject": "Where is my order ORD-557214?",
        "body": ("Hello,\n\n"
                 "Where is my order ORD-557214? The status says being packed for four "
                 "days now and there is no tracking number yet. When will it ship?\n\n"
                 "Thanks,\nKevin"),
    },
    {
        "key": "edit",
        "hint": "чернетка буде згенерована — ВІДРЕДАГУЙ її перед відправкою",
        "name": "Hannah Davis",
        "addr": "h.davis@gmail.com",
        "subject": "Product return",
        "body": ("Hi,\n\n"
                 "I would like to return the BoomCube 30 speaker from order ORD-385130. "
                 "What is the return procedure and who pays for shipping?\n\n"
                 "Hannah"),
    },
    {
        "key": "refuse",
        "hint": "система відмовиться (no_kb_article) — чернетки не буде",
        "name": "Chloe Martin",
        "addr": "c.martin@gmail.com",
        "subject": "Question about vacancies",
        "body": ("Hello,\n\n"
                 "Do you have any open support agent positions? I have two years of "
                 "experience and would like to send my CV.\n\n"
                 "Best regards,\nChloe"),
    },
    {
        "key": "human",
        "hint": "емоційне звернення — маршрут на людину, чернетки не буде",
        "name": "Sophia Walker",
        "addr": "s.walker95@gmail.com",
        "subject": "This is ridiculous",
        "body": ("This is ridiculous!!! Worst service ever! You promised delivery in "
                 "2 days and it is day five and nothing has changed. I have run out of "
                 "patience.\n\nSophia"),
    },
]


def send(sc):
    msg = MIMEText(sc["body"])
    msg["Subject"] = sc["subject"]
    msg["From"] = f"{sc['name']} <{sc['addr']}>"
    msg["To"] = SUPPORT
    s = smtplib.SMTP("localhost", SMTP_PORT, timeout=15)
    s.send_message(msg)
    s.quit()


def fetch_mail():
    """Ask Zammad to poll the inbound mailbox now instead of waiting for the scheduler."""
    subprocess.run(
        ["docker", "exec", RAILS, "bundle", "exec", "rails", "runner",
         "Channel.where(area: 'Email::Account').each { |c| c.fetch(true) }"],
        capture_output=True, timeout=300)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--login", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--only", help="ключ одного сценарію: accept / edit / refuse / human")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    picked = [s for s in SCENARIOS if not args.only or s["key"] == args.only]
    if not picked:
        raise SystemExit(f"невідомий сценарій: {args.only}")

    print(f"1. Клієнти пишуть на {SUPPORT} (SMTP localhost:{SMTP_PORT})")
    for sc in picked:
        send(sc)
        print(f"   [{sc['key']:<7}] {sc['addr']:<24} «{sc['subject']}»")
        print(f"             {sc['hint']}")

    print("\n2. Zammad забирає пошту (це робить планувальник, підганяємо вручну)")
    hd = Helpdesk(Api(args.url, args.login, args.password))
    before = {t["id"] for t in hd.open_tickets()}
    fetch_mail()

    created = []
    for _ in range(60):
        created = [t for t in hd.open_tickets() if t["id"] not in before]
        if len(created) >= len(picked):
            break
        time.sleep(1)

    for t in sorted(created, key=lambda x: x["id"]):
        print(f"   #{t['number']}  {t['title'][:56]}")
    if len(created) < len(picked):
        print(f"   ! очікували {len(picked)}, створено {len(created)} — "
              f"перевір вхідну скриньку: http://localhost:8026")

    print(f"\n3. Далі запусти тріаж (він і створить чернетки):")
    print(f"   python scripts/zammad_worker.py --login {args.login} --password ... --pass triage")
    print(f"   або постійний нагляд: ... --watch")
    print(f"\n   Вхідна пошта:  http://localhost:8026")
    print(f"   Zammad:        {args.url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

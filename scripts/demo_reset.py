"""Wipe the sandbox back to an empty, predictable state.

Removes every ticket from the local Zammad, empties both Mailpit mailboxes and
truncates the add-on's own live store. The generated dataset in data/reference,
data/pilot and data/baseline is NOT touched — only what the manual demo created.

  python scripts/demo_reset.py --login admin@technova.test --password ... --yes
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zammad_seed import Api                                          # noqa: E402

LIVE_DIR = os.path.join(ROOT, "data", "live")
# shadow.jsonl included so a reset also clears out any earlier engine-alternation A/B
# data -- otherwise a fresh --engine ab run's shadow rows would sit next to stale ones
# keyed by an engine version that no longer matches, and pass_shadow's idempotency
# check would just skip them forever.
LIVE_FILES = ("drafts.jsonl", "operator_actions.jsonl", "shadow.jsonl")
MAILBOXES = {"вихідна пошта (до клієнтів)": 8025, "вхідна пошта (від клієнтів)": 8026}


def try_call(api, method, path):
    """Delete-or-report: one stubborn ticket must not abort the whole reset."""
    try:
        api.call(method, path)
        return True
    except SystemExit as e:
        print(f"    ! {e}")
        return False


def wipe_tickets(api):
    tickets = api.call("GET", "/api/v1/tickets?per_page=200&page=1") or []
    if not tickets:
        print("  тікетів немає — нічого видаляти")
        return 0
    ok = 0
    for t in tickets:
        if try_call(api, "DELETE", f"/api/v1/tickets/{t['id']}"):
            ok += 1
    print(f"  видалено тікетів: {ok}/{len(tickets)}")
    return ok


def wipe_mailbox(port):
    req = urllib.request.Request(f"http://localhost:{port}/api/v1/messages", method="DELETE")
    try:
        with urllib.request.urlopen(req, timeout=15):
            return True
    except (urllib.error.URLError, OSError) as e:
        print(f"    ! Mailpit :{port} недоступний ({e})")
        return False


def wipe_live():
    os.makedirs(LIVE_DIR, exist_ok=True)
    for name in LIVE_FILES:
        path = os.path.join(LIVE_DIR, name)
        n = sum(1 for _ in open(path, encoding="utf-8")) if os.path.exists(path) else 0
        with open(path, "w", encoding="utf-8", newline="\n"):
            pass
        print(f"  data/live/{name:<24} очищено ({n} рядків було)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--login", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--yes", action="store_true", help="без цього нічого не видаляється")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    api = Api(args.url, args.login, args.password)
    tickets = api.call("GET", "/api/v1/tickets?per_page=200&page=1") or []
    live_rows = sum(
        sum(1 for _ in open(os.path.join(LIVE_DIR, n), encoding="utf-8"))
        for n in LIVE_FILES if os.path.exists(os.path.join(LIVE_DIR, n)))

    print(f"Буде видалено: {len(tickets)} тікетів у Zammad, {live_rows} рядків у data/live, "
          f"уся пошта в обох Mailpit.")
    print("Датасет (reference/pilot/baseline) не чіпається.")
    if not args.yes:
        print("\nСухий прогін. Додайте --yes, щоб виконати насправді.")
        return 0

    print("\nZammad:")
    wipe_tickets(api)
    print("Mailpit:")
    for label, port in MAILBOXES.items():
        if wipe_mailbox(port):
            print(f"  {label} (:{port}) очищено")
    print("Сховище надбудови:")
    wipe_live()
    print("\nСтенд порожній. Далі: python scripts/demo_inbox.py --login ... --password ...")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Seed a local Zammad with synthetic TicketPilot data (groups, customers, tickets).

Stdlib only. Uses HTTP Basic auth against the local demo instance.

  python scripts/zammad_seed.py --url http://localhost:8080 \
      --login admin@technova.test --password '<пароль>' \
      --data data --count 20
"""

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request

PRIORITY_MAP = {"P1": 3, "P2": 2, "P3": 1}  # Zammad: 1 low / 2 normal / 3 high
GROUPS = ["L1-Billing", "L1-Tech", "L1-Logistics", "L1-Returns", "L1-General"]


class Api:
    def __init__(self, url, login, password):
        self.base = url.rstrip("/")
        cred = base64.b64encode(f"{login}:{password}".encode()).decode()
        self.auth = f"Basic {cred}"

    def call(self, method, path, payload=None, ok404=False):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            method=method,
            headers={"Authorization": self.auth, "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = r.read().decode()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as e:
            if ok404 and e.code == 404:
                return None
            detail = e.read().decode()[:300]
            raise SystemExit(f"{method} {path} -> HTTP {e.code}: {detail}")


def load_jsonl(path, limit=None):
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
            if limit and len(rows) >= limit:
                break
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080")
    ap.add_argument("--login", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--data", default="data")
    ap.add_argument("--count", type=int, default=20)
    args = ap.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    api = Api(args.url, args.login, args.password)

    me = api.call("GET", "/api/v1/users/me")
    print(f"Zammad OK, залогінено як: {me['email']} (id={me['id']})")

    # --- groups ---
    existing = {g["name"]: g["id"] for g in api.call("GET", "/api/v1/groups")}
    group_ids = {}
    for name in GROUPS:
        if name in existing:
            group_ids[name] = existing[name]
        else:
            g = api.call("POST", "/api/v1/groups", {"name": name, "active": True})
            group_ids[name] = g["id"]
            print(f"  створено групу {name} (id={g['id']})")

    # --- grant the seeding agent full access to all groups ---
    api.call("PUT", f"/api/v1/users/{me['id']}",
             {"group_ids": {str(gid): ["full"] for gid in group_ids.values()}})
    print("  видано full-доступ до груп")

    # --- data ---
    data = args.data
    tickets = load_jsonl(os.path.join(data, "pilot", "tickets.jsonl"))
    golds = {g["ticket_id"]: g
             for g in load_jsonl(os.path.join(data, "pilot", "gold_labels.jsonl"))}
    customers = {c["customer_id"]: c
                 for c in load_jsonl(os.path.join(data, "reference", "customers.jsonl"))}
    picked = tickets[-args.count:]  # найсвіжіші

    created = []
    for t in picked:
        g = golds[t["ticket_id"]]
        c = customers[t["customer_id"]]
        title = t.get("subject") or (t["body"].replace("\n", " ")[:70] + "…")
        tags = [f"cat:{g['category']}", f"sub:{g['subcategory']}", f"src:{t['ticket_id']}"]
        tags += [s.replace("_", "-") for s in g["signals"]]
        payload = {
            "title": title,
            "group_id": group_ids[g["route_group"]],
            "priority_id": PRIORITY_MAP[g["priority"]],
            "customer_id": f"guess:{c['email']}",
            "tags": ",".join(tags),
            "article": {
                "subject": t.get("subject"),
                "body": t["body"],
                "type": "web",
                "internal": False,
                "sender": "Customer",
            },
            "note": f"Synthetic ticket {t['ticket_id']} ({t['channel']}, {t['created_at']})",
        }
        z = api.call("POST", "/api/v1/tickets", payload)
        created.append(z)
        print(f"  #{z['number']}  {g['route_group']:<13} {g['priority']}  {title[:60]}")

    print(f"\nГотово: {len(created)} тікетів. Відкрий {args.url}/#ticket/zoom/{created[-1]['id']}")


if __name__ == "__main__":
    main()

"""Customers, orders and operators reference data."""

from datetime import date, timedelta

from . import names
from .catalog import (CARRIERS, GROUP_ROSTER, EXP_OPERATORS, CTRL_OPERATORS,
                      OPERATOR_NAMES, ORDER_STATUSES, PAYMENTS, PRODUCTS,
                      PURCHASE_CHANNELS)
from .rng import child, maybe, wpick


def gen_customers(cfg):
    rng = child(cfg.seed, "customers")
    pilot_end = date.fromisoformat(cfg.pilot_start) + timedelta(weeks=cfg.pilot_weeks)
    customers = []
    orders = []
    used_order_ids = set()

    for i in range(1, cfg.customers + 1):
        person = names.make_person(rng)
        segment = "vip" if maybe(rng, cfg.vip_share) else "regular"
        created = pilot_end - timedelta(days=rng.randrange(30, 1400))
        cust_id = f"C-{i:05d}"
        customers.append({
            "customer_id": cust_id,
            "name": person["full"],
            "first_name": person["first"],
            "gender": person["gender"],
            "language": "en",
            "email": names.make_email(rng, person),
            "phone": names.make_phone(rng),
            "city": rng.choice(names.CITIES),
            "segment": segment,
            "created_at": created.isoformat(),
        })

        if maybe(rng, cfg.no_order_customer_share):
            continue
        n_orders = 1 + min(int(rng.expovariate(0.9)), 5)
        if segment == "vip":
            n_orders += 2
        for _ in range(n_orders):
            while True:
                oid = f"ORD-{rng.randrange(100000, 999999)}"
                if oid not in used_order_ids:
                    used_order_ids.add(oid)
                    break
            sku, name, price, warranty = rng.choice(PRODUCTS)
            qty = 2 if maybe(rng, 0.08) else 1
            odate = pilot_end - timedelta(days=rng.randrange(1, 540))
            orders.append({
                "order_id": oid,
                "customer_id": cust_id,
                "order_date": odate.isoformat(),
                "sku": sku,
                "product": name,
                "qty": qty,
                "amount_usd": price * qty,
                "warranty_months": warranty,
                "status": wpick(rng, ORDER_STATUSES),
                "purchase_channel": wpick(rng, PURCHASE_CHANNELS),
                "payment_method": wpick(rng, PAYMENTS),
                "carrier": wpick(rng, CARRIERS),
                "branch": rng.randrange(1, 250),
            })
    return customers, orders


def gen_operators():
    rows = []
    for group, ops in GROUP_ROSTER.items():
        for op in ops:
            arm = "exp" if op in EXP_OPERATORS else ("ctrl" if op in CTRL_OPERATORS else "none")
            rows.append({"operator_id": op, "name": OPERATOR_NAMES[op],
                         "group": group, "pilot_arm": arm})
    return rows


def gen_products():
    return [{"sku": p[0], "name": p[1], "price_usd": p[2], "warranty_months": p[3]}
            for p in PRODUCTS]

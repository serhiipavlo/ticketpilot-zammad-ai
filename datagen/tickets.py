"""Ticket + gold-label generation (ground truth for FR-1..FR-4 and FR-6).

Pipeline: plan specs (singles + repeat chains) -> sort by time -> assign ids ->
render text with span tracking -> emit gold labels from the same plan, so labels
are correct by construction, not re-derived from text.
"""

import re
from datetime import date, datetime, timedelta

from . import textbank as tb
from .catalog import (CHANNEL_TEXT, DEVICES, GROUPS, KB_COVERAGE, ORDER_SUBCATS,
                      REFUSE_SUBCATS, SECONDARY_POOL, SUBCAT_TO_CAT, SUBCAT_WEIGHTS,
                      URGENT_SUBCATS)
from .entities import join_pieces, render
from .rng import child, maybe, wpick

WEEKDAY_W = [1.25, 1.15, 1.05, 1.0, 0.95, 0.55, 0.45]
HOUR_W = [0.15, 0.10, 0.08, 0.06, 0.06, 0.08, 0.15, 0.30, 0.55, 0.85, 1.00, 1.00,
          0.90, 0.85, 0.90, 1.00, 0.95, 0.85, 0.70, 0.55, 0.45, 0.35, 0.25, 0.20]

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]

# subcats where anger/churn/legal make no sense
SAFE_SUBCATS = {"praise", "partnership", "vacancy"}

_SLOT_RE = re.compile(r"\{([a-z_]+)\}")


def slots_of(tmpl):
    return set(_SLOT_RE.findall(tmpl))


def pick_tmpl(rng, bank, allowed):
    cands = [t for t in bank if slots_of(t) <= allowed]
    if not cands:
        cands = sorted(bank, key=lambda t: len(slots_of(t) - allowed))[:1]
    return rng.choice(cands)


def sample_dt(rng, start, days):
    for _ in range(300):
        d = rng.randrange(days)
        day = start + timedelta(days=d)
        if rng.random() > WEEKDAY_W[day.weekday()] / 1.25:
            continue
        h = rng.randrange(24)
        if rng.random() > HOUR_W[h]:
            continue
        return datetime(day.year, day.month, day.day, h, rng.randrange(60), rng.randrange(60))
    day = start + timedelta(days=rng.randrange(days))
    return datetime(day.year, day.month, day.day, 12, 0, 0)


def fmt_date(rng, d):
    v = rng.random()
    if v < 0.45:
        return f"{d.month:02d}/{d.day:02d}/{d.year}"
    if v < 0.70:
        return f"{d.month:02d}/{d.day:02d}"
    return f"{MONTHS[d.month - 1]} {d.day}"


def corrupt_order_id(rng, oid):
    digits = oid.split("-")[1]
    i = rng.randrange(len(digits))
    op = rng.random()
    if op < 0.4:                                # drop a digit
        mutated = digits[:i] + digits[i + 1:]
    elif op < 0.7 and i < len(digits) - 1:      # swap neighbours
        mutated = digits[:i] + digits[i + 1] + digits[i] + digits[i + 2:]
    else:                                       # change a digit
        mutated = digits[:i] + str((int(digits[i]) + 3) % 10) + digits[i + 1:]
    return f"ORD-{mutated}"


def compute_priority(signals, subcat):
    s = set(signals)
    if ("legal_threat" in s or ("churn_threat" in s and "vip" in s)
            or ("repeat_contact" in s and "churn_threat" in s)):
        return "P1"
    if s & {"churn_threat", "vip", "repeat_contact"} or subcat in URGENT_SUBCATS:
        return "P2"
    return "P3"


def _annotate(spans, ctx):
    """Attach normalized values / corruption flags to raw spans."""
    out = []
    for s in spans:
        s = dict(s)
        t = s["type"]
        if t == "order_id":
            if ctx.get("corrupted"):
                s["norm"] = None
                s["corrupted"] = True
                s["actual"] = ctx.get("real_order_id")
            else:
                s["norm"] = ctx.get("real_order_id")
                s["corrupted"] = False
        elif t == "product":
            s["norm"] = ctx.get("sku")
        elif t == "amount":
            s["norm"] = ctx.get("amount")
        elif t == "incident_date":
            s["norm"] = ctx.get("incident_iso")
        elif t == "purchase_channel":
            s["norm"] = ctx.get("purchase_channel_code")
        elif t == "phone":
            s["norm"] = s["text"]
        else:
            s["norm"] = s["text"]
        out.append(s)
    return out


def _plan_specs(cfg, rng, phase, count, start, days, cust_with_orders, customers):
    end_dt = datetime(start.year, start.month, start.day) + timedelta(days=days)
    specs = []
    target_followups = int(count * cfg.repeat_followup_rate)
    followups = 0
    while followups < target_followups and len(specs) + 3 <= count:
        chain_len = rng.choice([2, 2, 2, 3])
        cust = rng.choice(cust_with_orders)
        cat = wpick(rng, {"delivery": 0.40, "billing": 0.30, "return": 0.20, "technical": 0.10})
        subcat = wpick(rng, SUBCAT_WEIGHTS[cat])
        t = sample_dt(rng, start, max(1, days - 20))
        chain_ids = []
        for k in range(chain_len):
            specs.append({"dt": t, "cat": cat, "subcat": subcat, "cust": cust,
                          "chain": chain_ids, "chain_idx": k})
            nxt = t + timedelta(days=rng.uniform(2.0, 8.0))
            if nxt >= end_dt:
                nxt = t + (end_dt - t) * rng.uniform(0.3, 0.9)
            t = nxt
        followups += chain_len - 1

    while len(specs) < count:
        cat = wpick(rng, cfg.category_mix)
        subcat = wpick(rng, SUBCAT_WEIGHTS[cat])
        if subcat in ORDER_SUBCATS:
            cust = rng.choice(cust_with_orders)
        else:
            cust = rng.choice(customers)
        specs.append({"dt": sample_dt(rng, start, days), "cat": cat, "subcat": subcat,
                      "cust": cust, "chain": None, "chain_idx": 0})
    specs.sort(key=lambda s: s["dt"])
    return specs


def gen_tickets(cfg, phase, customers, orders):
    rng = child(cfg.seed, f"tickets:{phase}")
    if phase == "baseline":
        start = date.fromisoformat(cfg.baseline_start)
        days = cfg.baseline_months * 30
        count = cfg.tickets_per_month * cfg.baseline_months
    else:
        start = date.fromisoformat(cfg.pilot_start)
        days = cfg.pilot_weeks * 7
        count = round(cfg.tickets_per_month * cfg.pilot_weeks * 7 / 30)

    orders_by_cust = {}
    for o in orders:
        orders_by_cust.setdefault(o["customer_id"], []).append(o)
    cust_with_orders = [c for c in customers if c["customer_id"] in orders_by_cust]

    specs = _plan_specs(cfg, rng, phase, count, start, days, cust_with_orders, customers)

    tickets, golds = [], []
    for seq, spec in enumerate(specs, 1):
        tid = f"TCK-{spec['dt']:%Y%m%d}-{seq:05d}"
        if spec["chain"] is not None:
            prior_ids = list(spec["chain"])
            spec["chain"].append(tid)
        else:
            prior_ids = []
        t, g = _build_ticket(cfg, rng, phase, spec, tid, prior_ids,
                             orders_by_cust.get(spec["cust"]["customer_id"], []))
        tickets.append(t)
        golds.append(g)
    return tickets, golds


def _values_for(cust, order, ctx):
    vals = {
        "name": cust["name"], "first_name": cust["first_name"],
        "email": cust["email"], "phone": cust["phone"],
        "customer_ref": cust["customer_id"],
        "city": cust["city"],
        "device": ctx["device"],
        "branch": ctx["branch"],
        "incident_date": ctx["incident_text"],
    }
    if order:
        vals.update({
            "order_id": ctx["display_order_id"],
            "product": order["product"],
            "amount": order["amount_usd"],
            "purchase_channel": CHANNEL_TEXT[order["purchase_channel"]],
            "carrier": order["carrier"],
        })
    return vals


def _build_ticket(cfg, rng, phase, spec, tid, prior_ids, cust_orders):
    cust = spec["cust"]
    cat, subcat = spec["cat"], spec["subcat"]

    channel = wpick(rng, cfg.channel_mix)
    typo = cfg.typo_rate.get(channel, 0.01)

    chain_idx = spec["chain_idx"]
    safe = subcat in SAFE_SUBCATS
    emotional = (not safe) and maybe(rng, min(0.5, cfg.emotional_rate * (1 + 0.8 * chain_idx)))
    ambiguous = (spec["chain"] is None and not emotional
                 and cat in ("billing", "technical", "delivery", "return")
                 and maybe(rng, cfg.ambiguous_rate))
    hot = subcat in {"delivery_delay", "damaged_package", "marked_delivered_not_received",
                     "refund_after_return", "double_charge"}
    churn = (not safe) and maybe(rng, min(0.6, cfg.churn_rate * (2.2 if hot else 1.0)
                                          * (1 + 1.5 * chain_idx)))
    legal = (not safe) and maybe(rng, min(0.4, cfg.legal_rate * (2.0 if subcat in URGENT_SUBCATS else 1.0)
                                          * (1 + chain_idx)))

    # --- order / entity plan ---
    order = None
    if cust_orders and (subcat in ORDER_SUBCATS or maybe(rng, 0.3)):
        order = rng.choice(cust_orders)
    missing_ref = order is not None and subcat in ORDER_SUBCATS and maybe(rng, cfg.missing_order_ref_rate)
    corrupted = order is not None and not missing_ref and maybe(rng, cfg.corrupted_entity_rate)

    if order:
        incident = date.fromisoformat(order["order_date"]) + timedelta(days=rng.randrange(0, 6))
        if incident >= spec["dt"].date():
            incident = spec["dt"].date() - timedelta(days=1)
    else:
        incident = spec["dt"].date() - timedelta(days=rng.randrange(2, 20))
    vague = maybe(rng, cfg.vague_date_rate)
    incident_text = rng.choice(tb.VAGUE_DATES) if vague else fmt_date(rng, incident)

    ctx = {
        "device": rng.choice(DEVICES),
        "branch": rng.randrange(1, 250),
        "incident_text": incident_text,
        "incident_iso": incident.isoformat(),
        "real_order_id": order["order_id"] if order else None,
        "display_order_id": (corrupt_order_id(rng, order["order_id"]) if corrupted
                             else order["order_id"]) if order else None,
        "corrupted": corrupted,
        "sku": order["sku"] if order else None,
        "amount": order["amount_usd"] if order else None,
        "purchase_channel_code": order["purchase_channel"] if order else None,
    }
    values = _values_for(cust, order, ctx)

    entity_slots = {"order_id", "product", "amount", "purchase_channel", "email",
                    "phone", "customer_ref"}
    if not vague:
        entity_slots.add("incident_date")

    allowed = {k for k, v in values.items() if v is not None}
    if missing_ref:
        allowed = allowed - {"order_id"}

    def rnd(tmpl, tr=None):
        return render(tmpl, values, rng=rng, typo_rate=typo if tr is None else tr,
                      entity_slots=entity_slots)

    # --- assemble body sentences ---
    sentences = []
    if chain_idx > 0 and prior_ids:
        n = min(chain_idx + 1, 5)
        rep_vals = dict(values)
        rep_vals.update({"nth": tb.ORDINALS[n], "prev_id": prior_ids[-1]})
        tmpl = rng.choice(tb.REPEAT if n == 2 else tb.REPEAT[:1])
        sentences.append(render(tmpl, rep_vals, rng=rng, typo_rate=typo,
                                entity_slots=entity_slots))

    body_tmpl = pick_tmpl(rng, tb.BODY[subcat], allowed)
    sentences.append(rnd(body_tmpl))

    if missing_ref and maybe(rng, 0.7):
        sentences.append(rnd(pick_tmpl(rng, tb.NO_ORDER, allowed)))

    secondary = None
    if ambiguous:
        pool = [s for s in SECONDARY_POOL
                if s != subcat and (order is not None or s not in ORDER_SUBCATS)]
        if pool:
            secondary = rng.choice(pool)
            sec_tmpl = pick_tmpl(rng, tb.BODY[secondary], allowed)
            sec_text, sec_spans = rnd(sec_tmpl)
            conn = rng.choice(tb.CONNECTOR)
            sentences.append((conn + sec_text,
                              [{**s, "start": s["start"] + len(conn),
                                "end": s["end"] + len(conn)} for s in sec_spans]))
        else:
            ambiguous = False

    if order and not missing_ref and "{order_id}" not in body_tmpl and maybe(rng, cfg.context_line_rate):
        sentences.append(rnd(pick_tmpl(rng, tb.CONTEXT, allowed)))
    if maybe(rng, cfg.customer_ref_rate):
        sentences.append(rnd(tb.CUSTOMER_REF_LINE[0]))

    if emotional:
        sentences.insert(0, (rng.choice(tb.ANGER), []))
        if maybe(rng, 0.5):
            sentences.append((rng.choice(tb.ANGER), []))
    if churn:
        sentences.append((rng.choice(tb.CHURN), []))
    if legal:
        sentences.append((rng.choice(tb.LEGAL), []))

    para = join_pieces(sentences, " ")

    # --- frame per channel ---
    pieces = []
    if channel == "email":
        pieces.append((rng.choice(tb.EMAIL_GREET), []))
        pieces.append(para)
        pieces.append(rnd(rng.choice(tb.CLOSINGS), tr=0.0))
        body, spans = join_pieces(pieces, "\n\n")
    elif channel == "web_form":
        if maybe(rng, 0.5):
            pieces.append((rng.choice(tb.WEBFORM_GREET), []))
        pieces.append(para)
        if maybe(rng, 0.3):
            pieces.append((cust["name"], []))
        body, spans = join_pieces(pieces, "\n\n")
    else:  # chat
        if maybe(rng, 0.4):
            pieces.append((rng.choice(tb.CHAT_GREET), []))
        pieces.append(para)
        body, spans = join_pieces(pieces, ", " if len(pieces) > 1 and maybe(rng, 0.5) else "\n")
        if body and body[0].isalpha() and not any(s["start"] == 0 for s in spans):
            body = body[0].lower() + body[1:]

    subject = None
    subj_spans = []
    if channel in ("email", "web_form"):
        subj_tmpl = pick_tmpl(rng, tb.SUBJECT[subcat], allowed)
        subject, subj_spans = render(subj_tmpl, values, rng=rng, typo_rate=0.0,
                                     entity_slots=entity_slots)

    # --- gold ---
    signals = []
    if churn:
        signals.append("churn_threat")
    if legal:
        signals.append("legal_threat")
    if chain_idx > 0:
        signals.append("repeat_contact")
    if cust["segment"] == "vip":
        signals.append("vip")

    if emotional:
        expected, refuse_reason = "route_human", "emotional_escalation"
    elif subcat in REFUSE_SUBCATS:
        expected, refuse_reason = "refuse", REFUSE_SUBCATS[subcat]
    elif ambiguous:
        expected, refuse_reason = "refuse", "ambiguous_request"
    else:
        expected, refuse_reason = "draft", None

    ents = _annotate([dict(s, field="body") for s in spans], ctx)
    ents += _annotate([dict(s, field="subject") for s in subj_spans], ctx)

    ticket = {
        "ticket_id": tid,
        "phase": phase,
        "created_at": spec["dt"].strftime("%Y-%m-%dT%H:%M:%S"),
        "channel": channel,
        "language": "en",
        "customer_id": cust["customer_id"],
        "subject": subject,
        "body": body,
        "prior_ticket_ids": prior_ids,
    }
    gold = {
        "ticket_id": tid,
        "phase": phase,
        "category": cat,
        "subcategory": subcat,
        "secondary_category": SUBCAT_TO_CAT[secondary] if secondary else None,
        "secondary_subcategory": secondary,
        "ambiguous": ambiguous,
        "emotional": emotional,
        "vip": cust["segment"] == "vip",
        "language": "en",
        "signals": signals,
        "repeat_index": chain_idx,
        "priority": compute_priority(signals, subcat),
        "route_group": GROUPS[cat],
        "kb_article_ids": KB_COVERAGE.get(subcat, []),
        "expected_action": expected,
        "refuse_reason": refuse_reason,
        "order_id_actual": ctx["real_order_id"],
        "entities": ents,
    }
    return ticket, gold

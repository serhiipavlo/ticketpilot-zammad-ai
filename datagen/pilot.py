"""Pilot-phase simulation: system predictions and drafts (FR-1..FR-6),
operator feedback events (FR-7), hidden truth for audits under `_sim`.

The anti-metric case (section 1.4): a draft contains a factual error, the
operator does NOT catch it and accepts/keeps it -> `_sim.audit_flag = true`
in operator_actions.jsonl. A monthly manual audit of ~100 tickets should
surface these rows.
"""

import difflib
import re
from datetime import date, datetime, timedelta

from . import textbank as tb
from .catalog import (ALL_GROUPS, CTRL_OPERATORS, EXP_OPERATORS, GROUP_ROSTER,
                      KB_COVERAGE, OUTDATED_FOR, TAXONOMY)
from .rng import child, lognorm, maybe, norm_clip, wpick

MODEL_VERSION = "tp-draft-v0.3"

CLARIFY = "Could you share a few more details so we can resolve this faster?"
CAUTION = "Apologies for the wait — we're keeping an eye on this."
THANKS = "Thanks for reaching out."
SOURCES = "Sources"
NO_ORDER_PLACEHOLDER = "(we'll confirm the number)"

_SLOT_RE = re.compile(r"\{([a-z_]+)\}")


def assign_operators(cfg, tickets, golds):
    rng = child(cfg.seed, "assign")
    out = {}
    for t, g in zip(tickets, golds):
        op = rng.choice(GROUP_ROSTER[g["route_group"]])
        arm = "exp" if op in EXP_OPERATORS else ("ctrl" if op in CTRL_OPERATORS else "none")
        out[t["ticket_id"]] = {"operator_id": op, "arm": arm}
    return out


def _inject_error(rng, cfg, subcat, should_have_refused):
    """Returns error|None. error = {type, detail, facts_override, citations_override,
    text_swap, promise, fixes}: fixes = [(wrong_str, correct_str), ...]."""
    p = cfg.draft_error_rate + (0.30 if should_have_refused else 0.0)
    if not maybe(rng, p):
        return None
    tmpl = tb.DRAFT_BODY.get(subcat, "")
    fact_slots = [s for s in _SLOT_RE.findall(tmpl) if s in tb.WRONG_FACTS]
    etype = wpick(rng, {"wrong_fact": 0.60, "outdated_cite": 0.25, "invented_promise": 0.15})
    if etype == "outdated_cite" and subcat not in OUTDATED_FOR:
        etype = "wrong_fact" if fact_slots else "invented_promise"
    if etype == "wrong_fact" and not fact_slots:
        etype = "invented_promise"

    if etype == "wrong_fact":
        slot = rng.choice(fact_slots)
        wrong, correct = tb.WRONG_FACTS[slot], tb.FACTS[slot]
        return {"type": "wrong_fact", "detail": f"{slot}: {wrong} instead of {correct}",
                "facts_override": {slot: wrong}, "citations_override": None,
                "text_swap": None, "promise": None, "fixes": [(wrong, correct)]}
    if etype == "outdated_cite":
        overrides = tb.OUTDATED_FACTS.get(subcat, {})
        swap = tb.OUTDATED_TEXT_SWAP.get(subcat)
        fixes = [(w, tb.FACTS[s]) for s, w in overrides.items()]
        if swap:
            fixes.append((swap[1], swap[0]))
        return {"type": "outdated_cite",
                "detail": f"cites stale article {OUTDATED_FOR[subcat]}",
                "facts_override": overrides, "citations_override": [OUTDATED_FOR[subcat]],
                "text_swap": swap, "promise": None, "fixes": fixes}
    promise = rng.choice(tb.PROMISE)
    return {"type": "invented_promise", "detail": "invented compensation promise",
            "facts_override": {}, "citations_override": None, "text_swap": None,
            "promise": promise, "fixes": [(" " + promise, "")]}


def _make_draft_text(rng, subcat, dvals, error):
    facts = dict(tb.FACTS)
    citations = list(KB_COVERAGE.get(subcat, []))
    if error:
        facts.update(error["facts_override"])
        if error["citations_override"]:
            citations = error["citations_override"]
    merged = {**facts, **dvals}
    greet = rng.choice(tb.DRAFT_GREET).format(**dvals)
    body = tb.DRAFT_BODY[subcat].format(**merged)
    if error and error["text_swap"]:
        body = body.replace(error["text_swap"][0], error["text_swap"][1])
    if error and error["promise"]:
        body = body + " " + error["promise"]
    cite_line = f"{SOURCES}: " + ", ".join(f"[{c}]" for c in citations)
    close = rng.choice(tb.DRAFT_CLOSE)
    return "\n\n".join([greet, body, cite_line, close]), citations


def _mutate_draft(rng, text, error, fix):
    edited = text
    if fix and error:
        for wrong, correct in error["fixes"]:
            edited = edited.replace(wrong, correct)
        if maybe(rng, 0.5):
            edited = edited.replace("\n\n", "\n\n" + THANKS + " ", 1)
    elif maybe(rng, 0.5):
        # heavy edit: operator keeps only the core sentence and rewrites the rest
        paras = edited.split("\n\n")
        body_i = 1 if len(paras) > 1 else 0
        first_sent = paras[body_i].split(". ")[0].rstrip(".") + "."
        paras[body_i] = first_sent + " " + CLARIFY
        if maybe(rng, 0.5) and len(paras) > 3:
            del paras[-2]  # drop the citation line too
        edited = "\n\n".join(paras)
    else:
        ops = rng.sample(["clarify", "caution", "thanks", "drop"], k=1 + (1 if maybe(rng, 0.35) else 0))
        paras = edited.split("\n\n")
        body_i = 1 if len(paras) > 1 else 0
        for op in ops:
            if op == "clarify":
                paras[body_i] = paras[body_i] + " " + CLARIFY
            elif op == "caution":
                paras[body_i] = CAUTION + " " + paras[body_i]
            elif op == "thanks":
                paras[0] = paras[0] + " " + THANKS
            elif op == "drop":
                sent = paras[body_i].split(". ")
                if len(sent) > 2:
                    del sent[rng.randrange(1, len(sent) - 1)]
                    paras[body_i] = ". ".join(sent)
        edited = "\n\n".join(paras)
    return edited


def _predict_priority(rng, gold_priority):
    if maybe(rng, 0.9):
        return gold_priority
    order = ["P1", "P2", "P3"]
    i = order.index(gold_priority)
    return order[max(0, min(2, i + rng.choice([-1, 1])))]


def gen_pilot(cfg, tickets, golds, orders, customers):
    rng = child(cfg.seed, "pilot")
    assign = assign_operators(cfg, tickets, golds)
    orders_by_id = {o["order_id"]: o for o in orders}
    cust_by_id = {c["customer_id"]: c for c in customers}
    pilot_start = date.fromisoformat(cfg.pilot_start)

    drafts, actions = [], []
    assist, sysroute = {}, {}
    dseq = 0

    for t, g in zip(tickets, golds):
        tid = t["ticket_id"]
        info = assign[tid]
        if info["arm"] != "exp":
            continue

        cust = cust_by_id[t["customer_id"]]
        order = orders_by_id.get(g["order_id_actual"]) if g["order_id_actual"] else None
        created = datetime.strptime(t["created_at"], "%Y-%m-%dT%H:%M:%S")

        # --- classification (FR-1) ---
        if g["ambiguous"]:
            cat_ok = maybe(rng, cfg.clf_accuracy_ambiguous)
            pred_cat = g["category"] if cat_ok else (g["secondary_category"] or
                       rng.choice([c for c in TAXONOMY if c != g["category"]]))
        else:
            cat_ok = maybe(rng, cfg.clf_accuracy)
            pred_cat = g["category"] if cat_ok else rng.choice(
                [c for c in TAXONOMY if c != g["category"]])
        pred_sub = g["subcategory"] if (cat_ok and maybe(rng, 0.9)) else rng.choice(TAXONOMY[pred_cat])
        conf = norm_clip(rng, 0.87 if cat_ok else 0.62, 0.06 if cat_ok else 0.12, 0.30, 0.99)
        if g["ambiguous"]:
            conf = max(0.30, conf - 0.15)

        # --- routing (FR-4) ---
        route_ok = maybe(rng, cfg.ai_routing_accuracy)
        assigned_group = g["route_group"] if route_ok else rng.choice(
            [x for x in ALL_GROUPS if x != g["route_group"]])
        routing_conf = norm_clip(rng, 0.90 if route_ok else 0.60, 0.06, 0.30, 0.99)
        sysroute[tid] = assigned_group

        # --- entities (FR-2) ---
        pents = []
        for e in g["entities"]:
            if e["field"] != "body":
                continue
            rec = cfg.ent_recall_corrupted if e.get("corrupted") else cfg.ent_recall
            if maybe(rng, rec):
                c = norm_clip(rng, 0.55 if e.get("corrupted") else 0.92,
                              0.12 if e.get("corrupted") else 0.05, 0.20, 0.99)
                pents.append({"type": e["type"], "text": e["text"], "norm": e["norm"],
                              "confidence": round(c, 3)})

        # --- draft-or-refuse decision (FR-5 / FR-6) ---
        should_have_refused = False
        missed_emotional = False
        action, refuse_reason = "draft", None
        if g["expected_action"] == "route_human":
            if maybe(rng, cfg.emotional_detect_rate):
                action, refuse_reason = "route_human", "emotional_escalation"
            else:
                missed_emotional = True
        if action == "draft":
            if g["expected_action"] == "refuse":
                if maybe(rng, 1 - cfg.missed_refusal_rate):
                    action, refuse_reason = "refuse", g["refuse_reason"]
                else:
                    should_have_refused = True
            elif g["expected_action"] == "draft" and maybe(rng, cfg.false_refusal_rate):
                action, refuse_reason = "refuse", "low_confidence"
        dsub = None
        if action == "draft":
            for cand in (g["subcategory"], pred_sub):
                if cand in tb.DRAFT_BODY:
                    dsub = cand
                    break
            if dsub is None:
                action, refuse_reason = "refuse", "low_confidence"

        error = None
        text, citations = None, []
        if action == "draft":
            dvals = {
                "first_name": cust["first_name"],
                "order_id": g["order_id_actual"] or NO_ORDER_PLACEHOLDER,
                "product": order["product"] if order else "device",
                "warranty_months": str(order["warranty_months"]) if order else "12–24",
            }
            error = _inject_error(rng, cfg, dsub, should_have_refused)
            text, citations = _make_draft_text(rng, dsub, dvals, error)

        lat_mult = 1.0 if action == "draft" else 0.45
        latency = int(lognorm(rng, cfg.latency_median_ms * lat_mult, cfg.latency_sigma,
                              300, 15000))
        tokens_in = cfg.overhead_tokens + cfg.kb_context_tokens + len(t["body"]) // 3
        tokens_out = (len(text) // 3) if text else 60
        cost = tokens_in / 1e6 * cfg.price_in_per_mtok + tokens_out / 1e6 * cfg.price_out_per_mtok

        dseq += 1
        draft_id = f"DR-{dseq:06d}"
        draft_created = created + timedelta(seconds=rng.uniform(2, 6))
        drafts.append({
            "draft_id": draft_id, "ticket_id": tid,
            "created_at": draft_created.strftime("%Y-%m-%dT%H:%M:%S"),
            "model_version": MODEL_VERSION, "language": "en",
            "action": action, "refuse_reason": refuse_reason,
            "refuse_reason_text": tb.REFUSE_TEXT.get(refuse_reason) if refuse_reason else None,
            "predicted": {"category": pred_cat, "subcategory": pred_sub,
                          "confidence": round(conf, 3),
                          "priority": _predict_priority(rng, g["priority"]),
                          "route_group": assigned_group,
                          "routing_confidence": round(routing_conf, 3)},
            "entities": pents,
            "text": text, "citations": citations,
            "latency_ms": latency, "tokens_in": tokens_in, "tokens_out": tokens_out,
            "cost_usd": round(cost, 5),
            "_sim": {"category_correct": pred_cat == g["category"],
                     "should_have_refused": should_have_refused,
                     "missed_emotional": missed_emotional,
                     "factual_error": ({"type": error["type"], "detail": error["detail"]}
                                       if error else None),
                     "cited_outdated": bool(error and error["type"] == "outdated_cite")},
        })

        # --- operator feedback (FR-7) ---
        if action == "route_human":
            assist[tid] = "routed_human"
            continue
        if action == "refuse":
            assist[tid] = "refused"
            continue

        week = min(max((created.date() - pilot_start).days // 7, 0),
                   len(cfg.accept_base_by_week) - 1)
        p_accept = cfg.accept_base_by_week[week]
        if should_have_refused or missed_emotional:
            p_accept *= 0.45
        if pred_cat != g["category"]:
            p_accept *= 0.80

        error_present = error is not None
        caught = error_present and maybe(rng, cfg.error_catch_rate)
        fix = False
        reject_reason = None
        if caught:
            if maybe(rng, 0.6):
                act = "rejected"
                reject_reason = "factually_wrong"
            else:
                act, fix = "edited", True
        else:
            r = rng.random()
            if r < p_accept:
                act = "accepted"
            elif r < p_accept + 0.75 * (1 - p_accept):
                act = "edited"
            else:
                act = "rejected"
                reject_reason = wpick(rng, {"tone": 0.40, "missing_info": 0.35,
                                            "wrong_category": 0.25})

        edited_text, diff, ratio = None, None, 0.0
        if act == "edited":
            edited_text = _mutate_draft(rng, text, error, fix)
            ratio = 1 - difflib.SequenceMatcher(None, text, edited_text).ratio()
            diff = "\n".join(difflib.unified_diff(
                text.splitlines(), edited_text.splitlines(),
                fromfile="draft", tofile="edited", lineterm=""))

        accepted_by_rule = act == "accepted" or (act == "edited" and ratio < 0.20)
        audit_flag = error_present and not caught and act in ("accepted", "edited")

        if act == "accepted":
            review = lognorm(rng, 40, 0.4, 10, 240)
        elif act == "edited":
            review = lognorm(rng, 150, 0.4, 40, 900)
        else:
            review = lognorm(rng, 90, 0.5, 20, 600)
        decided = draft_created + timedelta(seconds=review + rng.uniform(30, 900))

        actions.append({
            "event_id": f"EV-{dseq:06d}", "ticket_id": tid, "draft_id": draft_id,
            "operator_id": info["operator_id"], "action": act,
            "edit_ratio": round(ratio, 3), "accepted_by_rule": accepted_by_rule,
            "edited_text": edited_text, "diff": diff, "reject_reason": reject_reason,
            "review_seconds": int(review),
            "decided_at": decided.strftime("%Y-%m-%dT%H:%M:%S"),
            "_sim": {"factual_error_present": error_present, "error_caught": caught,
                     "error_fixed": fix, "audit_flag": audit_flag},
        })
        assist[tid] = act
    return assign, drafts, actions, assist, sysroute

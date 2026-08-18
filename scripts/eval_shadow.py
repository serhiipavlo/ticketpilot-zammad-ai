"""Compares the primary triage engine against a silently-running shadow engine.

This is the payoff of shadow mode (see zammad_worker.py's module docstring for why the
shadow pass runs the way it does): shadow mode by itself only produces data. This script
turns data/live/drafts.jsonl + data/live/shadow.jsonl + data/live/operator_actions.jsonl
into an answer to "would the other engine have served operators better?"

Four sections, in order of how much they can actually tell you:

  1. THE A/B (build_ab_report) — the honest measurement, and the reason engine
     alternation (--engine ab) exists at all. For each ticket with an operator action,
     grades the draft that was actually PRIMARY for that ticket -- the one the operator
     really worked from -- against what they sent, and groups by which engine that was.
     Both engines end up with some tickets where their draft is the one being judged,
     so "mean edit_ratio, grouped by engine" measures draft quality instead of measuring
     distance-from-whichever-template-was-shown-every-time. Needs data collected with
     --engine ab (every row must carry an `arm`); older data has no `arm` at all, and
     this section says so and skips rather than printing an empty table.

  2. Agreement — how often do the two engines land on the same category, subcategory,
     route_group, priority and action? Cheap to compute, always available, but doesn't
     say which engine is RIGHT — only that they see the ticket the same way or don't.

  3. THE COUNTERFACTUAL (build_report) — the ORIGINAL, CONFOUNDED comparison: for
     tickets an operator actually answered, grades the SHADOW draft (never shown to
     anyone) against what they sent, and compares that to the primary draft's own
     edit_ratio. Under a fixed --engine this is the only quality signal available, but
     it is confounded by construction -- the primary was graded on a draft the operator
     actually worked from, the shadow was graded on phrasing distance from a template
     nobody asked it to match. Under --engine ab the confound is reduced (the "primary"
     role itself rotates across tickets) but not gone: a ticket's *shadow* draft, even
     under ab, was still never the one the operator saw and edited. Section 1 above is
     what actually answers "which engine drafts better" -- keep this section for
     agreement/latency and as a sanity check, not as the headline number.

  4. Latency/cost — mean/p95 per engine, where the engine reports it. The rules engine
     never does (no model call); the LLM engine always does.

  python scripts/eval_shadow.py
  python scripts/eval_shadow.py --data data --json
"""

import argparse
import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zammad_seed import load_jsonl                                    # noqa: E402
from zammad_worker import norm_ws, to_text                            # noqa: E402
import difflib                                                        # noqa: E402

# Same thresholds pass_feedback uses (FR-7 / brief 1.4): <0.02 is "sent verbatim",
# <0.20 counts as accepted under the brief's rule even though something was touched.
ACCEPTED_MAX = 0.02
ACCEPTED_BY_RULE_MAX = 0.20

FIELDS = ("category", "subcategory", "route_group", "priority")
DISAGREE_CAP = 15


def load_soft(path):
    """A missing live file just means 'nothing recorded yet' — same tolerance
    datagen/server.py's _load_soft applies, for the same reason (these files are
    written by a worker that may not have run a given pass yet)."""
    if not os.path.isfile(path):
        return []
    return load_jsonl(path)


def edit_ratio(draft_text, sent_raw):
    """The exact formula zammad_worker.pass_feedback uses to grade a draft against
    what the operator actually sent, reused verbatim so this number means the same
    thing here as it does on the live board."""
    draft_norm = norm_ws(to_text(draft_text or ""))
    sent_norm = norm_ws(to_text(sent_raw or ""))
    return 1 - difflib.SequenceMatcher(None, draft_norm, sent_norm).ratio()


def mean(xs):
    return statistics.fmean(xs) if xs else None


def p95(xs):
    if not xs:
        return None
    s = sorted(xs)
    return s[int(0.95 * (len(s) - 1))]


def load_live(data_dir):
    live_dir = os.path.join(data_dir, "live")
    drafts = load_soft(os.path.join(live_dir, "drafts.jsonl"))
    shadow = load_soft(os.path.join(live_dir, "shadow.jsonl"))
    actions = load_soft(os.path.join(live_dir, "operator_actions.jsonl"))

    # "last row wins" per ticket, same convention datagen/server.py uses for
    # operator_actions -- a re-run only ever appends, so the latest entry is current.
    primary_by_id = {d["zammad_id"]: d for d in drafts}
    shadow_by_id = {s["zammad_id"]: s for s in shadow}
    action_by_id = {a["zammad_id"]: a for a in actions}
    return primary_by_id, shadow_by_id, action_by_id


AB_SAMPLE_MIN = 10


def build_ab_report(data_dir):
    """THE A/B: for every ticket with an operator action, grade the draft that was
    actually PRIMARY for that ticket (drafts.jsonl's `arm`) against what the operator
    sent, grouped by arm. This is what module docstring section 1 is about, and it is
    the only section of this report that measures draft quality without the "the
    operator only ever saw one engine's phrasing" confound -- see build_report's
    counterfactual for that one.

    Needs data collected with --engine ab: without at least one drafts.jsonl row
    carrying `arm`, there is no A/B to report, and this returns None rather than a
    report full of zeros -- print_report treats that as "go collect --engine ab data",
    not as "the A/B came out empty".
    """
    primary_by_id, _, action_by_id = load_live(data_dir)

    arms = sorted({d["arm"] for d in primary_by_id.values() if d.get("arm")})
    if not arms:
        return None

    per_arm = {}
    for arm in arms:
        pool = [d for d in primary_by_id.values() if d.get("arm") == arm]
        drafted = [d for d in pool if d["action"] == "draft"]

        # edit_ratio is only defined where the operator actually acted on a draft --
        # refusals/route_human have no text to grade, and undrafted tickets have no
        # feedback to grade it against yet.
        ratios = []
        accepted = accepted_by_rule = 0
        for d in drafted:
            action = action_by_id.get(d["zammad_id"])
            if not action or not d.get("text"):
                continue
            r = edit_ratio(d["text"], action.get("sent_text"))
            ratios.append(r)
            accepted += r < ACCEPTED_MAX
            accepted_by_rule += r < ACCEPTED_BY_RULE_MAX

        n = len(ratios)
        per_arm[arm] = {
            "pool_n": len(pool),               # every ticket this arm was primary for
            "drafted_n": len(drafted),
            "refused_n": len(pool) - len(drafted),
            "refusal_rate": (len(pool) - len(drafted)) / len(pool) if pool else None,
            "feedback_n": n,                    # of those, how many have edit_ratio
            "mean_edit_ratio": mean(ratios),
            "median_edit_ratio": statistics.median(ratios) if ratios else None,
            "accepted": accepted,
            "accepted_rate": accepted / n if n else None,
            "accepted_by_rule": accepted_by_rule,
            "accepted_by_rule_rate": accepted_by_rule / n if n else None,
        }

    total_pool = sum(v["pool_n"] for v in per_arm.values())
    return {
        "arms": arms,
        "per_arm": per_arm,
        "balance": {arm: (per_arm[arm]["pool_n"] / total_pool if total_pool else None)
                   for arm in arms},
        "total_feedback": sum(v["feedback_n"] for v in per_arm.values()),
    }


def compare_predictions(primary, shadow):
    """Returns {field: bool agree} for the classification/routing fields, plus the
    action (draft/refuse/route_human) decision. None for fields not comparable
    (shadow row errored out before producing a prediction)."""
    if shadow.get("error"):
        return None
    p, s = primary["predicted"], shadow["predicted"]
    agree = {f: p[f] == s[f] for f in FIELDS}
    agree["action"] = primary["action"] == shadow["action"]
    return agree


def build_report(data_dir):
    primary_by_id, shadow_by_id, action_by_id = load_live(data_dir)

    joint_ids = sorted(set(primary_by_id) & set(shadow_by_id))
    shadow_errors = [tid for tid in joint_ids if shadow_by_id[tid].get("error")]
    comparable_ids = [tid for tid in joint_ids if tid not in shadow_errors]

    agree_rate = {f: 0 for f in FIELDS}
    agree_rate["action"] = 0
    disagreements = []
    for tid in comparable_ids:
        primary, shadow = primary_by_id[tid], shadow_by_id[tid]
        agree = compare_predictions(primary, shadow)
        for f in FIELDS:
            agree_rate[f] += agree[f]
        agree_rate["action"] += agree["action"]
        if not all(agree.values()):
            p, s = primary["predicted"], shadow["predicted"]
            disagreements.append({
                "ticket_number": primary["ticket_number"],
                "primary": {"category": p["category"], "subcategory": p["subcategory"],
                            "route_group": p["route_group"], "priority": p["priority"],
                            "action": primary["action"]},
                "shadow": {"category": s["category"], "subcategory": s["subcategory"],
                          "route_group": s["route_group"], "priority": s["priority"],
                          "action": shadow["action"]},
            })
    n_comp = len(comparable_ids)
    if n_comp:
        agree_rate = {k: v / n_comp for k, v in agree_rate.items()}

    # ---- the counterfactual --------------------------------------------------
    feedback_ids = sorted(set(action_by_id) & set(primary_by_id))
    ratios_primary, ratios_shadow = [], []
    both_ids = []
    for tid in feedback_ids:
        action = action_by_id[tid]
        primary = primary_by_id[tid]
        r_primary = None
        if primary["action"] == "draft" and primary.get("text"):
            r_primary = edit_ratio(primary["text"], action.get("sent_text"))
            ratios_primary.append(r_primary)

        shadow = shadow_by_id.get(tid)
        r_shadow = None
        if shadow and not shadow.get("error") and shadow["action"] == "draft" and shadow.get("text"):
            r_shadow = edit_ratio(shadow["text"], action.get("sent_text"))
            ratios_shadow.append(r_shadow)

        if r_primary is not None and r_shadow is not None:
            both_ids.append((tid, r_primary, r_shadow))

    wins_primary = sum(1 for _, rp, rs in both_ids if rp < rs)
    wins_shadow = sum(1 for _, rp, rs in both_ids if rs < rp)
    ties = len(both_ids) - wins_primary - wins_shadow

    counterfactual = {
        "feedback_tickets": len(feedback_ids),
        "primary_draft_available": len(ratios_primary),
        "shadow_draft_available": len(ratios_shadow),
        "both_available": len(both_ids),
        "mean_edit_ratio_primary": mean(ratios_primary),
        "mean_edit_ratio_shadow": mean(ratios_shadow),
        "wins_primary": wins_primary,
        "wins_shadow": wins_shadow,
        "ties": ties,
        "accepted_primary": sum(1 for r in ratios_primary if r < ACCEPTED_MAX),
        "accepted_shadow": sum(1 for r in ratios_shadow if r < ACCEPTED_MAX),
        "accepted_by_rule_primary": sum(1 for r in ratios_primary if r < ACCEPTED_BY_RULE_MAX),
        "accepted_by_rule_shadow": sum(1 for r in ratios_shadow if r < ACCEPTED_BY_RULE_MAX),
        "detail": [{"ticket_number": primary_by_id[tid]["ticket_number"],
                   "edit_ratio_primary": round(rp, 3), "edit_ratio_shadow": round(rs, 3)}
                  for tid, rp, rs in both_ids],
    }

    # ---- latency/cost ---------------------------------------------------------
    shadow_lat = [s["latency_ms"] for s in shadow_by_id.values()
                 if not s.get("error") and s.get("latency_ms") is not None]
    # Both numbers are wall clock stopped by the worker around the engine call, not
    # self-reported by the engines: the rules engine measures nothing of its own, and
    # two clocks started in different places would not belong in the same column.
    # Rows written before pass_triage recorded latency simply have no value here.
    primary_lat = [d["latency_ms"] for d in primary_by_id.values()
                   if d.get("latency_ms") is not None]
    latency = {
        "shadow_mean_ms": mean(shadow_lat), "shadow_p95_ms": p95(shadow_lat),
        "shadow_n": len(shadow_lat),
        "primary_mean_ms": mean(primary_lat), "primary_p95_ms": p95(primary_lat),
        "primary_n": len(primary_lat),
    }

    shadow_versions = sorted({s["engine"] for s in shadow_by_id.values()})
    primary_versions = sorted({d["model_version"] for d in primary_by_id.values()})

    report = {
        "coverage": {
            "primary_tickets": len(primary_by_id),
            "shadow_tickets": len(shadow_by_id),
            "shadow_errors": len(shadow_errors),
            "operator_feedback_tickets": len(action_by_id),
            "comparable_tickets": n_comp,
            "primary_engine": primary_versions,
            "shadow_engine": shadow_versions,
        },
        "agreement": agree_rate,
        "disagreements_shown": disagreements[:DISAGREE_CAP],
        "disagreements_omitted": max(0, len(disagreements) - DISAGREE_CAP),
        "disagreements_total": len(disagreements),
        "counterfactual": counterfactual,
        "latency": latency,
        "ab": build_ab_report(data_dir),
    }
    return report


def field_row(row):
    return (f"{row['category']}/{row['subcategory']} · {row['route_group']} · "
            f"{row['priority']} · {row['action']}")


def print_ab_report(ab):
    print("A/B: чернетки, які оператор справді бачив")
    print("=" * 62)
    if ab is None:
        print("Жодного рядка з полем `arm` -- ці дані ще не зібрано під --engine ab.")
        print("Запустіть: python scripts/zammad_worker.py --pass all --engine ab ...")
        print()
        return

    print("Для кожного тікета з дією оператора беремо чернетку двигуна, який був")
    print("ОСНОВНИМ саме для цього тікета (той текст, з яким оператор реально працював),")
    print("і групуємо edit_ratio за арм.")
    print()
    print(f"тікетів з дією оператора, придатних для цієї оцінки: {ab['total_feedback']}")
    print()
    print("Баланс арм (нерівний розподіл -- це вже само по собі знахідка):")
    for arm in ab["arms"]:
        v = ab["per_arm"][arm]
        print(f"  {arm:<8} {v['pool_n']:4d} тікетів  ({ab['balance'][arm]:.0%} усіх)")
    print()

    if ab["total_feedback"] < AB_SAMPLE_MIN:
        print(f"  !! ЗАСТЕРЕЖЕННЯ: менш ніж {AB_SAMPLE_MIN} тікетів із фідбеком оператора")
        print("     сумарно по обох армах. Наведені нижче середні НЕ Є висновком --")
        print("     це замала вибірка, щоб стверджувати, який двигун кращий.")
        print()

    print(f"{'арм':<8} {'n':>4}  {'edit avg':>9} {'edit med':>9}  "
          f"{'accepted':>9} {'by_rule':>8}  {'refusal':>8}")
    for arm in ab["arms"]:
        v = ab["per_arm"][arm]
        edit_avg = f"{v['mean_edit_ratio']:.1%}" if v["mean_edit_ratio"] is not None else "—"
        edit_med = f"{v['median_edit_ratio']:.1%}" if v["median_edit_ratio"] is not None else "—"
        acc = f"{v['accepted_rate']:.0%}" if v["accepted_rate"] is not None else "—"
        rule = f"{v['accepted_by_rule_rate']:.0%}" if v["accepted_by_rule_rate"] is not None else "—"
        refuse = f"{v['refusal_rate']:.0%}" if v["refusal_rate"] is not None else "—"
        print(f"{arm:<8} {v['feedback_n']:>4}  {edit_avg:>9} {edit_med:>9}  "
              f"{acc:>9} {rule:>8}  {refuse:>8}")
    print()
    print("refusal -- частка тікетів цієї арми, де двигун ВЗАГАЛІ не дав чернетки")
    print("(refuse/route_human). Двигун, що частіше відмовляється, виглядає краще за")
    print("edit_ratio просто тому, що менше чернеток -- ця колонка існує, щоб це не")
    print("ховалося за гарними цифрами вище.")
    print()


def print_report(r):
    print_ab_report(r.get("ab"))

    cov = r["coverage"]
    print("Тіньовий режим: основний двигун проти тіньового (застаріла, змішана оцінка)")
    print("=" * 62)
    print(f"Основний двигун:  {', '.join(cov['primary_engine']) or '—'}")
    print(f"Тіньовий двигун:  {', '.join(cov['shadow_engine']) or '—'}")
    print()
    print("Покриття:")
    print(f"  тікетів з основним прогоном (drafts.jsonl):   {cov['primary_tickets']}")
    print(f"  тікетів з тіньовим прогоном (shadow.jsonl):   {cov['shadow_tickets']}"
          f"  (з них помилок: {cov['shadow_errors']})")
    print(f"  тікетів з дією оператора (operator_actions):  {cov['operator_feedback_tickets']}")
    print(f"  придатних для порівняння (є в обох):          {cov['comparable_tickets']}")
    print()

    if cov["comparable_tickets"] == 0:
        print("Немає жодного тікета, тріажованого ОБОМА двигунами — порівнювати нема що.")
        print("Запустіть: python scripts/zammad_worker.py --pass shadow ...")
    else:
        print("Згода двигунів (частка тікетів, де основний і тіньовий дали однакову")
        print("відповідь), n=" + str(cov["comparable_tickets"]) + ":")
        a = r["agreement"]
        print(f"  категорія          {a['category']:6.1%}")
        print(f"  підкатегорія       {a['subcategory']:6.1%}")
        print(f"  група маршрутизації{a['route_group']:6.1%}")
        print(f"  пріоритет          {a['priority']:6.1%}")
        print(f"  рішення (draft/refuse/route_human) {a['action']:6.1%}")
        print()

        total = r["disagreements_total"]
        print(f"Розбіжності: {total}"
              + (f" (показано {len(r['disagreements_shown'])}, "
                 f"пропущено {r['disagreements_omitted']})" if total else ""))
        for d in r["disagreements_shown"]:
            print(f"  #{d['ticket_number']}")
            print(f"    основний: {field_row(d['primary'])}")
            print(f"    тіньовий: {field_row(d['shadow'])}")
    print()

    print("КОНТРФАКТИЧНА ОЦІНКА (вторинна, ЗМІШАНА оцінка -- дивись A/B-секцію вище для")
    print("чесного порівняння). Тут порівнюється основна чернетка з ТІНЬОВОЮ -- текстом,")
    print("який оператор ніколи не бачив -- на тікетах, де відомо, що він фактично")
    print("надіслав. Під --engine ab змішання менше (роль \"основного\" сама чергується")
    print("по тікетах), але не зникає: тіньова чернетка й під ab лишається текстом, який")
    print("ніхто не показував оператору й не редагував.")
    cf = r["counterfactual"]
    print(f"  тікетів з дією оператора:                 {cf['feedback_tickets']}")
    print(f"  з них: у основного була чернетка          {cf['primary_draft_available']}")
    print(f"         у тіньового була чернетка          {cf['shadow_draft_available']}")
    print(f"         чернетки були в ОБОХ (справедливе порівняння) {cf['both_available']}")
    if cf["feedback_tickets"] < 10:
        print()
        print("  !! ЗАСТЕРЕЖЕННЯ: менш ніж 10 тікетів із фідбеком оператора.")
        print("     Контрфактична оцінка нижче НЕ Є висновком — це замала вибірка,")
        print("     щоб стверджувати, який двигун кращий. Зібрати більше даних, перш")
        print("     ніж на це спиратися.")
    print()
    if cf["primary_draft_available"]:
        print(f"  середній edit_ratio, основний:   {cf['mean_edit_ratio_primary']:.3f}")
    if cf["shadow_draft_available"]:
        print(f"  середній edit_ratio, тіньовий:   {cf['mean_edit_ratio_shadow']:.3f}")
    if cf["both_available"]:
        print(f"  перемоги основного (менше правок): {cf['wins_primary']}")
        print(f"  перемоги тіньового (менше правок): {cf['wins_shadow']}")
        print(f"  нічия:                              {cf['ties']}")
        print(f"  класифіковано б як 'accepted' (<{ACCEPTED_MAX:.0%}):"
              f"     основний {cf['accepted_primary']} / тіньовий {cf['accepted_shadow']}")
        print(f"  класифіковано б як 'accepted_by_rule' (<{ACCEPTED_BY_RULE_MAX:.0%}):"
              f" основний {cf['accepted_by_rule_primary']} / тіньовий {cf['accepted_by_rule_shadow']}")
        print()
        for row in cf["detail"]:
            print(f"    #{row['ticket_number']}  основний {row['edit_ratio_primary']:.3f}"
                  f"  тіньовий {row['edit_ratio_shadow']:.3f}")
    print()

    lat = r["latency"]
    print("Латентність (мс), заміряна воркером навколо виклику двигуна:")
    for label, key in (("основний", "primary"), ("тіньовий", "shadow")):
        if lat[f"{key}_n"]:
            print(f"  {label}:  середня {lat[f'{key}_mean_ms']:.0f}"
                  f"  p95 {lat[f'{key}_p95_ms']:.0f}  (n={lat[f'{key}_n']})")
        else:
            print(f"  {label}:  не зафіксовано (записи зроблено до появи цього поля)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--json", action="store_true", help="вивести звіт як JSON")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    report = build_report(args.data)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_report(report)


if __name__ == "__main__":
    main()

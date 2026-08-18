"""The anti-metric, measured on live data instead of simulated.

Brief section 1.4 names the most dangerous failure mode of the whole system, and it is
not a wrong answer: it is a draft carrying a factual error that the operator did NOT
catch and sent anyway. Every other metric rewards that case. `accepted, 0% edits` is the
best score the feedback loop can produce, and it is exactly what this failure looks like
from the outside. The brief's answer is a manual audit of ~100 tickets a month; this
script is what makes that audit cheap enough to actually happen, by pointing the auditor
at the rows worth reading.

WHAT THIS CAN AND CANNOT SEE

"Factual error" is not decidable from the data. What IS decidable is a detectable subset:
a draft that was accepted while grounded on an article the knowledge base itself knows is
stale (KB-003/KB-009/KB-012 contradict the current KB-002/KB-008/KB-011 while all six
still carry status "active"). So this reports STALE-SOURCE ACCEPTANCE, a lower bound on
the anti-metric, and says so everywhere rather than claiming to be the whole thing. A
draft can still be wrong while citing a perfectly current article; only a human reading
it, or a judge model, finds that one.

Reading the hidden `_sim.outdated` field is legitimate HERE and nowhere else. An audit
tool is allowed to know the ground truth — that is what makes it an audit. Production
code (triage.py, triage_llm.py, retriever.py) must never look, which is why real
retrieval surfaces those articles at all: see eval_retrieval.py.

  python scripts/eval_antimetric.py
  python scripts/eval_antimetric.py --data data --json
"""

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zammad_seed import load_jsonl                                   # noqa: E402

# Same threshold pass_feedback and the brief (1.4) use for "the operator accepted it":
# untouched, or edited by less than 20% of the text.
ACCEPTED_BY_RULE_MAX = 0.20


def load_soft(path):
    return load_jsonl(path) if os.path.isfile(path) else []


def load_live(data_dir):
    live = os.path.join(data_dir, "live")
    drafts = {d["zammad_id"]: d for d in load_soft(os.path.join(live, "drafts.jsonl"))}
    actions = {a["zammad_id"]: a for a in load_soft(os.path.join(live, "operator_actions.jsonl"))}
    kb = {a["kb_id"]: a
          for a in load_soft(os.path.join(data_dir, "reference", "kb_articles.jsonl"))}
    return drafts, actions, kb


def stale_ids(kb):
    """The audit's ground truth. Production has no equivalent of this call."""
    return {kid for kid, a in kb.items() if a.get("_sim", {}).get("outdated")}


def build_report(data_dir):
    drafts, actions, kb = load_live(data_dir)
    stale = stale_ids(kb)

    rows = []
    for zid, d in drafts.items():
        if d.get("action") != "draft":
            continue                      # a refusal cannot mislead anyone
        act = actions.get(zid)
        if not act:
            continue                      # nobody has answered yet
        cited_stale = sorted(set(d.get("citations") or []) & stale)
        accepted = bool(act.get("accepted_by_rule")) or \
            (act.get("edit_ratio") is not None and act["edit_ratio"] < ACCEPTED_BY_RULE_MAX)
        rows.append({
            "ticket_number": d.get("ticket_number"),
            "zammad_id": zid,
            "arm": d.get("arm"),
            "model_version": d.get("model_version"),
            "subcategory": (d.get("predicted") or {}).get("subcategory"),
            "citations": d.get("citations") or [],
            "cited_stale": cited_stale,
            "edit_ratio": act.get("edit_ratio"),
            "operator_action": act.get("action"),
            "accepted": accepted,
            # the anti-metric row: grounded on a stale source AND waved through
            "flagged": bool(cited_stale) and accepted,
        })

    answered = rows
    accepted_rows = [r for r in rows if r["accepted"]]
    flagged = [r for r in rows if r["flagged"]]
    # caught: stale source, but the operator rewrote enough that it is not "accepted"
    caught = [r for r in rows if r["cited_stale"] and not r["accepted"]]

    per_arm = {}
    for r in rows:
        arm = r["arm"] or "(невідомо)"
        a = per_arm.setdefault(arm, {"answered": 0, "accepted": 0, "stale": 0, "flagged": 0})
        a["answered"] += 1
        a["accepted"] += r["accepted"]
        a["stale"] += bool(r["cited_stale"])
        a["flagged"] += r["flagged"]

    return {
        "stale_articles": sorted(stale),
        "drafts_total": sum(1 for d in drafts.values() if d.get("action") == "draft"),
        "answered": len(answered),
        "accepted": len(accepted_rows),
        "grounded_on_stale": sum(1 for r in rows if r["cited_stale"]),
        "flagged": len(flagged),
        "caught_by_operator": len(caught),
        "rate_of_answered": len(flagged) / len(answered) if answered else None,
        "rate_of_accepted": len(flagged) / len(accepted_rows) if accepted_rows else None,
        "per_arm": per_arm,
        "rows": rows,
    }


def pct(x):
    return "—" if x is None else f"{x * 100:.1f}%"


def print_report(r):
    print("ANTI-МЕТРИКА на живих даних (детектована підмножина)")
    print("=" * 62)
    print("Бриф 1.4: найнебезпечніший режим відмови — чернетка з фактичною")
    print("помилкою, яку оператор НЕ помітив і прийняв. Автоматично видно лише")
    print("частину таких випадків: коли прийнята чернетка спирається на статтю,")
    print("яку сама база знань вважає застарілою. Це НИЖНЯ межа anti-метрики,")
    print("а не вся вона — чернетка може бути хибною і з актуальним джерелом.")
    print()
    print(f"Застарілі статті в базі: {', '.join(r['stale_articles']) or '—'}")
    print()
    print("Покриття:")
    print(f"  чернеток видано:                     {r['drafts_total']}")
    print(f"  з них оператор уже відповів:         {r['answered']}")
    print(f"  з них прийнято (правок < 20%):       {r['accepted']}")
    print(f"  заземлено на застарілу статтю:       {r['grounded_on_stale']}")
    print()
    print(f"  >> ANTI-МЕТРИКА (застаріле джерело + прийнято): {r['flagged']}")
    print(f"     від усіх відповідей:  {pct(r['rate_of_answered'])}")
    print(f"     від прийнятих:        {pct(r['rate_of_accepted'])}")
    print(f"     спіймано оператором (переписав):  {r['caught_by_operator']}")
    print()

    if r["per_arm"]:
        print("За армами:")
        print(f"  {'арм':<12}{'відповіді':>10}{'прийнято':>10}{'застаріле':>11}{'anti':>7}")
        for arm, a in sorted(r["per_arm"].items()):
            print(f"  {arm:<12}{a['answered']:>10}{a['accepted']:>10}"
                  f"{a['stale']:>11}{a['flagged']:>7}")
        print()

    flagged = [x for x in r["rows"] if x["flagged"]]
    if flagged:
        print("РЯДКИ ДЛЯ РУЧНОГО АУДИТУ (саме їх читає аудитор):")
        for x in flagged:
            print(f"  #{x['ticket_number']}  арм={x['arm']}  {x['subcategory']}")
            print(f"     застаріле джерело: {', '.join(x['cited_stale'])}"
                  f"   правок: {pct(x['edit_ratio'])}  ({x['operator_action']})")
        print()
    elif r["answered"]:
        print("Жодного випадку не виявлено на наявних даних.")
        print()

    if r["answered"] < 20:
        print("!! ЗАСТЕРЕЖЕННЯ: вибірка замала для оцінки ЧАСТОТИ. Бриф закладає")
        print("   аудит ~100 звернень на місяць саме тому, що подія рідкісна:")
        print("   на десятках тікетів відсоток стрибає від нуля до десятків")
        print("   через один випадок. Наявні числа — привід прочитати конкретні")
        print("   рядки вище, а не оцінка рівня проблеми.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    r = build_report(args.data)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print_report(r)
    return 0


if __name__ == "__main__":
    sys.exit(main())

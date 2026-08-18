"""Validation report: recomputes the brief's metrics from generated files
(section 1.1 baseline table, 1.4 pilot targets) and prints distributions.
"""

import json
import os
import statistics
from collections import Counter


def _load(data_dir, rel):
    path = os.path.join(data_dir, rel)
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _mean(xs):
    return statistics.fmean(xs) if xs else 0.0


def _p95(xs):
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[int(0.95 * (len(s) - 1))]


def _pct(x):
    return f"{100 * x:.1f}%"


def _share(rows, pred):
    return sum(1 for r in rows if pred(r)) / len(rows) if rows else 0.0


def _line(label, value, target=""):
    print(f"  {label:<46} {value:>12}  {target}")


def run_report(data_dir):
    with open(os.path.join(data_dir, "manifest.json"), "r", encoding="utf-8") as f:
        manifest = json.load(f)
    cfg = manifest["config"]

    base_ops = _load(data_dir, "baseline/ops_log.jsonl")
    base_gold = _load(data_dir, "baseline/gold_labels.jsonl")
    pil_ops = _load(data_dir, "pilot/ops_log.jsonl")
    pil_gold = _load(data_dir, "pilot/gold_labels.jsonl")
    drafts = _load(data_dir, "pilot/drafts.jsonl")
    acts = _load(data_dir, "pilot/operator_actions.jsonl")

    print("=" * 78)
    print("TicketPilot datagen — валідаційний звіт")
    print("=" * 78)

    # ---------------- baseline (section 1.1) ----------------
    months = cfg["baseline_months"]
    csat_b = [r["csat"] for r in base_ops if r["csat"] is not None]
    print(f"\nBASELINE ({months} міс., {len(base_ops)} тікетів)"
          f"{'':>18}факт        ціль (бриф 1.1)")
    _line("Звернень на місяць", f"{len(base_ops) / months:.0f}", "2 200")
    _line("Середній час обробки AHT, хв", f"{_mean([r['aht_minutes'] for r in base_ops]):.1f}", "26")
    _line("  з них пошук інформації, хв", f"{_mean([r['search_minutes'] for r in base_ops]):.1f}", "~9")
    _line("Час першої відповіді FRT, год", f"{_mean([r['frt_minutes'] for r in base_ops]) / 60:.1f}", "4.5")
    _line("Помилково змаршрутизовано", _pct(_share(base_ops, lambda r: r["misrouted"])), "18%")
    _line("Ескалації на L2", _pct(_share(base_ops, lambda r: r["escalated_l2"])), "—")
    _line("CSAT (середній, 1–5)", f"{_mean(csat_b):.2f}", "— (baseline)")

    # ---------------- ticket distributions ----------------
    gold_all = base_gold + pil_gold
    n = len(gold_all)
    print(f"\nРОЗПОДІЛИ ({n} тікетів, обидві фази)")
    cats = Counter(g["category"] for g in gold_all)
    print("  Категорії:  " + "  ".join(f"{c}={_pct(v / n)}" for c, v in cats.most_common()))
    langs = Counter(g["language"] for g in gold_all)
    print("  Мови:       " + "  ".join(f"{c}={_pct(v / n)}" for c, v in langs.most_common()))
    prio = Counter(g["priority"] for g in gold_all)
    print("  Пріоритети: " + "  ".join(f"{c}={_pct(v / n)}" for c, v in sorted(prio.items())))
    exp_act = Counter(g["expected_action"] for g in gold_all)
    print("  Очікувана дія: " + "  ".join(f"{c}={_pct(v / n)}" for c, v in exp_act.most_common()))
    ents = [e for g in gold_all for e in g["entities"]]
    corrupted = sum(1 for e in ents if e.get("corrupted"))
    print(f"  Сутностей: {len(ents)} (у сер. {len(ents) / n:.1f}/тікет), "
          f"пошкоджених order_id: {corrupted}")
    print(f"  Сигнали: churn={sum(1 for g in gold_all if 'churn_threat' in g['signals'])}, "
          f"legal={sum(1 for g in gold_all if 'legal_threat' in g['signals'])}, "
          f"repeat={sum(1 for g in gold_all if 'repeat_contact' in g['signals'])}, "
          f"vip={sum(1 for g in gold_all if 'vip' in g['signals'])}, "
          f"emotional={sum(1 for g in gold_all if g['emotional'])}")

    # ---------------- pilot A/B ----------------
    print(f"\nПІЛОТ ({cfg['pilot_weeks']} тижнів, {len(pil_ops)} тікетів) — A/B за операторами")
    print(f"  {'група':<10}{'n':>6}{'AHT хв':>10}{'FRT год':>10}{'мисрут':>9}"
          f"{'ескал.':>9}{'CSAT':>7}")
    stats = {}
    for arm in ("exp", "ctrl", "none"):
        rows = [r for r in pil_ops if r["arm"] == arm]
        if not rows:
            continue
        csat = [r["csat"] for r in rows if r["csat"] is not None]
        stats[arm] = {
            "aht": _mean([r["aht_minutes"] for r in rows]),
            "frt": _mean([r["frt_minutes"] for r in rows]) / 60,
            "mis": _share(rows, lambda r: r["misrouted"]),
            "esc": _share(rows, lambda r: r["escalated_l2"]),
            "csat": _mean(csat),
        }
        s = stats[arm]
        print(f"  {arm:<10}{len(rows):>6}{s['aht']:>10.1f}{s['frt']:>10.1f}"
              f"{_pct(s['mis']):>9}{_pct(s['esc']):>9}{s['csat']:>7.2f}")

    # ---------------- drafts / feedback ----------------
    drafted = [d for d in drafts if d["action"] == "draft"]
    refused = [d for d in drafts if d["action"] == "refuse"]
    routed = [d for d in drafts if d["action"] == "route_human"]
    print(f"\nЧЕРНЕТКИ (exp-гілка): всього {len(drafts)}, draft={len(drafted)}, "
          f"refuse={len(refused)}, route_human={len(routed)}")
    rr = Counter(d["refuse_reason"] for d in refused)
    print("  Причини відмов: " + ", ".join(f"{k}={v}" for k, v in rr.most_common()))
    lat = [d["latency_ms"] for d in drafted]
    print(f"  Латентність чернетки: p50={statistics.median(lat):.0f} мс, "
          f"p95={_p95(lat):.0f} мс (NFR: p95 ≤ 4000)")

    acc_rule = _share(acts, lambda a: a["accepted_by_rule"])
    acts_c = Counter(a["action"] for a in acts)
    print(f"  Дії операторів: accepted={acts_c['accepted']}, edited={acts_c['edited']}, "
          f"rejected={acts_c['rejected']}")
    edit_ratios = [a["edit_ratio"] for a in acts if a["action"] == "edited"]
    med_edit = f"{statistics.median(edit_ratios):.2f}" if edit_ratios else "—"
    print(f"  Прийнято за правилом (<20% правок): {_pct(acc_rule)}   "
          f"медіана edit_ratio: {med_edit}")

    errors = [d for d in drafted if d["_sim"]["factual_error"]]
    audit = [a for a in acts if a["_sim"]["audit_flag"]]
    print(f"  Фактичні помилки в чернетках: {len(errors)} "
          f"({_pct(len(errors) / len(drafted)) if drafted else '0%'}), "
          f"anti-метрика (прийнято з помилкою): {len(audit)}")

    cost_mean = _mean([d["cost_usd"] for d in drafts])
    human_cost = _mean([r["aht_minutes"] for r in base_ops]) / 60 * cfg["human_hour_cost_usd"]
    cost_share = cost_mean / human_cost if human_cost else 0
    print(f"  Вартість AI на звернення: ${cost_mean:.4f} "
          f"(людська альтернатива ${human_cost:.2f} → {_pct(cost_share)})")

    # ---------------- acceptance criteria check (1.4) ----------------
    print("\nПЕРЕВІРКА ЦІЛЕЙ (бриф 1.4, метрики на exp-гілці)")
    exp = stats.get("exp", {})
    ctrl = stats.get("ctrl", {})

    def check(name, ok, detail):
        print(f"  [{'v' if ok else 'x'}] {name:<42} {detail}")

    check("AHT ≤ 19 хв", exp.get("aht", 99) <= 19, f"{exp.get('aht', 0):.1f} хв")
    check("Прийнятих чернеток ≥ 55%", acc_rule >= 0.55, _pct(acc_rule))
    check("Точність маршрутизації ≥ 94%", (1 - exp.get("mis", 1)) >= 0.94,
          _pct(1 - exp.get("mis", 1)))
    check("Вартість ≤ 1.5% людської", cost_share <= 0.015, _pct(cost_share))
    check("CSAT не гірше (Δ ≥ -0.05)", exp.get("csat", 0) >= ctrl.get("csat", 5) - 0.05,
          f"exp {exp.get('csat', 0):.2f} vs ctrl {ctrl.get('csat', 0):.2f}")
    check("Ескалації не зросли", exp.get("esc", 1) <= ctrl.get("esc", 0) + 0.01,
          f"exp {_pct(exp.get('esc', 0))} vs ctrl {_pct(ctrl.get('esc', 0))}")
    print()


def sample_tickets(data_dir, n, phase):
    tickets = _load(data_dir, f"{phase}/tickets.jsonl")
    golds = {g["ticket_id"]: g for g in _load(data_dir, f"{phase}/gold_labels.jsonl")}
    drafts = {}
    if phase == "pilot":
        for d in _load(data_dir, "pilot/drafts.jsonl"):
            drafts[d["ticket_id"]] = d
    step = max(1, len(tickets) // n)
    shown = 0
    for t in tickets[::step]:
        if shown >= n:
            break
        shown += 1
        g = golds[t["ticket_id"]]
        print("=" * 78)
        print(f"{t['ticket_id']}  [{t['channel']}/{t['language']}]  {t['created_at']}  "
              f"клієнт {t['customer_id']}")
        if t["subject"]:
            print(f"Тема: {t['subject']}")
        print("-" * 78)
        print(t["body"])
        print("-" * 78)
        print(f"GOLD: {g['category']}/{g['subcategory']}  prio={g['priority']}  "
              f"група={g['route_group']}  дія={g['expected_action']}"
              f"{' (' + g['refuse_reason'] + ')' if g['refuse_reason'] else ''}")
        if g["signals"]:
            print(f"      сигнали: {', '.join(g['signals'])}")
        if g["entities"]:
            ents = ", ".join(f"{e['type']}='{e['text']}'" for e in g["entities"][:6])
            print(f"      сутності: {ents}")
        d = drafts.get(t["ticket_id"])
        if d:
            print(f"DRAFT [{d['action']}]"
                  f"{' причина: ' + str(d['refuse_reason']) if d['refuse_reason'] else ''}")
            if d["text"]:
                print("  " + d["text"].replace("\n", "\n  "))
    print("=" * 78)

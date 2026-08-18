"""Operational log simulation.

Baseline phase reproduces the brief's section 1.1 table (AHT ~26 min incl.
~9 min of searching, FRT ~4.5 h, 18% misrouting). Pilot phase reuses the same
model but conditions AHT/FRT/routing on the assist outcome of the exp arm.
"""

from datetime import datetime, timedelta

from .catalog import ALL_GROUPS, GROUP_ROSTER
from .rng import child, lognorm, maybe, norm_clip


def gen_ops(cfg, phase, tickets, golds, assign=None, assist=None, sysroute=None):
    rng = child(cfg.seed, f"ops:{phase}")
    rows = []
    for t, g in zip(tickets, golds):
        tid = t["ticket_id"]
        if assign:
            op = assign[tid]["operator_id"]
            arm = assign[tid]["arm"]
        else:
            op = rng.choice(GROUP_ROSTER[g["route_group"]])
            arm = "none"
        outcome = (assist or {}).get(tid, "none")

        final_group = g["route_group"]
        if arm == "exp" and sysroute and tid in sysroute:
            assigned = sysroute[tid]
        else:
            assigned = (final_group if maybe(rng, 1 - cfg.misroute_rate)
                        else rng.choice([x for x in ALL_GROUPS if x != final_group]))
        misrouted = assigned != final_group

        if outcome == "accepted":
            search = norm_clip(rng, cfg.search_accept_mean, 1.0, 1.0, 8.0)
            handle = lognorm(rng, cfg.aht_accept_handle_median, cfg.aht_sigma, 3.0, 60.0)
        elif outcome == "edited":
            search = norm_clip(rng, cfg.search_edit_mean, 1.2, 1.5, 10.0)
            handle = lognorm(rng, cfg.aht_edit_handle_median, cfg.aht_sigma, 4.0, 70.0)
        elif outcome == "rejected":
            search = norm_clip(rng, cfg.search_reject_mean, 2.0, 3.0, 16.0)
            handle = lognorm(rng, cfg.aht_handle_median, cfg.aht_sigma, 4.0, 90.0)
        elif outcome == "refused":
            # explicit refusal still shows category + KB links, so search is cheaper
            search = norm_clip(rng, cfg.search_refused_mean, 2.0, 2.5, 14.0)
            handle = lognorm(rng, cfg.aht_handle_median, cfg.aht_sigma, 4.0, 90.0)
        else:  # "none" (baseline/ctrl) or "routed_human"
            search = norm_clip(rng, cfg.search_mean, cfg.search_sd, 3.0, 18.0)
            handle = lognorm(rng, cfg.aht_handle_median, cfg.aht_sigma, 4.0, 90.0)
        aht = search + handle + (cfg.misroute_extra_min if misrouted else 0.0)

        if outcome in ("accepted", "edited"):
            frt_med = cfg.frt_exp_median_h[t["channel"]]
        else:
            frt_med = cfg.frt_median_h[t["channel"]]
        frt = lognorm(rng, frt_med * 60, cfg.frt_sigma, 2.0, 3 * 24 * 60)

        esc_rate = cfg.escalation_rate_exp if arm == "exp" else cfg.escalation_rate
        escalated = maybe(rng, esc_rate)

        csat = None
        if maybe(rng, cfg.csat_response_rate):
            v = 4.35 - (0.5 if misrouted else 0.0) - (0.4 if frt > 480 else 0.0) \
                - (0.6 if escalated else 0.0)
            if outcome in ("accepted", "edited"):
                v += 0.08
            csat = int(round(max(1.0, min(5.0, rng.gauss(v, 0.5)))))

        created = datetime.strptime(t["created_at"], "%Y-%m-%dT%H:%M:%S")
        resolved = created + timedelta(minutes=frt + aht + rng.uniform(0, 120))
        rows.append({
            "ticket_id": tid, "phase": phase, "arm": arm,
            "assigned_group": assigned, "final_group": final_group,
            "misrouted": misrouted, "operator_id": op,
            "frt_minutes": round(frt, 1), "search_minutes": round(search, 1),
            "aht_minutes": round(aht, 1), "assist": outcome,
            "escalated_l2": escalated, "csat": csat,
            "resolved_at": resolved.strftime("%Y-%m-%dT%H:%M:%S"),
        })
    return rows

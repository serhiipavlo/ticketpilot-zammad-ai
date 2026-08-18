"""All generation knobs in one dataclass. Override via JSON file or CLI flags.

Calibration targets come from the project brief (section 1.1 / 1.4):
  baseline: 2200 tickets/mo, AHT ~26 min (search ~9 min), FRT ~4.5 h, misroute 18%
  pilot exp arm: AHT <= 19, draft acceptance >= 55% (edits < 20% count as accepted),
  routing accuracy >= 94%, cost <= 1.5% of the human alternative.
"""

import dataclasses
import json
from dataclasses import dataclass, field


@dataclass
class GenConfig:
    seed: int = 42

    # --- volumes / windows ---
    customers: int = 6000
    vip_share: float = 0.06
    no_order_customer_share: float = 0.08
    tickets_per_month: int = 2200
    baseline_start: str = "2026-04-01"
    baseline_months: int = 2
    pilot_start: str = "2026-06-15"
    pilot_weeks: int = 6

    # --- mixes ---
    channel_mix: dict = field(default_factory=lambda: {"email": 0.45, "chat": 0.35, "web_form": 0.20})
    category_mix: dict = field(default_factory=lambda: {
        "delivery": 0.28, "billing": 0.24, "technical": 0.22, "return": 0.16, "other": 0.10})

    # --- ticket-level rates ---
    ambiguous_rate: float = 0.07       # two topics in one message
    emotional_rate: float = 0.06       # emotionally charged -> route to human, no draft
    churn_rate: float = 0.05
    legal_rate: float = 0.02
    repeat_followup_rate: float = 0.08  # share of tickets that are follow-ups in a chain
    vague_date_rate: float = 0.35
    missing_order_ref_rate: float = 0.22
    corrupted_entity_rate: float = 0.06
    customer_ref_rate: float = 0.10
    context_line_rate: float = 0.45
    typo_rate: dict = field(default_factory=lambda: {"chat": 0.035, "email": 0.008, "web_form": 0.015})

    # --- baseline operations (no AI) ---
    aht_handle_median: float = 13.1    # + search + misroute penalty ~= 26 min mean
    aht_sigma: float = 0.42
    search_mean: float = 9.0
    search_sd: float = 2.2
    misroute_rate: float = 0.18
    misroute_extra_min: float = 15.0
    frt_median_h: dict = field(default_factory=lambda: {"email": 5.2, "chat": 0.5, "web_form": 6.0})
    frt_sigma: float = 0.6
    escalation_rate: float = 0.08
    csat_response_rate: float = 0.32

    # --- pilot: simulated system quality ---
    ai_routing_accuracy: float = 0.955
    clf_accuracy: float = 0.93
    clf_accuracy_ambiguous: float = 0.62
    ent_recall: float = 0.92
    ent_recall_corrupted: float = 0.50
    false_refusal_rate: float = 0.04   # gold says draft, system refuses (cheap error)
    missed_refusal_rate: float = 0.15  # gold says refuse, system drafts anyway (dangerous)
    emotional_detect_rate: float = 0.90
    draft_error_rate: float = 0.035    # factual error injected into draft
    error_catch_rate: float = 0.80     # operator notices the error
    accept_base_by_week: list = field(default_factory=lambda: [0.45, 0.50, 0.54, 0.58, 0.61, 0.63])
    latency_median_ms: float = 2050.0
    latency_sigma: float = 0.35

    # --- pilot: operator economics of assisted handling ---
    aht_accept_handle_median: float = 9.5
    aht_edit_handle_median: float = 12.0
    search_accept_mean: float = 3.2
    search_edit_mean: float = 4.5
    search_reject_mean: float = 8.5
    search_refused_mean: float = 7.0   # refusal still shows category + KB links
    frt_exp_median_h: dict = field(default_factory=lambda: {"email": 1.2, "chat": 0.25, "web_form": 1.5})
    escalation_rate_exp: float = 0.07

    # --- economics ---
    price_in_per_mtok: float = 3.0
    price_out_per_mtok: float = 15.0
    kb_context_tokens: int = 1100
    overhead_tokens: int = 350
    human_hour_cost_usd: float = 7.0

    def to_dict(self):
        return dataclasses.asdict(self)


def load_config(path=None, overrides=None):
    cfg = GenConfig()
    data = {}
    if path:
        with open(path, "r", encoding="utf-8") as f:
            data.update(json.load(f))
    if overrides:
        data.update({k: v for k, v in overrides.items() if v is not None})
    valid = {f.name for f in dataclasses.fields(GenConfig)}
    unknown = set(data) - valid
    if unknown:
        raise ValueError(f"Unknown config keys: {sorted(unknown)}")
    for k, v in data.items():
        setattr(cfg, k, v)
    return cfg

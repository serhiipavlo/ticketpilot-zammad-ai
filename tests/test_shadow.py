"""Shadow mode: the comparison logic that must hold with no Zammad, no Ollama running.

Mirrors tests/test_llm_guardrails.py and tests/test_retriever.py: pure computation over
hand-built fixtures. Covers three surfaces:

  - eval_shadow.build_report()'s agreement/disagreement/counterfactual math, including
    the case where a shadow row recorded an engine failure (it must be excluded from
    aggregates, not poison them)
  - datagen.server.Store.live()'s shadow join, including a missing/empty shadow.jsonl
  - zammad_worker.resolve_shadow_engine()'s refusal when shadow == primary
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from datagen.config import GenConfig                     # noqa: E402
from datagen.pipeline import generate_all                 # noqa: E402
from datagen.server import Store                          # noqa: E402
from datagen.writers import write_jsonl, write_manifest   # noqa: E402
from eval_shadow import build_report                       # noqa: E402
from zammad_worker import resolve_shadow_engine            # noqa: E402


def write_live(data_dir, drafts=(), shadow=(), actions=()):
    live_dir = os.path.join(data_dir, "live")
    os.makedirs(live_dir, exist_ok=True)
    for name, rows in (("drafts.jsonl", drafts), ("shadow.jsonl", shadow),
                       ("operator_actions.jsonl", actions)):
        path = os.path.join(live_dir, name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")


def draft_row(zid, action="draft", text=None, category="delivery",
              subcategory="where_is_order", route_group="L1-Logistics", priority="P3",
              model_version="tp-baseline-v1"):
    return {"zammad_id": zid, "ticket_number": str(39000 + zid), "created_at": "2026-01-01T00:00:00+00:00",
            "title": "t", "customer_email": "c@example.com", "customer_name": "C",
            "refuse_reason_text": None, "model_version": model_version, "action": action,
            "refuse_reason": None if action != "refuse" else "no_kb_article",
            "predicted": {"category": category, "subcategory": subcategory,
                         "confidence": 0.9, "priority": priority,
                         "route_group": route_group, "routing_confidence": 0.9},
            "entities": [], "text": text, "citations": ["KB-001"] if text else []}


def shadow_row(zid, primary_engine="tp-baseline-v1", engine="tp-llm-v1/m", error=None,
               **kw):
    row = {"zammad_id": zid, "ticket_number": str(39000 + zid),
           "created_at": "2026-01-01T00:00:01+00:00", "engine": engine,
           "primary_engine": primary_engine, "error": error}
    if error is None:
        base = draft_row(zid, **kw)
        row.update({k: base[k] for k in ("action", "refuse_reason", "predicted",
                                         "entities", "text", "citations")})
    return row


def action_row(zid, sent_text, edit_ratio=0.0):
    return {"zammad_id": zid, "ticket_number": str(39000 + zid), "action": "accepted",
            "edit_ratio": edit_ratio, "accepted_by_rule": edit_ratio < 0.20,
            "decided_at": "2026-01-01T00:01:00Z", "operator": 1,
            "draft_text": "", "sent_text": sent_text, "diff": ""}


class TestEvalShadowAgreementAndCounterfactual(unittest.TestCase):
    """Ticket 1: both engines fully agree, and the operator sent the primary draft
    verbatim (so the primary should "win" the counterfactual on edit distance).
    Ticket 2: same classification, but the shadow engine's ACTION differs (draft vs
    refuse) -- a real disagreement, not a shadow error.
    Ticket 3: the shadow engine errored out on this ticket."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        drafts = [
            draft_row(1, text="Hi, your order is on the way."),
            draft_row(2, action="refuse", category="billing", subcategory="invoice_needed",
                      route_group="L1-Billing", priority="P2"),
            draft_row(3, text="Some other draft."),
        ]
        shadow = [
            shadow_row(1, text="Hi, your order ships shortly -- a completely different reply."),
            shadow_row(2, action="draft", category="billing", subcategory="invoice_needed",
                      route_group="L1-Billing", priority="P2", text="Here is your invoice."),
            shadow_row(3, error="TimeoutError: model did not respond"),
        ]
        actions = [action_row(1, "Hi, your order is on the way.", edit_ratio=0.0)]
        write_live(cls.tmp, drafts, shadow, actions)
        cls.report = build_report(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_coverage_counts(self):
        cov = self.report["coverage"]
        self.assertEqual(cov["primary_tickets"], 3)
        self.assertEqual(cov["shadow_tickets"], 3)
        self.assertEqual(cov["shadow_errors"], 1)
        # the errored ticket must not be counted as comparable
        self.assertEqual(cov["comparable_tickets"], 2)

    def test_agreement_rates_exclude_the_error_row(self):
        a = self.report["agreement"]
        # category/subcategory/route_group/priority agree on both comparable tickets
        self.assertEqual(a["category"], 1.0)
        self.assertEqual(a["subcategory"], 1.0)
        self.assertEqual(a["route_group"], 1.0)
        self.assertEqual(a["priority"], 1.0)
        # action agrees only on ticket 1 (draft/draft); ticket 2 is refuse vs draft
        self.assertEqual(a["action"], 0.5)

    def test_disagreement_is_reported_for_ticket_2_only(self):
        shown = self.report["disagreements_shown"]
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0]["ticket_number"], draft_row(2)["ticket_number"])
        self.assertEqual(shown[0]["primary"]["action"], "refuse")
        self.assertEqual(shown[0]["shadow"]["action"], "draft")

    def test_counterfactual_primary_wins_on_the_verbatim_ticket(self):
        cf = self.report["counterfactual"]
        self.assertEqual(cf["feedback_tickets"], 1)
        self.assertEqual(cf["both_available"], 1)
        self.assertEqual(cf["wins_primary"], 1)
        self.assertEqual(cf["wins_shadow"], 0)
        self.assertLess(cf["mean_edit_ratio_primary"], cf["mean_edit_ratio_shadow"])
        self.assertEqual(cf["accepted_primary"], 1)   # sent verbatim -> ratio 0 < 2%
        self.assertEqual(cf["accepted_shadow"], 0)     # a materially different reply


class TestEvalShadowNoData(unittest.TestCase):
    """Nothing has ever run: all three files missing. Must report zero, not crash."""

    def test_empty_report(self):
        tmp = tempfile.mkdtemp()
        try:
            r = build_report(tmp)
            self.assertEqual(r["coverage"]["primary_tickets"], 0)
            self.assertEqual(r["coverage"]["comparable_tickets"], 0)
            self.assertEqual(r["counterfactual"]["both_available"], 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestStoreLiveShadowTolerance(unittest.TestCase):
    """Store.live() must tolerate a missing shadow.jsonl (shadow mode never run) and
    an empty one (worker started but wrote nothing yet), and must join a real one in
    without breaking the existing primary/feedback summary fields."""

    @classmethod
    def setUpClass(cls):
        cfg = GenConfig(seed=3, customers=60, tickets_per_month=40,
                        baseline_months=1, pilot_weeks=1)
        cls.tmp = tempfile.mkdtemp()
        datasets = generate_all(cfg)
        files = []
        for rel, rows in datasets.items():
            write_jsonl(os.path.join(cls.tmp, rel), rows)
            files.append((rel, len(rows)))
        write_manifest(cls.tmp, cfg, files)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        live_dir = os.path.join(self.tmp, "live")
        if os.path.isdir(live_dir):
            shutil.rmtree(live_dir)

    def test_no_live_dir_at_all(self):
        store = Store(self.tmp)
        data = store.live()
        self.assertEqual(data["rows"], [])
        self.assertEqual(data["summary"]["shadow"]["tickets"], 0)
        self.assertEqual(data["summary"]["shadow"]["action_agree_rate"], 0.0)

    def test_drafts_without_shadow_file(self):
        write_live(self.tmp, drafts=[draft_row(1, text="hi")])
        store = Store(self.tmp)
        data = store.live()
        self.assertEqual(len(data["rows"]), 1)
        self.assertIsNone(data["rows"][0]["shadow"])
        self.assertEqual(data["summary"]["shadow"]["tickets"], 0)

    def test_empty_shadow_file(self):
        write_live(self.tmp, drafts=[draft_row(1, text="hi")])
        open(os.path.join(self.tmp, "live", "shadow.jsonl"), "w").close()
        store = Store(self.tmp)
        data = store.live()
        self.assertIsNone(data["rows"][0]["shadow"])

    def test_shadow_joined_with_per_row_edit_ratio(self):
        drafts = [draft_row(1, text="Hi, your order is on the way.")]
        shadow = [shadow_row(1, text="A totally different worded reply about the order.")]
        actions = [action_row(1, "Hi, your order is on the way.", edit_ratio=0.0)]
        write_live(self.tmp, drafts, shadow, actions)
        store = Store(self.tmp)
        data = store.live()
        row = data["rows"][0]
        self.assertIsNotNone(row["shadow"])
        self.assertIn("edit_ratio", row["shadow"])
        self.assertGreater(row["shadow"]["edit_ratio"], row["feedback"]["edit_ratio"])
        self.assertEqual(data["summary"]["shadow"]["wins_primary"], 1)
        self.assertEqual(data["summary"]["shadow"]["wins_shadow"], 0)
        self.assertEqual(data["summary"]["shadow"]["action_agree_rate"], 1.0)

    def test_shadow_error_row_excluded_from_agreement(self):
        drafts = [draft_row(1, text="hi")]
        shadow = [shadow_row(1, error="Exception: boom")]
        write_live(self.tmp, drafts, shadow)
        store = Store(self.tmp)
        data = store.live()
        self.assertEqual(data["summary"]["shadow"]["comparable"], 0)
        self.assertEqual(data["summary"]["shadow"]["action_agree_rate"], 0.0)


class TestResolveShadowEngine(unittest.TestCase):
    def test_defaults_to_the_opposite_engine(self):
        self.assertEqual(resolve_shadow_engine("rules", None), "llm")
        self.assertEqual(resolve_shadow_engine("llm", None), "rules")

    def test_explicit_opposite_is_accepted(self):
        self.assertEqual(resolve_shadow_engine("rules", "llm"), "llm")

    def test_refuses_when_shadow_equals_primary(self):
        with self.assertRaises(SystemExit):
            resolve_shadow_engine("rules", "rules")
        with self.assertRaises(SystemExit):
            resolve_shadow_engine("llm", "llm")


if __name__ == "__main__":
    unittest.main()

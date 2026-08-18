"""Engine alternation (--engine ab): the real A/B the shadow counterfactual needs to be
honest. Mirrors tests/test_shadow.py's style -- pure computation over hand-built
fixtures, no live Zammad or Ollama. Covers four surfaces:

  - zammad_worker.assign_arm()'s determinism and distribution, and complement_arm()'s
    "never equal to the primary" guarantee
  - eval_shadow.build_ab_report()'s per-arm aggregation, including the refusal-rate
    column that keeps an engine from looking good purely by drafting less
  - datagen.server.Store.live()'s per-arm summary and the `arm` field on rows
  - legacy rows with no `arm` at all (written before this feature, or by a fixed
    --engine run) not crashing either consumer
"""

import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from datagen.config import GenConfig                      # noqa: E402
from datagen.pipeline import generate_all                  # noqa: E402
from datagen.server import Store                           # noqa: E402
from datagen.writers import write_jsonl, write_manifest    # noqa: E402
from eval_shadow import build_ab_report                     # noqa: E402
from zammad_worker import assign_arm, complement_arm        # noqa: E402
from test_shadow import draft_row, action_row, write_live   # noqa: E402


class TestAssignArm(unittest.TestCase):
    def test_deterministic_across_calls(self):
        for zid in (1, 2, 3, 100, 999):
            self.assertEqual(assign_arm(zid, ["rules", "llm"]),
                             assign_arm(zid, ["rules", "llm"]))

    def test_matches_modulo_by_hand(self):
        engines = ["rules", "llm"]
        for zid in range(10):
            self.assertEqual(assign_arm(zid, engines), engines[zid % 2])

    def test_distribution_over_a_range_hits_every_arm(self):
        engines = ["rules", "llm"]
        seen = {assign_arm(zid, engines) for zid in range(50)}
        self.assertEqual(seen, {"rules", "llm"})
        # roughly balanced -- exactly balanced in fact, since it's a plain modulo
        counts = {e: sum(1 for zid in range(50) if assign_arm(zid, engines) == e)
                  for e in engines}
        self.assertEqual(counts["rules"], 25)
        self.assertEqual(counts["llm"], 25)

    def test_single_engine_pool_always_returns_that_engine(self):
        for zid in range(10):
            self.assertEqual(assign_arm(zid, ["rules"]), "rules")


class TestComplementArm(unittest.TestCase):
    def test_never_equals_the_primary_two_engine_pool(self):
        engines = ["rules", "llm"]
        for zid in range(20):
            primary = assign_arm(zid, engines)
            shadow = complement_arm(primary, engines)
            self.assertNotEqual(primary, shadow)
            self.assertIn(shadow, engines)

    def test_two_engine_pool_picks_the_other_one(self):
        self.assertEqual(complement_arm("rules", ["rules", "llm"]), "llm")
        self.assertEqual(complement_arm("llm", ["rules", "llm"]), "rules")

    def test_larger_pool_wraps_deterministically(self):
        engines = ["rules", "llm", "third"]
        self.assertEqual(complement_arm("rules", engines), "llm")
        self.assertEqual(complement_arm("llm", engines), "third")
        self.assertEqual(complement_arm("third", engines), "rules")


class TestBuildAbReport(unittest.TestCase):
    """Hand-built fixture: two arms, an uneven split, one refusal on the "llm" arm so
    the refusal-rate column has something to show, and one ticket per arm with operator
    feedback so mean/median/accepted have data."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        drafts = [
            draft_row(1, text="Hi, your order is on the way."),      # rules, sent verbatim
            draft_row(2, text="Some other draft that gets rewritten a lot by hand."),
            draft_row(3, text="Third ticket, no feedback yet."),      # rules, no action
            draft_row(4, action="refuse"),                            # llm, refused
        ]
        drafts[0]["arm"] = "rules"
        drafts[1]["arm"] = "llm"
        drafts[2]["arm"] = "rules"
        drafts[3]["arm"] = "llm"
        actions = [
            action_row(1, "Hi, your order is on the way.", edit_ratio=0.0),
            action_row(2, "A completely different reply written from scratch by hand",
                      edit_ratio=0.9),
        ]
        write_live(cls.tmp, drafts, [], actions)
        cls.ab = build_ab_report(cls.tmp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_arms_found(self):
        self.assertEqual(self.ab["arms"], ["llm", "rules"])

    def test_pool_sizes_and_balance(self):
        rules, llm = self.ab["per_arm"]["rules"], self.ab["per_arm"]["llm"]
        self.assertEqual(rules["pool_n"], 2)   # tickets 1, 3
        self.assertEqual(llm["pool_n"], 2)     # tickets 2, 4
        self.assertAlmostEqual(self.ab["balance"]["rules"], 0.5)
        self.assertAlmostEqual(self.ab["balance"]["llm"], 0.5)

    def test_refusal_rate_reflects_the_declined_draft(self):
        # llm: ticket 2 drafted, ticket 4 refused -> refusal rate 0.5
        self.assertEqual(self.ab["per_arm"]["llm"]["refusal_rate"], 0.5)
        # rules: both tickets drafted -> refusal rate 0
        self.assertEqual(self.ab["per_arm"]["rules"]["refusal_rate"], 0.0)

    def test_edit_ratio_only_counts_tickets_with_feedback(self):
        rules, llm = self.ab["per_arm"]["rules"], self.ab["per_arm"]["llm"]
        # ticket 3 (rules) has no operator action yet -- excluded from feedback_n
        self.assertEqual(rules["feedback_n"], 1)
        self.assertEqual(llm["feedback_n"], 1)
        self.assertAlmostEqual(rules["mean_edit_ratio"], 0.0, places=3)
        self.assertGreater(llm["mean_edit_ratio"], 0.4)

    def test_accepted_counts(self):
        rules = self.ab["per_arm"]["rules"]
        self.assertEqual(rules["accepted"], 1)          # sent verbatim
        self.assertEqual(rules["accepted_rate"], 1.0)
        llm = self.ab["per_arm"]["llm"]
        self.assertEqual(llm["accepted"], 0)             # heavily rewritten

    def test_total_feedback(self):
        self.assertEqual(self.ab["total_feedback"], 2)


class TestBuildAbReportNoArmData(unittest.TestCase):
    """Legacy data: drafts.jsonl rows written before the `arm` field existed (or by a
    fixed --engine run). build_ab_report must recognise there is nothing to report,
    not crash and not silently produce a report full of zeros."""

    def test_returns_none_without_any_arm(self):
        tmp = tempfile.mkdtemp()
        try:
            write_live(tmp, drafts=[draft_row(1, text="hi")])  # no "arm" key at all
            self.assertIsNone(build_ab_report(tmp))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_returns_none_with_no_data_at_all(self):
        tmp = tempfile.mkdtemp()
        try:
            self.assertIsNone(build_ab_report(tmp))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestStoreLiveArms(unittest.TestCase):
    """Store.live() must expose `arm` per row and a per-arm summary, and must not choke
    on legacy rows that have no `arm` at all."""

    @classmethod
    def setUpClass(cls):
        cfg = GenConfig(seed=4, customers=60, tickets_per_month=40,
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

    def test_legacy_rows_without_arm_do_not_crash(self):
        write_live(self.tmp, drafts=[draft_row(1, text="hi")])   # no "arm" key
        store = Store(self.tmp)
        data = store.live()
        self.assertIsNone(data["rows"][0]["arm"])
        self.assertEqual(data["summary"]["arms"], {})

    def test_per_arm_summary(self):
        drafts = [
            draft_row(1, text="Hi, your order is on the way."),
            draft_row(2, text="Here is your invoice, have a nice day."),
        ]
        drafts[0]["arm"] = "rules"
        drafts[1]["arm"] = "llm"
        actions = [
            action_row(1, "Hi, your order is on the way.", edit_ratio=0.0),
            action_row(2, "A wildly different invoice reply written by the operator",
                      edit_ratio=0.85),
        ]
        write_live(self.tmp, drafts, [], actions)
        store = Store(self.tmp)
        data = store.live()

        by_id = {r["zammad_id"]: r for r in data["rows"]}
        self.assertEqual(by_id[1]["arm"], "rules")
        self.assertEqual(by_id[2]["arm"], "llm")

        arms = data["summary"]["arms"]
        self.assertEqual(arms["rules"]["n"], 1)
        self.assertEqual(arms["llm"]["n"], 1)
        self.assertLess(arms["rules"]["mean_edit_ratio"], arms["llm"]["mean_edit_ratio"])
        self.assertEqual(arms["rules"]["accept_rate"], 1.0)
        self.assertEqual(arms["llm"]["accept_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()

"""Smoke + invariant tests for the generator. Run: python -m unittest discover -s tests"""

import json
import unittest

from datagen.config import GenConfig
from datagen.pipeline import generate_all
from datagen.tickets import compute_priority


def small_cfg(seed=7):
    return GenConfig(seed=seed, customers=800, tickets_per_month=400,
                     baseline_months=1, pilot_weeks=3)


class TestGeneration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = generate_all(small_cfg())

    def test_determinism(self):
        again = generate_all(small_cfg())
        for key in self.data:
            self.assertEqual(json.dumps(self.data[key], ensure_ascii=False, sort_keys=True,
                                        default=str),
                             json.dumps(again[key], ensure_ascii=False, sort_keys=True,
                                        default=str),
                             f"non-deterministic output: {key}")

    def test_entity_spans_match_text(self):
        for phase in ("baseline", "pilot"):
            tickets = {t["ticket_id"]: t for t in self.data[f"{phase}/tickets.jsonl"]}
            for g in self.data[f"{phase}/gold_labels.jsonl"]:
                t = tickets[g["ticket_id"]]
                for e in g["entities"]:
                    src = t["body"] if e["field"] == "body" else t["subject"]
                    self.assertEqual(src[e["start"]:e["end"]], e["text"],
                                     f"span mismatch in {g['ticket_id']}")

    def test_refusal_rubric(self):
        for g in self.data["pilot/gold_labels.jsonl"]:
            if g["emotional"]:
                self.assertEqual(g["expected_action"], "route_human")
            elif g["subcategory"] in ("partnership", "vacancy", "loyalty_balance", "unclear"):
                self.assertEqual(g["expected_action"], "refuse")
            if g["expected_action"] == "draft":
                self.assertTrue(g["kb_article_ids"],
                                f"draftable ticket without KB coverage: {g['subcategory']}")

    def test_priority_rubric(self):
        self.assertEqual(compute_priority(["legal_threat"], "how_to_return"), "P1")
        self.assertEqual(compute_priority(["churn_threat", "vip"], "how_to_return"), "P1")
        self.assertEqual(compute_priority(["vip"], "how_to_return"), "P2")
        self.assertEqual(compute_priority([], "double_charge"), "P2")
        self.assertEqual(compute_priority([], "how_to_return"), "P3")

    def test_baseline_distributions(self):
        ops = self.data["baseline/ops_log.jsonl"]
        mis = sum(1 for r in ops if r["misrouted"]) / len(ops)
        self.assertTrue(0.12 <= mis <= 0.24, f"misroute {mis}")
        aht = sum(r["aht_minutes"] for r in ops) / len(ops)
        self.assertTrue(21 <= aht <= 31, f"baseline AHT {aht}")

    def test_pilot_feedback_consistency(self):
        drafts = {d["draft_id"]: d for d in self.data["pilot/drafts.jsonl"]}
        for a in self.data["pilot/operator_actions.jsonl"]:
            d = drafts[a["draft_id"]]
            self.assertEqual(d["action"], "draft")
            if a["action"] == "edited":
                self.assertIsNotNone(a["edited_text"])
                self.assertIsNotNone(a["diff"])
            if a["_sim"]["audit_flag"]:
                self.assertIsNotNone(d["_sim"]["factual_error"])
                self.assertFalse(a["_sim"]["error_caught"])

    def test_chains_reference_prior_tickets(self):
        for phase in ("baseline", "pilot"):
            ids = {t["ticket_id"] for t in self.data[f"{phase}/tickets.jsonl"]}
            repeats = 0
            for t in self.data[f"{phase}/tickets.jsonl"]:
                for pid in t["prior_ticket_ids"]:
                    repeats += 1
                    self.assertIn(pid, ids)
            self.assertGreater(repeats, 0)


if __name__ == "__main__":
    unittest.main()

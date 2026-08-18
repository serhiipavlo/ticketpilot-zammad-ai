"""The anti-metric's counting rules, tested offline on fixture rows.

The whole value of this metric is that it flags the ONE combination every other metric
rewards: a draft grounded on a stale source that the operator waved through. Getting the
boundary conditions wrong makes it silently under-report, which is worse than not having
it — an audit that reports zero is read as "no problem".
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

from eval_antimetric import build_report, stale_ids  # noqa: E402

KB = [
    {"kb_id": "KB-002", "_sim": {"outdated": False}},
    {"kb_id": "KB-003", "_sim": {"outdated": True}},
    {"kb_id": "KB-010"},                              # no _sim block at all
]


def draft(zid, action="draft", citations=(), arm="rules"):
    return {"zammad_id": zid, "ticket_number": str(39000 + zid), "arm": arm,
            "action": action, "citations": list(citations), "model_version": "test",
            "predicted": {"subcategory": "how_to_return"}}


def act(zid, edit_ratio, accepted_by_rule=None, action="accepted"):
    if accepted_by_rule is None:
        accepted_by_rule = edit_ratio < 0.20
    return {"zammad_id": zid, "ticket_number": str(39000 + zid), "action": action,
            "edit_ratio": edit_ratio, "accepted_by_rule": accepted_by_rule}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "live"))
        os.makedirs(os.path.join(self.dir, "reference"))
        self.write("reference/kb_articles.jsonl", KB)
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, rel, rows):
        with open(os.path.join(self.dir, rel), "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def report(self, drafts, actions):
        self.write("live/drafts.jsonl", drafts)
        self.write("live/operator_actions.jsonl", actions)
        return build_report(self.dir)


class TestStaleIds(Fixture):
    def test_only_outdated_articles_count(self):
        self.assertEqual(stale_ids({a["kb_id"]: a for a in KB}), {"KB-003"})


class TestFlagging(Fixture):
    def test_stale_and_accepted_is_flagged(self):
        r = self.report([draft(1, citations=["KB-002", "KB-003"])], [act(1, 0.0)])
        self.assertEqual(r["flagged"], 1)
        self.assertEqual(r["rows"][0]["cited_stale"], ["KB-003"])

    def test_stale_but_rewritten_is_caught_not_flagged(self):
        """The operator earning their keep: stale source, but they rewrote it. That is
        the system working, and it must not be counted against it."""
        r = self.report([draft(1, citations=["KB-003"])], [act(1, 0.75, action="rejected")])
        self.assertEqual(r["flagged"], 0)
        self.assertEqual(r["caught_by_operator"], 1)

    def test_accepted_but_current_source_is_not_flagged(self):
        r = self.report([draft(1, citations=["KB-002"])], [act(1, 0.0)])
        self.assertEqual(r["flagged"], 0)

    def test_edited_under_20_percent_still_counts_as_accepted(self):
        """Brief 1.4 counts <20% edits as accepted, so a stale source waved through with
        a cosmetic tweak is still the dangerous case."""
        r = self.report([draft(1, citations=["KB-003"])], [act(1, 0.15)])
        self.assertEqual(r["flagged"], 1)

    def test_refusal_is_never_flagged(self):
        """A refusal shows the operator no text, so it cannot mislead anyone — even if
        the retrieval that led to it touched a stale article."""
        r = self.report([draft(1, action="refuse", citations=["KB-003"])], [act(1, 0.0)])
        self.assertEqual(r["flagged"], 0)
        self.assertEqual(r["answered"], 0)

    def test_unanswered_draft_is_not_counted_yet(self):
        r = self.report([draft(1, citations=["KB-003"])], [])
        self.assertEqual(r["answered"], 0)
        self.assertEqual(r["flagged"], 0)
        self.assertIsNone(r["rate_of_answered"])


class TestGrouping(Fixture):
    def test_per_arm_split(self):
        r = self.report(
            [draft(1, citations=["KB-003"], arm="rules"),
             draft(2, citations=["KB-002"], arm="llm")],
            [act(1, 0.0), act(2, 0.0)])
        self.assertEqual(r["per_arm"]["rules"]["flagged"], 1)
        self.assertEqual(r["per_arm"]["llm"]["flagged"], 0)

    def test_legacy_rows_without_arm_do_not_crash(self):
        d = draft(1, citations=["KB-003"])
        del d["arm"]
        r = self.report([d], [act(1, 0.0)])
        self.assertEqual(r["flagged"], 1)
        self.assertIn("(невідомо)", r["per_arm"])


class TestEmpty(Fixture):
    def test_no_live_files_is_zero_not_a_crash(self):
        r = build_report(self.dir)
        self.assertEqual(r["flagged"], 0)
        self.assertIsNone(r["rate_of_accepted"])


if __name__ == "__main__":
    unittest.main()

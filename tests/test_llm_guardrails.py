"""Guardrails on generated text — the part that must hold without a model running.

These are the checks standing between a hallucinating model and a customer, so they are
tested offline: no Ollama, no network, no fixtures. If check_guardrails ever loosens,
these fail before anything reaches a ticket.
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from triage_llm import PROMISE_RE, check_guardrails  # noqa: E402

ARTICLE = {
    "kb_id": "KB-001",
    "title": "Returns",
    "body": ("Items in original condition can be returned within 14 days of purchase. "
             "Return shipping is paid by the customer, except for defective items. "
             "Money is returned within 5–7 business days."),
}

SAFE = ("Items in original condition can be returned within 14 days of purchase. "
        "Return shipping is paid by the customer, except for defective items.")


class TestPromiseGuardrail(unittest.TestCase):
    """Invented promises are 'critical' in the brief's cost matrix (1.5): they create a
    legal obligation, so the draft is withheld entirely rather than trimmed."""

    def test_safe_text_passes(self):
        self.assertIsNone(check_guardrails(SAFE, ARTICLE))

    def test_promises_are_caught(self):
        for bad in [
            "As an apology, we've applied a 20% discount to your next order.",
            "We will refund your shipping cost as compensation.",
            "Here is a voucher for your trouble.",
            "We'll add store credit to your account.",
            "We will waive the return shipping fee for you.",
            "You will get free shipping on your next order.",
            "We have issued a gift card to make up for this.",
        ]:
            with self.subTest(bad=bad):
                self.assertTrue(PROMISE_RE.search(bad), f"не спіймано: {bad}")
                self.assertEqual(check_guardrails(SAFE + " " + bad, ARTICLE),
                                 "guardrail_promise")

    def test_quoting_policy_is_not_a_promise(self):
        """The KB itself talks about refunds and shipping; describing policy must stay
        allowed, otherwise every return answer would be refused."""
        ok = ("Return shipping is paid by the customer, except for defective items. "
              "Money is returned within 5–7 business days.")
        self.assertIsNone(check_guardrails(ok, ARTICLE))


class TestNumberGuardrail(unittest.TestCase):
    def test_number_from_the_article_passes(self):
        self.assertIsNone(check_guardrails(
            "Money is returned within 5–7 business days.", ARTICLE))

    def test_invented_window_is_caught(self):
        self.assertEqual(
            check_guardrails("We will process it within 2-3 business days.", ARTICLE),
            "guardrail_unsupported_number")


class TestEmptyGeneration(unittest.TestCase):
    def test_empty_and_stub_are_rejected(self):
        for bad in ["", "   ", "OK.", "Sure, will do."]:
            with self.subTest(bad=bad):
                self.assertEqual(check_guardrails(bad, ARTICLE), "generation_failed")


if __name__ == "__main__":
    unittest.main()

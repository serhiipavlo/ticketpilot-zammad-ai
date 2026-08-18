"""Offline tests for the three optional RAG stages in retriever.py (rewrite, hybrid,
rerank) and the Pipeline that composes them. Same style as tests/test_retriever.py: no
network, no Ollama, in-memory fakes only, plus one tiny hand-built KB fixture small
enough that the BM25/RRF arithmetic can be checked by hand in a comment.
"""

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from retriever import (Bm25Index, Pipeline, RetrieverUnavailable,   # noqa: E402
                       category_boost, parse_stages, rrf_fuse)
from triage_llm import Llm                                          # noqa: E402


def _doc(kb_id, tokens, category="cat", subcategory="sub"):
    """A minimal KB article: title empty, body = the given tokens space-joined, so
    article_text() (title+'\\n'+body) tokenizes to exactly `tokens`."""
    return {"kb_id": kb_id, "title": "", "body": " ".join(tokens),
           "category": category, "subcategory": subcategory}


class TestBm25(unittest.TestCase):
    """Three docs of equal length (3 tokens each), so avgdl == doc length for all of
    them and the BM25 length-normalisation term collapses to a constant (k1) regardless
    of b -- this keeps the hand arithmetic below to just the term-frequency part.

    Corpus:
      d1 = "a a b"   (a:2, b:1)
      d2 = "b b c"   (b:2, c:1)
      d3 = "a c c"   (a:1, c:2)
    df(a)=2, df(b)=2, df(c)=2 (each term is in exactly 2 of 3 docs) so every term gets
    the same idf = ln(1 + (3-2+0.5)/(2+0.5)) = ln(1 + 1.5/2.5) = ln(1.6) ~= 0.4700.

    Query "a": only d1 (f=2) and d3 (f=1) contain it; d2 (f=0) scores 0.
      norm = k1 * (1 - b + b*dl/avgdl) = k1 * 1 = 1.4   (dl == avgdl everywhere)
      score(d1) = idf * (2 * (k1+1)) / (2 + norm) = 0.4700 * 4.8 / 3.4 ~= 0.6635
      score(d3) = idf * (1 * (k1+1)) / (1 + norm) = 0.4700 * 2.4 / 2.4 = 0.4700
      score(d2) = 0
    Expected order: d1 > d3 > d2.
    """

    def setUp(self):
        self.kb = [_doc("d1", ["a", "a", "b"]), _doc("d2", ["b", "b", "c"]),
                  _doc("d3", ["a", "c", "c"])]
        self.idx = Bm25Index(self.kb)

    def test_term_frequency_and_absence_rank_as_hand_computed(self):
        ranked = self.idx.rank("a")
        ids_in_order = [kid for _, kid in ranked]
        self.assertEqual(ids_in_order, ["d1", "d3", "d2"])
        scores = {kid: s for s, kid in ranked}
        self.assertAlmostEqual(scores["d1"], 0.6635, places=3)
        self.assertAlmostEqual(scores["d3"], 0.4700, places=3)
        self.assertEqual(scores["d2"], 0.0)

    def test_query_term_not_in_corpus_scores_everything_zero(self):
        ranked = self.idx.rank("zzz")
        self.assertTrue(all(s == 0.0 for s, _ in ranked))

    def test_empty_kb_does_not_divide_by_zero(self):
        idx = Bm25Index([])
        self.assertEqual(idx.rank("anything"), [])


class TestRrfFuse(unittest.TestCase):
    """Two 4-item rankings, fused with rrf_k=1 to keep the fractions simple:
      ranking1 = [A, B, C, D]   (A=1, B=2, C=3, D=4)
      ranking2 = [D, A, C, B]   (D=1, A=2, C=3, B=4)

      fused(A) = 1/(1+1) + 1/(1+2) = 0.5000 + 0.3333 = 0.8333
      fused(D) = 1/(1+4) + 1/(1+1) = 0.2000 + 0.5000 = 0.7000
      fused(B) = 1/(1+2) + 1/(1+4) = 0.3333 + 0.2000 = 0.5333
      fused(C) = 1/(1+3) + 1/(1+3) = 0.2500 + 0.2500 = 0.5000
    Expected order: A > D > B > C -- distinct from either input ranking alone, which is
    the point of fusing two different signals.
    """

    def test_fused_order_matches_hand_computation(self):
        fused = rrf_fuse([["A", "B", "C", "D"], ["D", "A", "C", "B"]], rrf_k=1)
        self.assertAlmostEqual(fused["A"], 0.8333, places=3)
        self.assertAlmostEqual(fused["D"], 0.7000, places=3)
        self.assertAlmostEqual(fused["B"], 0.5333, places=3)
        self.assertAlmostEqual(fused["C"], 0.5000, places=3)
        order = sorted(fused, key=lambda k: -fused[k])
        self.assertEqual(order, ["A", "D", "B", "C"])

    def test_single_ranking_fuses_to_itself_in_order(self):
        fused = rrf_fuse([["X", "Y", "Z"]], rrf_k=60)
        order = sorted(fused, key=lambda k: -fused[k])
        self.assertEqual(order, ["X", "Y", "Z"])


class TestCategoryBoostIsSoft(unittest.TestCase):
    """category_boost() must never be strong enough to overturn a genuinely strong
    signal from the other stage -- only nudge close calls. See category_boost()'s
    docstring in retriever.py for why a hard filter is the wrong design."""

    def test_subcategory_match_boost_value(self):
        article = {"category": "delivery", "subcategory": "where_is_order"}
        boost = category_boost(article, "delivery", "where_is_order", confidence=0.9)
        self.assertAlmostEqual(boost, 0.9 * 0.01, places=6)

    def test_category_only_match_is_smaller_than_subcategory_match(self):
        article = {"category": "delivery", "subcategory": "delivery_delay"}
        cat_only = category_boost(article, "delivery", "where_is_order", confidence=0.9)
        sub_match = category_boost(article, "delivery", "delivery_delay", confidence=0.9)
        self.assertGreater(sub_match, cat_only)
        self.assertGreater(cat_only, 0.0)

    def test_no_match_gives_zero_boost(self):
        article = {"category": "billing", "subcategory": "refund_status"}
        self.assertEqual(category_boost(article, "delivery", "where_is_order", 0.95), 0.0)

    def test_strong_match_in_wrong_predicted_category_still_wins(self):
        # X: strong RRF-fused score (0.02) but its category does NOT match the
        # classifier's prediction. Y: a much weaker fused score (0.005) that DOES match.
        # Even at very high classifier confidence the boost (<=0.01) cannot make Y's
        # total exceed X's -- a strong semantic/keyword match survives a wrong prior.
        x = {"category": "technical", "subcategory": "login_issue"}
        y = {"category": "delivery", "subcategory": "where_is_order"}
        fused = {"X": 0.02, "Y": 0.005}
        fused["X"] += category_boost(x, "delivery", "where_is_order", confidence=0.97)
        fused["Y"] += category_boost(y, "delivery", "where_is_order", confidence=0.97)
        self.assertGreater(fused["X"], fused["Y"])

    def test_low_confidence_barely_moves_a_close_ranking(self):
        # two near-tied fused scores; a LOW-confidence classification should not be
        # able to flip which one ranks first.
        y = {"category": "delivery", "subcategory": "where_is_order"}
        fused = {"X": 0.0110, "Y": 0.0100}
        boost = category_boost(y, "delivery", "where_is_order", confidence=0.05)
        fused["Y"] += boost
        self.assertGreater(fused["X"], fused["Y"])   # still X first
        self.assertLess(boost, 0.001)   # boost itself was negligible


class TestStageParsing(unittest.TestCase):
    def test_unset_env_var_means_no_stages(self):
        os.environ.pop("TP_RAG_STAGES", None)
        self.assertEqual(parse_stages(), set())

    def test_empty_string_means_no_stages(self):
        os.environ["TP_RAG_STAGES"] = ""
        try:
            self.assertEqual(parse_stages(), set())
        finally:
            os.environ.pop("TP_RAG_STAGES", None)

    def test_env_var_is_parsed_when_no_cli_value_given(self):
        os.environ["TP_RAG_STAGES"] = "hybrid,rerank"
        try:
            self.assertEqual(parse_stages(), {"hybrid", "rerank"})
        finally:
            os.environ.pop("TP_RAG_STAGES", None)

    def test_cli_value_overrides_env_var(self):
        os.environ["TP_RAG_STAGES"] = "rerank"
        try:
            self.assertEqual(parse_stages("hybrid,rewrite"), {"hybrid", "rewrite"})
        finally:
            os.environ.pop("TP_RAG_STAGES", None)

    def test_whitespace_and_trailing_commas_are_tolerated(self):
        self.assertEqual(parse_stages(" hybrid , rerank ,"), {"hybrid", "rerank"})


class _FakeIndexBackend:
    """Mirrors tests/test_retriever.py's fake: a fixed, pre-sorted (score, kb_id) list
    stands in for LocalIndex.search_vectors, so Pipeline's stage logic can be tested
    without touching disk, the network, or a real embedding model."""

    def __init__(self, results):
        self._results = results

    def embed_query(self, query):
        return [0.0]

    def search_vectors(self, query_vec, k=3):
        return self._results[:k]


class TestPipelineOffMatchesPlainVectorSearch(unittest.TestCase):
    def test_no_stages_is_just_the_gated_vector_ranking(self):
        backend = _FakeIndexBackend([(0.90, "KB-001"), (0.60, "KB-002"), (0.40, "KB-003")])
        kb = [_doc("KB-001", ["x"]), _doc("KB-002", ["y"]), _doc("KB-003", ["z"])]
        p = Pipeline(backend, kb=kb, threshold=0.55, stages=set())
        hits = p.search("irrelevant text", k=3)
        self.assertEqual([h["kb_id"] for h in hits], ["KB-001", "KB-002"])

    def test_gate_failure_returns_empty_list_with_no_stages(self):
        backend = _FakeIndexBackend([(0.40, "KB-001"), (0.30, "KB-002")])
        p = Pipeline(backend, kb=[], threshold=0.55, stages=set())
        self.assertEqual(p.search("nothing fits", k=3), [])


class TestPipelineDegradesWhenLlmUnreachable(unittest.TestCase):
    """rewrite and rerank both need the chat model; hybrid does not. If the chat model
    is unreachable, rewrite/rerank must be skipped (not fatal) and the pipeline must
    still return a result from vector+hybrid alone -- see rewrite_query()'s and
    rerank_candidates()'s docstrings in retriever.py for why."""

    def setUp(self):
        self.kb = [
            {"kb_id": "KB-001", "title": "Where is my order",
            "body": "order status shipped tracking", "category": "delivery",
            "subcategory": "where_is_order"},
            {"kb_id": "KB-002", "title": "Delivery delay",
            "body": "delayed parcel tracking stuck", "category": "delivery",
            "subcategory": "delivery_delay"},
            {"kb_id": "KB-003", "title": "Login issue",
            "body": "password account locked", "category": "technical",
            "subcategory": "login_issue"},
        ]
        self.backend = _FakeIndexBackend(
            [(0.90, "KB-001"), (0.70, "KB-002"), (0.60, "KB-003")])
        # a host nothing listens on: connection refused, fast and offline -- same trick
        # tests/test_retriever.py uses for RetrieverUnavailable
        self.unreachable_llm = Llm(host="http://127.0.0.1:1", timeout=2)

    def test_rewrite_and_rerank_are_skipped_but_hybrid_still_runs(self):
        p = Pipeline(self.backend, llm=self.unreachable_llm, kb=self.kb, threshold=0.55,
                    stages={"rewrite", "hybrid", "rerank"})
        hits = p.search("where is my order, tracking shows nothing", k=3)
        self.assertTrue(hits)   # did not raise, did not come back empty
        self.assertEqual({h["kb_id"] for h in hits}, {"KB-001", "KB-002", "KB-003"})

    def test_rerank_alone_falls_back_to_the_incoming_order(self):
        p = Pipeline(self.backend, llm=self.unreachable_llm, kb=self.kb, threshold=0.55,
                    stages={"rerank"})
        hits = p.search("ticket text", k=3)
        # with the LLM unreachable, rerank_candidates() degrades to a no-op (all-equal
        # scores, and Python's sort is stable), so the vector order must survive intact
        self.assertEqual([h["kb_id"] for h in hits], ["KB-001", "KB-002", "KB-003"])

    def test_embedding_backend_failure_still_raises_retriever_unavailable(self):
        # the vector backend itself is a hard dependency (not best-effort like
        # rewrite/rerank) -- if IT fails, the pipeline must still raise, not swallow it
        class _DeadBackend:
            def embed_query(self, query):
                raise RetrieverUnavailable("embedding backend unreachable: refused")

            def search_vectors(self, query_vec, k=3):
                return []

        p = Pipeline(_DeadBackend(), llm=self.unreachable_llm, kb=self.kb,
                    threshold=0.55, stages={"hybrid"})
        with self.assertRaises(RetrieverUnavailable):
            p.search("ticket text", k=3)


if __name__ == "__main__":
    unittest.main()

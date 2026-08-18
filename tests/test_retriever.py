"""Retrieval logic that must hold without Ollama, Qdrant, or a built index running.

Mirrors tests/test_llm_guardrails.py: no network, no fixtures beyond a tiny in-memory
index. The point of these tests is that the parts of retriever.py that are pure Python
(cosine math, thresholding, freshness checks, degradation paths) stay correct even in an
environment where the embedding model was never pulled.
"""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from retriever import LocalIndex, Retriever, RetrieverUnavailable, _cosine  # noqa: E402
import kb_index                                                             # noqa: E402


class TestCosine(unittest.TestCase):
    def test_identical_vectors_score_one(self):
        v = [1.0, 2.0, 3.0]
        self.assertAlmostEqual(_cosine(v, v), 1.0, places=9)

    def test_orthogonal_vectors_score_zero(self):
        self.assertAlmostEqual(_cosine([1.0, 0.0], [0.0, 1.0]), 0.0, places=9)

    def test_opposite_vectors_score_negative_one(self):
        self.assertAlmostEqual(_cosine([1.0, 0.0], [-1.0, 0.0]), -1.0, places=9)

    def test_zero_vector_does_not_divide_by_zero(self):
        # a degenerate/zero-length vector must not raise; there is no meaningful
        # similarity to a zero vector, so it is defined as 0.0
        self.assertEqual(_cosine([0.0, 0.0], [1.0, 1.0]), 0.0)

    def test_scale_invariant(self):
        # cosine cares about direction, not magnitude
        a = [1.0, 2.0, 2.0]
        b = [2.0, 4.0, 4.0]
        self.assertAlmostEqual(_cosine(a, b), 1.0, places=9)


class _FakeIndexBackend:
    """A minimal stand-in for LocalIndex.search_vectors so Retriever's threshold logic
    can be tested without touching disk or the network."""

    def __init__(self, results):
        self._results = results   # list of (score, kb_id), already sorted descending

    def embed_query(self, query):
        return [0.0]   # never actually compared; search_vectors below ignores it

    def search_vectors(self, query_vec, k=3):
        return self._results[:k]


class TestRetrieverThreshold(unittest.TestCase):
    def test_hits_above_threshold_are_returned_best_first(self):
        backend = _FakeIndexBackend([(0.90, "KB-001"), (0.70, "KB-002"), (0.40, "KB-003")])
        r = Retriever(backend, kb=[{"kb_id": "KB-001", "title": "A"},
                                   {"kb_id": "KB-002", "title": "B"},
                                   {"kb_id": "KB-003", "title": "C"}],
                      threshold=0.55)
        hits = r.search("irrelevant, backend is faked", k=3)
        self.assertEqual([h["kb_id"] for h in hits], ["KB-001", "KB-002"])
        self.assertEqual(hits[0]["title"], "A")

    def test_nothing_above_threshold_returns_empty_list_not_an_error(self):
        """The whole point of the threshold: real retrieval must be able to say
        'I found nothing relevant', so the FR-6 no_kb_article refusal is real."""
        backend = _FakeIndexBackend([(0.40, "KB-001"), (0.30, "KB-002")])
        r = Retriever(backend, kb=[], threshold=0.55)
        self.assertEqual(r.search("nothing fits", k=3), [])

    def test_threshold_is_inclusive(self):
        backend = _FakeIndexBackend([(0.55, "KB-001")])
        r = Retriever(backend, kb=[{"kb_id": "KB-001", "title": "A"}], threshold=0.55)
        hits = r.search("boundary", k=3)
        self.assertEqual([h["kb_id"] for h in hits], ["KB-001"])

    def test_k_limits_result_count_even_when_all_pass(self):
        backend = _FakeIndexBackend([(0.9, "KB-001"), (0.8, "KB-002"), (0.7, "KB-003")])
        r = Retriever(backend, kb=[], threshold=0.5)
        hits = r.search("many hits", k=2)
        self.assertEqual(len(hits), 2)


class TestLocalIndexDegradation(unittest.TestCase):
    """If the index file is missing or the embedding backend is unreachable, callers
    must get a catchable RetrieverUnavailable, never a crash -- triage.py depends on
    this to fall back to the oracle instead of dying when Ollama is down."""

    def test_missing_index_file_raises_retriever_unavailable(self):
        missing = os.path.join(tempfile.gettempdir(), "tp_test_does_not_exist_kb_index.json")
        self.assertFalse(os.path.exists(missing))
        idx = LocalIndex(index_path=missing)
        with self.assertRaises(RetrieverUnavailable):
            idx.search_vectors([0.0, 0.0], k=3)

    def test_unreachable_embedding_host_raises_retriever_unavailable(self):
        # a host nothing listens on: connection refused, fast and offline
        idx = LocalIndex(host="http://127.0.0.1:1")
        with self.assertRaises(RetrieverUnavailable):
            idx.embed_query("hello")

    def test_corrupt_index_file_raises_retriever_unavailable(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write("{not valid json")
            path = f.name
        try:
            idx = LocalIndex(index_path=path)
            with self.assertRaises(RetrieverUnavailable):
                idx.search_vectors([0.0], k=3)
        finally:
            os.remove(path)


class TestIndexFreshnessCheck(unittest.TestCase):
    """check_index() compares the article-id set in kb_index.json against the current
    kb_articles.jsonl -- the common way the index goes stale (KB gained/lost/renamed an
    article) without needing to re-embed anything to detect it."""

    def _write_kb(self, dirpath, ids):
        path = os.path.join(dirpath, "kb.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for kid in ids:
                f.write(json.dumps({"kb_id": kid, "title": kid, "body": "x"}) + "\n")
        return path

    def _write_index(self, dirpath, ids):
        path = os.path.join(dirpath, "index.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"model": "bge-m3", "dimension": 2, "built_at": "now",
                      "articles": [{"kb_id": k, "text_used": k, "vector": [0.1, 0.2]}
                                  for k in ids]}, f)
        return path

    def test_matching_article_sets_are_fresh(self):
        with tempfile.TemporaryDirectory() as d:
            kb_path = self._write_kb(d, ["KB-001", "KB-002"])
            idx_path = self._write_index(d, ["KB-001", "KB-002"])
            self.assertTrue(kb_index.check_index(kb_path, idx_path))

    def test_missing_article_in_index_is_stale(self):
        with tempfile.TemporaryDirectory() as d:
            kb_path = self._write_kb(d, ["KB-001", "KB-002", "KB-003"])
            idx_path = self._write_index(d, ["KB-001", "KB-002"])
            self.assertFalse(kb_index.check_index(kb_path, idx_path))

    def test_extra_article_in_index_is_stale(self):
        with tempfile.TemporaryDirectory() as d:
            kb_path = self._write_kb(d, ["KB-001"])
            idx_path = self._write_index(d, ["KB-001", "KB-002"])
            self.assertFalse(kb_index.check_index(kb_path, idx_path))

    def test_missing_index_file_is_reported_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            kb_path = self._write_kb(d, ["KB-001"])
            missing = os.path.join(d, "does_not_exist.json")
            self.assertFalse(kb_index.check_index(kb_path, missing))


class TestArticleText(unittest.TestCase):
    def test_embeds_title_and_body_together(self):
        # see kb_index.py's module docstring for why: titles carry intent in a few
        # dense words that short ticket queries can match against directly
        article = {"title": "Refund timing after a return", "body": "Money is returned..."}
        text = kb_index.article_text(article)
        self.assertIn(article["title"], text)
        self.assertIn(article["body"], text)


if __name__ == "__main__":
    unittest.main()

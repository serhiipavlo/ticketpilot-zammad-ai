"""Real KB retrieval — replaces the oracle in triage.py's retrieve_kb().

The old retrieve_kb() looked up KB_COVERAGE[subcategory]: a hardcoded map from the
generator's own ground-truth subcategory straight to "the" article. That is not
retrieval, it is the answer key. It can never miss (every subcategory has an entry),
never rank a wrong article above the right one, and never surface one of the stale
KB-003/KB-009/KB-012 articles that the data intentionally seeded as active-but-outdated.
A real support desk has none of those guarantees: the classifier's subcategory can be
wrong, the KB can contain contradicting versions of the same policy, and sometimes
nothing in the KB is actually relevant. This module measures and lives with that.

Design:
  - search(query, k) embeds the query text (subject+body — the same text a real query
    would be) and ranks KB articles by cosine similarity, pure Python, no numpy.
  - a score threshold below which nothing is returned at all. This is what makes the
    FR-6 "no_kb_article" refusal a real signal instead of decorative: with the oracle,
    every subcategory had "coverage" so that refusal reason could only fire for the two
    subcategories deliberately left out (partnership, vacancy). With real retrieval it
    fires whenever nothing in the KB is actually close enough to be safe to cite.
    The threshold (SCORE_THRESHOLD below) is picked empirically in eval_retrieval.py's
    output, not guessed here — see the comment next to the constant.
  - two interchangeable backends, LocalIndex (kb_index.json, default, zero external
    services) and QdrantIndex (Qdrant REST, opt-in). Same search() contract either way,
    so triage.py never needs to know which one is in use.
  - graceful degradation: if Ollama or the index is unreachable, search() raises
    RetrieverUnavailable and the caller (triage.py) falls back rather than crashing —
    same "support keeps working when the model is down" contract triage_llm.py already
    has for the chat model.

  python scripts/retriever.py --query "where is my order ORD-123456" --k 3
  python scripts/retriever.py --backend qdrant --build   # push kb_index.json into Qdrant
"""

import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kb_index import (EMBED_MODEL, INDEX_PATH, OLLAMA_HOST,           # noqa: E402
                      embed_texts, load_kb)

QDRANT_HOST = os.environ.get("TP_QDRANT_HOST", "http://localhost:6333")
QDRANT_COLLECTION = os.environ.get("TP_QDRANT_COLLECTION", "tp_kb_articles")

# Empirical threshold, picked from a 400-ticket score dump (top-1 cosine score, bucketed
# by whether gold had no article / had an article the retriever got right / had an
# article the retriever got wrong):
#   gold empty (no relevant article exists) : min .393  median .514  p90 .574
#   gold present, top-1 correct             : min .489  median .663  p10  .573
#   gold present, top-1 wrong                : min .487  median .610  p10  .536
# The three overlap too much for a threshold to be a clean classifier (bge-m3 scores
# same-domain support tickets similarly whether the topic matches or not), so 0.55 was
# chosen to be asymmetric on purpose: it clears 22/33 (67%) of the true "nothing fits"
# cases while dropping only 9/226 (4%) of the cases the retriever would have gotten
# right — because a missed refusal is recoverable (the guardrails and the operator still
# see the draft before it ships), while an unnecessary refusal throws away a ticket that
# had a perfectly good answer. Re-derive this by rerunning the snippet in
# eval_retrieval.py's docstring commit if the KB or the embedding model changes.
SCORE_THRESHOLD = float(os.environ.get("TP_KB_SCORE_THRESHOLD", "0.55"))


class RetrieverUnavailable(Exception):
    """Raised when the index or the embedding backend cannot serve a query at all.
    Distinct from "found nothing above threshold", which is a normal, meaningful
    empty result, not a failure."""


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


class LocalIndex:
    """Reads data/reference/kb_index.json and scores in pure Python. Default backend:
    no extra service needed beyond Ollama for the query-side embedding."""

    def __init__(self, index_path=INDEX_PATH, host=OLLAMA_HOST, model=None):
        self.index_path = index_path
        self.host = host
        self._articles = None   # lazy: don't touch disk until first search()
        self._model = model

    def _load(self):
        if self._articles is not None:
            return
        if not os.path.exists(self.index_path):
            raise RetrieverUnavailable(f"index not found: {self.index_path}")
        try:
            with open(self.index_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise RetrieverUnavailable(f"index unreadable: {e}")
        self._articles = data.get("articles", [])
        self._model = self._model or data.get("model", EMBED_MODEL)

    def search_vectors(self, query_vec, k=3):
        self._load()
        scored = [(_cosine(query_vec, a["vector"]), a["kb_id"]) for a in self._articles]
        scored.sort(key=lambda sv: -sv[0])
        return scored[:k]

    def embed_query(self, query):
        try:
            vecs = embed_texts([query], host=self.host, model=self._model or EMBED_MODEL)
        except (urllib.error.URLError, OSError, ValueError, RuntimeError) as e:
            raise RetrieverUnavailable(f"embedding backend unreachable: {e}")
        return vecs[0]


class QdrantIndex:
    """Same interface via Qdrant REST instead of a local JSON scan. Useful once the KB
    is large enough that a linear scan stops being "obviously fine"; at 23 articles it
    is not needed for speed, it exists to show the same retrieval logic works against a
    real vector DB without touching retriever.py's public contract."""

    def __init__(self, host=QDRANT_HOST, collection=QDRANT_COLLECTION,
                 ollama_host=OLLAMA_HOST, model=EMBED_MODEL):
        self.host = host.rstrip("/")
        self.collection = collection
        self.ollama_host = ollama_host
        self.model = model
        self._kb_ids_checked = False

    def _request(self, method, path, body=None, timeout=30):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            self.host + path, data=data, method=method,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise RetrieverUnavailable(f"qdrant unreachable ({path}): {e}")

    def build(self, index_path=INDEX_PATH):
        """Push kb_index.json's vectors into a fresh Qdrant collection. Point id is the
        numeric suffix of kb_id (KB-004 -> 4); the kb_id string itself is kept in the
        payload since Qdrant point ids must be int or UUID."""
        with open(index_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        dim = data["dimension"]
        self._request("PUT", f"/collections/{self.collection}",
                      {"vectors": {"size": dim, "distance": "Cosine"}})
        points = []
        for a in data["articles"]:
            pid = int(a["kb_id"].split("-")[1])
            points.append({"id": pid, "vector": a["vector"], "payload": {"kb_id": a["kb_id"]}})
        self._request("PUT", f"/collections/{self.collection}/points?wait=true",
                      {"points": points})
        return len(points)

    def embed_query(self, query):
        try:
            vecs = embed_texts([query], host=self.ollama_host, model=self.model)
        except (urllib.error.URLError, OSError, ValueError, RuntimeError) as e:
            raise RetrieverUnavailable(f"embedding backend unreachable: {e}")
        return vecs[0]

    def search_vectors(self, query_vec, k=3):
        resp = self._request(
            "POST", f"/collections/{self.collection}/points/search",
            {"vector": query_vec, "limit": k, "with_payload": True})
        result = resp.get("result", [])
        return [(hit["score"], hit["payload"]["kb_id"]) for hit in result]


class Retriever:
    """The public interface triage.py uses. Wraps a backend (LocalIndex/QdrantIndex),
    applies the score threshold, and returns the {"kb_id","score","title"} shape the
    eval script and any future caller can inspect."""

    def __init__(self, backend=None, kb=None, threshold=SCORE_THRESHOLD):
        self.backend = backend or LocalIndex()
        self.threshold = threshold
        # title lookup for the return shape; kb is the already-loaded article list the
        # rest of triage.py already has in hand, so no extra file read here unless the
        # caller doesn't supply one (e.g. ad-hoc CLI use)
        self._titles = {a["kb_id"]: a["title"] for a in (kb or self._load_kb())}

    @staticmethod
    def _load_kb():
        try:
            return load_kb()
        except OSError:
            return []

    def search(self, query, k=3):
        """Returns up to k hits at or above the threshold, best first. Empty list means
        either nothing scored high enough, or (if RetrieverUnavailable propagates instead)
        the backend could not be reached at all — callers must distinguish those by
        catching RetrieverUnavailable, not by treating [] as failure."""
        query_vec = self.backend.embed_query(query)
        scored = self.backend.search_vectors(query_vec, k=k)
        hits = []
        for score, kb_id in scored:
            if score < self.threshold:
                break     # scored is sorted descending, so nothing after this clears it
            hits.append({"kb_id": kb_id, "score": round(score, 4),
                        "title": self._titles.get(kb_id, "")})
        return hits


def build_backend(name, kb=None):
    """name: 'local' or 'qdrant'. Central place so triage.py and eval_retrieval.py pick
    the backend the same way."""
    if name == "qdrant":
        return Retriever(QdrantIndex(), kb=kb)
    return Retriever(LocalIndex(), kb=kb)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--query")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--backend", choices=["local", "qdrant"], default="local")
    ap.add_argument("--build", action="store_true",
                    help="with --backend qdrant: push kb_index.json into Qdrant")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if args.build:
        if args.backend != "qdrant":
            print("--build only applies to --backend qdrant (local index: use kb_index.py --build)")
            return 1
        n = QdrantIndex().build()
        print(f"Завантажено {n} векторів у Qdrant, колекція {QDRANT_COLLECTION}")
        return 0

    if not args.query:
        print("вкажіть --query")
        return 1

    r = build_backend(args.backend)
    try:
        hits = r.search(args.query, k=args.k)
    except RetrieverUnavailable as e:
        print(f"Ретрівер недоступний: {e}")
        return 1
    if not hits:
        print("Нічого не знайдено вище порогу.")
    for h in hits:
        print(f"  {h['kb_id']}  score={h['score']:.4f}  {h['title']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

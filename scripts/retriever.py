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
import re
import sys
import urllib.error
import urllib.request
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from kb_index import (EMBED_MODEL, INDEX_PATH, OLLAMA_HOST,           # noqa: E402
                      article_text, embed_texts, load_kb)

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


# =============================================================================
# RAG pipeline: three independently toggleable stages layered on top of the plain
# vector Retriever above. None of this changes LocalIndex/QdrantIndex/Retriever, and an
# empty stage set behaves byte-identically to Retriever.search() — that is what keeps
# the "off" ablation row pinned to today's shipped baseline (see eval_retrieval.py
# --ablate). Stage selection is a plain env var / CLI flag, parsed once by
# parse_stages() so every script agrees on the same three names: "rewrite", "hybrid",
# "rerank".
# =============================================================================

ALL_STAGES = ("rewrite", "hybrid", "rerank")


def parse_stages(value=None):
    """value overrides the TP_RAG_STAGES env var when given (used by --stages CLI
    flags). Comma-separated, e.g. "hybrid,rerank". Empty/unset -> empty set, i.e. no
    stages, i.e. today's exact behaviour."""
    raw = value if value is not None else os.environ.get("TP_RAG_STAGES", "")
    return {s.strip() for s in raw.split(",") if s.strip()}


# --- stage 1: query rewriting -----------------------------------------------------

REWRITE_SYSTEM = (
    "You turn a raw customer support ticket into a short search query for a knowledge "
    "base. The ticket may contain a greeting, a signature, order numbers, and emotional "
    "language that are irrelevant to what needs looking up. Keep only the actual "
    "information need, in a few plain words. Do not add facts that are not in the "
    "ticket. Answer with JSON only."
)
REWRITE_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}


def rewrite_query(llm, text):
    """One extra chat-model call (~1-4s) that trades the raw ticket for a cleaner
    retrieval query. Best-effort: on any transport/parse failure this returns the
    original text unchanged rather than raising, because a chat-model outage must not
    take down retrieval when only stages 1 and 3 actually need the chat model (the
    vector backend only needs the embedding model)."""
    try:
        raw = llm.chat(REWRITE_SYSTEM, text, REWRITE_SCHEMA)
        data = json.loads(raw)
        q = (data.get("query") or "").strip()
        return q if q else text
    except Exception:
        return text


# --- stage 2: hybrid retrieval (BM25 + category prior, fused with RRF) ------------

# k1 and b are the textbook Okapi BM25 defaults (Robertson & Zaragoza's own reference
# values), not tuned for this corpus: with 23 documents there is nowhere near enough
# data to fit them meaningfully, and the corpus is a homogeneous set of moderate-length
# support articles, so the standard moderate length-normalisation (b=0.75) is a safe
# choice rather than a guess.
BM25_K1 = 1.4
BM25_B = 0.75

# RRF: the reciprocal-rank-fusion constant, 60, is the value from the original paper
# (Cormack et al.) and is not sensitive to corpus size — it exists to flatten the curve
# for the very top ranks, not to be tuned per dataset.
RRF_K = 60

# Category-prior boost magnitude. Kept deliberately small relative to a single RRF rank
# step (1/(60+1) - 1/(60+2) ~= 0.00026 at rank 1-2, but the boost is scaled up to be
# visible around ranks 3-10 where RRF gaps shrink) -- see category_boost()'s docstring
# for why this is a soft nudge and not a filter.
SUBCAT_BOOST_WEIGHT = 0.01
CATEGORY_BOOST_WEIGHT = 0.003

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text):
    return _TOKEN_RE.findall(text.lower())


class Bm25Index:
    """Pure-Python BM25 over the KB's title+body text (the same text_used kb_index.py
    embeds — see kb_index.article_text()). Built once per process and reused; at 23
    documents a linear scan per query is microseconds, so no inverted-index structure
    is needed, just per-document term counts."""

    def __init__(self, kb, k1=BM25_K1, b=BM25_B):
        self.k1, self.b = k1, b
        self.kb_ids = [a["kb_id"] for a in kb]
        docs = [_tokenize(article_text(a)) for a in kb]
        self.doc_len = [len(d) for d in docs]
        self.avgdl = (sum(self.doc_len) / len(docs)) if docs else 0.0
        self.term_counts = [Counter(d) for d in docs]
        df = Counter()
        for d in docs:
            df.update(set(d))
        n = len(docs)
        # Okapi IDF with the standard +0.5 smoothing so a term in every document does
        # not go negative and swamp the ranking.
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def rank(self, query):
        """Returns [(score, kb_id), ...] sorted best first, full corpus, no threshold —
        BM25 scores are unbounded so a fixed cutoff would be meaningless here; only the
        vector cosine score is gated (see Pipeline)."""
        q_terms = _tokenize(query)
        scored = []
        for i, kid in enumerate(self.kb_ids):
            tc = self.term_counts[i]
            dl = self.doc_len[i]
            norm = self.k1 * (1 - self.b + self.b * dl / self.avgdl) if self.avgdl else self.k1
            s = 0.0
            for term in q_terms:
                f = tc.get(term)
                if not f:
                    continue
                idf = self.idf.get(term, 0.0)
                s += idf * (f * (self.k1 + 1)) / (f + norm)
            scored.append((s, kid))
        scored.sort(key=lambda sv: -sv[0])
        return scored


def rrf_fuse(rankings, rrf_k=RRF_K):
    """rankings: list of ranked kb_id lists (best first, one list per signal — here the
    vector ranking and the BM25 ranking). Returns {kb_id: fused_score}.

    Why RRF and not a weighted sum of raw scores: cosine similarity lives in [0,1] (well,
    [-1,1] but support-ticket text never scores negative in practice) and BM25 is
    unbounded and depends on term rarity/document length in a way that varies query to
    query. Averaging those two numbers directly would mean the fusion result is
    dominated by whichever signal happens to have the bigger numbers that day. RRF sidesteps
    the whole normalisation problem by only ever looking at RANK, never at score
    magnitude, so nothing needs calibrating."""
    fused = {}
    for ranking in rankings:
        for rank, kid in enumerate(ranking, start=1):
            fused[kid] = fused.get(kid, 0.0) + 1.0 / (rrf_k + rank)
    return fused


def category_boost(article, predicted_category, predicted_subcategory, confidence,
                   subcat_weight=SUBCAT_BOOST_WEIGHT, category_weight=CATEGORY_BOOST_WEIGHT):
    """Soft prior from the classifier, never a hard filter.

    Why soft: classification and retrieval are two independently-built, independently-
    measured components. A hard filter (only consider articles in the predicted
    category) would chain them into one failure path — a misclassified ticket would
    make the *correct* article unreachable no matter how well retrieval scores it, and
    retrieval could never recover from a classification error. A soft, confidence-scaled
    boost instead lets a strong semantic/keyword match in the "wrong" predicted category
    still win, while giving a real (if small) nudge toward the predicted category when
    the classifier is confident and several candidates are otherwise close.

    confidence is triage.classify()'s heuristic keyword-margin confidence, not
    triage_llm.classify()'s better-calibrated one — see retriever.py's caller: the
    heuristic is what is actually available in retrieve_kb()'s call chain without
    threading an LLM classification result through it just for this boost."""
    if predicted_subcategory and article.get("subcategory") == predicted_subcategory:
        return confidence * subcat_weight
    if predicted_category and article.get("category") == predicted_category:
        return confidence * category_weight
    return 0.0


# --- stage 3: LLM reranking --------------------------------------------------------

RERANK_POOL = 5   # top-N candidates handed to the reranker, per the spec's default N=5

RERANK_SYSTEM = (
    "You help a customer support system rank knowledge base articles by how well each "
    "one answers a specific customer ticket. Score each candidate from 0.0 (does not "
    "answer the ticket at all) to 1.0 (directly and completely answers it). Answer with "
    "JSON only: a 'scores' array with exactly one number per candidate, in the same "
    "order the candidates were given."
)
RERANK_SCHEMA = {
    "type": "object",
    "properties": {"scores": {"type": "array", "items": {"type": "number"}}},
    "required": ["scores"],
}


def rerank_candidates(llm, query, candidates):
    """candidates: list of KB article dicts (kb_id/title/body), best-first from
    whatever stage ran before this one. One chat call scores the whole list at once —
    not one call per candidate — because this is exactly the call site
    triage_llm.py's build_body() cares about: it grounds the draft on citations[0]
    alone (see triage_llm.triage(): `by_id.get(citations[0])`), so whatever ends up
    ranked #1 here IS the retrieval result in practice, not "somewhere in the top-k".
    Reranking is what turns recall@3 into recall@1, which is the metric that actually
    matters for this system.

    Degrades to the input order (a no-op reorder) if the LLM call fails, returns the
    wrong number of scores, or returns unparsable JSON — a chat-model outage should
    skip this stage, not take down retrieval."""
    if not candidates:
        return []
    listing = "\n\n".join(
        f"{i + 1}. [{c['kb_id']}] {c['title']}\n{c['body']}"
        for i, c in enumerate(candidates))
    user = (f"Customer ticket:\n{query}\n\nCandidate articles:\n{listing}\n\n"
           f"Score each of the {len(candidates)} candidates now, in order.")
    try:
        raw = llm.chat(RERANK_SYSTEM, user, RERANK_SCHEMA)
        data = json.loads(raw)
        scores = [float(s) for s in data["scores"]]
        if len(scores) != len(candidates):
            raise ValueError(f"expected {len(candidates)} scores, got {len(scores)}")
    except Exception:
        # zip with an all-equal fallback score: sort() is stable, so this preserves the
        # incoming order exactly -- a genuine no-op, not a random reshuffle.
        scores = [0.0] * len(candidates)
    order = sorted(zip(scores, candidates), key=lambda sc: -sc[0])
    return [(s, c["kb_id"]) for s, c in order]


class Pipeline:
    """Composes the existing vector backend (LocalIndex/QdrantIndex, untouched) with the
    optional rewrite/hybrid/rerank stages. triage.py and eval_retrieval.py only use this
    when stages is non-empty; an empty stage set is never wrapped in a Pipeline at all
    (see build_pipeline/retrieve_kb), so the "off" behaviour is Retriever.search()
    itself, byte-for-byte, not "Pipeline with nothing turned on" which would risk subtle
    drift from float rounding or dict ordering.

    Threshold handling (the score-scale problem): SCORE_THRESHOLD=0.55 was empirically
    calibrated against raw vector cosine similarity (see the long comment on
    SCORE_THRESHOLD near the top of this file). RRF-fused scores (small fractions, ~0.01
    -0.03 here) and LLM rerank scores (an arbitrary 0-1 the model assigns, not a
    similarity) are on completely different scales that were never calibrated against
    that threshold. Rather than invent and hand-tune a second cutoff for each new scale
    -- which nothing in this task validated -- this pipeline keeps a single rule: the
    "is anything relevant at all" decision is made ONCE, from the raw cosine ranking,
    before hybrid/rerank ever touch the candidate list. If the top cosine score does not
    clear SCORE_THRESHOLD, Pipeline.search() returns [] immediately, exactly like
    Retriever.search() would, and hybrid/rerank never run. If it does clear, hybrid and
    rerank are free to reorder (and rerank to prune to its top-N pool) among the
    candidates that already passed — they only ever change WHICH article ranks first,
    never whether the pipeline was willing to answer at all. This keeps FR-6's refusal
    signal meaningful (it isn't silently disabled) while being honest that it is a
    simplification: a production system doing heavy reranking would probably want its
    own calibrated rerank-score cutoff too, derived the same empirical way SCORE_THRESHOLD
    was, which nothing here has the eval data to derive responsibly."""

    def __init__(self, backend, llm=None, kb=None, threshold=SCORE_THRESHOLD, stages=None):
        self.backend = backend
        self.llm = llm
        self.kb = kb or []
        self.threshold = threshold
        self.stages = set(stages or [])
        self._by_id = {a["kb_id"]: a for a in self.kb}
        self._titles = {a["kb_id"]: a.get("title", "") for a in self.kb}
        self._bm25 = None

    def _get_bm25(self):
        if self._bm25 is None:
            self._bm25 = Bm25Index(self.kb)
        return self._bm25

    def _get_llm(self):
        if self.llm is None:
            # imported lazily: triage_llm.py has no reason to load at import time for
            # callers that never enable rewrite/rerank (e.g. TP_RAG_STAGES unset)
            from triage_llm import Llm
            self.llm = Llm()
        return self.llm

    def _classify_heuristic(self, text):
        # lazy import to avoid a module-load-time cycle with triage.py, which imports
        # this module; by the time Pipeline.search() actually runs both modules are
        # already fully loaded, so this is just a name lookup, not a real re-import cost
        # concern in the hot path (classify() is pure keyword scoring, microseconds).
        try:
            import triage as _triage
            cat, sub, conf, _ = _triage.classify(text)
            return cat, sub, conf
        except Exception:
            return None, None, 0.0

    def rank_all(self, text):
        """Runs every active stage and returns (ranked_ids, gate_passed, score_lookup)
        for the FULL kb, ignoring the threshold gate on the returned ranking itself --
        only gate_passed says whether SCORE_THRESHOLD was cleared. This is what lets
        eval_retrieval.py measure recall@k against the unfiltered ranking (as the plain,
        non-ablate report already does -- see its module docstring) while still
        reporting how often the pipeline would actually have refused to cite anything.
        search() below is a thin wrapper around this that applies the gate."""
        query = text
        if "rewrite" in self.stages:
            query = rewrite_query(self._get_llm(), text)

        query_vec = self.backend.embed_query(query)
        kb_size = len(self.kb) or 1
        full_ranked = self.backend.search_vectors(query_vec, k=kb_size)
        gate_passed = bool(full_ranked) and full_ranked[0][0] >= self.threshold

        vector_ids = [kid for _, kid in full_ranked]
        score_lookup = {kid: score for score, kid in full_ranked}
        ranked_ids = vector_ids

        if "hybrid" in self.stages:
            bm25_ids = [kid for _, kid in self._get_bm25().rank(query)]
            fused = rrf_fuse([vector_ids, bm25_ids])
            cat, sub, conf = self._classify_heuristic(text)
            for kid, score in list(fused.items()):
                article = self._by_id.get(kid, {})
                fused[kid] = score + category_boost(article, cat, sub, conf)
            ranked_ids = sorted(fused, key=lambda kid: -fused[kid])
            score_lookup = fused

        if "rerank" in self.stages:
            pool_ids = ranked_ids[:RERANK_POOL]
            candidates = [self._by_id[kid] for kid in pool_ids if kid in self._by_id]
            reranked = rerank_candidates(self._get_llm(), text, candidates)
            reranked_ids = [kid for _, kid in reranked]
            reranked_lookup = {kid: s for s, kid in reranked}
            rest_ids = [kid for kid in ranked_ids if kid not in reranked_lookup]
            ranked_ids = reranked_ids + rest_ids
            score_lookup = {**score_lookup, **reranked_lookup}

        return ranked_ids, gate_passed, score_lookup

    def search(self, text, k=3):
        ranked_ids, gate_passed, score_lookup = self.rank_all(text)
        if not gate_passed:
            return []
        # When neither hybrid nor rerank ran, score_lookup still holds raw cosine
        # scores (rewrite alone only changes which text got embedded, not the score
        # scale), so the individual-hit threshold filter from the old Retriever.search()
        # still applies and this stays byte-identical to it -- ranked_ids is sorted
        # descending, so "stop at the first hit below threshold" is equivalent to
        # filtering every hit, exactly like Retriever.search() does. Once hybrid or
        # rerank has reordered/rescaled the scores, per-hit cosine filtering would be
        # meaningless (see the class docstring's threshold-handling section), so only
        # the top-1 gate above still applies and every candidate in ranked_ids is
        # eligible to appear in the top-k.
        filter_by_cosine = not (self.stages & {"hybrid", "rerank"})
        hits = []
        for kid in ranked_ids:
            score = score_lookup.get(kid, 0.0)
            if filter_by_cosine and score < self.threshold:
                break
            hits.append({"kb_id": kid, "score": round(score, 4),
                        "title": self._titles.get(kid, "")})
            if len(hits) >= k:
                break
        return hits


def build_pipeline(name, stages, kb=None, llm=None):
    """Same backend selection as build_backend(), wrapped in a Pipeline instead of a
    plain Retriever. Only called when stages is non-empty (see retrieve_kb in
    triage.py) -- an empty-stages Pipeline is never constructed, so "off" always means
    the plain Retriever path, not this class with nothing enabled."""
    backend = QdrantIndex() if name == "qdrant" else LocalIndex()
    return Pipeline(backend, llm=llm, kb=kb, stages=stages)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--query")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--backend", choices=["local", "qdrant"], default="local")
    ap.add_argument("--build", action="store_true",
                    help="with --backend qdrant: push kb_index.json into Qdrant")
    ap.add_argument("--stages", default=None,
                    help="comma-separated: rewrite,hybrid,rerank. Empty/omitted = "
                         "TP_RAG_STAGES env var, or no stages at all (today's behaviour)")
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

    stages = parse_stages(args.stages)
    if stages:
        r = build_pipeline(args.backend, stages, kb=Retriever._load_kb())
    else:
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

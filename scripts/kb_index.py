"""Builds the embedding index for the knowledge base — the offline half of retrieval.

Why this exists as a separate build step instead of embedding on the fly: embedding is
the slow, network-dependent part of retrieval (an Ollama round trip per article), while
search is cheap arithmetic (cosine similarity over ~23 vectors). Splitting them means
retriever.py can run fast and offline against a pre-built index, and only rebuilding the
KB touches the network again. This mirrors how a real vector DB pipeline is shaped:
index-time embedding, query-time embedding + search.

Embedding text = title + body, not body alone. The title carries the subcategory intent
in a few dense words ("Refund timing after a return"), and tickets are often just as
terse ("where is my refund"). Titles push the article's embedding closer to short,
intent-only queries; body-only embeddings tend to average out to generic "billing"/
"delivery" vectors and lose that signal. Concatenating title+body costs nothing at index
time (offline) and is exactly what the query side does NOT need to imitate.

The index is a build artifact, not source: data/ is gitignored, so `--build` must be
re-run after `git clone` or after kb_articles.jsonl changes. Use `--check` to verify the
index exists and its article set matches the current source file before trusting it.

  python scripts/kb_index.py --build
  python scripts/kb_index.py --check
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

OLLAMA_HOST = os.environ.get("TP_OLLAMA_HOST", "http://localhost:11434")
EMBED_MODEL = os.environ.get("TP_EMBED_MODEL", "bge-m3")
KB_PATH = os.path.join(ROOT, "data", "reference", "kb_articles.jsonl")
INDEX_PATH = os.path.join(ROOT, "data", "reference", "kb_index.json")


def load_kb(path=KB_PATH):
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def embed_texts(texts, host=OLLAMA_HOST, model=EMBED_MODEL, timeout=120):
    """One batched POST /api/embed call for the whole list — the first call pays the
    ~8s model-load cost once, every call after that is fast. Never loop per-item."""
    if not texts:
        return []
    payload = json.dumps({"model": model, "input": texts}).encode("utf-8")
    req = urllib.request.Request(
        host.rstrip("/") + "/api/embed", data=payload,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = json.loads(r.read().decode("utf-8"))
    vecs = body.get("embeddings")
    if not vecs or len(vecs) != len(texts):
        raise RuntimeError(f"embed: expected {len(texts)} vectors, got {len(vecs) if vecs else 0}")
    return vecs


def article_text(article):
    """Text fed to the embedding model. See module docstring for the title+body choice."""
    return f"{article['title']}\n{article['body']}"


def build_index(kb_path=KB_PATH, index_path=INDEX_PATH, host=OLLAMA_HOST, model=EMBED_MODEL):
    kb = load_kb(kb_path)
    texts = [article_text(a) for a in kb]
    print(f"Ембедимо {len(texts)} статей моделлю {model}...")
    t0 = time.time()
    vecs = embed_texts(texts, host=host, model=model)
    dt = time.time() - t0
    print(f"  готово за {dt:.1f}s")

    entries = []
    for a, text, vec in zip(kb, texts, vecs):
        entries.append({"kb_id": a["kb_id"], "text_used": text, "vector": vec})

    index = {
        "model": model,
        "dimension": len(vecs[0]) if vecs else 0,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_count": len(kb),
        "articles": entries,
    }
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    with open(index_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
    print(f"Індекс записано у {index_path} ({index['dimension']} вимірів, "
          f"{len(entries)} статей)")
    return index


def check_index(kb_path=KB_PATH, index_path=INDEX_PATH):
    """Freshness check: does the index exist, and does its article set match the
    current source file. Does NOT verify vectors are up to date content-wise (that
    would require re-embedding, which is what --build is for) — it only catches the
    common case of the KB gaining/losing/renaming articles since the index was built."""
    if not os.path.exists(index_path):
        print(f"Індекс не знайдено: {index_path}")
        print("  запустіть: python scripts/kb_index.py --build")
        return False
    with open(index_path, "r", encoding="utf-8") as f:
        index = json.load(f)
    kb = load_kb(kb_path)
    kb_ids = {a["kb_id"] for a in kb}
    idx_ids = {e["kb_id"] for e in index.get("articles", [])}

    ok = kb_ids == idx_ids
    print(f"Індекс: {index_path}")
    print(f"  модель        {index.get('model')}")
    print(f"  вимірність    {index.get('dimension')}")
    print(f"  побудовано    {index.get('built_at')}")
    print(f"  статей у kb   {len(kb_ids)}")
    print(f"  статей у idx  {len(idx_ids)}")
    if ok:
        print("  статус        АКТУАЛЬНИЙ (набір статей збігається)")
    else:
        missing = kb_ids - idx_ids
        extra = idx_ids - kb_ids
        print("  статус        ЗАСТАРІЛИЙ")
        if missing:
            print(f"    відсутні в індексі: {sorted(missing)}")
        if extra:
            print(f"    зайві в індексі:    {sorted(extra)}")
        print("  запустіть: python scripts/kb_index.py --build")
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--kb", default=KB_PATH)
    ap.add_argument("--index", default=INDEX_PATH)
    ap.add_argument("--host", default=OLLAMA_HOST)
    ap.add_argument("--model", default=EMBED_MODEL)
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if args.build:
        build_index(args.kb, args.index, args.host, args.model)
    elif args.check:
        ok = check_index(args.kb, args.index)
        sys.exit(0 if ok else 1)
    else:
        ap.error("вкажіть --build або --check")


if __name__ == "__main__":
    main()

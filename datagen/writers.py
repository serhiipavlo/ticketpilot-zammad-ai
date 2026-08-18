"""JSONL output + run manifest."""

import hashlib
import json
import os
from datetime import datetime, timezone


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def write_jsonl(path, rows):
    ensure_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write_manifest(out_dir, cfg, files):
    manifest = {
        "generator": "ticketpilot-datagen",
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "seed": cfg.seed,
        "config": cfg.to_dict(),
        "files": [],
    }
    for rel, count in files:
        full = os.path.join(out_dir, rel)
        manifest["files"].append({"path": rel.replace(os.sep, "/"), "rows": count,
                                  "sha256": file_sha256(full)})
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

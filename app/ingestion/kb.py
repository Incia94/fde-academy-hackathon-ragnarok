"""Builds the knowledge base at startup: parse -> classify -> chunk -> structured rules. The whole result is
cached on disk keyed by the hashes of every file, so a restart with the same data room takes about a second and a
changed data room (the hidden test's DATA_DIR) is re-read automatically."""
import glob
import hashlib
import json
import os
import pickle
import time

import config
from ingestion import chunker, parsers, registry

# On read-only serverless hosts the cache goes to /tmp (writable, per instance).
KB_CACHE = os.path.join("/tmp" if os.environ.get("SERVERLESS") or os.environ.get("VERCEL") else config.CACHE_DIR, "kb.pickle")
KB_VERSION = "10"


class KnowledgeBase:
    def __init__(self):
        self.files = {}      # name -> DocMeta
        self.parsed = {}     # name -> ParsedFile
        self.chunks = []     # [Chunk]
        self.rules = None
        self.build_seconds = 0.0

    def doc(self, name):
        return self.files.get(name)

    def find(self, doc_type=None, status=None):
        return [m for m in self.files.values() if (doc_type is None or m.doc_type == doc_type)
                and (status is None or m.status in (status if isinstance(status, (set, list, tuple)) else {status}))]

    def text_of(self, name):
        pf = self.parsed.get(name)
        return "\n".join(t for _, t in pf.pages) if pf and pf.pages else (pf.text if pf else "")


def _fingerprint(paths):
    h = hashlib.sha256(KB_VERSION.encode())
    h.update(config.SIU_PDF_PASSWORD.encode())  # decrypting changes what is readable
    for p in paths:
        st = os.stat(p)
        h.update(f"{p}|{st.st_size}|{int(st.st_mtime)}".encode())
    for extra in (parsers.VISION_CACHE, parsers.RUNTIME_CACHE):
        if os.path.exists(extra):
            h.update(open(extra, "rb").read())
    return h.hexdigest()


def build(force=False):
    t0 = time.time()
    paths = sorted(p for p in glob.glob(os.path.join(config.DOCS_DIR, "**", "*"), recursive=True) if os.path.isfile(p))
    fp = _fingerprint(paths)
    if not force and os.path.exists(KB_CACHE):
        try:
            cached = pickle.load(open(KB_CACHE, "rb"))
            if cached.get("fp") == fp:
                kb = cached["kb"]
                kb.build_seconds = time.time() - t0
                return kb
        except Exception:
            pass
    kb = KnowledgeBase()
    for full in paths:
        rel = os.path.relpath(full, config.DOCS_DIR).replace(os.sep, "/")
        if os.path.basename(full).startswith("."):
            continue
        pf = parsers.parse_file(full, rel)
        meta = registry.classify(pf)
        kb.files[pf.name] = meta
        kb.parsed[pf.name] = pf
        if meta.status in ("excluded_sensitive", "noise"):
            continue  # never indexed
        kb.chunks.extend(chunker.chunk_document(meta, pf))
    from ingestion import rules
    kb.rules = rules.extract(kb)
    kb.build_seconds = time.time() - t0
    try:
        os.makedirs(config.CACHE_DIR, exist_ok=True)
        pickle.dump({"fp": fp, "kb": kb}, open(KB_CACHE, "wb"))
    except OSError:
        pass
    return kb


def summary(kb):
    rows = []
    for m in sorted(kb.files.values(), key=lambda x: x.path):
        rows.append({"file": m.path, "type": m.doc_type, "status": m.status, "access": m.access, "version": m.version,
                     "effective_from": m.effective_from, "region": m.region, "method": m.method, "readable": m.readable,
                     "chunks": sum(1 for c in kb.chunks if c.path == m.path)})
    return rows


if __name__ == "__main__":
    kb = build(force=True)
    print(json.dumps(summary(kb), indent=1))

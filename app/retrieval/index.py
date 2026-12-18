"""Hybrid retrieval: metadata filter first (status, access, insurer), then BM25 and dense embeddings, merged with
reciprocal rank fusion, optionally reranked by a local cross-encoder, then cross-references followed one hop."""
import math
import re
import time

import config

STOP = set("a an the of to in on for and or is are be by with what which who how does do can my our your it its at as "
           "from that this there their under any when where much many will shall must should after before than into "
           "per i we you me have has had need".split())

SYNONYMS = {"intimate": ["report", "intimation", "notify"], "report": ["intimate", "intimation"],
            "nil": ["zero", "zd"], "zero": ["nil"], "dep": ["depreciation"], "rc": ["registration", "certificate"], "book": ["certificate"],
            "towing": ["tow", "flatbed", "hauled"], "flatbed": ["towing"], "hauled": ["towing"], "tow": ["towing"],
            "ncb": ["no", "claim", "bonus"], "bonus": ["ncb"], "lost": ["lose", "missing"], "update": ["updates", "interval"],
            "approve": ["approval", "authority"], "authority": ["approve", "approval"], "photo": ["photographs", "photo"],
            "photographs": ["photo"], "hospitalisation": ["hospital", "hospitalization"], "cap": ["limit", "up"],
            "complaint": ["grievance"], "grievance": ["complaint"], "buy": ["bought", "purchase"],
            "purchase": ["bought"], "old": ["age", "years"], "settle": ["settles", "settled"], "documents": ["document", "needed"],
            "needed": ["required", "documents"], "required": ["needed"], "waiting": ["referred"]}


SUFFIXES = ("ational", "ations", "ation", "ated", "ates", "ate", "ings", "ing", "ies", "ed", "es", "ly", "s")


def stem(t):
    """A deliberately small suffix stripper: depreciated/depreciation -> depreci, surveyed -> survey, tyres -> tyre."""
    if t[0].isdigit() or len(t) <= 4:
        return t
    for suf in SUFFIXES:
        if t.endswith(suf) and len(t) - len(suf) >= 4 and not (suf == "s" and t.endswith("ss")):
            return t[: -len(suf)] + ("y" if suf == "ies" else "")
    return t


def tokens(text):
    return [stem(t) for t in re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", text.lower()) if t not in STOP]


_SYN = None


def expand(qt):
    """Synonyms are keyed and expanded in stemmed form, so they meet the stemmed index."""
    global _SYN
    if _SYN is None:
        _SYN = {stem(k): [stem(v) for v in vs] for k, vs in SYNONYMS.items()}
    out = list(qt)
    for t in qt:
        out += _SYN.get(t, [])
    return out


class HybridIndex:
    def __init__(self, chunks):
        from rank_bm25 import BM25Okapi
        self.chunks = chunks
        self.bm25 = BM25Okapi([tokens(c.text) or ["_"] for c in chunks])
        self.dense = None
        self.reranker = None
        if config.DENSE_ENABLED:
            try:
                from fastembed import TextEmbedding
                import numpy as np
                self.model = TextEmbedding(config.EMBED_MODEL)
                vecs = list(self.model.embed([c.text[:1500] for c in chunks]))
                m = np.array(vecs, dtype="float32")
                self.dense = m / (np.linalg.norm(m, axis=1, keepdims=True) + 1e-9)
            except Exception as e:  # offline or model unavailable: BM25 alone, recorded in /health
                self.dense_error = f"{type(e).__name__}"
        if config.RERANK_ENABLED:
            try:
                from fastembed.rerank.cross_encoder import TextCrossEncoder
                self.reranker = TextCrossEncoder(config.RERANK_MODEL)
            except Exception:
                self.reranker = None

    def search(self, query, allow, k=5, pool=30):
        """allow(chunk) -> bool is the permission and status filter; it runs before ranking."""
        t0 = time.time()
        idx = [i for i, c in enumerate(self.chunks) if allow(c)]
        if not idx:
            return [], 0.0
        qt = expand(tokens(query))
        scores = self.bm25.get_scores(qt)
        bm = sorted(idx, key=lambda i: -scores[i])[:pool]
        ranks = {i: 1.0 / (60 + r) for r, i in enumerate(bm)}
        if self.dense is not None:
            import numpy as np
            qv = np.array(list(self.model.embed([query]))[0], dtype="float32")
            qv /= np.linalg.norm(qv) + 1e-9
            sims = self.dense[idx] @ qv
            order = [idx[j] for j in np.argsort(-sims)[:pool]]
            for r, i in enumerate(order):
                ranks[i] = ranks.get(i, 0) + 1.0 / (60 + r)
        # Authority prior: a wording clause outranks a bulletin that repeats it (Manual section 2).
        for i in ranks:
            a = self.chunks[i].meta.get("authority", 5)
            ranks[i] *= 1.0 + 0.04 * max(0, 5 - min(a, 5))
            if self.chunks[i].clause in ("header", "document"):
                ranks[i] *= 0.75  # a title block rarely decides anything
        fused = sorted(ranks, key=lambda i: -ranks[i])
        # Collapse near-duplicates (the same reminder in twenty bulletins) to their best-ranked copy.
        seen, dedup = set(), []
        for i in fused:
            m_ = self.chunks[i].meta
            body = ((m_["doc_type"] if m_["doc_type"] != "policy_wording" else self.chunks[i].file),
                    re.sub(r"^\[[^\]]*\]\s*[^:]{0,20}:\s*", "", self.chunks[i].text).lower()[:160])
            if body in seen:
                continue
            seen.add(body)
            dedup.append(i)
        fused = dedup[:pool]
        if self.reranker is not None:
            try:
                rs = list(self.reranker.rerank(query, [self.chunks[i].text for i in fused[:20]]))
                fused = [i for _, i in sorted(zip(rs, fused[:20]), key=lambda x: -x[0])] + fused[20:]
            except Exception:
                pass
        out = [(self.chunks[i], ranks[i], scores[i]) for i in fused[:k]]
        return out, (time.time() - t0) * 1000

    def follow_refs(self, hits, allow, max_extra=3):
        """One hop along cross-references inside the hits: 'section 7.3', 'clause C4A', 'Annexure C', 'see 9.5'."""
        extra, seen = [], {h[0].id for h in hits}
        for c, _, _ in hits[:3]:
            # Cross-document references: "section 3.4 of the Motor Claims Manual", "SOP section 4".
            for m in re.finditer(r"section (\d{1,2}(?:\.\d{1,2})?) of the Motor Claims Manual|Motor Claims Manual,? section (\d{1,2}\.\d{1,2})|SOP section (\d{1,2})", c.text):
                sec = m.group(1) or m.group(2) or m.group(3)
                dtype = "sop" if m.group(3) else "manual"
                for c2 in self.chunks:
                    if c2.meta["doc_type"] == dtype and c2.meta["status"] == "in_force" and c2.clause == sec and c2.id not in seen and allow(c2):
                        extra.append((c2, 0.0, 0.0))
                        seen.add(c2.id)
        for c, _, _ in hits:
            for ref in re.findall(r"(?:section|clause|see|under|in) (\d{1,2}\.\d{1,2}|[A-H]\d{1,2}A?|Annexure [A-E])", c.text):
                for c2 in self.chunks:
                    if c2.path == c.path and c2.clause == ref and c2.id not in seen and allow(c2):
                        extra.append((c2, 0.0, 0.0))
                        seen.add(c2.id)
            if len(extra) >= max_extra:
                break
        return hits + extra[:max_extra]


DECIDING_STATUSES = {"in_force", "approved_future"}

from guardrails.retrieval_validator import allow_for  # noqa: E402,F401  (the filter lives with the guardrails)

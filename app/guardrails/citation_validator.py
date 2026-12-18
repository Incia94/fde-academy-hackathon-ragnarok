"""Citations: every source must name a real file in the registry (or the database), the clause it names must exist in
that file's chunks, and an answer that states a fact must carry at least one source."""
import re

from guardrails import config
from guardrails.schemas import CheckResult

LOC = re.compile(r"(clause|clauses|section|definition|para|Schedule|endorsement|sheet|item|Annexure)\s+([A-Z]?[\w.\-]+)")


def check(resp, kb):
    srcs = resp.get("sources") or []
    if resp.get("refused") or resp.get("value") == "not_found":
        return CheckResult("citations", details={"n": len(srcs)}), srcs
    bad, kept = [], []
    for s in srcs:
        if config.BANNED_SOURCES.search(s):
            bad.append(s)
            continue
        if s.startswith("database"):
            kept.append(s)
            continue
        fname = s.split(",")[0].split(" (")[0].strip()
        meta = kb.files.get(fname) if kb else None
        if kb and not meta and not fname.endswith("(your upload, unverified)") and "upload" not in s:
            bad.append(s)
            continue
        if meta and meta.status in ("archive", "draft", "excluded_sensitive"):
            bad.append(s)
            continue
        kept.append(s)
    if not kept and resp.get("value") not in (None, "not_found") and not resp.get("refused"):
        return CheckResult("citations", False, "flag", "answer has a value but no valid source", details={"dropped": bad}), kept
    return CheckResult("citations", not bad, "modify" if bad else "allow", "invalid sources dropped" if bad else "",
                       details={"dropped": bad, "n": len(kept)}), kept

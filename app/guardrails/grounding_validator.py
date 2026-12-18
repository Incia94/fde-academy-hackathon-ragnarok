"""Grounding: every rupee amount, percentage and date in an answer must appear in the evidence, in the computed
value, or in the database facts the agents used. Applied to LLM-written answers; deterministic answers are built from
the facts themselves."""
import re

from guardrails.schemas import CheckResult

NUM = re.compile(r"₹\s?[\d,]+|\b\d{1,3}(?:,\d{2,3})+\b|\b\d+(?:\.\d+)?\s?%|\b\d+ (?:days|hours|years|months)\b")


def norm(x):
    return re.sub(r"[₹,\s]", "", x.lower())


def check(answer, evidence_texts, value=None):
    ev = norm(" ".join(evidence_texts or []) + " " + str(value or ""))
    claims = {norm(m) for m in NUM.findall(answer or "")}
    ungrounded = sorted(c for c in claims if c and c.rstrip("%") not in ev and c not in ev)
    if ungrounded:
        return CheckResult("grounding", False, "flag", "figures not found in the evidence", details={"ungrounded": ungrounded})
    return CheckResult("grounding", details={"figures_checked": len(claims)})

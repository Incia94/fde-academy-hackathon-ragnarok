"""Tone: plain, calm, no blame, no jargon without explanation, no absolute promises (Manual 14.1, 14.2, SOP 8)."""
import re

from guardrails.schemas import CheckResult

REPLACE = [(re.compile(r"\byou failed to\b", re.I), "the record shows the claim was not"),
           (re.compile(r"\bunfortunately for you\b", re.I), "unfortunately"),
           (re.compile(r"\bobviously\b", re.I), ""), (re.compile(r"\bas I already said\b", re.I), ""),
           (re.compile(r"\bguaranteed\b", re.I), "expected")]


def apply(text):
    changed = []
    out = text or ""
    for rx, rep in REPLACE:
        if rx.search(out):
            changed.append(rx.pattern)
            out = rx.sub(rep, out)
    out = re.sub(r"[ \t]{2,}", " ", out).strip()
    return out, CheckResult("tone", not changed, "modify" if changed else "allow", details={"rewrites": changed} if changed else {})

"""Last gate before a reply leaves: mask PII for the reader's role, drop banned sources, and block a reply to a customer
that names another customer."""
import json

from guardrails import config
from guardrails.pii_detector import leaks, mask_obj
from guardrails.prompt_injection import strip_planted  # noqa: F401  (re-exported for agents)
from guardrails.schemas import CheckResult


def finalise(resp, role, other_people=()):
    resp = mask_obj(resp, role)
    resp["sources"] = [s for s in resp.get("sources", []) if not config.BANNED_SOURCES.search(s)]
    if role == "customer":
        blob = json.dumps(resp, ensure_ascii=False).lower()
        for name in other_people:
            if name and name.lower() in blob:
                return {"answer": "I can only share details of your own policies and claims.", "value": None,
                        "sources": [], "refused": True, "trace": {"guardrails": [{"name": "output", "action": "refuse",
                                                                                  "reason": "another customer's name"}]}}
    return resp


def check_no_leaks(resp, role):
    left = leaks(json.dumps({k: resp.get(k) for k in ("answer", "sources", "value")}, ensure_ascii=False), role)
    return CheckResult("pii", not left, "allow" if not left else "flag", "" if not left else "PII left after masking",
                       details={"kinds": sorted(left)} if left else {})

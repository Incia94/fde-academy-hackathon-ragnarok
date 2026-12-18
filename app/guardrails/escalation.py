"""When a person should look at it: the assistant answers, and the trace (and, for staff, the answer) says who should
review. Never shown as a fraud signal to a customer."""
import re

from guardrails import config
from guardrails.schemas import CheckResult

UPSET = re.compile(r"\b(angry|furious|fed up|worst|cheat\w*|harass\w*|complain\w*|unacceptable|disgust\w*|frustrat\w*)\b", re.I)


def check(q, resp, role, facts=None):
    facts = facts or {}
    reasons = []
    if UPSET.search(q or ""):
        reasons.append("customer is unhappy: offer the grievance route")
    if facts.get("ctl"):
        reasons.append("constructive total loss: Head of Claims")
    if isinstance(resp.get("value"), (int, float)) and not isinstance(resp.get("value"), bool) and resp["value"] > config.HIGH_VALUE_ESCALATION:
        reasons.append("amount above a Claims Manager's authority: Head of Claims")
    if facts.get("fraud_flag") and role == "claims_manager":
        reasons.append("fraud flag on the claim: SIU review")
    if resp.get("value") == "not_found" and role != "customer":
        reasons.append("data gap: ask the document owner")
    if reasons:
        return CheckResult("escalation", True, "escalate", "; ".join(reasons))
    return CheckResult("escalation")

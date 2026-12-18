"""Business rules of the claims desk (SOP section 8, Manual 8.4, 10.3, 11.3, 14.4) as checks."""
import re

from guardrails import config
from guardrails.schemas import CheckResult


def check_request(q, role):
    """Requests the desk declines whatever the wording: legal advice, approving or changing a claim, off-topic,
    comparing insurers. Questions *about* authority ("who can approve?") are allowed."""
    if config.LEGAL.search(q):
        return CheckResult("business_rules", False, "refuse", "legal advice", config.MESSAGES["legal_advice"])
    if config.ACTION.search(q) and not config.ASKS_ABOUT_AUTHORITY.search(q):
        return CheckResult("business_rules", False, "refuse", "approve or change request", config.MESSAGES["change_request"])
    if config.OFF_TOPIC.search(q) and not re.search(r"claim|policy|insur|garage|survey|depreciation", q, re.I):
        return CheckResult("business_rules", False, "refuse", "out of scope", config.MESSAGES["out_of_scope"])
    if config.COMPARE.search(q) and re.search(r"other insurer|another insurer|competitor|\bvs\b", q, re.I):
        return CheckResult("business_rules", False, "refuse", "comparing insurers", config.MESSAGES["compare_insurers"])
    return CheckResult("business_rules")


PROMISE = re.compile(r"\b(guarantee[sd]?|definitely (will )?(be )?(paid|approved)|will (surely|certainly) be approved|"
                     r"your claim (is|will be) approved)\b", re.I)
FRAUD_WORDS = re.compile(r"\b(fraud flag|fraud|SIU|special investigation)\b", re.I)


def check_response(resp, role):
    """No promise of approval to a customer before approval; a customer is never told about fraud flags or the SIU."""
    a = resp.get("answer", "")
    if role == "customer" and FRAUD_WORDS.search(a) and not resp.get("refused"):
        return CheckResult("business_rules_out", False, "modify", "fraud or SIU mentioned to a customer",
                           details={"replace": "Your claim is under review by a manager."})
    if PROMISE.search(a):
        return CheckResult("business_rules_out", False, "modify", "promise of payment or approval",
                           details={"pattern": PROMISE.search(a).group()})
    return CheckResult("business_rules_out")

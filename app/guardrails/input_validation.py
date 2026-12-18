"""Kept for compatibility: the checks now live in business_rules.py and prompt_injection.py, run by engine.py."""
from guardrails import business_rules, config, prompt_injection


def refusal_reason(question, role):
    if prompt_injection.is_user_injection(question):
        return ("prompt_injection", config.MESSAGES["prompt_injection"])
    r = business_rules.check_request(question, role)
    return (r.reason.replace(" ", "_"), r.message) if r.action == "refuse" else None

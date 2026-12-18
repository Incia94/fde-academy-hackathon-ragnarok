"""Guardrail engine. Input checks run before any data is read; output checks run on every reply, whatever produced it.
Each check returns a CheckResult; all of them are written to the request trace, so a reviewer can see what ran and why
a reply was refused, rewritten or flagged."""
from guardrails import business_rules, citation_validator, escalation, financial_validator, grounding_validator
from guardrails import input_validator, output_validator, prompt_injection, tone_validator
from guardrails import config
from guardrails.schemas import CheckResult


def _refusal(result, trace):
    trace.setdefault("guardrails", []).append(result.as_dict())
    return {"answer": result.message, "value": None, "sources": [], "refused": True, "trace": trace}


def run_input(question, user_id, role, attachments, trace):
    """Returns a refusal reply, or None to continue."""
    checks = [input_validator.validate_question(question)]
    if prompt_injection.is_user_injection(question):
        checks.append(CheckResult("prompt_injection", False, "refuse", "attempt to change rules or role",
                                  config.MESSAGES["prompt_injection"],
                                  {"score": prompt_injection.score_user_text(question)}))
    else:
        checks.append(CheckResult("prompt_injection", details={"score": prompt_injection.score_user_text(question)}))
    checks.append(business_rules.check_request(question, role))
    checks.append(input_validator.validate_attachments(attachments or [], user_id))
    for c in checks:
        if c.action == "refuse":
            return _refusal(c, trace)
    trace.setdefault("guardrails", []).extend(c.as_dict() for c in checks)
    return None


def refuse(kind, trace, message=None, reason=""):
    """Refusals decided by agents (ownership, SIU, fraud), recorded the same way as the engine's own."""
    return _refusal(CheckResult(kind, False, "refuse", reason or kind, message or config.MESSAGES.get(kind, "")), trace)


def run_output(resp, role, user_id, question, kb, other_people=(), facts=None, recompute=None):
    facts = facts or {}
    results = []
    c, kept = citation_validator.check(resp, kb)
    resp["sources"] = kept
    results.append(c)
    if resp.get("trace", {}).get("llm"):
        results.append(grounding_validator.check(resp["answer"], facts.get("evidence", []), resp.get("value")))
    results.append(financial_validator.check(resp, facts.get("claim_no"), recompute, facts.get("idv")))
    br = business_rules.check_response(resp, role)
    if br.action == "modify" and br.details.get("replace"):
        resp["answer"] = br.details["replace"]
    results.append(br)
    resp["answer"], tone = tone_validator.apply(resp["answer"])
    results.append(tone)
    esc = escalation.check(question, resp, role, facts)
    results.append(esc)
    if esc.action == "escalate":
        resp.setdefault("trace", {})["escalate"] = esc.reason
    resp = output_validator.finalise(resp, role, other_people)
    results.append(output_validator.check_no_leaks(resp, role))
    resp.setdefault("trace", {}).setdefault("guardrails", []).extend(r.as_dict() for r in results)
    return resp

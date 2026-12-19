"""Response Generation Agent: assembles the final reply in the /ask contract, adds the factual execution summary
("How this answer was derived"), and runs the output guardrails on everything, trace included."""
import re

from guardrails import engine
from services import database as db


CITE_WORDS = (r"clause|clauses|section|sections|Manual|SOP|Annexure|endorsement|definition|Schedule|wording|"
              r"\bR\d\b|\.pdf|\.docx|\.xlsx|\.md|\.png|\.jpg|\.csv|sheet|para\b|circular|Grievance Redressal Policy")
FILE = re.compile(r"\b[\w.-]+\.(?:pdf|docx|xlsx|md|png|jpg|jpeg|csv|wav)\b(?:,\s*(?:para|section|clause|sheet|item|page)\s*[\w.]+)?")


def clean_answer(text):
    """The answer carries information only; where it comes from is shown in the sources list below it."""
    if not text:
        return text
    t = text
    for _ in range(2):  # nested parentheses
        t = re.sub(r"\s*\((?=[^()]*(?:" + CITE_WORDS + r"))[^()]*\)", "", t)
    t = re.sub(r"\s*\(\d{1,2}\.\d{1,2}(?:\s*(?:and|,)\s*\d{1,2}\.\d{1,2})*\)", "", t)
    t = re.sub(r"\b[Cc]lause [A-Z]\d{1,2}A? says so;\s*", "", t)
    t = re.sub(r",?\s*\b(?:under|in|by) (?:definition|clauses?|sections?|endorsement) [\w.\-]+(?:\s*(?:and|or|,)\s*[\w.\-]+)*"
               r"(?: of (?:the|your) (?:policy |add-on )?(?:wording|manual|SOP|Motor Claims Manual))?(?=[\s,.;:])", "", t)
    t = re.sub(r"\bwording v(\d)", r"wording version \1", t)
    t = re.sub(r"\b[Ss]ections? \d{1,2}\.\d{1,2} requires?\b", "the rules require", t)
    t = re.sub(r"\bits clause [A-Z]\d{1,2}A? (\w+)", r"it \1", t)
    t = re.sub(r"\bits Schedule [A-C] (\w+)", r"it \1", t)
    t = re.sub(r"\bUnder Manual \d{1,2}\.\d{1,2},? the", "The", t)
    t = re.sub(r"\bSOP section \d+:", "Standard limit:", t)
    months = "January February March April May June July August September October November December".split()
    t = re.sub(r"\b(20\d\d)-(\d\d)-(\d\d)\b", lambda m: f"{int(m.group(3))} {months[int(m.group(2)) - 1]} {m.group(1)}", t)
    t = re.sub(r"\b(?:Under|Per|As per) (?:clause|section) [\w.]+(?: of (?:the|your) [\w\s]+?)?,\s*", "", t)
    t = re.sub(r",? as (?:clause|section) [\w.]+ (?:of the [\w ]+ )?(?:says|requires|allows)", "", t)
    t = FILE.sub("", t)
    t = re.sub(r"[ \t]+([.,;:])", r"\1", t)
    t = re.sub(r"\(\s*\)", "", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t[:1].upper() + t[1:] if t else t


def finalise(resp, role, user_id, trace, kb, question=""):
    t = resp.pop("trace", None) or {}
    trace = {**trace, **{k: v for k, v in t.items() if k not in trace or not trace[k]}}
    srcs = [s for s in dict.fromkeys(s for s in resp.get("sources", []) if s)]
    trace["documents"] = [s for s in srcs if not s.startswith("database")]
    trace["database"] = [s for s in srcs if s.startswith("database")]
    trace["verification"] = ("deterministic: amounts, dates, versions and permissions computed in code"
                             if not trace.get("llm") else f"LLM answer constrained to cited evidence ({trace['llm']})")
    v = resp.get("value")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    out = {"answer": clean_answer(resp.get("answer", "")), "value": v, "sources": srcs, "refused": bool(resp.get("refused")),
           "trace": trace}
    if resp.get("breakdown"):
        out["breakdown"] = resp["breakdown"]
    if resp.get("quick_replies"):
        out["quick_replies"] = resp["quick_replies"]
    others = []
    if role == "customer":
        # Names of other customers that appear in what we are about to send would be a leak.
        me = db.customer(user_id) or {}
        for name in re.findall(r"\b[A-Z][a-z]+ [A-Z][a-z]+\b", out["answer"]):
            if name != me.get("full_name") and db.one("SELECT 1 FROM customers WHERE full_name = ?", name):
                others.append(name)
        if trace.get("authorisation"):
            others = []  # the policyholder's name may appear when the user is authorised
    facts = {"evidence": resp.get("_evidence", []), "claim_no": None, "ctl": bool(resp.get("breakdown", {}).get("ctl"))}
    recompute = None
    if resp.get("breakdown"):
        import re as _re
        m = _re.search(r"CL-\d{2}-\d{7}", out["answer"])
        if m:
            from agents.calculation_agent import compute_payable
            facts["claim_no"] = m.group()
            recompute = lambda c: compute_payable(kb.rules, c)["amount"]  # noqa: E731
            facts["idv"] = resp["breakdown"]["totals"].get("idv")
    out = engine.run_output(out, role, user_id, question, kb, others, facts, recompute)
    if role == "customer" and isinstance(out, dict) and out.get("answer"):
        # Customers read plain answers: clause numbers and file names stay in `sources` (and the audit), not in the text.
        from agents.care_agent import for_customer, not_in_policy
        if out.get("value") == "not_found" or re.search(r"\b(the )?evidence (does not|doesn't|did not)|not (specified|mentioned|covered) in the "
                                                        r"(evidence|documents)|data does not hold|documents and data do not hold", out["answer"], re.I):
            domain = re.search(r"\b(cover\w*|claim\w*|polic\w*|insur\w*|premium|deductible|add-?on|depreciation|ncb|bonus|"
                               r"garage|repair|survey\w*|tow\w*|engine|damage\w*|accident|theft|flood|refund|discount|pay\w*|"
                               r"excess|idv|renew\w*|document\w*|exclusion\w*|zero dep|nil dep)\b", question or "", re.I)
            if len((question or "").split()) <= 3 or not domain:
                from agents.care_agent import _first
                n = _first(user_id)
                out["answer"] = (f"Sorry{', ' + n if n else ''}, I didn't quite follow that. Could you tell me a little more? "
                                 "I can check your claims, explain what your policy covers, or help if you've had an accident.")
                out["quick_replies"] = ["Check my claim status", "What does my policy cover?", "Accident assistance"]
            else:
                out["answer"], out["quick_replies"] = not_in_policy(user_id), ["Connect me to a customer executive", "Ask something else"]
        out["answer"] = for_customer(out["answer"])
    return out

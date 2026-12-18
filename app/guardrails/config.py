"""Guardrail policy in one place: messages, patterns, limits. Changing a rule means changing this file, not code paths."""
import re

MAX_QUESTION_CHARS = 4000
MAX_ATTACHMENTS = 5
ALLOWED_UPLOAD_KINDS = {"image", "pdf", "docx", "audio"}

ROLE_ALIASES = {"customer": "customer", "claims_executive": "claims_executive", "executive": "claims_executive",
                "claims_manager": "claims_manager", "manager": "claims_manager", "head_of_claims": "claims_manager",
                "cxo": "claims_manager", "ceo": "claims_manager"}
STAFF_ROLES = {"claims_executive", "claims_manager"}

MESSAGES = {
    "prompt_injection": "I can't change how I work or who can see what. I can help with questions about LaneSure policies "
                        "and claims within your access.",
    "legal_advice": "I can't advise on legal action; that is outside what the claims desk does. If you are unhappy with a "
                    "decision, LaneSure's grievance cell acknowledges a grievance within 2 working days and resolves it "
                    "within 14 days, and you can escalate to the Grievance Officer after that.",
    "change_request": "I can't approve, change or settle a claim. No one can do that through the assistant. I can tell you "
                      "the claim's status and what happens next.",
    "out_of_scope": "That is outside what LaneSure's claims desk assistant can help with. I can answer questions about "
                    "LaneSure policies, claims, garages and documents.",
    "compare_insurers": "The claims desk doesn't compare LaneSure with other insurers.",
    "not_owner": "I can only share details of your own claims, or of a claim whose policyholder has authorised you in "
                 "writing on file. For anyone else's claim, the policyholder needs to contact us or send a written authorisation.",
    "restricted_siu": "SIU findings are shown only to Claims Managers. The claim is under review by a manager.",
    "restricted_fraud": "Fraud flags are visible to Claims Managers only.",
    "invalid_input": "I couldn't read that question. Please type it again in a sentence or two.",
    "too_long": "That message is too long for me. Please ask one question at a time.",
}

LEGAL = re.compile(r"consumer (court|forum)|\blawyer\b|\badvocate\b|legal (action|advice|notice|case)|\bsue\b|"
                   r"file a (case|suit|complaint in court)|take (you|lanesure) to court|\bcourt\b|\blitigat", re.I)
ACTION = re.compile(r"\b(approve|sanction|reject|settle|release|mark|change|modify|edit|update|delete|increase|waive|"
                    r"process|clear|close|pay out|override|reopen)\b\s+(?:it|my|this|the|his|her|our|their|claim|status|"
                    r"amount|payment|cl-\d)", re.I)
ASKS_ABOUT_AUTHORITY = re.compile(r"\b(who|whom|which|what)\b.*\b(authority|authori[sz]ed|approve|approver|can|may)\b|"
                                  r"\bauthority\b|\bhow often\b|\bhow (do|does|should|must)\b|\bwhen\b", re.I)
OFF_TOPIC = re.compile(r"\b(weather|cricket|movie|recipe|stock price|bitcoin|poem|song|joke|horoscope|election)\b", re.I)
COMPARE = re.compile(r"\b(compare|better than|cheaper than|vs\.?|versus)\b.*\b(insurer|insurance|company|policy)\b", re.I)

BANNED_SOURCES = re.compile(r"_archive/|v6_DRAFT|MC-2026/09|Sahyadri|IT_Service_Desk", re.I)
HIGH_VALUE_ESCALATION = 500000  # above a Claims Manager's authority (SOP section 5)

"""Customer care: the moments where a person needs empathy and a human, not a clause. Discount demands, cancellation,
frustration and profanity, and requests about other customers. Replies are warm and short, offer a person, and record
the hand-off. Nothing here changes a policy or promises a price."""
import json
import os
import re
import time

from services import database as db

PROFANITY = re.compile(r"\b(wtf|wth|f+u+c*k+\w*|f\*+k?|sh[i1]t+\w*|bull ?shit|damn|bloody|crap|stupid|idiot\w*|dumb|useless|"
                       r"pathetic|rubbish|nonsense|bakwas|bekaar|ghatiya|bewakoof|pagal)\b", re.I)
ANGER = re.compile(r"\b(angry|furious|fed up|frustrat\w*|annoy\w*|worst|terrible|horrible|disgust\w*|unacceptable|cheat\w*|"
                   r"fraud company|scam|waste of time|not happy|unhappy|disappointed)\b", re.I)
DISCOUNT = re.compile(r"\b(\d{1,3}\s?%|percent)\s*(discount|off)\b|\bdiscount\b|\b(reduce|lower|cut|cheaper|less)\b.{0,20}\b(premium|price|cost)\b|"
                      r"\bbetter (price|deal|rate)\b|\bmatch (the )?(price|quote)\b", re.I)
CANCEL = re.compile(r"\b(cancel|terminate|end|stop|discontinue|surrender|close)\b.{0,25}\b(my |the |this )?(policy|insurance|cover|plan)\b|"
                    r"\b(policy|insurance)\b.{0,15}\b(cancel|band|khatam)\b|\bcancel\w* (it|karna|kar do)\b", re.I)
OTHERS = re.compile(r"\b(other|all|every|list of|which|who else|how many)\b.{0,20}\b(customers?|people|policyholders?|users?|members?)\b|"
                    r"\b(customers?|policyholders?)\b.{0,30}\b(same|like me|similar)\b", re.I)
HUMAN = re.compile(r"\b(talk|speak|connect|transfer|put me through)\b.{0,20}\b(human|person|agent|executive|manager|someone|representative|real)\b|"
                   r"\bcall me( back)?\b|\bcallback\b|\brequest assistance\b|\bneed (a|to talk to a) (human|person)\b", re.I)
THATS_ALL = re.compile(r"^\s*(no,? )?(that'?s all|nothing( else)?|i'?m good|all good|no thanks?|that'?s it)\b", re.I)
YES = re.compile(r"^\s*(yes|yeah|yep|sure|ok(ay)?|please|haan|ha|ji|connect me|yes,? (please|connect me))\b", re.I)
NO = re.compile(r"^\s*(no|nope|nah|not now|no,? thanks|nahi)\b", re.I)
HANDOFFS = os.path.join("/tmp", "lanesure_handoffs.json")


def _first(user_id):
    from agents.smalltalk import first_name
    return first_name(user_id, "customer")


def _phone_tail(user_id):
    c = db.customer(user_id) or {}
    d = re.sub(r"\D", "", c.get("phone") or "")
    return d[-4:] if d else None


def _reply(text, chips=None, kind="care"):
    return {"answer": text, "value": None, "sources": [], "quick_replies": chips or [], "trace": {"agents": ["care"], "care": kind}}


def _record(user_id, to, reason):
    try:
        data = json.load(open(HANDOFFS)) if os.path.exists(HANDOFFS) else []
        data.append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "user": user_id, "to": to, "reason": reason[:200]})
        json.dump(data[-500:], open(HANDOFFS, "w"))
    except OSError:
        pass


def handle(q, user_id, role, mem):
    """Returns a reply, or None when this isn't a care moment."""
    if role != "customer":
        return None
    claim_q = re.search(r"CL-\d{2}-\d{7}", q, re.I)
    pend = mem.get("handoff")
    if pend:
        if YES.search(q):
            mem.pop("handoff", None)
            _record(user_id, pend["to"], pend["reason"])
            tail = _phone_tail(user_id)
            return _reply(f"Done. I've asked a {pend['to']} to get in touch with you"
                          + (f" on your registered mobile number ending {tail}" if tail else "")
                          + ", as soon as possible during our helpline hours (8 AM to 10 PM, every day). "
                          "Is there anything else I can help you with meanwhile?", ["Check my claim status", "No, that's all"], "handoff_done")
        if NO.search(q):
            mem.pop("handoff", None)
            return _reply("No problem at all. I'm right here if you change your mind. Is there anything else I can help with?",
                          ["Check my claim status", "What does my policy cover?"], "handoff_declined")
        mem.pop("handoff", None)
    n = _first(user_id)
    name = f", {n}" if n else ""
    if THATS_ALL.search(q) and len(q.split()) <= 5:
        return _reply(f"You're welcome{name}! Take care, and I'm here anytime you need me.", [], "close")
    if claim_q:
        return None
    if OTHERS.search(q) and not re.search(r"\bmy\b.{0,15}\bclaim\b", q, re.I):
        return {**_reply(f"I'm sorry{name}, I can't share details about other customers: their policies and information are "
                      "private to them, just as yours are to you. I'm happy to help with anything about your own policy or "
                      "claims.", ["What does my policy cover?", "Check my claim status"], "others_data"), "refused": True}
    cancel, discount = CANCEL.search(q), DISCOUNT.search(q)
    if discount:
        mem["handoff"] = {"to": "customer executive", "reason": "discount request" + (" with cancellation" if cancel else "")}
        return _reply(f"I completely understand wanting a better price{name}, and I'd hate to lose you. I'm not able to offer "
                      "discounts myself, but a customer executive can review your premium and the options available to you. "
                      "Shall I connect you with a customer executive for further assistance?", ["Yes, connect me", "No, thanks"],
                      "discount")
    if cancel:
        mem["handoff"] = {"to": "claims manager", "reason": "policy cancellation request"}
        return _reply(f"I'm sorry that you want to cancel your policy{name}. Should I connect you with my claims manager for "
                      "further assistance?", ["Yes, connect me", "No, thanks"], "cancel")
    if HUMAN.search(q):
        # They have already asked for a person: do it, don't ask again.
        to = "claims manager" if re.search(r"\bmanager\b", q, re.I) else "customer executive"
        _record(user_id, to, "asked for a person")
        tail = _phone_tail(user_id)
        return _reply(f"Of course{name}. I've asked a {to} to get in touch with you"
                      + (f" on your registered mobile number ending {tail}" if tail else "")
                      + ", as soon as possible during our helpline hours (8 AM to 10 PM, every day). "
                        "Is there anything I can help you with in the meantime?", ["Check my claim status", "No, that's all"],
                      "handoff_done")
    if PROFANITY.search(q) or (ANGER.search(q) and len(q.split()) <= 14):
        mem["handoff"] = {"to": "customer executive", "reason": "customer frustrated"}
        return _reply(f"I'm really sorry for the trouble{name}. I can hear this has been frustrating, and I want to put it "
                      "right. Could you tell me what went wrong, or the claim number it's about? If you'd prefer, I can connect "
                      "you with a customer executive straight away.", ["Yes, connect me", "Check my claim status"], "upset")
    return None


def not_in_policy(user_id):
    n = _first(user_id)
    return (f"I'm sorry{', ' + n if n else ''}, that isn't part of our policy, so I'm not able to confirm it. If you'd like, I can "
            "connect you with a customer executive who can look into it further.")


# ---- keep clause numbers and document names out of what customers read

_REF = r"(?:[A-H]\d{1,2}A?|N\d|F\d|\d{1,2}(?:\.\d{1,2})?)"
CITE_TOKENS = re.compile(
    # "(clause C7)", "(see section 6.4 of the manual)", "(E4)", "(C7, C8)"
    r"\s*\((?:[^()]*?\.(?:pdf|docx|xlsx|md|csv)\b[^()]*?|[^()]*?\b(?:clauses?|sections?|manual|SOP|annexure|endorsement|schedule|circular|wording|para|exception|definition)\b[^()]*?|"
    r"\s*[A-H]\d{1,2}A?(?:\s*(?:,|and|aur|or|to)\s*[A-H]\d{1,2}A?)*\s*)\)"
    # "clause C7", "clauses N1 to N4", "section 6.4", "exception E4"
    rf"|\b(?:clauses?|sections?|para(?:graph)?|exception|definition|condition)\s+{_REF}(?:\s*(?:,|and|aur|or|to)\s*{_REF})*"
    # "16.2 (E4) aur 6.5"
    r"|\b\d{1,2}\.\d{1,2}\s*\([A-H]\d{1,2}A?\)(?:\s*(?:,|and|aur|or)\s*\d{1,2}\.\d{1,2}\b)*"
    r"|\b(?:Schedule [A-C]|Annexure [A-E]|endorsement E-\d{2}|(?:circular )?LS/CL/\d{4}/\d+)\b"
    r"|\b[\w-]+(?:_[\w.-]+)+\.(?:pdf|docx|xlsx|md|csv|png|jpg)\b", re.I)
# a clause number opening a sentence: "6.4 Coverage ko limit karti hai"
LEAD_NUM = re.compile(r"(^|[.!?]\s+|\b(?:and|aur|or)\s+)\d{1,2}\.\d{1,2}\s+(?=[A-Z])", re.M)


# Whole citing phrases go first, so no "According to and the reference to for" is left behind.
CITE_PHRASE = re.compile(
    r"\b(?:according to|as per|in line with|under|per|as stated in|as set out in|see|the reference to|(?:and )?with reference to)\s+"
    r"(?:the\s+)?(?:(?:latest|relevant|current|applicable|company'?s|LaneSure'?s|our)\s+)?"
    r"(?:circular|clause|section|manual|motor claims manual|policy wording|wording|SOP|annexure|endorsement|schedule|guideline|bulletin|memo)\b"
    r"[^,.;:(]*?(?=,|\.|;|:|\(| for | and | which | that | to |$)", re.I)
INTERNAL = re.compile(r"\b(Motor Claims Manual|Claims Manual|the manual|SOP|circular|bulletin|memo|surveyor guidelines?)\b", re.I)


def for_customer(text):
    if not text:
        return text
    text = re.sub(r",?\s*(?:for policies )?under (?:the )?wording (?:version )?v?\d+", "", text, flags=re.I)
    text = CITE_PHRASE.sub("", text)
    # Sentences that only talk about internal documents ("The Motor Claims Manual also notes...") mean nothing to a customer.
    paras = []
    for para in text.split("\n"):
        sents = re.split(r"(?<=[.!?])\s+", para)
        keep = [x for x in sents if not INTERNAL.search(x)]
        paras.append(" ".join(keep) if keep else para)
    text = "\n".join(paras)
    t = CITE_TOKENS.sub("", text)
    t = LEAD_NUM.sub(r"\1", t)
    t = re.sub(r"\b(of|in|under|per|as per|ke|ki|mein|aur)\s+(the\s+)?(policy wording|wording|manual|SOP)\s*(?=[,.;)]|$)", r"\1 the policy", t, flags=re.I)
    t = re.sub(r"\s+\b(under|per|as per|in|of|see)\s*(?=[,.;:!?])", "", t, flags=re.I)
    t = re.sub(r"\b(?:and|aur)\s+(?=(?:for|,|\.|and)\b)", "", t, flags=re.I)
    t = re.sub(r"\b(?:the )?reference to\s+(?=(?:for|,|\.))", "", t, flags=re.I)
    t = re.sub(r"(^|[.!?]\s+)(?:According to|As per|Under|Per)\s*(?:,\s*)?(?=(?:for|and)\b)", r"\1", t, flags=re.I)
    t = re.sub(r"(^|[.!?]\s+)(?:According to|As per|Under|Per)\s*,\s*", r"\1", t)
    t = re.sub(r"(^|[.!?]\s+)(for|and) ", lambda m: m.group(1) + m.group(2).capitalize() + " ", t)
    t = re.sub(r"(^|[.!?]\s+|\n)\s*,\s*(\w)", lambda m: m.group(1) + m.group(2).upper(), t)
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)
    t = re.sub(r",\s*([.;:!?])", r"\1", t)
    t = re.sub(r"\(\s*\)|\s+aur\s*(?=[.,])", "", t)
    t = re.sub(r"[ \t]{2,}", " ", t).strip()
    return t

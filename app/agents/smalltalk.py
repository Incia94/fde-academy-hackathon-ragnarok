"""Conversational replies for greetings, thanks, 'who are you', 'what can you do' and goodbyes: warm, short, by name,
and never a 'no clause found'. Only fires when the message is small talk and nothing more; "Hi, what's my claim
status?" goes on to the claims agents."""
import re

from services import database as db

GREETING = r"(hi+|hello+|hey+|hiya|namaste|namaskar|namaskaram|vanakkam|sat sri akal|good (morning|afternoon|evening|day))"
THANKS = r"(thanks?( you)?( so much| a lot)?|thank u|ty|dhanyavaa?d|shukriya|much appreciated)"
BYE = r"(bye+|good ?bye|see you|that'?s all|nothing else|tata|alvida)"
HOW = r"(how are you( doing)?|how'?s it going|what'?s up|kaise ho|kya haal hai)"
WHO = r"(who are you|what are you|what is your name|are you (a )?(bot|human|ai))"
WHAT = r"(what can you do|how can you help|help( me)?|what do you do|what can i ask)"
FILLER = r"(ok(ay)?|cool|great|nice|fine|sure|alright|yes|no|hmm+|lovely|awesome|perfect)"

PARTS = {"greet": GREETING, "thanks": THANKS, "bye": BYE, "how": HOW, "who": WHO, "what": WHAT, "filler": FILLER}


def first_name(user_id, role):
    if role == "customer":
        c = db.customer(user_id)
        if not c:
            from services import alerts
            c = alerts._signup_profile(user_id)
        name = (c or {}).get("full_name") or ""
    else:
        name = (db.staff(user_id) or {}).get("full_name") or ""
    return name.split()[0] if name else ""


def classify(q):
    """Returns the kinds of small talk in the message, or None when there is real content left over."""
    t = re.sub(r"[^\w\s']", " ", q.lower()).strip()
    kinds = []
    for kind, rx in PARTS.items():
        if re.search(r"\b" + rx + r"\b", t):
            kinds.append(kind)
            t = re.sub(r"\b" + rx + r"\b", " ", t)
    rest = [w for w in t.split() if w not in {"there", "buddy", "lanesure", "ai", "bot", "again", "very", "much", "and", "so",
                                              "you", "too", "please", "dear", "sir", "madam", "ji", "the", "a", "i", "am", "to",
                                              "for", "your", "my", "me", "is", "it", "all", "with", "today", "now"}]
    if kinds and len(rest) <= 1:
        return kinds
    return None


def reply(kinds, user_id, role):
    n = first_name(user_id, role)
    hi = f"Hello {n}" if n else "Hello"
    staff = role != "customer"
    can = ("check a claim's status or payable amount, approval authority, garage status, survey and intimation rules, "
           "and read scans, letters and recordings on the claim file" if staff else
           "check your claim status, explain what your policy covers, work out what a claim could pay, tell you which "
           "documents you need, and look at a photo of damage")
    if "bye" in kinds:
        text = f"It was lovely speaking with you{', ' + n if n else ''}. Drive safe, and I'm here whenever you need me."
    elif "thanks" in kinds:
        text = f"You're very welcome{', ' + n if n else ''}! Is there anything else I can help you with?"
    elif "who" in kinds:
        text = (f"I'm LaneSure AI, your motor insurance buddy. I can {can}. You can type or speak in your own language, "
                f"and I'll answer from LaneSure's own policy documents.")
    elif "what" in kinds:
        text = f"Happy to help! I can {can}. What would you like to start with?"
    elif "how" in kinds:
        text = f"{hi}, I'm doing well, thank you for asking! How can I help you today?"
    elif "greet" in kinds:
        text = f"{hi}! How can I help you today?"
    else:
        text = "Got it. What would you like to do next?"
    chips = [] if "bye" in kinds else ["Check my claim status", "What does my policy cover?"] if role == "customer" else []
    return {"answer": text, "value": None, "sources": [], "quick_replies": chips, "trace": {"agents": ["conversation"], "smalltalk": kinds}}

"""A customer whose car is in a flood: safety first, then a plain answer from LaneSure's own rules. Flood is an insured
peril (clause C1); engine damage from water needs Engine Protect (exception E4); the report-by time (F1, or a regional
relief circular such as LS/CL/2026/41 for Pune, Kolhapur and Satara); flood claims always get a physical survey; towing."""
import re

from agents.calculation_agent import wording_for_start
from services import database as db

FLOOD = re.compile(r"\b(flood\w*|waterlog\w*|water-?logg\w*|inundat\w*|submerged|under water|in (deep )?water|"
                   r"paani (mein|me)|baadh|heavy rain\w*)\b", re.I)
ASK = re.compile(r"\b(claim|cover\w*|insur\w*|pay|paid|compensat\w*|what (do|should) i do|help|milega|hoga)\b", re.I)


def wants(q, role):
    # Anything naming a specific claim, policy, vehicle or person goes through the normal route and its access checks.
    specific = re.search(r"CL-\d{2}-\d{7}|LS-PC-\d{2}-\d{6}|\b[A-Z]{2}[\s-]?\d{1,2}[\s-]?[A-Z]{1,3}[\s-]?\d{4}\b|\d{6,}|\b(CU|NC)-\d+|"
                         r"\b(his|her|their|neighbou?r|friend|brother|sister|someone else)\b", q, re.I)
    return role == "customer" and FLOOD.search(q) and ASK.search(q) and not specific \
        and not re.search(r"\b(cap|limit|how much|maximum|max)\b", q, re.I)


def answer(kb, user_id):
    R = kb.rules
    pols = db.customer_policies(user_id) or []
    pol = pols[0] if pols else None
    w = wording_for_start(R, pol["start_date"]) if pol else None
    ep = bool(pol) and "EP" in (pol.get("addons") or "").split(",")
    cust = db.customer(user_id) or {}
    from agents.smalltalk import first_name
    n = first_name(user_id, "customer")
    srcs = []
    lines = [f"I'm sorry{', ' + n if n else ''}, that's stressful. **Yes, flood damage to your car is covered** under your "
             "policy's own-damage cover.", "",
             "**First, stay safe:** if you're in or near the car, move to higher ground, and don't try to drive through the water."]
    if w:
        srcs.append(f"{w['file']}, clause C1")
    lines += ["", "**Please don't try to start the engine.** If water gets into the engine because it is started or driven "
              "in water, that engine damage is covered only with the Engine Protect add-on, "
              + ("which you have." if ep else "which your policy doesn't have.") + " Have the car towed to a garage instead."]
    if w:
        srcs.append(f"{w['file']}, clause E4")
    if w and w.get("intimation"):
        lim = f"{w['intimation']['n']} {w['intimation']['unit']}"
        lines += ["", f"**Report it within {lim}** of the damage, through the LaneSure app or the helpline (8 AM to 10 PM, "
                      "every day)."]
        srcs.append(f"{w['file']}, clause F1")
        regions = (R.get("manual") or {}).get("regions", {})
        if cust.get("city") in regions.get("West-3", []):
            lines.append(f"If your car was damaged in the heavy rain in {cust['city']} between 20 and 30 November 2026, "
                         "you have 30 days from the damage to report it.")
            srcs.append("Circular_LS-CL-2026-41_scanned.pdf, para 1 and 2")
    from agents.policy_agent import towing
    t = towing(R, "towing", city=cust.get("city")) if cust.get("city") else None
    tow = f" LaneSure reimburses towing up to ₹{t['value']:,}; keep the towing bill." if t else ""
    if t:
        srcs += t["sources"]
    lines += ["", "A surveyor will inspect the car in person (flood claims always get a physical survey). Photos of the water "
                  "level on the car and inside the cabin help." + tow]
    srcs.append("Circular_LS-CL-2026-33_scanned.pdf, para 2")
    lines += ["", "I can walk you through it step by step and prepare the claim for you."]
    return {"answer": "\n".join(lines), "value": None, "sources": [s for s in srcs if s] + (["database: policies"] if pol else []),
            "quick_replies": ["Accident assistance", "Connect me to a customer executive"],
            "trace": {"agents": ["flood"]}}

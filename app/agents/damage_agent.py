"""Damage questions ("my bumper came loose, am I covered?"). Without a photo the assistant asks for one. With a photo,
a vision model lists the visible damaged parts, and the policy rules give an indicative view: what the policy covers,
the depreciation that would apply to each part, and what happens next. It is never a damage assessment or approval:
the surveyor's assessment decides (Manual 4.1, 4.4)."""
import re

from agents import policy_agent as pa
from agents.calculation_agent import GROUP_LABEL, completed_months, schedule_for_start, wording_for_start
from services import database as db

DAMAGE = re.compile(r"\b(hit|bump(ed)?|crash(ed)?|collid\w*|accident|dent(ed)?|scratch\w*|crack\w*|broke\w*|broken|"
                    r"smash\w*|loose|damage\w*|flood\w*|water|fell|fallen|rear-?ended|tree|pothole)\b", re.I)
COVER = re.compile(r"\b(cover\w*|insur\w*|claim|pay|paid|eligible|get money|reimburs\w*|compensat\w*)\b", re.I)

ASK_PHOTO = "I am not sure about this, can you upload a picture of the damage? I will assess it further."


PHYSICAL = re.compile(r"\b(hit|bump(ed)?|crash(ed)?|dent(ed)?|scratch\w*|crack\w*|broke\w*|broken|smash\w*|loose|"
                      r"damaged|fell|fallen|rear-?ended|came off|falling off|shattered|bent|flooded|submerged)\b", re.I)
FIRST_PERSON = re.compile(r"\b(my|i|i'm|we|our|mera|mere|meri|mujhe)\b", re.I)
RULE_Q = re.compile(r"\b(tow\w*|flatbed|limit|maximum|most|deductible|depreciation rate|how many days|how soon|authority|"
                    r"approve|garage g-\d+)\b", re.I)


def is_damage_question(q):
    """A person describing damage to their own car and asking about cover, not a question about a rule."""
    if re.search(r"CL-\d{2}-\d{7}", q, re.I) or RULE_Q.search(q):
        return False
    part, _ = pa.material_in(q)
    mentions_car = part or re.search(r"\b(car|vehicle|gaadi|gadi)\b", q, re.I)
    return bool(PHYSICAL.search(q) and COVER.search(q) and FIRST_PERSON.search(q) and mentions_car)


def active_policy(user_id, role):
    if role != "customer":
        return None
    own = [p for p in db.customer_policies(user_id) if p["start_date"] <= pa.today() <= p["end_date"]]
    return own[0] if own else None


def assess(R, q, user_id, role, photos):
    analyses = [p.get("vision") for p in photos if p.get("vision")]
    if not photos:
        return {"answer": ASK_PHOTO, "value": None, "sources": [], "trace": {"agents": ["damage"], "needs": "photo"}}
    if not analyses:
        return {"answer": "Thanks for the photo. I can't analyse images automatically in this deployment, so I can't say "
                          "which parts are affected. Please report the claim through the app or helpline, and a LaneSure "
                          "surveyor will inspect the damage and confirm what is payable.",
                "value": None, "sources": [], "trace": {"agents": ["damage"], "vision": "not configured"}}
    a = analyses[0]
    if a.get("kind") != "vehicle_damage" or not a.get("parts"):
        return {"answer": "I couldn't see vehicle damage clearly in that picture. Could you upload a closer photo of the "
                          "damaged area, in good light, with the registration plate visible in at least one photo?",
                "value": None, "sources": ["16_Motor_Claims_Manual_2026.pdf, section 4.5"], "trace": {"agents": ["damage"], "vision": a.get("_model")}}
    pol = active_policy(user_id, role)
    start = pol["start_date"] if pol else pa.today()
    w = wording_for_start(R, start)
    schedule, bands, sfile, slabel = schedule_for_start(R, start)
    addons = {x.strip().upper() for x in ((pol or {}).get("addons") or "").split(",") if x.strip()}
    age = completed_months(pol["registration_date"], pa.today()) if pol else None
    lines, srcs = [], [f"{w['file']}, clause C1", f"{w['file']}, clause C3", f"{sfile}, {slabel}"]
    for part in a["parts"][:6]:
        group, _ = pa.material_in(part.get("part", ""))
        dmg = part.get("damage") or "damaged"
        if not group:
            lines.append(f"{part.get('part', 'a part')} ({dmg}): the surveyor will decide its material group and rate")
            continue
        if group == "metal":
            if age is not None:
                rate = next((pct for up, pct, _ in bands if up is None or age <= up), None)
                rtxt = f"{rate}% depreciation if replaced (metal, car about {age} months old)"
            else:
                rtxt = "depreciation by the car's age if replaced (metal)"
        else:
            rate = schedule.get(group, (None,))[0]
            rtxt = f"{rate}% depreciation if replaced ({GROUP_LABEL.get(group, group)})" if rate is not None else "rate set by the surveyor"
        if "ZD" in addons and group not in set((R.get("addon") or {}).get("zd_excluded_groups") or []):
            rtxt += ", but your Nil Depreciation add-on removes it for the first two claims in the policy year"
        lines.append(f"{part['part']} ({dmg}): {rtxt}")
    lim = w.get("intimation") or {"n": 48, "unit": "hours"}
    ans = ("From the photo, this looks like accidental damage from an external cause, which own-damage cover includes. "
           "What I can see: " + "; ".join(lines) + ". Labour is paid in full without depreciation, and the compulsory "
           "deductible" + (" and your voluntary deductible" if pol and pol.get("voluntary_deductible") else "") +
           f" come off the total. Please report the claim within {lim['n']} {lim['unit']} of the accident. "
           "This is an indicative view from a photo, not an assessment or an approval: a LaneSure surveyor will inspect "
           "the car and the final amount follows the survey.")
    if "ZD" in addons:
        srcs.append("03_Addon_Covers_Wording.pdf, clauses N1 to N3")
    srcs += [f"{w['file']}, clause F1", "16_Motor_Claims_Manual_2026.pdf, section 4.1"]
    if pol:
        srcs.append("database: policies")
    return {"answer": ans, "value": None, "sources": srcs,
            "trace": {"agents": ["damage", "multimodal", "policy"], "vision": a.get("_model"), "photo_parts": a.get("parts"),
                      "policy_version": w["version"]}}

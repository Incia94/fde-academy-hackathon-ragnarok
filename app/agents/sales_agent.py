"""Buy-car-insurance conversation: a short guided flow with quick-reply buttons. It explains LaneSure's cover from its
own documents (NCB from Schedule C, add-on eligibility from the add-on wording), collects what an advisor needs, and
records a lead. It never quotes a premium: the claims desk does not quote premiums (SOP section 8), and the data room
holds no rating tables, so the advisor gives the exact price."""
import datetime as dt
import json
import os
import re
import time

import config
from agents.calculation_agent import wording_for_start
from services import database as db

START = re.compile(r"\b(buy|purchase|get|take|need|want|looking for|new)\b.{0,40}\b(car |motor |vehicle )?(insurance|policy|cover|insure)\b|"
                   r"\binsure (my|a|the) (car|vehicle)\b|\bcar insurance\b.{0,20}\b(buy|quote|price|cost)\b|"
                   r"\b(insurance|policy) (lena|chahiye|leni)\b", re.I)
MAKES = ["Maruti Suzuki", "Maruti", "Hyundai", "Tata", "Mahindra", "Honda", "Toyota", "Kia", "MG", "Skoda", "Volkswagen",
         "Renault", "Nissan", "Citroen", "Jeep", "BYD", "Mercedes", "BMW", "Audi"]
REG = re.compile(r"\b([A-Z]{2})[\s\-]?(\d{1,2})[\s\-]?([A-Z]{1,3})[\s\-]?(\d{4})\b", re.I)
EXIT = re.compile(r"\b(cancel|stop|exit|quit|never ?mind|something else|start over)\b", re.I)
LEADS = os.path.join("/tmp", "lanesure_leads.json")


def wants_to_buy(q):
    """Someone who wants a new policy, not someone describing damage ("my car was hit... can I get cover?")."""
    from agents.damage_agent import PHYSICAL, is_damage_question
    if is_damage_question(q) or PHYSICAL.search(q) or re.search(r"CL-\d{2}-\d{7}|\bclaim\b", q, re.I):
        return False
    return bool(START.search(q))


def _ncb_table(kb):
    rt = next(iter(kb.find("rate_table")), None)
    rows = (kb.parsed[rt.name].extra.get("sheets", {}).get("NCB", {}).get("rows", []) if rt else [])
    table = {}
    for r in rows:
        if isinstance(r[0], (int, float)) and isinstance(r[1], str) and "%" in r[1]:
            table[int(r[0])] = int(r[1].strip("%"))
    return table, (rt.name if rt else None)


def _cities():
    return sorted({r["city"] for r in db.q("SELECT DISTINCT city FROM garages")} | {"Kolkata", "Thane", "Gurugram", "Noida"})


def _flood_city(kb, city):
    if db.one("SELECT 1 FROM claims WHERE cause LIKE 'flood%' AND loss_city = ? LIMIT 1", city):
        return True
    return any(city in " ".join(c.get("paras", {}).values()) and re.search(r"rain|flood", c.get("subject") or "", re.I)
               for c in kb.rules.get("circulars", []))


def _reply(text, chips=None, sources=None, done=False):
    return {"answer": text, "value": None, "sources": sources or [], "quick_replies": chips or [],
            "trace": {"agents": ["sales"], "flow": "buy_insurance", "flow_done": done}}


def start(mem):
    mem["flow"] = {"name": "buy", "step": "car_type", "data": {}}
    return _reply("We can certainly help you get your car insured with LaneSure in just a few minutes.\n\nAre you looking to "
                  "insure a brand new car or an existing one you already own?", ["Brand new car", "Car I already own"])


def step(kb, q, mem, user_id):
    f = mem.get("flow") or {}
    d, s = f.setdefault("data", {}), f.get("step")
    t = q.strip()
    if EXIT.search(t):
        mem.pop("flow", None)
        return _reply("No problem, I've stopped that. What else can I help you with?", ["Check my claim status", "What does my policy cover?"], done=True)
    if s == "car_type":
        if re.search(r"\bnew\b|brand|showroom|naya|nayi|delivery", t, re.I):
            d["type"] = "new"
        elif re.search(r"own|existing|old|already|purana|renew|current|used|second", t, re.I):
            d["type"] = "existing"
        else:
            return _reply("Just to check: is it a brand new car, or a car you already own?", ["Brand new car", "Car I already own"])
        f["step"] = "make"
        return _reply("Great choice! Which car is it? Tell me the make and model, for example \"Hyundai Creta\" or "
                      "\"Maruti Suzuki Baleno\".", ["Maruti Suzuki Swift", "Hyundai Creta", "Tata Nexon", "Mahindra XUV700"])
    if s == "make":
        make = next((m for m in MAKES if re.search(r"\b" + re.escape(m) + r"\b", t, re.I)), None)
        d["car"] = t[:60] if len(t) >= 3 else None
        if not d["car"]:
            return _reply("Could you tell me the car's make and model?", ["Maruti Suzuki Swift", "Hyundai Creta", "Tata Nexon"])
        d["make"] = make
        f["step"] = "city"
        return _reply(f"Lovely, a {d['car']}. Which city will the car be registered and mostly driven in?",
                      ["Mumbai", "Pune", "Bengaluru", "Delhi", "Chennai", "Hyderabad"])
    if s == "city":
        city = next((c for c in _cities() if re.search(r"\b" + re.escape(c) + r"\b", t, re.I)), t.title()[:40])
        d["city"] = city
        if d.get("type") == "new":
            return finish(kb, mem, user_id)
        f["step"] = "reg"
        return _reply(f"Thanks! What's the car's registration number (for example MH12AB1234)? It helps us fetch the car's "
                      f"details. You can say \"skip\" if you don't have it handy.", ["Skip"])
    if s == "reg":
        m = REG.search(t)
        if m:
            d["reg"] = "".join(m.groups()).upper()
        elif not re.search(r"skip|later|don'?t|no", t, re.I):
            return _reply("That doesn't look like a registration number. It's usually like MH12AB1234. Or say \"skip\".", ["Skip"])
        f["step"] = "year"
        return _reply("When was the car first registered (the year)?", [str(y) for y in range(config.TODAY.year, config.TODAY.year - 6, -1)] + ["Older"])
    if s == "year":
        y = re.search(r"\b(19|20)\d{2}\b", t)
        if y:
            d["year"] = int(y.group())
        elif re.search(r"older", t, re.I):
            d["year"] = config.TODAY.year - 7
        else:
            return _reply("Which year was it first registered? For example 2022.", [str(y) for y in range(config.TODAY.year, config.TODAY.year - 6, -1)])
        f["step"] = "claims"
        return _reply("Did you make a claim on the car's insurance in the last policy year?", ["No claims", "Yes, I made a claim"])
    if s == "claims":
        if re.search(r"\byes|haan|ha\b|made a claim|claimed", t, re.I) and not re.search(r"\bno\b", t, re.I):
            d["claim_free_years"] = 0
            return finish(kb, mem, user_id)
        if re.search(r"\bno\b|none|nahi|never|no claims", t, re.I):
            f["step"] = "years"
            return _reply("Brilliant, that means a No Claim Bonus! For how many years in a row has the car been claim-free?",
                          ["1 year", "2 years", "3 years", "4 years", "5 or more"])
        return _reply("Did you make a claim in the last policy year?", ["No claims", "Yes, I made a claim"])
    if s == "years":
        n = re.search(r"\d+", t)
        d["claim_free_years"] = min(5, int(n.group())) if n else 1
        return finish(kb, mem, user_id)
    mem.pop("flow", None)
    return None


def finish(kb, mem, user_id):
    d = mem["flow"]["data"]
    mem.pop("flow", None)
    w = wording_for_start(kb.rules, config.TODAY.isoformat())
    addon = kb.rules.get("addon") or {}
    max_age = addon.get("zd_max_age_years") or 5
    ncb_tab, rt_file = _ncb_table(kb)
    lines, srcs = [], [f"{w['file']}, Part C (own damage) and clause C1"]
    lines.append(f"Your {d.get('car', 'car')} would be covered on LaneSure's Private Car Package Policy (wording version "
                 f"{w['version'].lstrip('v')}): own damage from accidents, fire, flood, storm, theft-related damage and "
                 f"transit, plus third-party liability as the law requires.")
    age_years = 0 if d.get("type") == "new" else max(0, config.TODAY.year - d.get("year", config.TODAY.year))
    recs = []
    if age_years <= max_age:
        recs.append("Nil Depreciation, so replaced parts are paid without wear-and-tear deductions (except tyres and batteries) for two claims a year")
        srcs.append(f"{addon.get('file', '03_Addon_Covers_Wording.pdf')}, clauses N1 to N4")
    else:
        lines.append(f"Nil Depreciation is only available for cars up to {max_age} years old, so it wouldn't apply to this car.")
        srcs.append(f"{addon.get('file', '03_Addon_Covers_Wording.pdf')}, clause N4")
    if d.get("city") and _flood_city(kb, d["city"]):
        recs.append(f"Engine Protect, because {d['city']} sees heavy rain and waterlogging, and water damage to the engine is otherwise excluded")
        srcs.append(f"{w['file']}, exception E4")
    recs.append("Consumables, which pays for engine oil, coolant, nuts and clips used in repairs"
                + (f" (up to ₹{w['consumables_cap']:,} a claim)" if w.get("consumables_cap") else ""))
    lines.append("Add-ons I'd suggest: " + "; ".join(recs) + ".")
    if d.get("type") == "existing":
        n = d.get("claim_free_years", 0)
        if n and ncb_tab:
            pct = ncb_tab.get(min(n, max(ncb_tab)), 0)
            lines.append(f"With {n} claim-free year{'s' if n > 1 else ''}, you'd get a No Claim Bonus of {pct}% off the own-damage "
                         f"premium. It belongs to you, not the car, so it moves with you to a new car too.")
            srcs.append(f"{rt_file}, sheet NCB" if rt_file else f"{w['file']}, Schedule C")
        elif d.get("claim_free_years") == 0:
            lines.append("As a claim was made last year, there's no No Claim Bonus this time; it builds up again from your next claim-free year.")
        srcs.append(f"{w['file']}, clauses G1 to G3")
        lines.append("Please keep ready: the registration certificate (RC), your previous policy (for the No Claim Bonus) and your driving licence.")
    else:
        lines.append("For a new car, cover can start from the delivery date; keep the invoice and the dealer's details handy.")
    lead = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "user": user_id, **{k: v for k, v in d.items()}}
    try:
        leads = json.load(open(LEADS)) if os.path.exists(LEADS) else []
        leads.append(lead)
        json.dump(leads[-500:], open(LEADS, "w"))
    except OSError:
        pass
    lines.append("I've passed these details to a LaneSure advisor, who will share your exact premium and help you complete "
                 "the purchase, usually within minutes. (In this demo, no purchase is made.)")
    return _reply("\n\n".join(lines), ["What does Nil Depreciation cover?", "What is Engine Protect?", "How does the No Claim Bonus work?"],
                  list(dict.fromkeys(srcs)), done=True)

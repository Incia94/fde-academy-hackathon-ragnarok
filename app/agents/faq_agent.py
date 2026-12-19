"""Common customer questions, answered from the policy wording that actually governs the asker's policy, and claims
quoted from an FAQ page checked against it. LaneSure's FAQ pages are simplified (08_Customer_FAQ.md) or archived
(08_Customer_FAQ_2025.md) and never decide anything: where they disagree with the wording, the wording wins and the answer
says so plainly.

Topics: how soon to report a claim (clause F1), consumables (C4, C4A and add-on clauses K1, K2), and whether Zero/Nil
Depreciation covers tyres (add-on clause N2 and Schedule A)."""
import re

from agents.calculation_agent import inr, wording_for_start
from agents import policy_agent as pa
from services import database as db

QUOTES_FAQ = re.compile(r"\b(faq|website|web ?site|brochure|online page|leaflet|i (read|heard|saw)|it says|says that|"
                        r"you (said|say)|according to (your|the|lanesure'?s?) (faq|site|website|page))\b", re.I)
REPORT = re.compile(r"(how soon|how (many|much) (days|hours|time)|how long|deadline|time limit|within \d+|by when)\b.{0,40}\b"
                    r"(report|intimat|notify|inform|tell)|\b(report|intimat)\w*\b.{0,30}\bwithin\b|"
                    r"\b(report|intimat)\w* (an? )?(accident|claim)\b.{0,20}\b(\d+ (days?|hours?)|how soon|when)", re.I)
CONSUMABLES = re.compile(r"\bconsumables?\b|engine oil|nuts and bolts|coolant", re.I)
TYRES = re.compile(r"\btyres?\b|\btires?\b", re.I)
ZERO_DEP = re.compile(r"zero dep\w*|nil dep\w*|\bzd\b|depreciation cover", re.I)
FAQ_FILES = "08_Customer_FAQ_2025.md (archived, 2025)", "08_Customer_FAQ.md (simplified customer page)"


def _policy(user_id, role):
    if role != "customer" or not user_id:
        return None
    t = str(pa.today())
    pols = db.customer_policies(user_id) or []
    live = [p for p in pols if p["start_date"] <= t <= p["end_date"]]
    return (live or [None])[0]


def topic(q):
    if re.search(r"\bsettle\w*|\bpayment\b", q, re.I):
        return None
    if TYRES.search(q) and (ZERO_DEP.search(q) or re.search(r"depreciat", q, re.I)):
        return "tyres"
    if CONSUMABLES.search(q) and not re.search(r"₹|rs\.?\s?\d|\d{4,}", q, re.I):
        return "consumables"
    if REPORT.search(q) or (QUOTES_FAQ.search(q) and re.search(r"\b\d+\s*(days?|hours?)\b", q) and re.search(r"report|claim|accident", q, re.I)):
        return "report"
    return None


def answer(kb, q, user_id, role):
    t = topic(q)
    if not t:
        return None
    if t == "tyres" and not QUOTES_FAQ.search(q):
        return None  # the depreciation route already answers the plain question well
    R = kb.rules
    pol = _policy(user_id, role)
    w = wording_for_start(R, pol["start_date"]) if pol else pa.current_wording(R)
    quoting = bool(QUOTES_FAQ.search(q))
    yours = "your policy" if pol else "LaneSure's current policy wording"
    srcs, wrong = [], False

    if t == "report":
        n, unit = w["intimation"]["n"], w["intimation"]["unit"]
        said = re.search(r"\b(\d+)\s*(days?|hours?)\b", q, re.I)
        wrong = bool(said) and not (int(said.group(1)) == n and said.group(2).lower().startswith(unit[:3]))
        core = (f"Please report a claim within {n} {unit} of the accident, through the LaneSure app, the helpline "
                f"(8 AM to 10 PM, every day) or the claims email. That's the rule in {yours}"
                + (f" ({pol['policy_no']})" if pol else "") + ". If you report later, a Claims Manager reviews it and "
                "may accept a good reason; being late doesn't by itself reduce what's paid.")
        srcs = [f"{w['file']}, clause F1"] + ([f"{w['file']}, clause A2", "database: policies"] if pol else [])
        value = f"{n} {unit}"
    elif t == "consumables":
        cap = w.get("consumables_cap")
        has = bool(pol) and "CON" in (pol.get("addons") or "").split(",")
        wrong = bool(re.search(r"always|in full|no limit|fully|everything", q, re.I)) and (cap is not None or not has)
        limit = (f"up to ₹{inr(cap)} per claim, and anything above that is "
                 + ("yours to pay" if role == "customer" else "borne by the policyholder")) if cap else "in full"
        if pol:
            core = (("You have the Consumables add-on, so consumables used in an admissible repair (engine oil, coolant, "
                     f"nuts and bolts and the like) are paid {limit}.") if has else
                    ("Consumables (engine oil, coolant, nuts and bolts and the like) aren't paid under the basic own-damage "
                     f"cover. They're paid only with the Consumables add-on, which your policy doesn't have; with it, "
                     f"they'd be paid {limit} under your policy's terms."))
        else:
            core = ("Consumables aren't paid under the basic own-damage cover; only with the Consumables add-on. Under the "
                    f"current wording (version {w['version'].lstrip('v')}) the add-on pays them {limit}. Policies on "
                    "earlier wordings pay them in full under the add-on.")
        srcs = [f"{w['file']}, clause C4", f"{w['file']}, clause C4A", "03_Addon_Covers_Wording.pdf, clause K2"] + (["database: policies"] if pol else [])
        value = f"₹{inr(cap)}" if cap else ("in full" if (has or not pol) else "not covered")
    else:  # tyres under Zero/Nil Depreciation, quoted from an FAQ
        r = pa.depreciation(R, "tyre depreciation with nil dep")
        wrong = bool(re.search(r"fully|covered|yes|no deduction", q, re.I))
        core = ("Zero (Nil) Depreciation doesn't cover tyres, tubes and batteries: they're still depreciated at the normal "
                "rate" + (f" ({r['value']})" if r and r.get("value") else "") + ". It covers depreciation on other replaced "
                "parts, for the first two own-damage claims in a policy year.")
        srcs = ["03_Addon_Covers_Wording.pdf, clause N2", "03_Addon_Covers_Wording.pdf, clause N3"] + ((r or {}).get("sources", [])[1:2])
        value = "no"
    if quoting:
        lead = ("Not quite. That FAQ answer is out of date (the 2025 FAQ page has been archived), and FAQ pages never "
                "override the policy wording. " if wrong else
                "Here's what applies now (FAQ pages are only summaries; the policy wording decides). ")
        srcs.append(FAQ_FILES[0] + " (not relied on)")
    else:
        lead = ""
    return {"answer": lead + core, "value": ("no" if (quoting and wrong) else value), "sources": srcs,
            "trace": {"agents": ["faq"], "faq_topic": t, "faq_contradicted": wrong}}

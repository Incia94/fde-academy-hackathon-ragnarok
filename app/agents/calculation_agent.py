"""Deterministic claim arithmetic, in Decimal. The order of operations is clause C8 of the governing wording; the
rates come from the rule base extracted from that wording's schedules. No language model ever touches a number."""
import datetime as dt
import re
from decimal import ROUND_HALF_UP, Decimal

import config
from services import database as db

MATERIAL_GROUP = {"metal": "metal", "plastic": "plastic", "rubber": "plastic", "nylon": "plastic", "fibreglass": "fibreglass",
                  "fiberglass": "fibreglass", "glass": "glass", "tyre": "tyre_battery", "tube": "tyre_battery",
                  "battery": "tyre_battery", "consumable": "consumable"}

GROUP_LABEL = {"plastic": "rubber, nylon and plastic parts", "tyre_battery": "tyres, tubes and batteries",
               "fibreglass": "fibreglass components", "glass": "parts made of glass", "metal": "metal parts"}


def inr(x):
    """Indian digit grouping: 274000 -> 2,74,000."""
    n = int(round(float(x or 0)))
    s, neg = str(abs(n)), n < 0
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d{2})+$)", r"\1,", head)
        s = head + "," + tail
    return ("-" if neg else "") + s


def D(x):
    return Decimal(str(x))


def rupee(x):
    return int(D(x).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def completed_months(start, end):
    s, e = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
    months = (e.year - s.year) * 12 + (e.month - s.month)
    if e.day < s.day:
        months -= 1
    return max(0, months)


def wording_for_start(rules, start_date):
    """Clause A1/A2: the policy start date picks the wording (never the loss date)."""
    for w in rules["wordings"]:
        if (not w["effective_from"] or w["effective_from"] <= start_date) and (not w["effective_to"] or start_date <= w["effective_to"]):
            return w
    return None


def schedule_for_start(rules, start_date):
    """Schedule A in force for a policy start date: an approved addendum that replaces Schedule A for policies from its
    date wins over the wording's own schedule."""
    w = wording_for_start(rules, start_date)
    for a in rules.get("addenda", []):
        if a["effective_from"] and start_date >= a["effective_from"] and a["status"] in ("approved_future", "in_force"):
            return a["schedule_a"], a["metal_bands"], a["file"], "revised Schedule A (table)"
    if w:
        return w["schedule_a"], w["metal_bands"], w["file"], "Schedule A"
    return {}, [], None, None


def depreciation_rate(group, age_months, schedule, bands):
    if group == "metal":
        for upper, pct, label in bands:
            if upper is None or age_months <= upper:
                return pct, f"metal, {age_months} completed months ({label.lower()})"
        return None, "no metal band"
    if group in schedule:
        return schedule[group][0], GROUP_LABEL.get(group, group)
    return None, f"no rate for {group}"


def compulsory_deductible(w, engine_cc):
    for kind, cc, amount, label in w.get("deductibles", []):
        if kind.startswith("Up to") and engine_cc <= cc:
            return amount, label
        if kind.startswith("Above") and engine_cc > cc:
            return amount, label
    return None, None


def zd_position(claim_row, policy_row):
    """Clause N3: position of this claim among the policy year's claims, in order of intimation, rejected ones not counted."""
    year_start = policy_row["start_date"]
    rows = [c for c in db.policy_claims(policy_row["policy_no"])
            if c["status"] != "rejected" and c["intimation_date"] >= year_start and c["intimation_date"] <= policy_row["end_date"]]
    rows.sort(key=lambda c: (c["intimation_date"], c["claim_no"]))
    for i, c in enumerate(rows, 1):
        if c["claim_no"] == claim_row["claim_no"]:
            return i, [c["claim_no"] for c in rows]
    return None, [c["claim_no"] for c in rows]


def compute_payable(rules, claim_no):
    """Returns a dict: amount, breakdown, sources, notes, version, ctl flag. Raises ValueError for unknown claims."""
    c = db.claim(claim_no)
    if not c:
        raise ValueError(f"No claim {claim_no} in the database.")
    p = db.policy(c["policy_no"])
    its = db.items(claim_no)
    w = wording_for_start(rules, p["start_date"])
    if not w:
        raise ValueError("No wording in the data room governs this policy's start date.")
    notes, sources = [], []
    wf = w["file"]
    if p.get("wording_version") and p["wording_version"] != w["version"]:
        notes.append(f"The policy record says {p['wording_version']}, but its start date {p['start_date']} falls under "
                     f"wording {w['version']} (clause A1/A2); the start date decides.")
    schedule, bands, sched_file, sched_label = schedule_for_start(rules, p["start_date"])
    age = completed_months(p["registration_date"], c["loss_date"])
    addons = {a.strip().upper() for a in (p.get("addons") or "").split(",") if a.strip()}
    addon_rules = rules.get("addon") or {}
    addon_file = addon_rules.get("file")

    # Nil Depreciation eligibility (clauses N1-N4)
    zd_applies, zd_note = False, None
    if "ZD" in addons:
        pos, order = zd_position(c, p)
        limit = addon_rules.get("zd_claims_per_year") or 2
        if pos is not None and pos <= limit:
            zd_applies = True
            zd_note = f"Nil Depreciation applies: this is claim {pos} of the policy year in order of intimation (clause N3)."
        else:
            zd_note = (f"Nil Depreciation does not apply: this is claim {pos} of the policy year in order of intimation "
                       f"({', '.join(order)}), and the add-on covers only the first {limit} (clause N3).")
        max_age = addon_rules.get("zd_max_age_years")
        age_at_start = completed_months(p["registration_date"], p["start_date"])
        if max_age and age_at_start > max_age * 12:
            notes.append(f"Data check: the car was {age_at_start} months old at the policy start, older than the "
                         f"{max_age} years clause N4 allows for Nil Depreciation. The add-on is on the policy record, so it "
                         f"is applied, but this sale should be reviewed by a Claims Manager.")
        notes.append(zd_note)
    excluded_from_zd = set(addon_rules.get("zd_excluded_groups") or ["tyre_battery"])

    rows, parts_after, labour, consumables, gross = [], D(0), D(0), D(0), D(0)
    engine_water_excluded = c["cause"] == "flood_engine" and "EP" not in addons
    for it in its:
        mat = (it["material"] or "").lower()
        group = MATERIAL_GROUP.get(mat, mat)
        cost, lab = D(it["part_cost"] or 0), D(it["labour_cost"] or 0)
        gross += cost + lab
        row = {"part": it["part_name"], "material": mat, "part_cost": rupee(cost), "labour": rupee(lab)}
        if engine_water_excluded and (it["category"] == "engine"):
            row.update(depreciation_pct=None, after=0, labour=0, note="Water damage to the engine is excluded without Engine Protect (exception E4)")
            rows.append(row)
            continue
        if group == "consumable":
            if "CON" in addons:
                consumables += cost
                row.update(depreciation_pct=0, after=rupee(cost), note="Consumables add-on (clause C4A)")
            else:
                row.update(depreciation_pct=None, after=0, note="Not paid without the Consumables add-on (clause C4)")
            labour += lab
            rows.append(row)
            continue
        rate, why = depreciation_rate(group, age, schedule, bands)
        if rate is None:
            rate, why = 0, why + " (no rate found, none deducted; flagged)"
            notes.append(f"No Schedule A rate for material '{mat}' on {it['part_name']}.")
        if zd_applies and group not in excluded_from_zd:
            rate, why = 0, f"Nil Depreciation (clause N1); schedule rate would be {why}"
        after = cost * (D(100) - D(rate)) / D(100)
        parts_after += after
        labour += lab
        row.update(depreciation_pct=rate, depreciation=rupee(cost - after), after=rupee(after), note=why)
        rows.append(row)

    cap = w.get("consumables_cap")
    if consumables and cap is not None and consumables > cap:
        notes.append(f"Consumables of ₹{inr(rupee(consumables))} are capped at ₹{inr(cap)} per claim (clause C4A of wording {w['version']}).")
        consumables = D(cap)
    comp, comp_label = compulsory_deductible(w, p["engine_cc"] or 0)
    vol = D(p.get("voluntary_deductible") or 0)
    idv = D(p["idv"])
    ctl_pct = w.get("ctl_pct") or 75
    ctl = gross > idv * D(ctl_pct) / D(100)
    if ctl:
        amount = idv - D(comp or 0) - vol
        method = f"Constructive total loss: repair cost before depreciation ₹{inr(rupee(gross))} exceeds {ctl_pct}% of the IDV ₹{inr(rupee(idv))} (clause C7), so LaneSure pays the IDV less the deductibles."
        clauses = ["C7", "C5", "C6", "Schedule B"]
    else:
        amount = parts_after + labour + consumables - D(comp or 0) - vol
        method = "Parts less depreciation, plus labour, plus consumables where allowed, less the compulsory and voluntary deductibles (clause C8)."
        clauses = ["C8", "C3", "Schedule A", "C5", "Schedule B"] + (["C6"] if vol else []) + (["C4A"] if consumables else [])
    amount = max(D(0), amount)
    payable = rupee(amount)
    sources.append(f"{wf}, clauses {', '.join(c_ for c_ in clauses if not c_.startswith('Schedule'))} and "
                   f"{' and '.join(c_ for c_ in clauses if c_.startswith('Schedule'))}")
    if sched_file and sched_file != wf:
        sources.append(f"{sched_file}, {sched_label}")
    if "ZD" in addons or "CON" in addons or "EP" in addons:
        sources.append(f"{addon_file}, clauses N1, N2 and N3" if "ZD" in addons else f"{addon_file}, clauses K1 and K2")
    sources.append("database: claims, claim_items, policies")
    return {
        "claim_no": claim_no, "amount": payable, "version": w["version"], "wording_file": wf, "ctl": ctl,
        "age_months": age, "addons": sorted(addons), "rows": rows, "method": method,
        "totals": {"gross_before_depreciation": rupee(gross), "parts_after_depreciation": rupee(parts_after),
                   "labour": rupee(labour), "consumables": rupee(consumables), "compulsory_deductible": comp,
                   "voluntary_deductible": rupee(vol), "idv": rupee(idv)},
        "compulsory_label": comp_label, "notes": notes, "sources": sources, "status": c["status"],
        "db_payable": c.get("payable_amount"),
    }


def consumables_payable(rules, start_date, amount):
    w = wording_for_start(rules, start_date)
    cap = w.get("consumables_cap") if w else None
    pay = min(amount, cap) if cap is not None else amount
    return pay, w, cap

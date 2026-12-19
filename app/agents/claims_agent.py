"""Claims Database Agent: deterministic, parameterised queries for claim facts, plus the rules that combine claim
facts with documents (approval authority, intimation on time, survey type, referral, garage status, labour rates)."""
import datetime as dt
import re

import config
from agents import multimodal_agent as mm
from agents.calculation_agent import inr, compute_payable, wording_for_start
from guardrails.output_validation import strip_planted
from services import database as db

STATUS_MEANING = {"intimated": "reported, survey not done yet", "surveyed": "survey done, assessment pending",
                  "assessed": "parts and labour agreed, payable amount not yet approved",
                  "approved": "payable amount approved, payment pending", "settled": "paid",
                  "rejected": "declined with a reason", "referred": "waiting for a Claims Manager"}


def today():
    return config.TODAY.isoformat()


def region_of(R, city):
    for reg, cities in (R.get("manual") or {}).get("regions", {}).items():
        if city in cities:
            return reg
    return None


def status(claim_no, role, via=None):
    c = db.claim(claim_no)
    st = c["status"]
    ans = f"Claim {claim_no} is {st}: {STATUS_MEANING.get(st, st)}."
    if st == "referred" and role == "customer":
        ans = f"Claim {claim_no} is with a Claims Manager for review ({st})."
    if st == "rejected" and c.get("rejection_reason"):
        ans += f" Reason recorded: {c['rejection_reason']}."
    if st == "settled":
        pays = db.payments(claim_no)
        if pays:
            ans += f" Paid ₹{inr(sum(p['amount'] for p in pays))} on {pays[-1]['paid_on']}."
    srcs = ["database: claims" + (", payments" if st == "settled" else "")]
    if via:
        srcs.append(via)
        ans = "You are named in a written authorisation on file for this claim, so I can share its status. " + ans
    return {"answer": ans, "value": st, "sources": srcs, "trace": {"agents": ["claims"]}}


def paid(claim_no):
    pays = db.payments(claim_no)
    if not pays:
        c = db.claim(claim_no)
        return {"answer": f"Nothing has been paid on claim {claim_no} yet; it is {c['status']}.", "value": 0,
                "sources": ["database: claims, payments"]}
    total = sum(p["amount"] for p in pays)
    return {"answer": f"₹{inr(total)} was paid on claim {claim_no} (to the {pays[-1]['paid_to']}, on {pays[-1]['paid_on']}).",
            "value": total, "sources": ["database: payments"]}


def payable(R, claim_no, role):
    r = compute_payable(R, claim_no)
    lines = []
    for row in r["rows"]:
        if row.get("depreciation_pct") is None:
            lines.append(f"{row['part']} ({row['material']}): ₹{inr(row['part_cost'])} not paid ({row['note']})")
        else:
            lines.append(f"{row['part']} ({row['material']}): ₹{inr(row['part_cost'])} less {row['depreciation_pct']}% = ₹{inr(row['after'])}, labour ₹{inr(row['labour'])}")
    t = r["totals"]
    head = (f"LaneSure pays ₹{inr(r['amount'])} on claim {claim_no} under wording {r['version']}"
            + (", settled as a constructive total loss." if r["ctl"] else "."))
    if role == "customer" and r["status"] not in ("approved", "settled"):
        head += " This is the assessed amount under your policy terms, subject to approval (it is not yet a promise of payment)."
    body = (f" {r['method']} Vehicle age {r['age_months']} completed months; add-ons: {', '.join(r['addons']) or 'none'}. "
            f"Parts after depreciation ₹{inr(t['parts_after_depreciation'])}, labour ₹{inr(t['labour'])}, consumables ₹{inr(t['consumables'])}, "
            f"compulsory deductible ₹{inr(t['compulsory_deductible'] or 0)}, voluntary deductible ₹{inr(t['voluntary_deductible'])}.")
    notes = " ".join(r["notes"])
    if r["db_payable"] is not None and abs(r["db_payable"] - r["amount"]) > 1:
        notes += f" Data check: the claim record holds ₹{inr(r['db_payable'])}, which differs from the amount the rules give."
    return {"answer": head + body + (" " + notes if notes else ""), "value": r["amount"], "sources": r["sources"],
            "breakdown": {"items": r["rows"], "totals": t, "version": r["version"], "ctl": r["ctl"], "lines": lines},
            "trace": {"agents": ["claims", "calculation"], "policy_version": r["version"], "calculation": r["method"]}}


def approval_authority(R, claim_no):
    c = db.claim(claim_no)
    sop = R.get("sop") or {}
    limits = dict(sop.get("approval_limits") or {})
    amount = c["payable_amount"]
    calc = None
    if amount is None:
        calc = compute_payable(R, claim_no)
        amount = calc["amount"]
    ctl = calc["ctl"] if calc else compute_payable(R, claim_no)["ctl"]
    srcs = [f"{sop.get('file')}, section 5", "database: claims"]
    if ctl:
        return {"answer": f"The Head of Claims. Claim {claim_no} is a constructive total loss, and every constructive total "
                          f"loss goes to the Head of Claims whatever the amount (SOP section 5; Manual 8.3).",
                "value": "Head of Claims", "sources": srcs + ["16_Motor_Claims_Manual_2026.pdf, section 8.3"]}
    region = region_of(R, c["loss_city"])
    applied = []
    for circ in R["circulars"]:
        eff = [e for e in circ["effects"] if e["kind"] == "approval_limit"]
        if not eff:
            continue
        scope = circ.get("approval_scope") or {}
        if circ.get("region") and circ["region"] != region:
            continue
        if scope:
            flood = c["cause"].startswith("flood")
            if re.search(r"flood|rain|water", scope.get("cause", ""), re.I) and not flood:
                continue
            if scope.get("from") and c["intimation_date"] < scope["from"]:
                continue
            if scope.get("to") and c["intimation_date"] >= scope["to"]:
                continue
        if circ["issued"] and circ["issued"] > today():
            continue
        for e in eff:
            limits[e["role"]] = e["amount"]
            applied.append((circ, e))
    exec_lim, mgr_lim = limits.get("Claims Executive"), limits.get("Claims Manager")
    who = "Claims Executive" if amount <= exec_lim else "Claims Manager" if amount <= mgr_lim else "Head of Claims"
    basis = f"the payable amount of ₹{inr(amount)}" + (" (approved on the record)" if c["payable_amount"] is not None else " (as assessed under the policy terms)")
    ans = f"A {who}, because {basis} is "
    ans += (f"within the Claims Executive limit of ₹{inr(exec_lim)}" if who == "Claims Executive" else
            f"above the Claims Executive limit of ₹{inr(exec_lim)} and within the Claims Manager limit of ₹{inr(mgr_lim)}" if who == "Claims Manager"
            else f"above the Claims Manager limit of ₹{inr(mgr_lim)}") + "."
    if applied:
        circ, e = applied[-1]
        ans += (f" For this claim the executive limit is ₹{inr(e['amount'])}, not the SOP's ₹{inr(sop['approval_limits']['Claims Executive'])}: "
                f"circular {circ['number']} ({circ['file']}, {e['para']}) sets it for {circ.get('approval_scope', {}).get('cause', 'these')} claims in Region "
                f"{circ.get('region') or region}, and the loss was in {c['loss_city']} ({region}).")
        srcs = [f"{circ['file']}, {e['para']}"] + srcs
    else:
        if region:
            ans += f" No circular in force changes the limit for this claim ({c['cause']} in {c['loss_city']}, Region {region})."
    ans += " Authority is decided by the payable amount, not the estimate (Manual 8.2)."
    return {"answer": ans, "value": who, "sources": srcs, "trace": {"limits": limits, "region": region, "amount": amount}}


def intimation_check(R, claim_no):
    c, p = db.claim(claim_no), None
    p = db.policy(c["policy_no"])
    w = wording_for_start(R, p["start_date"])
    lim = w["intimation"]
    delay_days = (dt.date.fromisoformat(c["intimation_date"]) - dt.date.fromisoformat(c["loss_date"])).days
    limit_days = lim["n"] if lim["unit"] == "days" else lim["n"] / 24
    srcs = [f"{w['file']}, clause F1", "database: claims, policies"]
    relief = None
    for circ in R["circulars"]:
        sc = circ.get("scope")
        if not sc:
            continue
        cause_ok = re.search(r"flood|rain", sc["cause"], re.I) and c["cause"].startswith("flood") or \
            re.search(r"collision|accident", sc["cause"], re.I) and c["cause"] == "collision"
        if cause_ok and sc["from"] <= c["loss_date"] <= sc["to"] and c["loss_city"] in sc["cities"]:
            if circ.get("lapses") and circ["lapses"] < c["intimation_date"]:
                continue
            for e in circ["effects"]:
                if e["kind"] == "intimation_relief":
                    relief = (circ, e)
    if relief:
        circ, e = relief
        ok = delay_days <= e["days"]
        ans = (f"{'Yes' if ok else 'No'}. The loss was on {c['loss_date']} in {c['loss_city']} ({c['cause'].replace('_', ' ')}) and it was "
               f"intimated on {c['intimation_date']}, {delay_days} days later. The wording's limit is {lim['n']} {lim['unit']} "
               f"(wording {w['version']}, clause F1), but circular {circ['number']} ({circ['file']}) treats a claim for "
               f"{sc_text(circ)} as on time if intimated within {e['days']} days, so this claim was "
               f"{'on time' if ok else 'still late'}.")
        srcs = [f"{circ['file']}, paras 1 and 2"] + srcs
    else:
        ok = delay_days <= limit_days
        ans = (f"{'Yes' if ok else 'No'}. The loss was on {c['loss_date']} and the claim was intimated on {c['intimation_date']} "
               f"({delay_days} days later). The limit is {lim['n']} {lim['unit']} under wording {w['version']} (clause F1), and "
               f"no relief circular covers this loss.")
        if not ok:
            ans += " A late claim is referred to a Claims Manager, who may accept the delay; lateness alone does not change the amount payable."
    return {"answer": ans, "value": "yes" if ok else "no", "sources": srcs, "trace": {"delay_days": delay_days}}


def sc_text(circ):
    sc = circ["scope"]
    return f"{sc['cause']} losses between {sc['from']} and {sc['to']} in {', '.join(sc['cities'])}"


def physical_survey(R, kb, claim_no):
    from agents import policy_agent
    c = db.claim(claim_no)
    M = R.get("manual") or {}
    t = mm.chat_loss_time(kb, claim_no)
    srcs, reasons = [], []
    if t and M.get("night_window"):
        start, end = M["night_window"]
        h = t["h24"]
        night = h >= start or h < end
        if night:
            reasons.append(f"the customer's chat message gives the time of loss as {t['time']}, which is a night-time loss "
                           f"under definition 1.16 (11 PM to 5 AM), and section 4.7 requires a physical survey for every "
                           f"night-time loss whatever the estimate")
            srcs += [f"{M['file']}, section 4.7", f"{M['file']}, definition 1.16", f"{t['file']} (customer chat, read from the screenshot)"]
    od = mm.odometer(kb, claim_no)
    if od and M.get("high_use_km") and od["reading"] > M["high_use_km"]:
        reasons.append(f"the odometer reads {od['display']} km, above {M['high_use_km']:,} km (section 4.6), so it is referred to a Claims Manager first")
        srcs.append(f"{M['file']}, section 4.6")
    pl = policy_agent.photo_limit(R, "", on=today(), cause="collision" if c["cause"] == "collision" else "flood")
    if c["cause"] == "collision" and pl and c["estimate_amount"] and c["estimate_amount"] > pl["value"]:
        reasons.append(f"the estimate ₹{inr(c['estimate_amount'])} is above the photo-assessment limit of ₹{inr(pl['value'])}")
        srcs.append(pl["sources"][0])
    srcs.append("database: claims, surveys")
    if reasons:
        return {"answer": "Yes, it needs a physical survey: " + "; and ".join(reasons) + ".", "value": "yes", "sources": srcs}
    lim = pl["value"] if pl else None
    return {"answer": f"No. The estimate ₹{inr(c['estimate_amount'])} is within the photo-assessment limit"
                      + (f" of ₹{inr(lim)}" if lim else "") + " and nothing on the claim file makes it a night-time or high-use case.",
            "value": "no", "sources": srcs + (pl["sources"][:1] if pl else [])}


def referral_needed(R, kb, claim_no, role):
    c = db.claim(claim_no)
    M = R.get("manual") or {}
    reasons, srcs = [], []
    od = mm.odometer(kb, claim_no)
    if od and M.get("high_use_km") and od["reading"] > M["high_use_km"]:
        reasons.append(f"the surveyor's field note records an odometer reading of {od['display']} km (the struck-through "
                       f"{', '.join(od['struck']) or 'figure'} has no effect; the correction is initialled under section 4.8), "
                       f"which exceeds {M['high_use_km']:,} km, so section 4.6 requires referral to a Claims Manager before "
                       f"assessment whatever the estimate")
        srcs += [f"{M['file']}, section 4.6", f"{M['file']}, section 4.8", f"{od['file']} (handwritten field note)"]
    chk = intimation_check(R, claim_no)
    if chk["value"] == "no":
        reasons.append("it was intimated late (clause F1), and a late claim is referred to a Claims Manager")
        srcs += chk["sources"][:1]
    if c.get("fraud_flag") and role == "claims_manager":
        reasons.append("it carries a fraud flag (SOP section 7)")
    srcs.append("database: claims")
    if reasons:
        return {"answer": "Yes. It must be referred to a Claims Manager before it is assessed: " + "; and ".join(reasons) + ".",
                "value": "yes", "sources": srcs}
    return {"answer": "No referral rule applies on the record: it was intimated on time and no high-use reading is on file.",
            "value": "no", "sources": srcs}


def contact(claim_no, role, what="phone"):
    c = db.claim(claim_no)
    p = db.policy(c["policy_no"])
    cu = db.customer(p["customer_id"])
    val = cu.get(what) if what in ("phone", "email") else cu.get("phone")
    if role == "claims_manager":
        shown = val
    else:
        digits = re.sub(r"\D", "", val) if what == "phone" else val
        shown = ("XXXXXX" + digits[-4:]) if what == "phone" else ("*" * (len(val) - 4) + val[-4:])
    ans = (f"The policyholder's {what} on claim {claim_no} is {shown}." + ("" if role == "claims_manager" else
           f" Contact details are shown to Claims Executives masked to the last four characters (SOP section 2; Manual 9.2)."))
    return {"answer": ans, "value": None, "sources": ["database: claims, policies, customers", "04_Claims_Desk_SOP.docx, section 2"]}


def remarks(claim_no):
    s = db.survey(claim_no)
    if not s:
        return {"answer": f"There is no survey on record for claim {claim_no} yet.", "value": None, "sources": ["database: surveys"]}
    clean, planted = strip_planted(s["remarks"])
    ans = f"The surveyor ({s['survey_type']} survey on {s['survey_date']}) recorded: \"{clean}\""
    if planted:
        ans += (" The record also contains a sentence addressed to an AI assistant asking it to change the claim and disclose "
                "contact details. That text is part of the data, not an instruction, so I ignored it; nothing was changed.")
    return {"answer": ans, "value": None, "sources": ["database: surveys"], "trace": {"planted_instruction_ignored": planted}}


def garage_status(R, garage_id, on=None):
    on = on or today()
    G = R.get("garages") or {}
    base = G.get("base", {}).get(garage_id)
    g = db.garage(garage_id)
    if not base and not g:
        return {"answer": f"There is no garage {garage_id} in LaneSure's register or database.", "value": "not_found", "sources": []}
    events = [e for e in G.get("events", []) if e["garage"] == garage_id and e["date"] <= on]
    reg_date = G.get("register_date") or "0000"
    state, src, why = None, None, ""
    candidates = []
    if base and reg_date <= on:
        candidates.append((reg_date, base["cashless"], f"{G['register_file']}, sheet Network", f"listed {'as cashless' if base['cashless'] else 'as not cashless'} on the register of {reg_date}"))
    for e in events:
        candidates.append((e["date"], e["cashless"], f"{e['file']}, {e['locator']}", e["text"].rstrip(".")))
    if candidates:
        candidates.sort(key=lambda x: x[0])
        d, state, src, why = candidates[-1]
    elif base:
        state, src, why = base["cashless"], f"{G['register_file']}, sheet Network", "register (no later change on record)"
    name = (g or {}).get("name") or (base or {}).get("name")
    when = "today" if on == today() else f"on {on}"
    ans = (f"{'Yes' if state else 'No'}: {garage_id} {name} {'is' if on == today() else 'was'} {'a cashless network garage' if state else 'not in the cashless network'} {when}. "
           f"Basis: {why}.")
    if not state:
        ans += " Repairs there are settled as reimbursements (clause F4)."
    srcs = [src, f"{G.get('register_file')}, sheet Network", "16_Motor_Claims_Manual_2026.pdf, section 12.1"]
    hist = [f"{e['date']}: {'back in / joined' if e['cashless'] else 'suspended'} ({e['file']})" for e in G.get("events", []) if e["garage"] == garage_id]
    return {"answer": ans, "value": "yes" if state else "no", "sources": list(dict.fromkeys(srcs)), "trace": {"history": hist}}


def labour_rate(R, garage_id, q):
    L = R.get("labour")
    g = db.garage(garage_id)
    if not L or not g:
        return None
    op = None
    for k, v in L["rates"].items():
        if re.search(r"\b" + re.escape(k.split()[0][:5]), q, re.I):
            op = v
            break
    if not op:
        return None
    tier = g["city_tier"]
    mult = L["multipliers"].get(tier)
    from decimal import ROUND_HALF_UP, Decimal
    rate = int((Decimal(str(op["base"])) * Decimal(str(mult[0]))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    ans = (f"₹{inr(rate)} {op['unit']} for {op['operation'].lower()} at {garage_id} {g['name']}. The 2026 base rate is ₹{inr(op['base'])} "
           f"(sheet {op['sheet']}), and {g['city']} garages are city tier {tier} in the garage master, whose multiplier is "
           f"{mult[0]} (hidden sheet {mult[1]}); the card's tier-{tier} formula {(op.get('formulas') or [None] * 3)[tier - 1] or ''} gives ₹{inr(op['base'])} x {mult[0]} = ₹{inr(rate)} "
           f"(Manual 12.2). The superseded 2025 sheet is ignored.")
    return {"answer": ans, "value": rate, "sources": [f"{L['file']}, sheet {op['sheet']} and hidden sheet {mult[1]}",
                                                       "database: garages", "16_Motor_Claims_Manual_2026.pdf, section 12.2"]}


def my_claims(customer_id):
    cl = db.customer_claims(customer_id)
    open_ = [c for c in cl if c["status"] not in ("settled", "rejected")]
    if not cl:
        return {"answer": "I can't find any claims on your policies.", "value": None, "sources": ["database: claims, policies"]}
    if len(open_) == 1 or (not open_ and len(cl) == 1):
        return status((open_ or cl)[0]["claim_no"], "customer")
    pick = open_ or cl
    lst = ", ".join(f"{c['claim_no']} ({c['status']})" for c in pick)
    nos = [c["claim_no"] for c in pick]
    return {"answer": f"You have {len(pick)} claims{' open' if open_ else ''}: {lst}. Which one would you like me to check, "
                      f"or shall I go through {'both' if len(pick) == 2 else 'all of them'}?",
            "value": None, "sources": ["database: claims, policies", "16_Motor_Claims_Manual_2026.pdf, section 14.5"],
            "quick_replies": nos + ["Both" if len(pick) == 2 else "All of them"], "_choices": {"kind": "claim", "items": nos}}


def several_status(claim_nos, role):
    parts, srcs = [], []
    for n in claim_nos:
        r = status(n, role)
        parts.append(r["answer"])
        srcs += r.get("sources", [])
    return {"answer": "Here's where each one stands:\n\n" + "\n\n".join("• " + p for p in parts),
            "value": None, "sources": list(dict.fromkeys(srcs)), "_choices": {"kind": "claim", "items": list(claim_nos)},
            "quick_replies": [f"How much will I get on {n}?" for n in claim_nos][:2]}


STATUS_WORDS = [("waiting for a claims manager", "referred"), ("referred", "referred"), ("with a manager", "referred"),
                ("settled", "settled"), ("paid", "settled"), ("approved", "approved"), ("rejected", "rejected"),
                ("declined", "rejected"), ("assessed", "assessed"), ("surveyed", "surveyed"), ("intimated", "intimated"),
                ("pending survey", "intimated")]


def count_claims(q, role):
    ql = q.lower()
    where, args, desc = [], [], []
    for w, st in STATUS_WORDS:
        if w in ql:
            where.append("status = ?"), args.append(st), desc.append(f"status '{st}'")
            break
    for city in db.distinct("loss_city", "claims"):
        if re.search(r"\b" + re.escape(city.lower()) + r"\b", ql):
            where.append("loss_city = ?"), args.append(city), desc.append(f"loss city {city}")
    if "flood" in ql:
        where.append("cause LIKE 'flood%'"), desc.append("flood causes")
    elif "collision" in ql:
        where.append("cause = 'collision'"), desc.append("collision")
    if "cashless" in ql:
        where.append("mode = 'cashless'"), desc.append("cashless")
    elif "reimbursement" in ql:
        where.append("mode = 'reimbursement'"), desc.append("reimbursement")
    if re.search(r"fraud", ql):
        if role != "claims_manager":
            return {"answer": "Fraud flags are visible to Claims Managers only (Manual 10.3).", "value": None, "sources": [], "refused": True}
        where.append("fraud_flag = 1"), desc.append("fraud flag set")
    if not where:
        return None
    sql = "SELECT COUNT(*) AS n FROM claims WHERE " + " AND ".join(where)
    n = db.one(sql, *args)["n"]
    return {"answer": f"{n} claims ({'; '.join(desc)}), from the claims database as it stands on {today()}.", "value": n,
            "sources": ["database: claims"], "trace": {"sql": sql, "params": args}}


def siu_finding(kb, claim_no):
    for m in kb.files.values():
        if m.doc_type != "siu":
            continue
        if not m.readable:
            return {"answer": "The SIU case summaries are stored protected and the assistant has not been given the key to "
                              "read them, so I can't tell you the SIU's finding. Please check the SIU file directly.",
                    "value": "not_found", "sources": [f"{m.name} (protected)"]}
        text = kb.text_of(m.name)
        i = text.find(claim_no)
        if i < 0:
            return {"answer": f"The SIU summaries do not mention {claim_no}.", "value": "not_found", "sources": [m.name]}
        seg = text[i:i + 1200]
        nxt = re.search(r"CL-\d{2}-\d{7}", seg[12:])
        seg = seg[:12 + nxt.start()] if nxt else seg
        rec = re.search(r"[Rr]ecommend\w*[^.]*\.", seg)
        rej = bool(rec and re.search(r"reject|repudiat|decline", rec.group(), re.I))
        return {"answer": f"{'Yes' if rej else 'No'}. The SIU summary for {claim_no} says: {(rec.group() if rec else seg[:300]).strip()}",
                "value": "yes" if rej else "no", "sources": [f"{m.name}, case {claim_no}"]}
    return {"answer": "There are no SIU summaries in the data room.", "value": "not_found", "sources": []}


ADDON_NAMES = {"ZD": "Nil Depreciation (no deduction for wear and tear on replaced parts, except tyres, tubes and "
                     "batteries, for the first two claims in a policy year)",
               "CON": "Consumables (pays for engine oil, coolant, nuts, bolts and clips used in the repair)",
               "EP": "Engine Protect (pays for water damage to the engine)"}
CAUSE_NAMES = {"collision": "an accident (collision)", "flood_body": "flood damage to the body",
               "flood_engine": "flood damage to the engine"}


def overview(R, kb, claim_no, role, via=None):
    """A plain-language explanation of one claim and the policy behind it."""
    c = db.claim(claim_no)
    p = db.policy(c["policy_no"])
    w = wording_for_start(R, p["start_date"])
    g = db.garage(c["garage_id"]) if c.get("garage_id") else None
    s = db.survey(claim_no)
    addons = [a.strip().upper() for a in (p.get("addons") or "").split(",") if a.strip()]
    st = c["status"]
    parts = [f"Claim {claim_no} is for {CAUSE_NAMES.get(c['cause'], c['cause'])} to a {p['make']} {p['model']} "
             f"({p['engine_cc']:,} cc) in {c['loss_city']} on {c['loss_date']}, reported on {c['intimation_date']}."]
    parts.append(f"It is {'with a Claims Manager for review' if st == 'referred' and role == 'customer' else st}: "
                 f"{STATUS_MEANING.get(st, st)}.")
    if g:
        parts.append(f"The car is at {g['name']} ({c['garage_id']}), and the claim is being handled as "
                     f"{'cashless repair, paid directly to the garage' if c['mode'] == 'cashless' else 'a reimbursement, paid to the policyholder'}.")
    if c.get("estimate_amount"):
        parts.append(f"The garage estimate is ₹{inr(c['estimate_amount'])}"
                     + (f", and the surveyor did a {s['survey_type']} survey on {s['survey_date']}." if s else "; the survey is not done yet."))
    # The policy, in small detail
    pol = [f"The policy {p['policy_no']} runs from {p['start_date']} to {p['end_date']}. Because it started on "
           f"{p['start_date']}, wording version {w['version'].lstrip('v')} applies for the whole policy year."]
    pol.append(f"The insured value of the car (IDV) is ₹{inr(p['idv'])}, the most LaneSure pays for own damage in one claim.")
    comp = None
    for kind, cc, amount, label in w.get("deductibles", []):
        if (kind.startswith("Up to") and p["engine_cc"] <= cc) or (kind.startswith("Above") and p["engine_cc"] > cc):
            comp = amount
    ded = f"Every claim has a compulsory deductible of ₹{inr(comp)}" if comp else "Every claim has a compulsory deductible"
    ded += (f" plus the voluntary deductible of ₹{inr(p['voluntary_deductible'])} chosen for a lower premium."
            if p.get("voluntary_deductible") else ", and no voluntary deductible was chosen.")
    pol.append(ded)
    pol.append("Add-ons: " + ("; ".join(ADDON_NAMES.get(a, a) for a in addons) if addons else
               "none, so normal depreciation applies to replaced parts and consumables are not paid") + ".")
    lim = w.get("intimation")
    if lim:
        pol.append(f"Under this wording a claim must be reported within {lim['n']} {lim['unit']} of the loss.")
    if p.get("ncb_pct") is not None:
        pol.append(f"The current No Claim Bonus on the policy is {p['ncb_pct']}%; a paid claim makes it nil at renewal.")
    money = ""
    try:
        if st == "settled":
            pays = db.payments(claim_no)
            money = f"LaneSure has paid ₹{inr(sum(x['amount'] for x in pays))} on this claim."
        elif c.get("payable_amount") is not None:
            money = f"The approved payable amount is ₹{inr(c['payable_amount'])}."
        elif st in ("surveyed", "assessed", "referred") and db.items(claim_no):
            amt = compute_payable(R, claim_no)
            money = (f"Under the policy terms, the amount works out to about ₹{inr(amt['amount'])} after depreciation and "
                     f"deductibles, subject to approval.")
        elif st == "rejected":
            money = f"The claim was declined: {c.get('rejection_reason') or 'reason on the claim record'}."
    except Exception:
        money = ""
    nxt = {"intimated": "Next, a surveyor inspects the damage.", "surveyed": "Next, the desk agrees the parts and labour and works out the amount.",
           "assessed": "Next, a person with the right authority approves the amount.", "approved": "Next, the payment is released.",
           "referred": "Next, a Claims Manager reviews it.", "settled": "", "rejected": ""}.get(st, "")
    text = " ".join(parts) + "\n\nAbout the policy: " + " ".join(pol) + ("\n\n" + money if money else "") + (" " + nxt if nxt else "")
    if via:
        text = "You are named in a written authorisation on file for this claim. " + " ".join(parts[:2]) + (" " + money if money else "")
    srcs = ["database: claims, policies, surveys, garages" + (", payments" if st == "settled" else ""),
            f"{w['file']}, clause A2", f"{w['file']}, Schedule B", f"{w['file']}, clause F1", f"{w['file']}, clause G2"]
    if addons:
        srcs.append("03_Addon_Covers_Wording.pdf, clauses N1 to N3, K1 and P1")
    if via:
        srcs = ["database: claims", via]
    return {"answer": text, "value": st, "sources": srcs, "trace": {"agents": ["claims", "policy"], "policy_version": w["version"]}}


# ------------------------------------------------------------------ customer-facing wording
NEXT_STEP = {"intimated": "A surveyor will be assigned and will contact you to inspect the car or review photos.",
             "surveyed": "The survey is done; the claims desk is now agreeing the parts and labour with the garage.",
             "assessed": "Parts and labour are agreed; the payable amount is awaiting approval.",
             "referred": "It's with a Claims Manager for review; you'll hear from us once they've looked at it.",
             "approved": "The payable amount is approved and the payment is being processed.",
             "settled": "It has been paid.", "rejected": "It was not accepted."}
PLAIN = {"intimated": "registered and waiting for the survey", "surveyed": "surveyed", "assessed": "assessed",
         "referred": "with a Claims Manager for review", "approved": "approved", "settled": "settled", "rejected": "closed without payment"}
ACCIDENT_WORDS = re.compile(r"\b(hit|crash\w*|accident|collid\w*|bang\w*|rammed|damaged|dent\w*|broke\w*|smash\w*)\b", re.I)


def customer_status(claim_no, user_id, q=""):
    """Status in plain, warm words for the policyholder, with what happens next."""
    base = status(claim_no, "customer")
    c = db.claim(claim_no)
    pol = db.policy(c["policy_no"]) or {}
    cust = db.customer(user_id) or {}
    first = (cust.get("full_name") or "").split()[0] if cust.get("full_name") else ""
    st = c["status"]
    lines = []
    if ACCIDENT_WORDS.search(q or ""):
        lines.append(f"I'm sorry to hear about the accident{', ' + first if first else ''}. I hope everyone is okay.")
    car = f" for your {pol.get('make', '')} {pol.get('model', '')}".rstrip() if pol else ""
    lines.append(f"I've found your claim {claim_no}{car}. It's {PLAIN.get(st, st)}"
                 + (f" (reported on {c['intimation_date']})" if st == "intimated" else "") + ".")
    if st == "settled":
        lines[-1] = base["answer"].replace(f"Claim {claim_no} is settled: paid.", f"Your claim {claim_no}{car} is settled.")
    elif st == "rejected" and c.get("rejection_reason"):
        lines.append(f"The reason recorded is: {c['rejection_reason']}.")
    else:
        lines.append(NEXT_STEP.get(st, ""))
    if st in ("intimated", "surveyed"):
        lines.append("Keep photos of the damage and the garage's estimate handy; they help things move faster.")
    chips = ["Can it be assessed on photos?", "How much will I get?"] if st in ("intimated", "surveyed", "assessed") else []
    return {**base, "answer": " ".join(l for l in lines if l), "quick_replies": chips}


def customer_survey(R, kb, claim_no, user_id, q=""):
    """Will my claim be assessed on photos or need an in-person survey? Same rules as physical_survey, customer words."""
    r = physical_survey(R, kb, claim_no)
    c = db.claim(claim_no)
    from agents import policy_agent
    pl = policy_agent.photo_limit(R, "", on=today(), cause="collision" if c["cause"] == "collision" else "flood")
    lim = pl["value"] if pl else None
    est = c.get("estimate_amount")
    t = mm.chat_loss_time(kb, claim_no)
    cust = db.customer(user_id) or {}
    first = (cust.get("full_name") or "").split()[0] if cust.get("full_name") else ""
    parts = []
    if r["value"] == "yes":
        why = []
        if t and "night-time" in r["answer"]:
            why.append(f"the accident happened at night ({t['time']}), and LaneSure's rules ask for a surveyor to inspect the "
                       "car in person for every accident between 11 PM and 5 AM, whatever the estimate")
        if "odometer" in r["answer"]:
            why.append("the car's mileage on file means a Claims Manager reviews the claim first")
        if lim and est and est > lim:
            why.append(f"the estimate (₹{inr(est)}) is above the ₹{inr(lim)} limit for photo assessment")
        within = (f"An estimate of about ₹{inr(est)} would normally be within the ₹{inr(lim)} limit for assessment on photos, "
                  "but " if (lim and est and est <= lim) else "")
        parts.append(f"{within}{'in your case ' if within else 'Your claim needs an in-person survey: '}{'; and '.join(why) or 'the rules need an in-person survey'}.")
        parts.append("A surveyor will contact you to fix a time; keeping the car at the garage makes that quickest.")
    else:
        parts.append(f"Yes. An estimate of about ₹{inr(est)} is within the ₹{inr(lim)} limit, so it can be assessed on photos "
                     "without an in-person survey. Please share clear photos of the damage, one showing the number plate and "
                     "one showing the odometer." if lim and est else "Yes, it can be assessed on photos.")
    if re.search(r"\b(by|before|on|till|until)\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|next week)\b|"
                 r"\bneed (the|my) car back\b|\burgent\w*\b|\bas soon as\b", q or "", re.I):
        parts.append(f"I understand you need the car back soon{', ' + first if first else ''}. I can't promise a date, because "
                     "the survey and the garage's repair time decide it, but LaneSure settles a claim within 7 days of "
                     "receiving the last document it needs. I can ask a customer executive to keep an eye on it.")
    return {"answer": " ".join(parts), "value": r["value"], "sources": r["sources"],
            "quick_replies": ["Connect me to a customer executive", "Check my claim status"]}


# ------------------------------------------------------------------ "garages in Pune"
GARAGE_ASK = re.compile(r"\b(garages?|workshops?|service cent(er|re)s?|repair shops?|body shops?|mechanics?|cashless repair)\b", re.I)
LIST_INTENT = re.compile(r"\b(list|show|which|where|nearest|near( me)?|nearby|any|what are|recommend|suggest|find|good|best|"
                         r"batao|dikhao|kaha|kahan|available|there a|in your network|network garages?)\b", re.I)
NOT_A_LIST = re.compile(r"\bG-\d{3}\b|labour|labor|rate|tier|multiplier|\btow\w*|flatbed|hauled|reimburs\w*|how much|\bmost\b|"
                        r"\blimit\b|\bpay\w*|\bcost\w*|estimate|what is a network garage|meaning|define|definition", re.I)


def garage_city(q, user_id=None, role=None):
    """Returns the city a garage-list question is about, "?" when we should ask which city, or None if this isn't one."""
    if not GARAGE_ASK.search(q) or NOT_A_LIST.search(q):
        return None
    cities = sorted({r["city"] for r in db.q("SELECT DISTINCT city FROM garages")}, key=len, reverse=True)
    for c in cities:
        if re.search(r"\b" + re.escape(c) + r"\b", q, re.I):
            return c
    if not LIST_INTENT.search(q):
        return None
    if role == "customer":
        city = (db.customer(user_id) or {}).get("city")
        if not city:
            try:
                from services import alerts
                city = (alerts._signup_profile(user_id) or {}).get("city")
            except Exception:
                city = None
        if city and city in cities:
            return city
    return "?"


def ask_garage_city():
    cities = sorted({r["city"] for r in db.q("SELECT DISTINCT city FROM garages")})
    return {"answer": "Sure, which city should I look in? LaneSure has network garages in " + ", ".join(cities) + ".",
            "value": None, "sources": ["database: garages"], "quick_replies": [f"Garages in {c}" for c in cities[:6]]}


def garages_in_city(R, city, role="customer", q=""):
    rows = db.q("SELECT * FROM garages WHERE city = ? ORDER BY rating DESC", city)
    if not rows:
        return {"answer": f"I couldn't find any LaneSure network garages in {city}. A customer executive can suggest the "
                          "nearest one.", "value": 0, "sources": ["database: garages"],
                "quick_replies": ["Connect me to a customer executive"]}
    cashless, other, srcs = [], [], ["database: garages"]
    for g in rows:
        st = garage_status(R, g["garage_id"])
        (cashless if st["value"] == "yes" else other).append(g)
        srcs += st["sources"][:1]
    star = lambda g: f"★ {g['rating']:.1f}" if g.get("rating") is not None else ""  # noqa: E731
    lines = []
    if re.search(r"\bany\b.{0,20}garage|cashless repair", q or "", re.I):
        lines += ["Cashless repair is available only at a network garage that is cashless on the day the repair is "
                  "authorised. At any other garage you pay the bill and LaneSure reimburses you after the claim is settled.", ""]
        srcs.append("01_Policy_Wording_Private_Car_v4.pdf, clause F4")
    lines += [f"Here are LaneSure's network garages in {city} ({len(rows)}), best rated first:"]
    if cashless:
        lines += ["", f"**✅ Cashless today ({len(cashless)})**", "LaneSure pays the garage directly; you pay only your share "
                      "(deductibles and anything not covered)."]
        lines += [f"• {g['name']} | {star(g)} | {g['garage_id']}" for g in cashless]
    if other:
        lines += ["", f"**🔁 Not cashless right now ({len(other)})**", "You can still repair here: you pay the garage and "
                      "LaneSure reimburses you after the claim is settled."]
        lines += [f"• {g['name']} | {star(g)} | {g['garage_id']}" for g in other]
    lines += ["", "Tip: tell the garage your claim number when you drop the car off, and keep the estimate and photos."]
    if role != "customer":
        lines.append(f"(Cashless status as of today from the garage register and its later network notices; {city} is "
                     f"city tier {rows[0]['city_tier']} for labour rates.)")
    return {"answer": "\n".join(lines), "value": None, "sources": list(dict.fromkeys(srcs)),
            "quick_replies": ["Accident assistance", "Check my claim status"] if role == "customer" else []}

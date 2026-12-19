"""Proactive alerts for customers. Every alert is built from the customer's own policy, claims, car and city, and from
LaneSure's documents, and carries its sources, like an answer. Weather comes from Open-Meteo's free forecast API (no key)
when it is reachable, and otherwise from rainfall circulars in the data room. Nothing is invented: when a feed is not
configured (vehicle recalls), no alert of that kind is produced.

Triggers: weather and waterlogging, hail and storms, policy coverage gaps, claim documentation deadlines, upcoming
renewal with a personalised coverage review, planned road-trip assistance, vehicle recalls (feed hook)."""
import datetime as dt
import json
import os
import re
import time

import config
from agents.calculation_agent import completed_months, inr, wording_for_start
from services import database as db

CITY_COORDS = {"Mumbai": (19.076, 72.878), "Delhi": (28.614, 77.209), "Bengaluru": (12.972, 77.594),
               "Chennai": (13.083, 80.271), "Kolkata": (22.573, 88.364), "Hyderabad": (17.385, 78.487),
               "Pune": (18.520, 73.857), "Kolhapur": (16.705, 74.243), "Satara": (17.680, 74.018), "Nashik": (19.998, 73.790),
               "Mysuru": (12.296, 76.639), "Coimbatore": (11.017, 76.956), "Goa": (15.491, 73.828), "Gurugram": (28.459, 77.027),
               "Noida": (28.535, 77.391), "Ghaziabad": (28.669, 77.454), "Thane": (19.218, 72.978), "Sangli": (16.852, 74.581)}
ADDON_LABEL = {"ZD": "Nil Depreciation", "CON": "Consumables", "EP": "Engine Protect"}
_WX_CACHE = {}


def today():
    return config.TODAY


def _alert(kind, severity, title, body, actions=None, sources=None, expires=None):
    return {"id": f"{kind}-{abs(hash(title + body)) % 10**8}", "kind": kind, "severity": severity, "title": title,
            "body": body, "actions": actions or [], "sources": sources or [], "created": today().isoformat(),
            "expires": expires}


# ------------------------------------------------------------------ weather

def forecast(city):
    """Daily forecast for the next 3 days from Open-Meteo (free, no key). Returns None when unreachable."""
    if os.environ.get("WEATHER_ENABLED", "true").lower() != "true" or city not in CITY_COORDS:
        return None
    hit = _WX_CACHE.get(city)
    if hit and hit[0] > time.time() - 1800:
        return hit[1]
    try:
        import httpx
        lat, lon = CITY_COORDS[city]
        r = httpx.get("https://api.open-meteo.com/v1/forecast", timeout=6, params={
            "latitude": lat, "longitude": lon, "daily": "precipitation_sum,weather_code,wind_gusts_10m_max",
            "forecast_days": 3, "timezone": "Asia/Kolkata"})
        r.raise_for_status()
        d = r.json()["daily"]
        days = [{"date": d["time"][i], "rain_mm": d["precipitation_sum"][i] or 0, "code": d["weather_code"][i],
                 "gust_kmh": d["wind_gusts_10m_max"][i] or 0} for i in range(len(d["time"]))]
        _WX_CACHE[city] = (time.time(), days)
        return days
    except Exception:
        return None


def advisories_from_documents(kb, city):
    """Rainfall advisories in the data room (circulars and bulletins) that name the city and are recent."""
    out = []
    for c in kb.rules.get("circulars", []):
        text = " ".join(c.get("paras", {}).values())
        if re.search(r"rain|flood|waterlog", (c.get("subject") or "") + text, re.I) and city in text and c["issued"]:
            age = (today() - dt.date.fromisoformat(c["issued"])).days
            if 0 <= age <= 45:
                out.append((c, age))
    return out


def weather_alerts(kb, cust, pol):
    city = cust.get("city")
    addons = {a.strip().upper() for a in (pol.get("addons") or "").split(",") if a.strip()} if pol else set()
    no_ep = pol is not None and "EP" not in addons
    w = wording_for_start(kb.rules, pol["start_date"]) if pol else None
    days = forecast(city)
    alerts = []
    gap = (" Your current motor policy does not include Engine Protect cover, so water damage to the engine (for example "
           "after driving or cranking it in water) would not be covered." if no_ep else "")
    advice = (" Consider moving your vehicle to a safe, covered parking area before conditions worsen, and don't start or "
              "drive the car through standing water.")
    srcs = ([f"{w['file']}, exception E4"] if (w and no_ep) else []) + (["03_Addon_Covers_Wording.pdf, clause P1"] if no_ep else [])
    if days:
        heavy = [d for d in days if d["rain_mm"] >= 50]
        hail = [d for d in days if d["code"] in (96, 99)]
        storm = [d for d in days if d["code"] in (95, 96, 99) or d["gust_kmh"] >= 70]
        if heavy:
            d0 = heavy[0]
            alerts.append(_alert("weather_rain", "high", f"Heavy rainfall forecast in {city}",
                                 f"Heavy rainfall and waterlogging are forecast in your area ({d0['rain_mm']:.0f} mm on {d0['date']})."
                                 + gap + advice, ["Find covered parking", "Add Engine Protect at renewal" if no_ep else "Review cover"],
                                 ["Open-Meteo forecast"] + srcs, d0["date"]))
        if hail or storm:
            d0 = (hail or storm)[0]
            alerts.append(_alert("weather_hail" if hail else "weather_storm", "medium",
                                 f"{'Hail' if hail else 'Severe storm'} risk in {city}",
                                 f"{'Hail' if hail else 'A thunderstorm with strong winds'} is forecast on {d0['date']}. Park "
                                 f"under cover and away from trees and hoardings. Storm damage to the car is covered under own damage "
                                 f"(hail isn't named separately, so the surveyor confirms); take photos straight away if it happens.",
                                 ["Find covered parking"], ["Open-Meteo forecast", f"{w['file']}, clause C1" if w else ""], d0["date"]))
    else:
        for c, age in advisories_from_documents(kb, city):
            alerts.append(_alert("weather_rain", "high", f"Heavy rainfall advisory for {city}",
                                 f"Heavy rainfall and waterlogging have been reported in your area (LaneSure advisory of {c['issued']})."
                                 + gap + advice, ["Find covered parking"], [f"{c['file']}"] + srcs))
            break
    return alerts


# ------------------------------------------------------------------ policy, claims, renewal

def coverage_gap_alerts(kb, cust, pol):
    if not pol:
        return []
    addons = {a.strip().upper() for a in (pol.get("addons") or "").split(",") if a.strip()}
    age_start = completed_months(pol["registration_date"], pol["start_date"])
    flood_city = bool(db.one("SELECT 1 FROM claims WHERE cause LIKE 'flood%' AND loss_city = ? LIMIT 1", cust["city"])) or \
        bool(advisories_from_documents(kb, cust["city"]))
    gaps = []
    if "EP" not in addons and flood_city:
        gaps.append(("Engine Protect", f"{cust['city']} has had flood claims, and without Engine Protect water damage to the engine is excluded."))
    max_age = (kb.rules.get("addon") or {}).get("zd_max_age_years") or 5
    if "ZD" not in addons and age_start <= max_age * 12:
        gaps.append(("Nil Depreciation", "your car is young enough for it; without it, replaced plastic parts lose up to 40-50% to depreciation."))
    if "CON" not in addons:
        gaps.append(("Consumables", "engine oil, coolant, nuts and clips used in a repair are not paid without it."))
    if not gaps:
        return []
    return [_alert("coverage_gap", "low", "Your cover has gaps you may want to close",
                   "Your policy " + pol["policy_no"] + " doesn't include " + "; ".join(f"{n} ({why.rstrip('.')})" for n, why in gaps) + "."
                   + " You can add these at renewal.", ["Review cover at renewal"],
                   ["03_Addon_Covers_Wording.pdf, clauses N1 to N4, K1 and P1", "database: policies"])]


def claim_deadline_alerts(kb, cust):
    out = []
    for c in db.customer_claims(cust["customer_id"]):
        if c["status"] in ("settled", "rejected"):
            continue
        p = db.policy(c["policy_no"])
        w = wording_for_start(kb.rules, p["start_date"])
        docs = w["clauses"].get("F6", "")
        if c["status"] in ("intimated", "surveyed"):
            out.append(_alert("claim_documents", "medium", f"Documents for claim {c['claim_no']}",
                              f"To keep claim {c['claim_no']} moving, have these ready: {docs[0].lower() + docs[1:] if docs else 'claim form, driving licence, RC and repair invoice.'} "
                              f"LaneSure settles within 7 days of receiving the last document it needs.",
                              ["Upload documents"], [f"{w['file']}, clauses F5 and F6", "database: claims"]))
        elif c["status"] in ("assessed", "approved"):
            out.append(_alert("claim_documents", "medium", f"Claim {c['claim_no']} is nearly done",
                              f"Your claim is {c['status']}. Sign the discharge voucher in the LaneSure app and share bank details "
                              f"(for reimbursement) so the payment can be released; settlement follows within 7 days of the last document.",
                              ["Sign discharge voucher"], [f"{w['file']}, clause F5", "16_Motor_Claims_Manual_2026.pdf, Annexure A", "database: claims"]))
    return out


def renewal_alerts(kb, cust, pol):
    if not pol:
        return []
    days = (dt.date.fromisoformat(pol["end_date"]) - today()).days
    if not (0 <= days <= 45):
        return []
    paid_claim = db.one("SELECT 1 FROM claims WHERE policy_no = ? AND status IN ('settled','approved') LIMIT 1", pol["policy_no"])
    ncb_line = ("Because a claim was paid this policy year, your No Claim Bonus will be nil at renewal (it is lost, not "
                "reduced by one slab)." if paid_claim else f"You've had no paid claim this year, so your No Claim Bonus "
                f"should step up from {pol['ncb_pct']}% at renewal.")
    addons = {a.strip().upper() for a in (pol.get("addons") or "").split(",") if a.strip()}
    review = []
    renew_on = (dt.date.fromisoformat(pol["end_date"]) + dt.timedelta(days=1)).isoformat()
    nxt = wording_for_start(kb.rules, renew_on)
    if nxt and nxt.get("consumables_cap") and "CON" in addons:
        review.append(f"under the wording that will apply, consumables are capped at ₹{inr(nxt['consumables_cap'])} per claim")
    for a in kb.rules.get("addenda", []):
        if a["effective_from"] and renew_on >= a["effective_from"]:
            p_rate = a["schedule_a"].get("plastic", (None,))[0]
            if p_rate is not None:
                review.append(f"new depreciation rates apply to policies from {a['effective_from']} (plastic parts {p_rate}%)")
    age = completed_months(pol["registration_date"], renew_on)
    if "ZD" in addons and age > 60:
        review.append("Nil Depreciation can only be bought for cars up to 5 years old, so it may not be available this time")
    body = (f"Your policy {pol['policy_no']} ends on {pol['end_date']} ({days} days). {ncb_line} "
            + ("Things to review: " + "; ".join(review) + "." if review else "")
            + f" Your car's insured value (IDV) is ₹{inr(pol['idv'])} today; it is usually revised at renewal.")
    return [_alert("renewal", "medium", "Your renewal is coming up", body, ["Review and renew"],
                   [f"{nxt['file'] if nxt else ''}, clause G2", "20_Rate_Card_Addendum_RC-2027-01.pdf", "database: policies, claims"])]


def recall_alerts(cust, pol):
    """Hook for a manufacturer recall feed (RECALL_FEED_PATH: JSON list of {make, model, from_reg, to_reg, title, body,
    source}). No feed ships with the data room, so no recall alerts are produced unless one is configured."""
    path = os.environ.get("RECALL_FEED_PATH", "")
    if not (path and pol and os.path.exists(path)):
        return []
    out = []
    for r in json.load(open(path)):
        if r.get("make", "").lower() == pol["make"].lower() and r.get("model", "").lower() in ("", pol["model"].lower()):
            if r.get("from_reg", "0000") <= pol["registration_date"] <= r.get("to_reg", "9999"):
                out.append(_alert("recall", "high", r["title"], r["body"], ["Book a service visit"], [r.get("source", "recall feed")]))
    return out


def for_customer(kb, customer_id):
    cust = db.customer(customer_id) or _signup_profile(customer_id)
    if not cust:
        return []
    pols = [p for p in db.customer_policies(customer_id) if p["start_date"] <= today().isoformat() <= p["end_date"]]
    pol = pols[0] if pols else None
    alerts = []
    for fn in (lambda: weather_alerts(kb, cust, pol), lambda: claim_deadline_alerts(kb, cust),
               lambda: renewal_alerts(kb, cust, pol), lambda: coverage_gap_alerts(kb, cust, pol), lambda: recall_alerts(cust, pol)):
        try:
            alerts += fn()
        except Exception:
            continue
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(alerts, key=lambda a: order.get(a["severity"], 3))


def trip_plan(kb, customer_id, destination, start=None):
    """Planned road-trip assistance: what changes at the destination, from LaneSure's own rules and garage register."""
    from agents import claims_agent as ca
    from agents import policy_agent as pa
    R = kb.rules
    dest = next((c for c in CITY_COORDS if c.lower() == (destination or "").strip().lower()), (destination or "").strip().title())
    garages = [g for g in db.q("SELECT * FROM garages WHERE city = ?", dest)]
    cashless = []
    for g in garages:
        st = ca.garage_status(R, g["garage_id"], start or today().isoformat())
        if st["value"] == "yes":
            cashless.append(f"{g['garage_id']} {g['name']}")
    tow = pa.towing(R, f"towing in {dest}", city=dest)
    pols = [p for p in db.customer_policies(customer_id) if p["start_date"] <= today().isoformat() <= p["end_date"]]
    w = wording_for_start(R, pols[0]["start_date"]) if pols else pa.current_wording(R)
    lim = w.get("intimation") or {"n": 48, "unit": "hours"}
    days = forecast(dest)
    wx = ""
    if days:
        rain = max(d["rain_mm"] for d in days)
        wx = f" Forecast for {dest}: up to {rain:.0f} mm of rain in the next 3 days." + (" Expect waterlogging; avoid flooded roads." if rain >= 50 else "")
    body = (f"Trip to {dest}: " + (f"{len(cashless)} cashless network garages there ({', '.join(cashless[:4])}{'…' if len(cashless) > 4 else ''}). "
                                    if cashless else f"No LaneSure cashless garage is listed in {dest}; repairs there would be reimbursed. ")
            + (f"Towing is reimbursed up to ₹{inr(tow['value'])} per claim in {dest}. " if tow else "")
            + f"If anything happens, report it within {lim['n']} {lim['unit']} through the app, the helpline (8 AM to 10 PM, every day) or email, "
              f"and take photos with the number plate visible." + wx)
    return _alert("road_trip", "low", f"Road-trip assistance: {dest}", body, ["Save garage list"],
                  ["07_Network_Garages_as_of_2026-11-01.xlsx and weekly bulletins", "16_Motor_Claims_Manual_2026.pdf, section 7.3",
                   f"{w['file']}, clause F1", "Circular_LS-CL-2025-09.pdf, para 1"] + (["Open-Meteo forecast"] if days else []))


# ------------------------------------------------------------------ new customers (sign-up store, outside the claims DB)

SIGNUP_PATH = os.path.join("/tmp", "lanesure_signups.json")


def _signups():
    try:
        return json.load(open(SIGNUP_PATH))
    except Exception:
        return {}


def _signup_profile(customer_id):
    return _signups().get(customer_id)


def register(name, phone, city):
    data = _signups()
    digits = re.sub(r"\D", "", phone)[-10:]
    for k, v in data.items():
        if v["phone_digits"] == digits:
            return v
    cid = f"NC-{len(data) + 1:05d}"
    rec = {"customer_id": cid, "full_name": name.strip()[:80], "phone": phone, "phone_digits": digits,
           "city": (city or "").strip().title()[:40], "email": None, "preferred_language": None, "new": True}
    data[cid] = rec
    try:
        json.dump(data, open(SIGNUP_PATH, "w"))
    except OSError:
        pass
    return rec


def find_signup_by_phone(phone):
    digits = re.sub(r"\D", "", phone)[-10:]
    return next((v for v in _signups().values() if v["phone_digits"] == digits), None)

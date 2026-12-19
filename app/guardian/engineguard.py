"""EngineGuard: three signals about the engine's health, each screened with transparent rules.

  1. Engine sound      (guardian/audio.py) a short clip recorded while the vehicle is safely parked.
  2. OBD-II data       diagnostic trouble codes (DTCs), coolant temperature, idle RPM, battery voltage and other supported
                       readings, read by a compatible OBD-II device or app and sent here (or typed in).
  3. Service history   odometer, last service date and mileage, and LaneSure's own record of previous repairs (claims on
                       this vehicle), checked against common servicing intervals.

None of this diagnoses a fault or predicts a claim. Mechanical breakdown and wear and tear are not covered by own-damage
cover (exception E5), so EngineGuard is about prevention: it tells the customer when an inspection may be worth it."""
import datetime as dt
import re

from services import database as db

DTC = re.compile(r"^[PBCU][0-3][0-9A-F]{3}$")
DTC_GROUPS = [  # SAE J2012 powertrain groups (P0xxx generic). Kept to plain, non-diagnostic descriptions.
    (r"^P00", "fuel and air metering or auxiliary emission controls"),
    (r"^P01|^P02", "fuel and air metering"),
    (r"^P03", "ignition system or misfire"),
    (r"^P04", "auxiliary emission controls"),
    (r"^P05", "vehicle speed, idle control or auxiliary inputs"),
    (r"^P06", "engine computer or its outputs"),
    (r"^P07|^P08|^P09", "transmission"),
    (r"^P0A|^P0B|^P0C", "hybrid or electric drive"),
    (r"^P", "powertrain"), (r"^B", "body systems"), (r"^C", "chassis (brakes, steering, suspension)"),
    (r"^U", "vehicle network communication"),
]
SERIOUS = re.compile(r"^P03|^P0A|^P0217|^P0218|^P0524|^P0520|^P052")  # misfire, hybrid drive, overheating, oil pressure
SERVICE_KM, SERVICE_MONTHS = 10000, 12


def _group(code):
    for pat, label in DTC_GROUPS:
        if re.match(pat, code):
            return label
    return "other systems"


def analyze_obd(data):
    """data: {dtc_codes: [str], coolant_temp_c, idle_rpm, battery_v, oil_pressure_kpa, fuel_trim_pct, check_engine_light}.
    Returns {result, severity, findings, notes}. result: ok, attention, inspection, insufficient."""
    codes = []
    for c in data.get("dtc_codes") or []:
        c = str(c).strip().upper()
        if not DTC.match(c):
            raise ValueError(f"'{c}' is not a valid diagnostic trouble code (format like P0301).")
        codes.append(c)
    def num(k, lo, hi):
        v = data.get(k)
        if v in (None, ""):
            return None
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"{k} must be a number.")
        if not lo <= v <= hi:
            raise ValueError(f"{k} = {v} is outside the range a sensor can report ({lo} to {hi}).")
        return v
    temp, rpm = num("coolant_temp_c", -40, 150), num("idle_rpm", 0, 8000)
    batt, oil, trim = num("battery_v", 0, 20), num("oil_pressure_kpa", 0, 1000), num("fuel_trim_pct", -50, 50)
    mil = bool(data.get("check_engine_light"))
    if not codes and all(v is None for v in (temp, rpm, batt, oil, trim)) and not mil:
        return {"result": "insufficient", "severity": "informational", "findings": [],
                "notes": ["No readings were provided. Connect a compatible OBD-II reader with the engine idling and send its data."]}
    findings, worst = [], 0
    for c in codes:
        serious = bool(SERIOUS.match(c))
        findings.append({"signal": f"Trouble code {c}", "meaning": f"stored for the {_group(c)}", "level": 2 if serious else 1})
    if temp is not None and temp >= 105:
        findings.append({"signal": f"Coolant at {temp:.0f} °C", "meaning": "the engine is running hot (normal is about 85 to 100 °C)", "level": 2})
    if rpm is not None and (rpm < 550 or rpm > 1100):
        findings.append({"signal": f"Idle at {rpm:.0f} RPM", "meaning": "idle speed is outside the usual 600 to 1,000 RPM", "level": 1})
    if batt is not None and batt < 12.2:
        findings.append({"signal": f"Battery at {batt:.1f} V", "meaning": "the battery or charging looks weak (healthy is 12.4 V or more at rest)", "level": 1})
    if oil is not None and oil < 70:
        findings.append({"signal": f"Oil pressure {oil:.0f} kPa", "meaning": "oil pressure is low for an idling engine", "level": 2})
    if trim is not None and abs(trim) > 15:
        findings.append({"signal": f"Fuel trim {trim:+.0f}%", "meaning": "the engine is correcting its fuel mixture a lot", "level": 1})
    if mil:
        findings.append({"signal": "Check-engine light on", "meaning": "the car's own computer has flagged a fault", "level": 1})
    worst = max([f["level"] for f in findings] or [0])
    result = {0: "ok", 1: "attention", 2: "inspection"}[worst]
    sev = {0: "informational", 1: "low", 2: "moderate"}[worst]
    notes = (["All the readings provided are within usual ranges."] if result == "ok" else
             ["These readings point to the area to check, not to a specific fault. A mechanic can confirm with a full scan."])
    return {"result": result, "severity": sev, "findings": findings, "notes": notes}


def analyze_service(customer_id, data):
    """data: {odometer_km, last_service_date (YYYY-MM-DD), last_service_km}. Adds LaneSure's own repair history (claims)."""
    from agents.policy_agent import today
    pols = db.customer_policies(customer_id) or []
    pol = pols[0] if pols else None
    def num(k):
        v = data.get(k)
        if v in (None, ""):
            return None
        try:
            v = int(float(v))
        except (TypeError, ValueError):
            raise ValueError(f"{k} must be a number.")
        if not 0 <= v <= 2_000_000:
            raise ValueError(f"{k} looks wrong.")
        return v
    odo, last_km = num("odometer_km"), num("last_service_km")
    last = data.get("last_service_date")
    if last:
        try:
            last = dt.date.fromisoformat(str(last))
        except ValueError:
            raise ValueError("last_service_date must be a date like 2026-06-15.")
    on = dt.date.fromisoformat(str(today()))
    findings = []
    if last and last > on:
        raise ValueError("The last service date is in the future.")
    if odo is not None and last_km is not None:
        if last_km > odo:
            raise ValueError("The last service mileage is higher than the current odometer reading.")
        since = odo - last_km
        if since >= SERVICE_KM:
            findings.append({"signal": f"{since:,} km since the last service", "meaning": f"past the usual {SERVICE_KM:,} km interval", "level": 2})
        elif since >= SERVICE_KM * 0.85:
            findings.append({"signal": f"{since:,} km since the last service", "meaning": "a service is due soon", "level": 1})
    if last:
        months = (on.year - last.year) * 12 + on.month - last.month
        if months >= SERVICE_MONTHS:
            findings.append({"signal": f"{months} months since the last service", "meaning": f"past the usual {SERVICE_MONTHS}-month interval", "level": 2})
        elif months >= SERVICE_MONTHS - 2:
            findings.append({"signal": f"{months} months since the last service", "meaning": "a service is due soon", "level": 1})
    repairs = []
    if pol:
        regs = [p["policy_no"] for p in pols if p["registration_no"] == pol["registration_no"]]
        for c in db.q("SELECT claim_no, loss_date, cause, status FROM claims WHERE policy_no IN (%s) ORDER BY loss_date"
                      % ",".join("?" * len(regs)), *regs):
            repairs.append({"claim_no": c["claim_no"], "date": c["loss_date"], "cause": c["cause"].replace("_", " "), "status": c["status"]})
        causes = {}
        for r in repairs:
            causes[r["cause"]] = causes.get(r["cause"], 0) + 1
        for cause, n in causes.items():
            if n >= 2 and not re.search(r"collision|theft|accident", cause):
                findings.append({"signal": f"{n} {cause} claims on this car", "meaning": "a recurring problem worth raising with your garage", "level": 1})
    if odo is None and not last and not repairs:
        return {"result": "insufficient", "severity": "informational", "findings": [], "repairs": [],
                "notes": ["Add your odometer reading and last service date to check servicing."]}
    worst = max([f["level"] for f in findings] or [0])
    return {"result": {0: "ok", 1: "attention", 2: "service_due"}[worst], "severity": {0: "informational", 1: "low", 2: "low"}[worst],
            "findings": findings, "repairs": repairs, "vehicle": f"{pol['make']} {pol['model']} ({pol['registration_no']})" if pol else None,
            "notes": ["Servicing intervals vary by maker; your owner's manual has the exact schedule." if findings else
                      "Servicing looks up to date from what you've told us."]}

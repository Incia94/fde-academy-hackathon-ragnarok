"""LaneSure Guardian HTTP API. Every endpoint needs a signed-in session (Bearer token); a customer only ever sees and acts on
their own events and notifications. Staff may ingest area events (weather, disaster) but never read a customer's
notifications. The Live Demo Simulator (/demo/*) exists only when DEMO_MODE=true."""
import hashlib
import os

from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field

from guardian import assist, audio, pipeline, samples, store, telematics, weather
from services import auth, killswitch

router = APIRouter()
STATE = {"get": None}  # set by main: a function returning (kb, index)
MAX_AUDIO = 8 * 1024 * 1024


def demo_mode():
    return os.environ.get("DEMO_MODE", "true").lower() == "true"  # the app shows the simulator only with ?demo=1


DEMO_CUSTOMER = os.environ.get("DEMO_CUSTOMER_ID", "CU-10027")


def _user(authorization):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Sign in required.")
    u = auth.user_from_token(authorization.split(" ", 1)[1])
    if not u:
        raise HTTPException(401, "Session expired. Please sign in again.")
    return u


def _customer(authorization):
    u = _user(authorization)
    if u["role"] != "customer":
        raise HTTPException(403, "Guardian is for customers' own vehicles.")
    return u["id"]


def _paused():
    if killswitch.blocked("alerts"):
        raise HTTPException(503, killswitch.MESSAGE)


def _kb():
    return STATE["get"]()


# ------------------------------------------------------------------ consent and status
class Consent(BaseModel):
    location: bool | None = None
    microphone: bool | None = None
    notifications: bool | None = None


@router.get("/guardian/status")
def status(authorization: str | None = Header(default=None)):
    cid = _customer(authorization)
    from services import database as db
    c = db.customer(cid) or {}
    pol = pipeline._policy(cid)
    ns = store.notifications(cid, 100)
    return {"customer_id": cid, "consents": store.consents(cid), "registered_location": c.get("city"),
            "vehicle": f"{pol['make']} {pol['model']} ({pol['registration_no']})" if pol else None,
            "policy_no": pol["policy_no"] if pol else None, "unread": sum(1 for n in ns if not n["read"]),
            "has_engine_baseline": store.baseline(cid) is not None, "demo_mode": demo_mode(),
            "live_feeds": weather.live_enabled(), "audio_method": "librosa" if audio.HAVE_LIBROSA else "numpy",
            "features": {"engine_sense": True, "impact_sense": "simulated telematics", "geo_guard": True},
            "paused": killswitch.blocked("alerts")}


@router.post("/guardian/consent")
def set_consent(c: Consent, authorization: str | None = Header(default=None)):
    cid = _customer(authorization)
    for k, v in c.model_dump().items():
        if v is not None:
            store.set_consent(cid, k, v)
    return {"consents": store.consents(cid)}


# ------------------------------------------------------------------ EngineSense
@router.post("/guardian/audio/analyze")
async def analyze_audio(authorization: str | None = Header(default=None), file: UploadFile | None = File(default=None),
                        sample: str | None = Form(default=None), save_as_baseline: bool = Form(default=False)):
    cid = _customer(authorization)
    _paused()
    if sample:
        if sample not in ("normal", "unusual"):
            raise HTTPException(422, "sample must be 'normal' or 'unusual'.")
        data, src = samples.read(sample), f"demonstration sample ({sample})"
    else:
        if file is None:
            raise HTTPException(422, "Send a recording (file) or choose a demonstration sample.")
        if not store.consents(cid)["microphone"]:
            raise HTTPException(403, "Please allow LaneSure to use your engine recordings first (microphone consent).")
        data = await file.read(MAX_AUDIO + 1)
        if len(data) > MAX_AUDIO:
            raise HTTPException(413, "The recording is too large (max 8 MB). Record 5 to 15 seconds.")
        src = "your recording"
    try:
        base = None if sample else store.baseline(cid)
        r = audio.assess(data, source=src, baseline=base)
    except audio.AudioError as e:
        raise HTTPException(422, str(e))
    r["demonstration"] = bool(sample)
    if save_as_baseline and not sample:
        if r["result"] == "insufficient":
            raise HTTPException(422, "That recording isn't clear enough to use as your baseline.")
        store.save_baseline(cid, r["profile"])
        r["baseline_saved"] = True
        r.pop("profile", None)
        return r
    profile = r.pop("profile", None)  # noqa: F841
    kb, index = _kb()
    ev = pipeline.process({"source": "engine_audio", "type": r["result"], "customer_id": cid, "simulated": bool(sample),
                           "payload": {"result": r["result"], "label": r["label"], "anomaly_index": r.get("anomaly_index"),
                                       "threshold": r["threshold"], "notes": r.get("notes", []), "demo_sample": bool(sample),
                                       "compared_with": r.get("compared_with"), "sha1": hashlib.sha1(data).hexdigest()}},
                          kb, index)
    r["event"] = {"id": ev["event_id"], "status": ev["status"], "notifications": ev["notifications"]}
    return r


@router.get("/guardian/audio/samples")
def audio_samples():
    return {"samples": [{"key": "normal", "label": "Normal idle (demonstration)", "url": "/static/guardian/demo_normal_engine.wav"},
                        {"key": "unusual", "label": "Unusual sounds (demonstration)", "url": "/static/guardian/demo_unusual_engine.wav"}]}


# ------------------------------------------------------------------ EngineGuard: OBD-II and service history
class OBD(BaseModel):
    dtc_codes: list[str] = Field(default_factory=list, max_length=30)
    coolant_temp_c: float | None = None
    idle_rpm: float | None = None
    battery_v: float | None = None
    oil_pressure_kpa: float | None = None
    fuel_trim_pct: float | None = None
    check_engine_light: bool = False
    source: str = Field(default="manual", max_length=40)  # "manual" or the device/app that sent it


@router.post("/guardian/obd")
def obd(o: OBD, authorization: str | None = Header(default=None)):
    cid = _customer(authorization)
    _paused()
    from guardian import engineguard
    try:
        r = engineguard.analyze_obd(o.model_dump())
    except ValueError as e:
        raise HTTPException(422, str(e))
    kb, index = _kb()
    ev = pipeline.process({"source": "obd", "type": r["result"], "customer_id": cid, "simulated": False,
                           "payload": {**r, "device": o.source}}, kb, index)
    r["event"] = {"id": ev["event_id"], "status": ev["status"], "notifications": ev["notifications"]}
    return r


class Service(BaseModel):
    odometer_km: float | None = None
    last_service_date: str | None = Field(default=None, max_length=10)
    last_service_km: float | None = None


@router.post("/guardian/service-history")
def service_history(sv: Service, authorization: str | None = Header(default=None)):
    cid = _customer(authorization)
    _paused()
    from guardian import engineguard
    try:
        r = engineguard.analyze_service(cid, sv.model_dump())
    except ValueError as e:
        raise HTTPException(422, str(e))
    kb, index = _kb()
    if r["result"] != "insufficient":
        ev = pipeline.process({"source": "service", "type": r["result"], "customer_id": cid, "simulated": False,
                               "payload": r}, kb, index)
        r["event"] = {"id": ev["event_id"], "status": ev["status"], "notifications": ev["notifications"]}
    return r


# ------------------------------------------------------------------ ImpactSense
class Telemetry(BaseModel):
    readings: list[dict] | None = None
    scenario: str | None = None


@router.post("/guardian/telemetry")
def telemetry(t: Telemetry, authorization: str | None = Header(default=None)):
    cid = _customer(authorization)
    _paused()
    if t.scenario:
        if t.scenario not in telematics.SCENARIOS:
            raise HTTPException(422, f"Unknown scenario. Use one of {list(telematics.SCENARIOS)}.")
        readings, simulated = telematics.scenario(t.scenario), True
    elif t.readings:
        readings, simulated = t.readings, True  # the web prototype only ever receives simulated readings
    else:
        raise HTTPException(422, "Send readings or a scenario.")
    kb, index = _kb()
    ev = pipeline.process({"source": "telematics", "type": t.scenario or "readings", "customer_id": cid, "simulated": simulated,
                           "payload": {"readings": readings, "scenario": t.scenario}}, kb, index)
    if ev["status"] == "invalid":
        raise HTTPException(422, ev["error"])
    a = ev.get("assessment") or {}
    return {"simulated": True, "classification": a.get("classification"), "label": a.get("label"), "severity": a.get("severity"),
            "signals": a.get("signals"), "event": {"id": ev["event_id"], "status": ev["status"],
                                                   "notifications": ev["notifications"]},
            "trace": [s["stage"] for s in ev["stages"]], "readings_preview": _preview(readings)}


def _preview(readings, points=120):
    step = max(1, len(readings) // points)
    out = []
    for r in readings[::step]:
        g = (float(r.get("ax", 0)) ** 2 + float(r.get("ay", 0)) ** 2) ** 0.5
        out.append({"t": round(float(r.get("t", 0)), 2), "g": round(g, 2), "speed": round(float(r.get("speed_kmh", 0)), 1)})
    return out


# ------------------------------------------------------------------ GeoGuard
@router.get("/guardian/weather-alerts")
def weather_alerts(authorization: str | None = Header(default=None)):
    cid = _customer(authorization)
    _paused()
    if not store.consents(cid)["location"]:
        return {"consent_required": True, "alerts": [],
                "message": "Allow LaneSure to use your registered vehicle location to receive weather and disaster alerts."}
    from services import database as db
    city = (db.customer(cid) or pipeline._customer(cid) or {}).get("city")
    live = weather.live_alerts(city) if city else []
    kb, index = _kb()
    out = []
    for a in live:
        ev = pipeline.process({"source": "disaster" if a["provider"].startswith("NDMA") else "weather", "type": a["hazard"],
                               "customer_id": cid, "area": city, "simulated": False,
                               "payload": {**a, "key": a["key"]}}, kb, index)
        out.append({**a, "event_id": ev["event_id"], "status": ev["status"]})
    return {"consent_required": False, "location": city, "live_feeds": weather.live_enabled(), "alerts": out,
            "note": "Live alerts from NDMA SACHET and Open-Meteo when reachable. Simulated alerts come only from the Live Demo "
                    "Simulator and are labelled."}


# ------------------------------------------------------------------ events and notifications
class Event(BaseModel):
    source: str
    type: str = ""
    customer_id: str | None = None
    area: str | None = Field(default=None, max_length=80)
    payload: dict = {}
    simulated: bool = True
    dedupe_key: str | None = Field(default=None, max_length=80)


@router.post("/events/ingest")
def ingest(e: Event, authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
    """Customers may ingest events about their own vehicle only. Area events (weather, disaster) come from staff or an
    operator integration holding ADMIN_TOKEN."""
    import hmac
    admin = os.environ.get("ADMIN_TOKEN")
    is_admin = bool(admin and x_admin_token and hmac.compare_digest(admin, x_admin_token))
    if not is_admin:
        u = _user(authorization)
        if u["role"] == "customer":
            if e.customer_id and e.customer_id != u["id"]:
                raise HTTPException(403, "You can only send events about your own vehicle.")
            e.customer_id = u["id"]
        elif e.source not in ("weather", "disaster"):
            raise HTTPException(403, "Staff can only send area events (weather or disaster).")
    _paused()
    kb, index = _kb()
    r = pipeline.process(e.model_dump(), kb, index)
    if r["status"] == "invalid":
        raise HTTPException(422, r["error"])
    return {k: v for k, v in r.items() if k != "assessment"} | {"severity": (r.get("assessment") or {}).get("severity")}


@router.get("/notifications")
def notifications(authorization: str | None = Header(default=None)):
    cid = _customer(authorization)
    ns = store.notifications(cid)
    return {"unread": sum(1 for n in ns if not n["read"]), "notifications": ns}


def _own(nid, cid):
    n = store.notification(nid)
    if not n or n["customer_id"] != cid:
        raise HTTPException(404, "Notification not found.")
    return n


@router.patch("/notifications/{nid}/read")
def read(nid: str, authorization: str | None = Header(default=None)):
    cid = _customer(authorization)
    _own(nid, cid)
    store.mark_read(nid)
    return {"id": nid, "read": True}


class Respond(BaseModel):
    action: str = Field(..., max_length=60)


@router.post("/notifications/{nid}/respond")
def respond(nid: str, r: Respond, authorization: str | None = Header(default=None)):
    cid = _customer(authorization)
    n = _own(nid, cid)
    kb, index = _kb()
    try:
        return {"id": nid, **assist.respond(kb, index, n, r.action, cid)}
    except ValueError as e:
        raise HTTPException(422, str(e))


# ------------------------------------------------------------------ Live Demo Simulator
class Demo(BaseModel):
    scenario: str


DEMO_SCENARIOS = {"engine_anomaly": "Trigger engine sound anomaly", "collision": "Trigger possible vehicle collision",
                  "false_positive": "Trigger false-positive impact", "weather_warning": "Trigger severe weather warning",
                  "regional_disaster": "Trigger confirmed regional disaster exposure", "reset": "Reset demo"}


@router.get("/demo/scenarios")
def demo_scenarios(authorization: str | None = Header(default=None)):
    if not demo_mode():
        raise HTTPException(404, "Not found.")
    _user(authorization)
    return {"scenarios": DEMO_SCENARIOS, "demo_customer": DEMO_CUSTOMER}


@router.post("/demo/trigger")
def demo_trigger(d: Demo, authorization: str | None = Header(default=None)):
    """Sends a scripted event through the same backend pipeline as a real one. The target is the signed-in customer (or the
    preconfigured demo customer when a staff member runs the demo)."""
    if not demo_mode():
        raise HTTPException(404, "Not found.")
    u = _user(authorization)
    cid = u["id"] if u["role"] == "customer" else DEMO_CUSTOMER
    if d.scenario not in DEMO_SCENARIOS:
        raise HTTPException(422, f"Unknown scenario. Use one of {list(DEMO_SCENARIOS)}.")
    if d.scenario == "reset":
        store.reset(cid)
        return {"scenario": "reset", "customer_id": cid, "message": "Demo events and notifications cleared."}
    _paused()
    kb, index = _kb()
    from services import database as db
    city = (db.customer(cid) or pipeline._customer(cid) or {}).get("city") or "Pune"
    if d.scenario == "engine_anomaly":
        data = samples.read("unusual")
        r = audio.assess(data, source="demonstration sample (unusual)")
        raw = {"source": "engine_audio", "type": r["result"], "customer_id": cid, "simulated": True,
               "payload": {"result": r["result"], "label": r["label"], "anomaly_index": r.get("anomaly_index"),
                           "threshold": r["threshold"], "notes": r.get("notes", []), "demo_sample": True,
                           "compared_with": r.get("compared_with"), "sha1": hashlib.sha1(data).hexdigest()}}
    elif d.scenario in ("collision", "false_positive"):
        sc = "collision" if d.scenario == "collision" else "pothole"
        raw = {"source": "telematics", "type": sc, "customer_id": cid, "simulated": True,
               "payload": {"readings": telematics.scenario(sc), "scenario": sc}}
    elif d.scenario == "weather_warning":
        a = weather.mock_alert(city, "heavy_rainfall", "preventive")
        raw = {"source": "weather", "type": a["hazard"], "area": city, "simulated": True, "payload": a}
    else:
        a = weather.mock_alert(city, "flood", "post_event")
        raw = {"source": "disaster", "type": a["hazard"], "area": city, "simulated": True, "payload": a}
    if raw["source"] in ("weather", "disaster") and not store.consents(cid)["location"]:
        return {"scenario": d.scenario, "customer_id": cid, "status": "needs_consent", "notifications": [],
                "hint": "No notification: location-based alerts are off for this customer. Turn on location in Guardian first."}
    r = pipeline.process(raw, kb, index)
    return {"scenario": d.scenario, "customer_id": cid, "event_id": r["event_id"], "status": r["status"],
            "notifications": r["notifications"], "skipped": r.get("skipped", []),
            "stages": [{k: v for k, v in s.items()} for s in r["stages"]],
            "hint": ("Duplicate event: already processed, so no second notification. Use Reset demo to run it again."
                     if r["status"] == "duplicate" else None)}

"""LaneSure Guardian: EngineSense, ImpactSense, GeoGuard, the event pipeline, notifications and the demo simulator."""
import io
import os
import wave

import numpy as np
import pytest

os.environ["GUARDIAN_LIVE_FEEDS"] = "false"
os.environ["WEATHER_ENABLED"] = "false"

PUNE, OTHER = "CU-10027", "CU-11971"  # Pune customer (demo), Coimbatore customer


def _tok(cid):
    from services import auth
    auth.send_otp(cid)
    return {"Authorization": f"Bearer {auth.verify_otp(cid, '000000')[0]}"}


@pytest.fixture
def H(client):
    from guardian import store
    store.reset(PUNE)
    store.set_consent(PUNE, "location", False)
    store.set_consent(PUNE, "microphone", True)
    return _tok(PUNE)


def _wav(y, sr=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


# ------------------------------------------------------------------ EngineSense
def test_normal_and_anomalous_samples():
    from guardian import audio, samples
    assert audio.assess(samples.read("normal"))["result"] == "normal"
    r = audio.assess(samples.read("unusual"))
    assert r["result"] == "anomaly" and r["anomaly_index"] > r["threshold"]


def test_unsupported_and_corrupted_audio_are_rejected(client, H):
    from guardian import audio
    with pytest.raises(audio.AudioError):
        audio.decode(b"%PDF-1.4 this is not audio" * 10)
    with pytest.raises(audio.AudioError):
        audio.decode(b"RIFF\x00\x00\x00\x00WAVEfmt " + b"\x00" * 60)
    r = client.post("/guardian/audio/analyze", headers=H, files={"file": ("x.ogg", b"OggS" + b"\x01" * 400, "audio/ogg")})
    assert r.status_code == 422


def test_low_quality_recordings_are_insufficient():
    from guardian import audio
    assert audio.assess(_wav(np.zeros(16000 * 5) + 0.0005))["result"] == "insufficient"         # silent
    assert audio.assess(_wav(np.random.default_rng(1).normal(0, 0.2, 16000 * 5)))["result"] == "insufficient"  # noise
    from guardian import samples
    short = samples.wav_bytes(samples._engine(1.0, 800, 9))
    assert audio.assess(short)["result"] == "insufficient"


def test_engine_anomaly_creates_a_notification_without_diagnosis(client, H):
    r = client.post("/guardian/audio/analyze", headers=H, data={"sample": "unusual"}).json()
    assert r["result"] == "anomaly" and r["demonstration"] and r["event"]["notifications"]
    n = client.get("/notifications", headers=H).json()["notifications"][0]
    assert n["body"].startswith("Your recent engine recording differs from") and "does not confirm a mechanical fault" in n["body"]
    assert n["actions"] == ["Find a garage", "Check engine protection cover", "Dismiss"] and n["why"]["badge"] == "Inspection recommended"
    assert "not a probability" in " ".join(n["why"]["limitations"]) and "demonstration" in n["title"]
    assert "not covered" in n["why"]["policy"]  # mechanical breakdown (E5), stated honestly


def test_recording_needs_microphone_consent(client, H):
    from guardian import samples, store
    store.set_consent(PUNE, "microphone", False)
    r = client.post("/guardian/audio/analyze", headers=H, files={"file": ("e.wav", samples.read("normal"), "audio/wav")})
    assert r.status_code == 403


# ------------------------------------------------------------------ ImpactSense
@pytest.mark.parametrize("sc,cls,notify", [("normal", "normal", False), ("hard_braking", "hard_braking", False),
                                           ("pothole", "pothole_impact", True), ("collision", "possible_collision", True)])
def test_telematics_scenarios(client, H, sc, cls, notify):
    r = client.post("/guardian/telemetry", headers=H, json={"scenario": sc}).json()
    assert r["classification"] == cls and r["simulated"] is True
    assert bool(r["event"]["notifications"]) == notify


def test_collision_notification_and_actions_never_auto_submit(client, H):
    client.post("/guardian/telemetry", headers=H, json={"scenario": "collision"})
    n = client.get("/notifications", headers=H).json()["notifications"][0]
    assert n["body"] == "A possible vehicle impact has been detected. Are you and your passengers safe?"
    assert n["actions"] == ["I am safe", "I need emergency assistance", "My vehicle is damaged", "False alarm"]
    r = client.post(f"/notifications/{n['id']}/respond", headers=H, json={"action": "I need emergency assistance"}).json()
    assert "112" in r["message"] and "has not called anyone" in r["message"]
    r = client.post(f"/notifications/{n['id']}/respond", headers=H, json={"action": "My vehicle is damaged"}).json()
    assert r["open_chat"] and "Can the car be driven safely?" in r["reply"]["answer"]
    a = client.post("/ask", headers=H, json={"question": "No, I need towing", "conversation_id": r["conversation_id"]}).json()
    assert "towing" in a["answer"].lower() and "DR-" not in a["answer"]  # nothing is submitted without confirmation


def test_false_alarm_is_recorded(client, H):
    client.post("/guardian/telemetry", headers=H, json={"scenario": "collision"})
    n = client.get("/notifications", headers=H).json()["notifications"][0]
    client.post(f"/notifications/{n['id']}/respond", headers=H, json={"action": "False alarm"})
    assert client.get("/notifications", headers=H).json()["notifications"][0]["status"] == "false_positive"


def test_invalid_readings_rejected(client, H):
    r = client.post("/guardian/telemetry", headers=H, json={"readings": [{"t": 0, "ax": "x"}] * 6})
    assert r.status_code == 422


# ------------------------------------------------------------------ GeoGuard
def test_missing_location_consent_blocks_weather_alerts(client, H):
    assert client.get("/guardian/weather-alerts", headers=H).json()["consent_required"]
    r = client.post("/demo/trigger", headers=H, json={"scenario": "weather_warning"}).json()
    assert not r["notifications"] and "location" in r["hint"]


def test_weather_alert_matching_and_non_matching_locations(client, H):
    from guardian import pipeline, store, weather
    store.set_consent(PUNE, "location", True)
    store.set_consent(OTHER, "location", True)
    store.reset(OTHER)
    from guardian import api
    kb, index = api.STATE["get"]()
    r = pipeline.process({"source": "weather", "area": "Pune", "simulated": True,
                          "payload": weather.mock_alert("Pune", "heavy_rainfall", "preventive")}, kb, index)
    owners = {store.notification(n)["customer_id"] for n in r["notifications"]}
    assert PUNE in owners and OTHER not in owners  # Coimbatore customer is not matched
    n = store.notification([x for x in r["notifications"] if store.notification(x)["customer_id"] == PUNE][0])
    assert n["body"].startswith("Heavy rainfall is forecast near your registered vehicle location.")
    assert "Engine Protect" in n["why"]["policy"]  # Kia Sonet policy has no EP
    assert "does not mean your vehicle was damaged" in " ".join(n["why"]["limitations"])


def test_post_event_disaster_notification_and_unsupported_coverage(client, H):
    from guardian import api, pipeline, store, weather
    store.set_consent(PUNE, "location", True)
    kb, index = api.STATE["get"]()
    r = pipeline.process({"source": "disaster", "area": "Pune", "simulated": True,
                          "payload": weather.mock_alert("Pune", "landslide", "post_event")}, kb, index)
    n = store.notification([x for x in r["notifications"] if store.notification(x)["customer_id"] == PUNE][0])
    assert "Was your vehicle affected?" in n["body"]
    assert "doesn't name landslide" in n["why"]["policy"] and n["why"]["escalation"]  # no invented cover; human review
    assert not pipeline.BANNED.search(n["why"]["policy"])


# ------------------------------------------------------------------ pipeline, notifications, security
def test_duplicate_events_are_ignored(client, H):
    a = client.post("/guardian/telemetry", headers=H, json={"scenario": "collision"}).json()
    b = client.post("/guardian/telemetry", headers=H, json={"scenario": "collision"}).json()
    assert a["event"]["status"] == "processed" and b["event"]["status"] == "duplicate" and not b["event"]["notifications"]


def test_unauthenticated_requests_are_refused(client):
    for m, u in [("get", "/guardian/status"), ("get", "/notifications"), ("get", "/guardian/weather-alerts"),
                 ("post", "/demo/trigger"), ("post", "/guardian/telemetry")]:
        r = getattr(client, m)(u, json={"scenario": "collision"}) if m == "post" else client.get(u)
        assert r.status_code == 401, u


def test_customers_cannot_touch_each_others_notifications(client, H):
    client.post("/guardian/telemetry", headers=H, json={"scenario": "collision"})
    nid = client.get("/notifications", headers=H).json()["notifications"][0]["id"]
    other = _tok(OTHER)
    assert client.patch(f"/notifications/{nid}/read", headers=other).status_code == 404
    assert client.post(f"/notifications/{nid}/respond", headers=other, json={"action": "False alarm"}).status_code == 404
    assert nid not in [n["id"] for n in client.get("/notifications", headers=other).json()["notifications"]]
    r = client.post("/events/ingest", headers=other, json={"source": "telematics", "customer_id": PUNE,
                                                          "payload": {"readings": []}})
    assert r.status_code == 403


def test_notification_read_and_dismiss(client, H):
    client.post("/guardian/telemetry", headers=H, json={"scenario": "pothole"})
    d = client.get("/notifications", headers=H).json()
    n = d["notifications"][0]
    assert d["unread"] >= 1 and not n["read"]
    client.patch(f"/notifications/{n['id']}/read", headers=H)
    client.post(f"/notifications/{n['id']}/respond", headers=H, json={"action": "Dismiss"})
    n2 = [x for x in client.get("/notifications", headers=H).json()["notifications"] if x["id"] == n["id"]][0]
    assert n2["read"] and n2["status"] == "dismissed"
    assert client.post(f"/notifications/{n['id']}/respond", headers=H, json={"action": "Hack"}).status_code == 422


def test_missing_policy_is_handled(client):
    from guardian import api, pipeline, store, telematics
    from services import alerts
    mobile = "9" + str(int(np.random.default_rng().integers(10**8, 10**9)))
    cid = alerts.register("Test Person", mobile, "Pune")["customer_id"]
    kb, index = api.STATE["get"]()
    r = pipeline.process({"source": "telematics", "customer_id": cid, "simulated": True,
                          "payload": {"readings": telematics.scenario("collision")}}, kb, index)
    n = store.notification(r["notifications"][0])
    assert "couldn't find an active LaneSure policy" in n["why"]["policy"] and n["why"]["escalation"]


def test_demo_trigger_runs_the_full_pipeline(client, H):
    r = client.post("/demo/trigger", headers=H, json={"scenario": "collision"}).json()
    stages = [s["stage"] for s in r["stages"]]
    assert stages == ["ingestion", "validation", "deduplication", "risk_assessment", "customer_matching", "policy_context",
                      "action_decision", "response_generation", "guardrails", "notification_delivery"]
    assert client.post("/demo/trigger", headers=H, json={"scenario": "reset"}).json()["scenario"] == "reset"
    assert client.get("/notifications", headers=H).json()["notifications"] == []


def test_demo_simulator_is_off_without_demo_mode(client, H, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    assert client.post("/demo/trigger", headers=H, json={"scenario": "collision"}).status_code == 404


def test_rate_limit_spares_high_severity(client, H, monkeypatch):
    from guardian import pipeline
    monkeypatch.setattr(pipeline, "MAX_PER_HOUR", 0)
    assert not client.post("/guardian/telemetry", headers=H, json={"scenario": "pothole"}).json()["event"]["notifications"]
    assert client.post("/guardian/telemetry", headers=H, json={"scenario": "collision"}).json()["event"]["notifications"]


# ------------------------------------------------------------------ EngineGuard: OBD-II and service history
def test_obd_readings(client, H):
    r = client.post("/guardian/obd", headers=H, json={"dtc_codes": ["P0301"], "coolant_temp_c": 108, "idle_rpm": 800}).json()
    assert r["result"] == "inspection" and r["event"]["notifications"]
    ok = client.post("/guardian/obd", headers=H, json={"coolant_temp_c": 90, "idle_rpm": 800, "battery_v": 12.6}).json()
    assert ok["result"] == "ok" and not ok["event"]["notifications"]
    assert client.post("/guardian/obd", headers=H, json={"dtc_codes": ["ZZZ"]}).status_code == 422
    assert client.post("/guardian/obd", headers=H, json={"coolant_temp_c": 999}).status_code == 422
    assert client.post("/guardian/obd", json={"dtc_codes": ["P0301"]}).status_code == 401


def test_service_history(client, H):
    r = client.post("/guardian/service-history", headers=H, json={"odometer_km": 48000, "last_service_date": "2025-09-10",
                                                                  "last_service_km": 36000}).json()
    assert r["result"] == "service_due" and r["event"]["notifications"]
    bad = client.post("/guardian/service-history", headers=H, json={"odometer_km": 1000, "last_service_km": 5000})
    assert bad.status_code == 422


def test_engine_actions_find_garage_and_engine_protect(client, H):
    client.post("/guardian/obd", headers=H, json={"dtc_codes": ["P0301"], "coolant_temp_c": 108})
    n = [x for x in client.get("/notifications", headers=H).json()["notifications"] if x["source"] == "obd"][0]
    g = client.post(f"/notifications/{n['id']}/respond", headers=H, json={"action": "Find a garage"}).json()
    assert "network garages in Pune" in g["reply"]["answer"]
    e = client.post(f"/notifications/{n['id']}/respond", headers=H, json={"action": "Check engine protection cover"}).json()
    assert "doesn't include Engine Protect" in e["reply"]["answer"] and "wear and tear" in e["reply"]["answer"]


def test_flood_post_event_queues_one_checkin_call(client, H):
    from guardian import api, calls, pipeline, store, weather
    import os
    if os.path.exists(calls.PATH):
        os.remove(calls.PATH)
    store.set_consent(PUNE, "location", True)
    kb, index = api.STATE["get"]()
    r = pipeline.process({"source": "disaster", "area": "Pune", "simulated": True, "dedupe_key": "call-test",
                          "payload": weather.mock_alert("Pune", "flood", "post_event")}, kb, index)
    mine = [c for c in calls.all_calls(PUNE)]
    assert len(mine) == 1 and "do not start the engine" in mine[0]["script"] and mine[0]["status"].startswith("queued")
    pipeline.process({"source": "disaster", "area": "Pune", "simulated": True, "dedupe_key": "call-test-2",
                      "payload": weather.mock_alert("Pune", "flood", "post_event")}, kb, index)
    assert len(calls.all_calls(PUNE)) == 1  # at most one call per customer per 12 hours


def test_only_ask_is_in_the_public_api(client):
    assert list(client.get("/openapi.json").json()["paths"]) == ["/ask"]

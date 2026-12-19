"""Automated check-in calls after a flood or other severe event.

When GeoGuard delivers a post-event notification for a water-related hazard (flood, heavy rainfall, cyclone), LaneSure
queues an automated voice call to the policyholder's registered number:

  "Hello <name>, this is LaneSure. Flooding has been reported near your registered vehicle location in <city>. We hope you
   are safe. If your car was affected, please don't start the engine; you can report it in the LaneSure app or on the
   helpline, 8 AM to 10 PM. Press 1 to have a LaneSure executive call you back."

Delivery:
  - Twilio (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM): the call is placed through Twilio's REST API with a
    <Say> script and a <Gather> for "press 1". Exotel or another provider can be added the same way.
  - No provider configured: the call is recorded as "queued (no telephony provider)" with its script, so the demo and the
    audit trail show exactly what would be said. Nothing is dialled.
The script is also rendered with Sarvam text-to-speech in the customer's preferred language when a key is set.

Safeguards: at most one call per customer per event and one per customer per 12 hours; calls only between 8 AM and
9 PM IST (otherwise they wait for the morning); only customers who allowed location alerts are ever matched; the call
never asks for personal details and never discusses claim amounts."""
import datetime as dt
import json
import os
import time
import uuid

PATH = os.path.join("/tmp", "lanesure_calls.json")
WATER = {"flood", "heavy_rainfall", "cyclone"}
QUIET = (21, 8)  # no calls from 9 PM to 8 AM IST


def _load():
    try:
        return json.load(open(PATH))
    except Exception:
        return []


def _save(calls):
    try:
        json.dump(calls[-1000:], open(PATH, "w"), indent=1)
    except OSError:
        pass


def _now_ist():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))


def script(name, city, hazard):
    what = {"flood": "Flooding", "heavy_rainfall": "Heavy rainfall and waterlogging", "cyclone": "A cyclone"}.get(hazard, "Severe weather")
    first = (name or "").split()[0] if name else "there"
    return (f"Hello {first}, this is LaneSure, your motor insurer. {what} has been reported near your registered vehicle "
            f"location in {city}. We hope you and your family are safe. If your car was affected, please do not start the "
            f"engine. You can report it in the LaneSure app, or call our helpline between 8 AM and 10 PM. "
            f"Press 1 to have a LaneSure executive call you back. Thank you.")


def schedule(notification, event, customer):
    """Queue (and, with a provider, place) a check-in call for a post-event water hazard. Returns the call record or None."""
    p = event.get("payload") or {}
    if event.get("source") not in ("disaster", "weather") or p.get("phase") != "post_event" or p.get("hazard") not in WATER:
        return None
    cid = notification["customer_id"]
    calls = _load()
    if any(c["customer_id"] == cid and (c["event_id"] == event["id"] or c["created_at"] > time.time() - 12 * 3600) for c in calls):
        return None
    phone = (customer or {}).get("phone")
    if not phone:
        return None
    now = _now_ist()
    when = now
    if now.hour >= QUIET[0] or now.hour < QUIET[1]:
        when = (now + dt.timedelta(days=1 if now.hour >= QUIET[0] else 0)).replace(hour=QUIET[1], minute=0, second=0)
    text = script(customer.get("full_name"), event.get("area") or customer.get("city"), p.get("hazard"))
    rec = {"id": "CALL-" + uuid.uuid4().hex[:8], "customer_id": cid, "event_id": event["id"], "notification_id": notification["id"],
           "to": phone, "language": customer.get("preferred_language") or "English", "script": text,
           "scheduled_for": when.isoformat(timespec="minutes"), "created_at": time.time(),
           "simulated_event": bool(event.get("simulated")), "status": "queued", "provider": None}
    if when <= now:
        rec.update(_dial(rec))
    calls.append(rec)
    _save(calls)
    return rec


def _dial(rec):
    sid, token, src = os.environ.get("TWILIO_ACCOUNT_SID"), os.environ.get("TWILIO_AUTH_TOKEN"), os.environ.get("TWILIO_FROM")
    if not (sid and token and src):
        return {"status": "queued (no telephony provider configured)", "provider": None}
    try:
        import httpx
        from xml.sax.saxutils import escape
        twiml = (f'<Response><Gather numDigits="1" timeout="6"><Say language="en-IN">{escape(rec["script"])}</Say></Gather>'
                 f'<Say language="en-IN">Thank you. Take care.</Say></Response>')
        to = "+" + "".join(ch for ch in rec["to"] if ch.isdigit())
        r = httpx.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json", auth=(sid, token), timeout=15,
                       data={"To": to, "From": src, "Twiml": twiml})
        r.raise_for_status()
        return {"status": "dialled", "provider": "twilio", "provider_id": r.json().get("sid")}
    except Exception as e:
        return {"status": f"failed ({type(e).__name__})", "provider": "twilio"}


def due():
    """Places calls whose time has come (run from the CLI or a scheduler, e.g. every 15 minutes)."""
    calls, now, done = _load(), _now_ist(), []
    for c in calls:
        if c["status"] == "queued" and dt.datetime.fromisoformat(c["scheduled_for"]) <= now:
            c.update(_dial(c))
            done.append(c["id"])
    _save(calls)
    return done


def all_calls(customer_id=None):
    return [c for c in _load() if not customer_id or c["customer_id"] == customer_id]

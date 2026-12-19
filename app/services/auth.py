"""Demo OTP authentication. Identity and role are resolved on the server from the database (customers by mobile
number, staff by staff ID or email); the client never chooses its role. The OTP is a fixed demo code shown on the login
screen, because no paid SMS provider is used. Sessions are HMAC-signed tokens."""
import base64
import hashlib
import hmac
import json
import re
import time

import config
from services import database as db

PENDING = {}


def resolve(identifier):
    ident = (identifier or "").strip()
    if re.fullmatch(r"ST-\d{3}", ident.upper()):
        s = db.staff(ident.upper())
        return s and {"id": s["staff_id"], "name": s["full_name"], "role": s["role"] if s["role"] != "head_of_claims" else "claims_manager",
                      "title": s["role"]}
    if "@" in ident:
        s = db.one("SELECT * FROM staff WHERE lower(email) = lower(?)", ident)
        if s:
            return {"id": s["staff_id"], "name": s["full_name"], "role": s["role"] if s["role"] != "head_of_claims" else "claims_manager", "title": s["role"]}
        c = db.one("SELECT * FROM customers WHERE lower(email) = lower(?)", ident)
        return c and {"id": c["customer_id"], "name": c["full_name"], "role": "customer", "title": "customer"}
    digits = re.sub(r"\D", "", ident)
    if len(digits) >= 10:
        c = db.find_customer_by_phone(digits)
        if c:
            return {"id": c["customer_id"], "name": c["full_name"], "role": "customer", "title": "customer"}
        from services import alerts
        n = alerts.find_signup_by_phone(digits)
        return n and {"id": n["customer_id"], "name": n["full_name"], "role": "customer", "title": "new customer"}
    if re.fullmatch(r"CU-\d{5}", ident.upper()):  # demo convenience: customer ID
        c = db.customer(ident.upper())
        return c and {"id": c["customer_id"], "name": c["full_name"], "role": "customer", "title": "customer"}
    return None


def send_otp(identifier):
    who = resolve(identifier)
    if not who or who["role"] not in ("customer", "claims_executive", "claims_manager"):
        return False
    PENDING[identifier.strip().lower()] = (who, time.time() + 300)
    return True


def verify_otp(identifier, otp):
    """Stateless check (works across serverless instances): the demo OTP, then the identity is resolved again here."""
    if otp != config.DEMO_OTP:
        return None
    who = resolve(identifier)
    if not who or who["role"] not in ("customer", "claims_executive", "claims_manager"):
        return None
    payload = base64.urlsafe_b64encode(json.dumps({**who, "exp": int(time.time()) + 8 * 3600}).encode()).decode()
    sig = hmac.new(config.SESSION_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}", who


def user_from_token(token):
    try:
        payload, sig = token.rsplit(".", 1)
        good = hmac.new(config.SESSION_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, good):
            return None
        data = json.loads(base64.urlsafe_b64decode(payload.encode()))
        return data if data.get("exp", 0) > time.time() else None
    except Exception:
        return None

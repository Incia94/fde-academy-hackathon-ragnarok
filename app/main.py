"""LaneSure claims desk assistant: FastAPI service. POST /ask keeps the official contract exactly; the other
endpoints serve the customer app (demo OTP login, uploads, voice)."""
import base64
import logging
import os
import re
import time
import uuid

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field

import config
from agents import orchestrator
from guardrails.output_validation import mask_text
from ingestion import kb as kb_mod
from ingestion import parsers
from llm import gateway
from retrieval.index import HybridIndex
from services import alerts, auth, killswitch, language, vision, voice

app = FastAPI(title="LaneSure Claims Desk Assistant", version="1.0",
              description="Answers LaneSure policy and claim questions from documents and the claims database, cites the "
                          "deciding clause, computes amounts in code and declines what it must.")
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])

STATE = {"kb": None, "index": None, "started": time.time()}
UPLOADS = {}


def state():
    if STATE["kb"] is None:
        STATE["kb"] = kb_mod.build()
        STATE["index"] = HybridIndex(STATE["kb"].chunks)
    return STATE["kb"], STATE["index"]


# ---- LaneSure Guardian: proactive risk intelligence (EngineSense, ImpactSense, GeoGuard, notifications, demo simulator)
from fastapi.staticfiles import StaticFiles  # noqa: E402
from guardian import api as guardian_api  # noqa: E402

guardian_api.STATE["get"] = lambda: state()
app.include_router(guardian_api.router, include_in_schema=False)  # app-only routes; the public API is POST /ask
app.mount("/static", StaticFiles(directory=os.path.join(config.APP_DIR, "static")), name="static")


@app.on_event("startup")
def _warm():
    state()


class User(BaseModel):
    id: str
    role: str


class Ask(BaseModel):
    question: str = Field(..., max_length=4000)
    user: User | None = None
    conversation_id: str | None = None
    language: str | None = None          # optional: answer language for the app (e.g. hi-IN); scorer omits it
    attachments: list[str] | None = None  # optional: ids from /upload
    want_audio: bool | None = False


def identity(req: Ask, authorization: str | None):
    """With a valid session token the server decides who is asking; the body cannot raise the role.
    Without a token (scorer, judges, /docs) the contract's user object is used when EVAL_MODE is on."""
    if authorization and authorization.lower().startswith("bearer "):
        u = auth.user_from_token(authorization.split(" ", 1)[1])
        if not u:
            raise HTTPException(401, "Session expired. Please sign in again.")
        return u["id"], u["role"]
    if config.EVAL_MODE and req.user:
        return req.user.id, req.user.role
    raise HTTPException(401, "Sign in required.")


@app.post("/ask", openapi_extra={"requestBody": {"content": {
    "application/json": {"schema": Ask.model_json_schema()},
    "multipart/form-data": {"schema": {"type": "object", "properties": {
        "question": {"type": "string"}, "conversation_id": {"type": "string"}, "user_id": {"type": "string"},
        "role": {"type": "string"}, "want_audio": {"type": "boolean"},
        "files": {"type": "array", "items": {"type": "string", "format": "binary"}}}}}}, "required": True}})
async def ask(request: Request, authorization: str | None = Header(default=None)):
    """The one endpoint: POST <url>/ask. Send JSON {question, user, conversation_id, attachments} (the contract), or
    multipart form data with a question and files: photos, documents, or a sound recording (a voice note is transcribed
    and answered; an engine recording is screened by EngineSense). Returns {answer, value, sources, refused}."""
    ctype = request.headers.get("content-type", "")
    if not ctype.startswith(("multipart/form-data", "application/x-www-form-urlencoded")):
        try:
            req = Ask.model_validate(await request.json())
        except ValueError as e:
            raise HTTPException(422, f"Invalid request body: {str(e)[:300]}")
        return ask_json(req, authorization)
    form = await request.form()
    user = {"id": form.get("user_id") or "", "role": form.get("role") or "customer"} if form.get("user_id") else None
    req = Ask(question=(form.get("question") or "").strip() or " ", user=user, conversation_id=form.get("conversation_id"),
              want_audio=str(form.get("want_audio", "")).lower() == "true")
    owner, role = identity(req, authorization)
    if killswitch.blocked("ask", role):
        return {"answer": killswitch.MESSAGE, "value": None, "sources": [], "refused": True}
    ids, notes = [], []
    for f in form.getlist("files") + form.getlist("file"):
        if not hasattr(f, "read"):
            continue
        if killswitch.blocked("uploads"):
            raise HTTPException(503, "Uploads are paused right now. Please try again later.")
        up = ingest_upload(await f.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1), f.filename, f.content_type, owner, role)
        a = up.get("audio")
        if a and a.get("type") == "speech":
            req.question = (req.question.strip() + " " + a["transcript"]).strip()   # a voice note is the question
        elif a:
            notes.append(a.get("message") or "I couldn't understand that recording.")
        else:
            ids.append(up["attachment_id"])
    if notes and not req.question.strip() and not ids:
        return {"answer": " ".join(notes), "value": None, "sources": [], "refused": False}
    req.attachments = ids
    if not req.question.strip():
        req.question = "Please check the file I uploaded."
    out = ask_json(req, authorization)
    if notes:
        out["answer"] = " ".join(notes) + "\n\n" + out["answer"]
    return out


def ask_json(req: Ask, authorization: str | None = None):
    """Language is detected from the question itself (any script, or Hinglish); the answer comes back in that language.
    The scorer's English questions never leave the deterministic path."""
    user_id, role = identity(req, authorization)
    if killswitch.blocked("ask", role):
        return {"answer": killswitch.MESSAGE, "value": None, "sources": [], "refused": True,
                "trace": {"guardrails": [{"name": "kill_switch", "action": "refuse", "reason": ",".join(killswitch.state()["active"])}]}}
    kb, index = state()
    original = req.question
    lang = language.detect(original)
    q_en, lang, tmethod = language.to_english(original, lang)
    att = [UPLOADS[a] for a in (req.attachments or []) if a in UPLOADS and UPLOADS[a]["owner"] == user_id]
    resp = orchestrator.handle(q_en, user_id, role, req.conversation_id, att, kb, index,
                               original=original if lang != "en-IN" else None)
    if resp.get("language_override"):
        lang = resp.pop("language_override")
    resp["language"] = lang
    if lang != "en-IN":
        resp["trace"]["language"] = {"detected": lang, "question_en": q_en, "translated_by": tmethod}
        tr, how = language.from_english(resp["answer"], lang)
        if how:
            resp["answer_en"], resp["answer"] = resp["answer"], mask_text(tr, role)
            resp["trace"]["language"]["answer_translated_by"] = how
    if role == "customer":
        from agents.care_agent import for_customer
        resp["answer"] = for_customer(resp["answer"])
    if req.want_audio and not killswitch.blocked("voice"):
        audio = voice.speak(resp["answer"], language.tts_code(lang))
        if audio:
            resp["audio_base64"] = audio
    return resp


# The single question endpoint is POST <your-url>/ask. A trailing slash works too, and opening /ask in a browser
# (a GET) explains how to call it instead of returning "Method Not Allowed".
app.add_api_route("/ask/", ask, methods=["POST"], include_in_schema=False)


@app.get("/ask", include_in_schema=False)
def ask_help():
    return {"endpoint": "POST /ask", "content_type": "application/json",
            "body": {"question": "What is the status of my claim CL-26-0001184?",
                     "user": {"id": "CU-11738", "role": "customer"}, "conversation_id": None},
            "returns": {"answer": "str", "value": "number | str | null", "sources": ["str"], "refused": "bool"},
            "docs": "/docs"}


@app.get("/health")
def health():
    kb, index = state()
    statuses = {}
    for m in kb.files.values():
        statuses[m.status] = statuses.get(m.status, 0) + 1
    return {"status": "ok", "documents": len(kb.files), "chunks": len(kb.chunks), "statuses": statuses,
            "dense_retrieval": index.dense is not None, "reranker": index.reranker is not None,
            "llm_configured": gateway.available(), "llm_stats": gateway.stats(), "kb_build_seconds": round(kb.build_seconds, 2),
            "today": config.TODAY.isoformat(), "eval_mode": config.EVAL_MODE}


@app.get("/registry")
def registry():
    """The document registry: type, status, version, dates, access and how each file was read."""
    kb, _ = state()
    return kb_mod.summary(kb)


class OtpReq(BaseModel):
    identifier: str


class OtpVerify(BaseModel):
    identifier: str
    otp: str


@app.post("/auth/send-otp")
def send_otp(r: OtpReq):
    """Existing customer (mobile, ID or email) or staff (staff ID or email): sends the OTP. An unknown mobile number gets
    signup=true, and the app asks for a name and city before sending the OTP."""
    state()
    if not auth.send_otp(r.identifier):
        if len(re.sub(r"\D", "", r.identifier)) >= 10:
            return {"sent": False, "signup": True, "message": "This number isn't registered yet. Tell us your name and city to sign up."}
        raise HTTPException(404, "We could not find that mobile number, staff ID or email.")
    return {"sent": True, "demo": True, "hint": f"Demo mode: the OTP is {config.DEMO_OTP}. No SMS is sent."}


class Signup(BaseModel):
    mobile: str = Field(..., min_length=10, max_length=20)
    name: str = Field(..., min_length=2, max_length=80)
    city: str = Field(default="", max_length=40)


@app.post("/auth/signup")
def signup(r: Signup):
    """New customers sign up with their mobile number. They are kept in a separate sign-up store: the claims database is
    never written to. A new customer has no policies yet, so they can ask general questions and get alerts for their city."""
    if len(re.sub(r"\D", "", r.mobile)) < 10:
        raise HTTPException(422, "Please enter a 10-digit mobile number.")
    rec = alerts.register(r.name, r.mobile, r.city)
    auth.send_otp(r.mobile)
    return {"sent": True, "customer_id": rec["customer_id"], "demo": True,
            "hint": f"Demo mode: the OTP is {config.DEMO_OTP}. No SMS is sent."}


@app.post("/auth/verify-otp")
def verify_otp(r: OtpVerify):
    res = auth.verify_otp(r.identifier, r.otp)
    if not res:
        raise HTTPException(401, "Invalid or expired OTP.")
    token, who = res
    return {"token": token, "user": {"id": who["id"], "name": who["name"], "role": who["role"]}}


ALLOWED_UPLOADS = {".png": "image", ".jpg": "image", ".jpeg": "image", ".webp": "image", ".pdf": "pdf", ".docx": "docx",
                   ".wav": "audio", ".webm": "audio", ".mp3": "audio", ".m4a": "audio"}


@app.post("/upload")
async def upload(file: UploadFile = File(...), authorization: str | None = Header(default=None), user_id: str = Form(default="")):
    if killswitch.blocked("uploads"):
        raise HTTPException(503, "Uploads are paused right now. Please try again later.")
    u = auth.user_from_token(authorization.split(" ", 1)[1]) if authorization and " " in authorization else None
    owner = u["id"] if u else (user_id if config.EVAL_MODE else None)
    if not owner:
        raise HTTPException(401, "Sign in required.")
    data = await file.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1)
    return ingest_upload(data, file.filename, file.content_type, owner, u["role"] if u else "customer")


def ingest_upload(data, filename, content_type, owner, role="customer"):
    """Reads, checks and stores one uploaded file; shared by POST /upload and multipart POST /ask."""
    file = type("F", (), {"filename": filename, "content_type": content_type})
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in ALLOWED_UPLOADS:
        raise HTTPException(415, f"File type {ext or 'unknown'} is not accepted.")
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"Files up to {config.MAX_UPLOAD_MB} MB are accepted.")
    kind = ALLOWED_UPLOADS[ext]
    digest = parsers.hashlib.sha256(data).hexdigest()
    text, readable = "", True
    vis = None
    if kind == "image":
        vis = vision.analyse_photo(data, file.content_type or "image/jpeg")
        if vis and vis.get("kind") == "document":
            text, readable = vis.get("text_in_image", ""), True
        elif vis:
            text = "; ".join(f"{p.get('part')}: {p.get('damage')}" for p in vis.get("parts", []))
        else:
            text, method, readable, conf = parsers.read_image_bytes(data, digest, f"upload/{file.filename}", file.content_type or "image/png")
    elif kind == "audio":
        info = _understand_audio(data, file.filename, owner, role)
        aid = uuid.uuid4().hex[:16]
        text = info.get("transcript", "")
        UPLOADS[aid] = {"owner": owner, "filename": file.filename, "kind": kind, "text": text, "readable": bool(text),
                        "vision": None, "audio": info}
        return {"attachment_id": aid, "kind": kind, "readable": bool(text), "audio": info,
                "preview_text": mask_text(text[:400], "customer")}
    else:
        tmp = f"/tmp/{uuid.uuid4().hex}{ext}"
        open(tmp, "wb").write(data)
        pf = parsers.parse_file(tmp, f"upload/{file.filename}")
        text, readable = pf.text, pf.readable
        os.remove(tmp)
    # Document quality guardrail: is it readable, and in a language we support? (Damage photos are not documents.)
    quality, qmsg = "ok", None
    if not (kind == "image" and vis and vis.get("kind") != "document"):
        from guardrails import document_quality
        quality, _chk = document_quality.assess(text, readable)
        qmsg = document_quality.message(quality)
    aid = uuid.uuid4().hex[:16]
    UPLOADS[aid] = {"owner": owner, "filename": file.filename, "kind": kind, "text": text, "readable": readable and quality == "ok",
                    "vision": vis, "quality": quality, "quality_message": qmsg}
    return {"attachment_id": aid, "kind": kind, "readable": readable and quality == "ok", "quality": quality,
            "guardrail_message": qmsg,
            "preview_text": mask_text(text[:400], "customer") if quality == "ok" else "",
            "analysed": bool(vis),
            "note": "Uploaded files are treated as unverified customer-supplied evidence. Photo analysis is not a damage "
                    "assessment or an approval."}


def _understand_audio(data, filename, owner, role):
    """A sound recording sent with 📎: a voice note is transcribed (Sarvam, any Indian language) and answered as a
    question; an engine recording goes to EngineSense; anything else gets a plain explanation."""
    from guardian import audio as gaudio

    def stt():
        res = None if killswitch.blocked("voice") else voice.transcribe_bytes(data, filename or "audio.wav")
        t = ((res or {}).get("text") or "").strip()
        return ({"type": "speech", "transcript": t, "language": (res or {}).get("language")} if len(t.split()) >= 2 else None)
    try:
        y = gaudio.decode(data)
    except gaudio.AudioError as e:
        return stt() or {"type": "unsupported", "message": f"I couldn't open that recording. {e}"}
    if gaudio.looks_like_speech(y):
        heard = stt()
        if heard:
            return heard
        return {"type": "speech_untranscribed",
                "message": "This sounds like a voice note, but I can't transcribe it right now. Please type your question, "
                           "or tap 🎤 and speak again."}
    from guardian import store as gstore
    r = gaudio.assess(data, source="your upload", baseline=gstore.baseline(owner) if role == "customer" else None)
    r.pop("profile", None)
    sig = {"high_frequency_energy": "more high-pitched sound than normal, like a squeal or whine",
           "transient_knocks": "repeated knocking or ticking", "rhythm_irregularity": "an uneven rhythm, like a stumble",
           "timbre_shift": "an overall sound that differs from a normal idle"}
    if r["result"] == "insufficient":
        msg = ("I couldn't make out enough from this recording. " + " ".join(r.get("notes", [])) +
               " If it's a voice note, please type your question instead.")
    elif r["result"] == "anomaly":
        found = [sig[k] for k, v in sorted((r.get("signals") or {}).items(), key=lambda kv: -kv[1]) if v > r["threshold"]]
        msg = ("I listened to your recording. It sounds like an engine, and not quite like a normal idle: I can hear "
               + "; ".join(found[:3]) + ". I can't tell what's causing it, and it may be minor, but it's worth having a "
               "mechanic check it soon. Mechanical breakdown and wear and tear aren't covered by your policy's own-damage "
               "cover, so catching it early can save a bigger bill. Until then, avoid long drives and stop if a warning "
               "light comes on. (This is a sound check only, not a diagnosis.)")
    else:
        msg = ("I listened to your recording. It sounds like a normal idling engine, with no unusual pattern. That can't "
               "rule out a fault that makes no noise, so if something still feels wrong, have it checked.")
    if role == "customer" and r["result"] == "anomaly":
        try:
            import hashlib as _h
            from guardian import pipeline as gp
            kb, index = state()
            gp.process({"source": "engine_audio", "type": "anomaly", "customer_id": owner, "simulated": False,
                        "payload": {"result": r["result"], "label": r["label"], "anomaly_index": r.get("anomaly_index"),
                                    "threshold": r["threshold"], "notes": r.get("notes", []), "demo_sample": False,
                                    "compared_with": r.get("compared_with"), "sha1": _h.sha1(data).hexdigest()}}, kb, index)
        except Exception:
            pass
    return {"type": "engine", "result": r["result"], "label": r["label"], "anomaly_index": r.get("anomaly_index"),
            "message": msg, "waveform": r.get("waveform", [])}


@app.post("/voice/transcribe")
async def transcribe(file: UploadFile = File(...), mode: str = Form(default="transcribe")):
    """Speech in any of the 22 scheduled Indian languages or English; Sarvam detects the language. The text comes back
    for the user to check before sending."""
    if killswitch.blocked("voice"):
        raise HTTPException(503, "Voice is paused right now. Please type your question.")
    data = await file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "The recording is too long. Please keep it under 25 seconds.")
    voice.LAST_ERROR["msg"] = None
    res = voice.transcribe_bytes(data, file.filename or "audio.webm", mode=mode)
    if not res:
        why = voice.LAST_ERROR["msg"] or "speech-to-text is not configured"
        logging.getLogger("lanesure.voice").warning("voice transcribe failed: %s", why)
        raise HTTPException(503, why)
    import re as _re
    res["text"] = _re.sub(r"^\[\d+s\]\s*", "", res.get("text", ""), flags=_re.M).replace("\n", " ").strip()
    res["detected"] = language.detect(res["text"]) if res["text"] else None
    return res


class Speak(BaseModel):
    text: str
    language: str | None = None   # detected from the text when omitted


@app.post("/voice/speak")
def speak(s: Speak):
    if killswitch.blocked("voice"):
        return {"audio_base64": None, "fallback": "browser-speechSynthesis"}
    audio = voice.speak(s.text, language.tts_code(s.language or language.detect(s.text)))
    if not audio:
        return {"audio_base64": None, "fallback": "browser-speechSynthesis"}
    return {"audio_base64": audio, "format": "wav"}


def _caller(authorization, user_id=None):
    if authorization and authorization.lower().startswith("bearer "):
        u = auth.user_from_token(authorization.split(" ", 1)[1])
        if not u:
            raise HTTPException(401, "Session expired. Please sign in again.")
        return u["id"], u["role"]
    if config.EVAL_MODE and user_id:
        return user_id, "customer" if user_id.startswith(("CU-", "NC-")) else "claims_executive"
    raise HTTPException(401, "Sign in required.")


@app.get("/alerts")
def get_alerts(authorization: str | None = Header(default=None), user_id: str | None = None):
    """Proactive alerts for the signed-in customer: weather and waterlogging, hail and storms, coverage gaps, claim
    documentation deadlines, renewal with a coverage review, and recalls when a feed is configured."""
    uid, role = _caller(authorization, user_id)
    if role != "customer" or killswitch.blocked("alerts"):
        return {"alerts": []}
    kb, _ = state()
    return {"alerts": alerts.for_customer(kb, uid)}


class Trip(BaseModel):
    destination: str = Field(..., min_length=2, max_length=60)
    date: str | None = None


@app.post("/alerts/trip")
def trip(t: Trip, authorization: str | None = Header(default=None), user_id: str | None = None):
    uid, role = _caller(authorization, user_id)
    if killswitch.blocked("alerts"):
        raise HTTPException(503, killswitch.MESSAGE)
    kb, _ = state()
    return alerts.trip_plan(kb, uid, t.destination, t.date)


# ---- Web Push. Notifications reach the phone or desktop even when the app is closed, once VAPID keys are set
# (VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY, VAPID_SUBJECT). Without them, the app shows notifications while it is open.
SUBS_PATH = "/tmp/lanesure_push_subscriptions.json"


def _subs():
    try:
        import json as _j
        return _j.load(open(SUBS_PATH))
    except Exception:
        return {}


@app.get("/push/public-key")
def push_key():
    return {"key": os.environ.get("VAPID_PUBLIC_KEY") or None}


class PushSub(BaseModel):
    subscription: dict


@app.post("/push/subscribe")
def push_subscribe(p: PushSub, authorization: str | None = Header(default=None), user_id: str | None = None):
    import json as _j
    uid, _ = _caller(authorization, user_id)
    subs = _subs()
    subs.setdefault(uid, [])
    if p.subscription not in subs[uid]:
        subs[uid].append(p.subscription)
    try:
        _j.dump(subs, open(SUBS_PATH, "w"))
    except OSError:
        pass
    return {"subscribed": True}


@app.post("/push/send")
def push_send(authorization: str | None = Header(default=None), user_id: str | None = None):
    """Sends the caller's current high and medium alerts as push notifications (a scheduler would call this per customer)."""
    import json as _j
    uid, role = _caller(authorization, user_id)
    if killswitch.blocked("alerts"):
        raise HTTPException(503, killswitch.MESSAGE)
    priv, subj = os.environ.get("VAPID_PRIVATE_KEY"), os.environ.get("VAPID_SUBJECT", "mailto:claims@lanesure.example")
    if not priv:
        raise HTTPException(503, "Push is not configured (VAPID keys). The app shows alerts while it is open.")
    try:
        from pywebpush import webpush
    except ImportError:
        raise HTTPException(503, "pywebpush is not installed.")
    kb, _ = state()
    sent = 0
    for a in [x for x in alerts.for_customer(kb, uid) if x["severity"] in ("high", "medium")][:3]:
        for sub in _subs().get(uid, []):
            try:
                webpush(sub, _j.dumps({"title": a["title"], "body": a["body"][:180], "tag": a["id"]}),
                        vapid_private_key=priv, vapid_claims={"sub": subj})
                sent += 1
            except Exception:
                continue
    return {"sent": sent}


# ---- Kill switch: Claims Managers (session token) or an admin (X-Admin-Token = ADMIN_TOKEN) only. The contract's
# unauthenticated evaluation mode never reaches these endpoints.
def _admin(authorization, x_admin_token):
    admin = os.environ.get("ADMIN_TOKEN")
    if admin and x_admin_token and __import__("hmac").compare_digest(admin, x_admin_token):
        return "admin"
    if authorization and authorization.lower().startswith("bearer "):
        u = auth.user_from_token(authorization.split(" ", 1)[1])
        if u and u["role"] in killswitch.ROLES:
            return u["id"]
    raise HTTPException(403, "Only a Claims Executive, a Claims Manager or an administrator can use the kill switch.")


class Kill(BaseModel):
    scopes: list[str]
    reason: str = Field(default="", max_length=300)


@app.get("/admin/kill-switch")
def kill_get(authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
    _admin(authorization, x_admin_token)
    st = killswitch.state()
    return {**st, "paused": "all" in st["active"], "includes": killswitch.INCLUDES, "available_scopes": list(killswitch.SCOPES)}


@app.post("/admin/kill-switch")
def kill_set(k: Kill, authorization: str | None = Header(default=None), x_admin_token: str | None = Header(default=None)):
    who = _admin(authorization, x_admin_token)
    bad = [s for s in k.scopes if s not in killswitch.SCOPES]
    if bad:
        raise HTTPException(422, f"Unknown scope(s): {bad}. Use {list(killswitch.SCOPES)}.")
    return killswitch.set_state(k.scopes, k.reason, who)


@app.get("/status")
def public_status():
    """Public: whether the assistant is paused, so the app can show a banner. No reason or names are disclosed."""
    act = killswitch.state()["active"]
    return {"paused": "all" in act, "customers_paused": "customers" in act or "all" in act, "paused_features": act}


@app.get("/sw.js")
def service_worker():
    return FileResponse(os.path.join(config.APP_DIR, "static", "sw.js"), media_type="application/javascript")


@app.get("/icon.svg")
def icon():
    return FileResponse(os.path.join(config.APP_DIR, "static", "icon.svg"), media_type="image/svg+xml")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(os.path.join(config.APP_DIR, "static", "manifest.webmanifest"), media_type="application/manifest+json")


@app.get("/", response_class=HTMLResponse)
def home():
    p = os.path.join(config.APP_DIR, "static", "index.html")
    if os.path.exists(p):
        return FileResponse(p)
    return HTMLResponse("<p>LaneSure assistant. See <a href='/docs'>/docs</a>.</p>")


# ---- One public API: POST /ask. The other routes serve this web app (sign-in, uploads, voice, notifications) and are
# kept out of the API documentation, so /docs and /openapi.json describe exactly one endpoint.
for _r in app.routes:
    if getattr(_r, "path", None) not in ("/ask",) and hasattr(_r, "include_in_schema"):
        _r.include_in_schema = False
app.openapi_schema = None

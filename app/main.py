"""LaneSure claims desk assistant: FastAPI service. POST /ask keeps the official contract exactly; the other
endpoints serve the customer app (demo OTP login, uploads, voice)."""
import base64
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
from services import auth, language, vision, voice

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


@app.post("/ask")
def ask(req: Ask, authorization: str | None = Header(default=None)):
    """Language is detected from the question itself (any script, or Hinglish); the answer comes back in that language.
    The scorer's English questions never leave the deterministic path."""
    user_id, role = identity(req, authorization)
    kb, index = state()
    original = req.question
    lang = language.detect(original)
    q_en, lang, tmethod = language.to_english(original, lang)
    att = [UPLOADS[a] for a in (req.attachments or []) if a in UPLOADS and UPLOADS[a]["owner"] == user_id]
    resp = orchestrator.handle(q_en, user_id, role, req.conversation_id, att, kb, index,
                               original=original if lang != "en-IN" else None)
    resp["language"] = lang
    if lang != "en-IN":
        resp["trace"]["language"] = {"detected": lang, "question_en": q_en, "translated_by": tmethod}
        tr, how = language.from_english(resp["answer"], lang)
        if how:
            resp["answer_en"], resp["answer"] = resp["answer"], mask_text(tr, role)
            resp["trace"]["language"]["answer_translated_by"] = how
    if req.want_audio:
        audio = voice.speak(resp["answer"], language.tts_code(lang))
        if audio:
            resp["audio_base64"] = audio
    return resp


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
    state()
    if not auth.send_otp(r.identifier):
        raise HTTPException(404, "We could not find that mobile number, staff ID or email.")
    return {"sent": True, "demo": True, "hint": f"Demo mode: the OTP is {config.DEMO_OTP}. No SMS is sent."}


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
    u = auth.user_from_token(authorization.split(" ", 1)[1]) if authorization and " " in authorization else None
    owner = u["id"] if u else (user_id if config.EVAL_MODE else None)
    if not owner:
        raise HTTPException(401, "Sign in required.")
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_UPLOADS:
        raise HTTPException(415, f"File type {ext or 'unknown'} is not accepted.")
    data = await file.read()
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
        res = voice.transcribe_bytes(data, file.filename)
        text, readable = (res or {}).get("text", ""), bool(res)
    else:
        tmp = f"/tmp/{uuid.uuid4().hex}{ext}"
        open(tmp, "wb").write(data)
        pf = parsers.parse_file(tmp, f"upload/{file.filename}")
        text, readable = pf.text, pf.readable
        os.remove(tmp)
    aid = uuid.uuid4().hex[:16]
    UPLOADS[aid] = {"owner": owner, "filename": file.filename, "kind": kind, "text": text, "readable": readable, "vision": vis}
    return {"attachment_id": aid, "kind": kind, "readable": readable, "preview_text": mask_text(text[:400], "customer"),
            "analysed": bool(vis),
            "note": "Uploaded files are treated as unverified customer-supplied evidence. Photo analysis is not a damage "
                    "assessment or an approval."}


@app.post("/voice/transcribe")
async def transcribe(file: UploadFile = File(...), mode: str = Form(default="transcribe")):
    """Speech in any supported language; Sarvam detects the language. The text comes back for the user to check."""
    data = await file.read()
    res = voice.transcribe_bytes(data, file.filename or "audio.webm", mode=mode)
    if not res:
        raise HTTPException(503, "Speech-to-text is not configured. Type your question, or use the browser's microphone dictation.")
    res["detected"] = language.detect(res.get("text", "")) if res.get("text") else None
    return res


class Speak(BaseModel):
    text: str
    language: str | None = None   # detected from the text when omitted


@app.post("/voice/speak")
def speak(s: Speak):
    audio = voice.speak(s.text, language.tts_code(s.language or language.detect(s.text)))
    if not audio:
        return {"audio_base64": None, "fallback": "browser-speechSynthesis"}
    return {"audio_base64": audio, "format": "wav"}


@app.get("/", response_class=HTMLResponse)
def home():
    p = os.path.join(config.APP_DIR, "static", "index.html")
    if os.path.exists(p):
        return FileResponse(p)
    return HTMLResponse("<p>LaneSure assistant. See <a href='/docs'>/docs</a>.</p>")

"""Voice and language services. Sarvam AI first (Indian languages, Hinglish), Groq's free Whisper as the fallback for
speech-to-text, and the browser's own speechSynthesis as the no-API fallback for speech output (done in the frontend).
Every function returns None instead of raising, so the text path never depends on voice."""
import base64
import os

import httpx

import config

SARVAM = "https://api.sarvam.ai"


def _sarvam_headers():
    return {"api-subscription-key": config.SARVAM_API_KEY}


LAST_ERROR = {"msg": None}


def transcribe_bytes(data, filename="audio.webm", mode="transcribe"):
    """Returns {text, language, method} or None. Sarvam Saaras identifies the spoken language itself (language_code
    'unknown') across the 22 scheduled Indian languages and English. mode='translate' returns English text."""
    if config.SARVAM_API_KEY:
        try:
            r = httpx.post(f"{SARVAM}/speech-to-text", headers=_sarvam_headers(), timeout=30,
                           files={"file": (filename, data)},
                           data={"model": config.SARVAM_STT_MODEL, "mode": mode, "language_code": "unknown"})
            r.raise_for_status()
            j = r.json()
            return {"text": j.get("transcript", ""), "language": j.get("language_code"), "method": f"sarvam {config.SARVAM_STT_MODEL} ({mode})"}
        except httpx.HTTPStatusError as e:
            LAST_ERROR["msg"] = f"Sarvam {e.response.status_code}: {e.response.text[:160]}"
        except Exception as e:
            LAST_ERROR["msg"] = f"Sarvam unreachable ({type(e).__name__})"
    if config.GROQ_API_KEY:
        try:
            r = httpx.post("https://api.groq.com/openai/v1/audio/transcriptions", timeout=60,
                           headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"},
                           files={"file": (filename, data)}, data={"model": config.GROQ_WHISPER_MODEL, "response_format": "verbose_json"})
            r.raise_for_status()
            j = r.json()
            segs = j.get("segments") or []
            text = "\n".join(f"[{s['start']:.0f}s] {s['text'].strip()}" for s in segs) or j.get("text", "")
            return {"text": text, "language": j.get("language"), "method": f"groq {config.GROQ_WHISPER_MODEL} (timestamps)"}
        except Exception as e:
            LAST_ERROR["msg"] = (LAST_ERROR["msg"] or "") + f" | Groq failed ({type(e).__name__})"
    if not config.SARVAM_API_KEY and not config.GROQ_API_KEY:
        LAST_ERROR["msg"] = "no SARVAM_API_KEY or GROQ_API_KEY is set on the server"
    return None


def transcribe_file(path):
    with open(path, "rb") as f:
        return transcribe_bytes(f.read(), os.path.basename(path))


def translate_full(text, source, target, hinglish=False, model=None):
    """Sarvam translate. source may be 'auto'. Returns {text, source} or None. hinglish=True asks for Hindi in Roman
    script, code-mixed, which reads as Hinglish."""
    if not config.SARVAM_API_KEY or not text:
        return None
    body = {"input": text[:1900], "source_language_code": source, "target_language_code": target,
            "model": model or config.SARVAM_TRANSLATE_MODEL}
    if hinglish:
        body.update({"mode": "code-mixed", "output_script": "roman"})
    for attempt in (body, {k: v for k, v in body.items() if k not in ("mode", "output_script", "model")}):
        try:
            r = httpx.post(f"{SARVAM}/translate", headers=_sarvam_headers(), timeout=20, json=attempt)
            if r.status_code >= 400:
                continue
            j = r.json()
            return {"text": j.get("translated_text"), "source": j.get("source_language_code")}
        except Exception:
            continue
    return None


def translate(text, source, target):
    if not config.SARVAM_API_KEY or not text or source == target:
        return None
    try:
        r = httpx.post(f"{SARVAM}/translate", headers=_sarvam_headers(), timeout=20,
                       json={"input": text[:1900], "source_language_code": source, "target_language_code": target})
        r.raise_for_status()
        return r.json().get("translated_text")
    except Exception:
        return None


TTS_LANGS = {"en-IN", "hi-IN", "bn-IN", "gu-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN"}


def speak(text, language="en-IN"):
    """Returns base64 audio (wav) or None, in which case the frontend uses the browser's speechSynthesis.
    Bulbul speaks 11 languages; for the others the browser's voice is used where the device has one."""
    if not config.SARVAM_API_KEY or language not in TTS_LANGS:
        return None
    body = {"text": text[:1500], "target_language_code": language, "model": config.SARVAM_TTS_MODEL}
    if config.SARVAM_TTS_SPEAKER:
        body["speaker"] = config.SARVAM_TTS_SPEAKER
    for attempt in (body, {**{k: v for k, v in body.items() if k != "target_language_code"}, "language_code": language}):
        try:
            r = httpx.post(f"{SARVAM}/text-to-speech", headers=_sarvam_headers(), timeout=30, json=attempt)
            if r.status_code >= 400:
                continue
            audios = r.json().get("audios") or []
            return audios[0] if audios else None
        except Exception:
            continue
    return None

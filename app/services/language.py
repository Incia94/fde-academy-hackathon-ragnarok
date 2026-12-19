"""Language layer. The question's language is detected automatically (script, Hinglish words, or Sarvam's own
detection), the question is translated to English for the core, and the answer is translated back into the same
language. Amounts, claim/policy/garage IDs, dates and percentages are locked before translation and restored after,
so a translator can never change a number. Without a Sarvam key, the free LLM chain translates; without either,
the answer stays in English."""
import re

from llm import gateway
from services import voice

# Every Indian script. Devanagari covers Hindi, Marathi, Nepali, Konkani, Maithili, Bodo, Dogri and Sanskrit; Bengali
# script covers Bengali and Assamese; Perso-Arabic covers Urdu, Kashmiri and Sindhi. Where a script is shared, Sarvam's
# own language identification (source 'auto') decides the exact language.
SCRIPTS = [("hi-IN", r"[\u0900-\u097F]"), ("bn-IN", r"[\u0980-\u09FF]"), ("pa-IN", r"[\u0A00-\u0A7F]"),
           ("gu-IN", r"[\u0A80-\u0AFF]"), ("od-IN", r"[\u0B00-\u0B7F]"), ("ta-IN", r"[\u0B80-\u0BFF]"),
           ("te-IN", r"[\u0C00-\u0C7F]"), ("kn-IN", r"[\u0C80-\u0CFF]"), ("ml-IN", r"[\u0D00-\u0D7F]"),
           ("ur-IN", r"[\u0600-\u06FF]"), ("mni-IN", r"[\uABC0-\uABFF]"), ("sat-IN", r"[\u1C50-\u1C7F]")]
# Mayura (conversational, code-mixed, auto-detect) covers these; Sarvam-Translate covers all 22 scheduled languages.
MAYURA = {"en-IN", "hi-IN", "bn-IN", "gu-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN"}
ALL_22 = {"as-IN", "bn-IN", "brx-IN", "doi-IN", "gu-IN", "hi-IN", "kn-IN", "ks-IN", "kok-IN", "mai-IN", "ml-IN", "mni-IN",
          "mr-IN", "ne-IN", "od-IN", "pa-IN", "sa-IN", "sat-IN", "sd-IN", "ta-IN", "te-IN", "ur-IN"}
HINGLISH = re.compile(r"\b(mera|mere|meri|mujhe|kitna|kitni|kitne|kya|hai|hain|agar|katega|kategi|mein|nahi|nahin|kaise|"
                      r"kab|kyun|batao|bataiye|chahiye|milega|milegi|hoga|karna|karo|gaya|gayi|wala|wali|abhi|aur|"
                      r"lekin|kripya|dijiye|pe|par|ka|ki|ke)\b", re.I)
NAMES = {"hi-IN": "Hindi", "bn-IN": "Bengali", "pa-IN": "Punjabi", "gu-IN": "Gujarati", "od-IN": "Odia",
         "ta-IN": "Tamil", "te-IN": "Telugu", "kn-IN": "Kannada", "ml-IN": "Malayalam", "mr-IN": "Marathi",
         "as-IN": "Assamese", "ur-IN": "Urdu", "ks-IN": "Kashmiri", "sd-IN": "Sindhi", "ne-IN": "Nepali", "kok-IN": "Konkani",
         "mai-IN": "Maithili", "brx-IN": "Bodo", "doi-IN": "Dogri", "sa-IN": "Sanskrit", "mni-IN": "Manipuri (Meitei)",
         "sat-IN": "Santali",
         "hinglish": "Hinglish (Hindi in Roman script, mixed with English)", "en-IN": "English"}
LOCK = re.compile(r"(?:₹|Rs\.?\s?)[\d,]+|CL-\d{2}-\d{7}|LS-PC-\d{2}-\d{6}|\bG-\d{3}\b|\b(?:CU|ST)-\d{3,5}\b|"
                  r"\d{1,3}(?:,\d{2,3})+|\d+(?:\.\d+)?\s?%|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2} (?:January|February|March|"
                  r"April|May|June|July|August|September|October|November|December) \d{4}\b|\bX{4,}\d{4}\b|\b\d+\b")


def detect(text):
    """Returns a language code: a script-based Indian language, 'hinglish', or 'en-IN'."""
    for code, rx in SCRIPTS:
        if len(re.findall(rx, text)) >= 3:
            return code
    if len(HINGLISH.findall(text)) >= 2:
        return "hinglish"
    return "en-IN"


def _lock(text):
    found = []

    def sub(m):
        found.append(m.group())
        return f"⟦{len(found)}⟧"
    return LOCK.sub(sub, text), found


def _unlock(text, found):
    for i, v in enumerate(found, 1):
        if f"⟦{i}⟧" not in text:
            return None  # the translator dropped a locked value: refuse the translation
        text = text.replace(f"⟦{i}⟧", v)
    return text


def _llm_translate(text, target_name):
    out, _ = gateway.complete("Translate the text into " + target_name + ". Keep every token like ⟦3⟧ exactly as it is. "
                              "Keep claim numbers, amounts and product names. Reply with the translation only.", text, 700)
    return out.strip() if out else None


def to_english(question, lang):
    """Returns (english_question, detected_lang, method)."""
    if lang == "en-IN":
        return question, lang, None
    locked, found = _lock(question)
    sarvam_src = "hi-IN" if lang == "hinglish" else lang
    if sarvam_src in MAYURA:
        res = voice.translate_full(locked, "auto", "en-IN")
    else:  # Urdu, Meitei, Santali and the other scheduled languages: Sarvam-Translate with the detected script language
        res = voice.translate_full(locked, sarvam_src, "en-IN", model="sarvam-translate:v1")
    if res and res.get("text"):
        detected = res.get("source") or sarvam_src
        if lang == "hinglish":
            detected = "hinglish"
        un = _unlock(res["text"], found)
        if un:
            return un, detected, "sarvam"
    t = _llm_translate(locked, "English")
    if t:
        un = _unlock(t, found)
        if un:
            return un, lang, "llm"
    return question, lang, None


def from_english(answer, lang):
    """Translate the answer into the asker's language, paragraph by paragraph (and sentence groups for long paragraphs,
    since a translate request is capped). Returns (text, method) or (answer, None) if any piece fails."""
    if lang in ("en-IN", None) or not answer:
        return answer, None
    pieces = []
    for para in answer.split("\n\n"):
        chunk, buf = [], ""
        for sent in re.split(r"(?<=[.!?])\s+", para):
            if len(buf) + len(sent) > 900 and buf:
                chunk.append(buf)
                buf = ""
            buf = (buf + " " + sent).strip()
        if buf:
            chunk.append(buf)
        out = []
        for c in chunk:
            t, how = _translate_piece(c, lang)
            if not how:
                return answer, None
            out.append(t)
        pieces.append(" ".join(out))
    return "\n\n".join(pieces), how


def _translate_piece(answer, lang):
    locked, found = _lock(answer)
    if lang == "hinglish":
        res = voice.translate_full(locked, "en-IN", "hi-IN", hinglish=True)
    elif lang in MAYURA:
        res = voice.translate_full(locked, "en-IN", lang)
    else:
        res = voice.translate_full(locked, "en-IN", lang, model="sarvam-translate:v1")
    if res and res.get("text"):
        un = _unlock(res["text"], found)
        if un:
            return un, "sarvam"
    t = _llm_translate(locked, NAMES.get(lang, lang))
    if t:
        un = _unlock(t, found)
        if un:
            return un, "llm"
    return answer, None


def tts_code(lang):
    return "hi-IN" if lang == "hinglish" else (lang or "en-IN")

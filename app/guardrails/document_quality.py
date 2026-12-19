"""Document quality guardrail for uploads. Before anything in an uploaded file is used or quoted, decide whether it can be
read at all and whether it is in a language the assistant supports (English, Hinglish and the scheduled Indian languages).

  ok                   enough clean text to work with
  unreadable           a scan or fax whose text is lost (line noise, blur), or text that is mostly garbled
  partly_readable      some clean lines, but most of it is not (e.g. only a fax header survives)
  unsupported_language readable text, but in a language the assistant does not handle

Anything but "ok" is answered with a plain explanation and a request for a clearer copy; the file's content is not quoted,
so a stray header naming someone else's claim is never repeated."""
import re

from guardrails.schemas import CheckResult

ILLEGIBLE_MARKERS = re.compile(r"\billegible\b|\bunreadable\b|line noise|\[body illegible|cannot be read|no word of the body", re.I)
# Letters by script. Indian scripts and Latin are supported; others (CJK, Cyrillic, Greek, Thai, Hebrew...) are not.
SUPPORTED = [(0x0041, 0x024F), (0x0900, 0x0DFF), (0x0600, 0x06FF), (0xABC0, 0xABFF), (0x1C50, 0x1C7F), (0x0980, 0x09FF)]
EN_STOP = set("the a an and or of to in on for is are was were be been with by at from this that it as your you we our "
              "claim policy car vehicle date amount please estimate damage repair garage insurance".split())
HINGLISH = re.compile(r"\b(mera|meri|mere|hai|hain|kya|nahi|aur|kitna|gaadi|gadi|ka|ki|ke)\b", re.I)
MESSAGES = {
    "unreadable": ("I'm sorry, I can't read this document properly. It looks like a poor-quality scan or fax, and the text "
                   "has been lost. Please upload a clearer copy: a photo taken in good light, or the original PDF."),
    "partly_readable": ("I can only read a small part of this document (for example the header); the rest is illegible, so I "
                        "won't rely on it. Please upload a clearer copy: a photo taken in good light, or the original PDF."),
    "unsupported_language": ("This document seems to be in a language I can't handle yet. I can read English, Hinglish and "
                             "India's scheduled languages. Could you upload a version in one of those, or tell me what it "
                             "says?"),
    "empty": ("I couldn't find any text in this file. If it's a scan, please upload a clearer photo or the original PDF."),
}


def _supported_char(ch):
    o = ord(ch)
    return any(a <= o <= b for a, b in SUPPORTED)


def assess(text, readable=True):
    """Returns (status, CheckResult). status is one of ok, unreadable, partly_readable, unsupported_language, empty."""
    t = (text or "").strip()
    if not t:
        return "empty", CheckResult("document_quality", False, "refuse", "no text found")
    if not readable or ILLEGIBLE_MARKERS.search(t):
        clean_lines = [l for l in t.splitlines() if l.strip() and not ILLEGIBLE_MARKERS.search(l)]
        status = "partly_readable" if clean_lines and sum(len(l) for l in clean_lines) > 60 else "unreadable"
        return status, CheckResult("document_quality", False, "refuse", "the document's text is illegible")
    letters = [c for c in t if c.isalpha()]
    if len(letters) < 15:
        return "unreadable", CheckResult("document_quality", False, "refuse", "too little text")
    foreign = sum(1 for c in letters if not _supported_char(c)) / len(letters)
    if foreign > 0.3:
        return "unsupported_language", CheckResult("document_quality", False, "refuse", f"{foreign:.0%} of letters are in an unsupported script")
    words = re.findall(r"\S+", t)
    good = [w for w in words if re.fullmatch(r"[\W\d]*[^\W\d_]{2,}[\W\d]*|[\d.,:/₹%-]+", w)]
    if len(words) >= 20 and len(good) / len(words) < 0.5:
        return "unreadable", CheckResult("document_quality", False, "refuse", "most of the text is garbled")
    latin = re.findall(r"\b[a-zA-Z]{2,}\b", t)
    if len(latin) >= 25 and not HINGLISH.search(t):
        en = sum(1 for w in latin if w.lower() in EN_STOP) / len(latin)
        if en < 0.04:
            return "unsupported_language", CheckResult("document_quality", False, "refuse", "Latin-script text that is not English")
    return "ok", CheckResult("document_quality")


def message(status):
    return MESSAGES.get(status)

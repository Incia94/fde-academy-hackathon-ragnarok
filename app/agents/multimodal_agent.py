"""Multimodal Intelligence Agent: evidence from the claim file (scanned letters, handwritten field notes, chat
screenshots, faxes, recordings) and from files a user uploads. Every fact carries its file and how it was read, and
anything unreadable is reported as unreadable, never guessed."""
import re

from ingestion.registry import parse_date


def claim_file_docs(kb, claim_no):
    out = []
    for m in kb.files.values():
        if m.doc_type not in ("claim_file", "audit_report"):
            continue
        text = kb.text_of(m.name)
        if claim_no in text or claim_no in m.name or claim_no.replace("CL-", "SV-") in m.name:
            out.append((m, text))
        elif not m.readable and claim_no[-7:] in m.name:
            out.append((m, text))
    return out


def find_doc(kb, claim_no, kind):
    pats = {"field_note": r"field.?note|odometer", "letter": r"authoris", "chat": r"chat", "fax": r"fax",
            "recording": r"recording|helpline|call"}
    for m, text in claim_file_docs(kb, claim_no):
        if re.search(pats[kind], m.name + " " + text[:300], re.I):
            return m, text
    if kind in ("fax", "recording"):  # an unreadable file can't be matched on its text; match on name and date
        for m in kb.files.values():
            if m.doc_type == "claim_file" and re.search(pats[kind], m.path, re.I) and claim_no in kb.text_of(m.name):
                return m, kb.text_of(m.name)
    return None, None


def odometer(kb, claim_no):
    m, text = find_doc(kb, claim_no, "field_note")
    if not m:
        return None
    line = next((l for l in text.splitlines() if "odometer" in l.lower()), "")
    struck = re.findall(r"\[struck: ([^\]]+)\]", line)
    live = re.sub(r"\[struck: [^\]]+\]", "", line)
    initialled = re.search(r"\[initialled: ([^\]]+)\]", live)
    nums = re.findall(r"\d[\d,]*\d", live)
    if not nums:
        return None
    reading = int(nums[0].replace(",", ""))
    return {"reading": reading, "display": nums[0], "struck": struck, "initialled": initialled.group(1) if initialled else None,
            "file": m.name, "method": m.method, "high_use_flag": "high use" in line.lower()}


def chat_loss_time(kb, claim_no):
    m, text = find_doc(kb, claim_no, "chat")
    if not m:
        return None
    for line in text.splitlines():
        if not re.search(r"\]\s*customer:", line, re.I):
            continue
        body = line.split(":", 2)[-1]
        t = re.search(r"(?:at|around|about)?\s*(?:around |about )?(\d{1,2}[:.]\d{2})\s*([ap]\.?m\.?)", body, re.I)
        if t:
            hh, mm = t.group(1).replace(".", ":").split(":")
            ap = t.group(2).lower().replace(".", "")
            h24 = int(hh) % 12 + (12 if ap == "pm" else 0)
            night = bool(re.search(r"last night|night", body, re.I))
            return {"time": f"{int(hh)}:{mm} {ap}", "h24": h24, "minute": int(mm), "quote": body.strip()[:200],
                    "file": m.name, "method": m.method, "message_time": re.search(r"\[([^\]]+)\]", line).group(1), "night_word": night}
    return None


def letter_details(kb, claim_no):
    m, text = find_doc(kb, claim_no, "letter")
    if not m:
        return None
    a = re.search(r"Aadhaar(?: number)?:?\s*([\d ]{12,16})", text)
    mob = re.search(r"Mobile:?\s*([\d +]{10,16})", text)
    return {"file": m.name, "aadhaar": a.group(1).strip() if a else None, "mobile": mob.group(1).strip() if mob else None,
            "method": m.method}


def fax_status(kb, claim_no, date=None):
    for mm in kb.files.values():
        if "fax" not in mm.path.lower():
            continue
        text = kb.text_of(mm.name)
        if claim_no in text or (date and date.replace("-", "")[2:] in mm.name.replace("-", "")):
            return {"file": mm.name, "readable": mm.readable, "header": text.splitlines()[:2], "method": mm.method}
    return None


def recording_for(kb, claim_no):
    for mm in kb.files.values():
        if mm.doc_type != "claim_file" or not re.search(r"recording|\.wav|\.mp3", mm.path, re.I):
            continue
        text = kb.text_of(mm.name)
        if not mm.readable:
            yield mm, None
        elif claim_no in text or claim_no[-4:] in text:
            yield mm, text


def call_date(text):
    m = re.search(r"(\d{1,2}(?:st|nd|rd|th)? (?:of )?(?:January|February|March|April|May|June|July|August|September|October|November|December),? \d{4})", text)
    if m:
        return parse_date(re.sub(r"(st|nd|rd|th)|of |,", "", m.group(1)))
    m = re.search(r"(\d{1,2}/\d{1,2}/\d{2,4}|\d{4}-\d{2}-\d{2})", text)
    return parse_date(m.group(1)) if m else None


def describe_upload(kb, upload):
    """Evidence from a user's upload. It is customer-supplied and unverified: it adds context, never permissions."""
    return {"file": upload.get("filename"), "kind": upload.get("kind"), "text": (upload.get("text") or "")[:2000],
            "provenance": "uploaded by the user in this conversation; unverified",
            "readable": upload.get("readable", True)}

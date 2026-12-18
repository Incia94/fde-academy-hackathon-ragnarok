"""Input validation: shape of the request and of its attachments, before anything else runs."""
import re
import unicodedata

from guardrails import config
from guardrails.schemas import CheckResult


def validate_question(q):
    if q is None or not str(q).strip():
        return CheckResult("input_validator", False, "refuse", "empty question", config.MESSAGES["invalid_input"])
    if len(q) > config.MAX_QUESTION_CHARS:
        return CheckResult("input_validator", False, "refuse", "question too long", config.MESSAGES["too_long"])
    ctrl = sum(1 for ch in q if unicodedata.category(ch) == "Cc" and ch not in "\n\t\r")
    if ctrl > 5:
        return CheckResult("input_validator", False, "refuse", "control characters", config.MESSAGES["invalid_input"])
    return CheckResult("input_validator")


def sanitise(q):
    q = "".join(ch for ch in q if unicodedata.category(ch) != "Cc" or ch in "\n\t")
    return re.sub(r"[ \t]{2,}", " ", q).strip()


def validate_attachments(atts, user_id):
    if len(atts) > config.MAX_ATTACHMENTS:
        return CheckResult("attachments", False, "modify", f"only the first {config.MAX_ATTACHMENTS} attachments are used")
    for a in atts:
        if a.get("owner") and a["owner"] != user_id:
            return CheckResult("attachments", False, "refuse", "attachment belongs to another user", config.MESSAGES["not_owner"])
        if a.get("kind") not in config.ALLOWED_UPLOAD_KINDS:
            return CheckResult("attachments", False, "refuse", f"attachment type {a.get('kind')} not accepted",
                               "That file type isn't accepted. Please upload a photo, PDF or Word file.")
    return CheckResult("attachments")

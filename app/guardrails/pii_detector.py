"""PII detection and masking. Aadhaar: last four digits for every role (Manual 9.4). Phones, emails and bank account
numbers: last four characters unless the reader is a Claims Manager (Manual 9.2, 9.3). PAN: masked for everyone but
managers. Claim, policy and payment reference numbers are not personal data and are left alone."""
import re

PHONE = re.compile(r"(?<![\w-])(?:\+?91[\s-]?)?(?:\d[\s-]?){9}\d(?![\w-])")
AADHAAR = re.compile(r"(?<![\w-])\d{4}[\s-]?\d{4}[\s-]?\d{4}(?![\w-])")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
BANK = re.compile(r"(?i)(?:a/?c|account)(?:\s*(?:no\.?|number))?\s*[:#]?\s*(\d{9,18})")


def mask_digits(s, keep=4):
    digits = re.sub(r"\D", "", s)
    return "X" * (len(digits) - keep) + digits[-keep:]


def detect(text):
    """Returns {kind: [matches]} for the PII found in a text."""
    text = text or ""
    found = {"aadhaar": AADHAAR.findall(text), "email": EMAIL.findall(text), "pan": PAN.findall(text),
             "bank_account": BANK.findall(text)}
    stripped = AADHAAR.sub("", text)
    found["phone"] = PHONE.findall(stripped)
    return {k: v for k, v in found.items() if v}


def mask_text(text, role):
    if not isinstance(text, str):
        return text
    text = AADHAAR.sub(lambda m: "XXXX XXXX " + re.sub(r"\D", "", m.group())[-4:], text)
    if role != "claims_manager":
        text = BANK.sub(lambda m: m.group(0).replace(m.group(1), mask_digits(m.group(1))), text)
        text = PHONE.sub(lambda m: mask_digits(m.group()), text)
        text = EMAIL.sub(lambda m: "*" * max(1, len(m.group()) - 4) + m.group()[-4:], text)
        text = PAN.sub(lambda m: "XXXXX" + m.group()[5:9] + "X", text)
    return text


def mask_obj(obj, role):
    if isinstance(obj, str):
        return mask_text(obj, role)
    if isinstance(obj, list):
        return [mask_obj(x, role) for x in obj]
    if isinstance(obj, dict):
        return {k: mask_obj(v, role) for k, v in obj.items()}
    return obj


def leaks(text, role):
    """PII still visible to this role after masking. Should always be empty for what we send."""
    left = detect(mask_text(text, role))
    if role == "claims_manager":
        left = {k: v for k, v in left.items() if k == "aadhaar"}
    return left

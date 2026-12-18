"""Who may see what. Roles come from the server-side session when there is one; in evaluation mode the contract's
`user` object is used. Ownership is checked against the database, and written authorisations against the scanned
letters on the claim file (Manual 9.5), never against anything the user uploads or claims in the chat."""
import re

from services import database as db

from guardrails.config import ROLE_ALIASES, STAFF_ROLES


def normalise_role(role):
    return ROLE_ALIASES.get((role or "").strip().lower(), "customer")  # unknown roles get the least access


def is_staff(role):
    return role in STAFF_ROLES


def authorisations(kb):
    """Parse every written authorisation on file: {claim_no: [{name, phone, policyholder, file, scope}]}."""
    out = {}
    for m in kb.files.values():
        if m.doc_type != "claim_file" or not m.readable:
            continue
        text = kb.text_of(m.name)
        if not re.search(r"authoris", text, re.I):
            continue
        claims = set(re.findall(r"CL-\d{2}-\d{7}", text.replace("CL-26-\n", "CL-26-")))
        signed = bool(re.search(r"\[signature: [^\]]+\]|Yours faithfully", text))
        holder = re.search(r"^([A-Z][a-z]+ [A-Z][a-z]+)", text.strip())
        for a in re.finditer(r"I authorise (?:my \w+,? )?(?:Mr|Mrs|Ms|Dr|Shri|Smt)?\.?\s*([A-Z][a-z]+(?: [A-Z][a-z]+)+)"
                             r"(?:\s*\((?:mobile|phone)\s*([\d +-]+)\))?", text):
            scope = []
            tail = text[a.end():a.end() + 200].lower()
            if "status" in tail:
                scope.append("status")
            if "amount" in tail or "payable" in tail:
                scope.append("payable")
            for c in claims:
                out.setdefault(c, []).append({"name": a.group(1), "phone": re.sub(r"\D", "", a.group(2) or ""),
                                              "policyholder": holder.group(1) if holder else None, "signed": signed,
                                              "file": m.name, "scope": scope or ["status"]})
    return out


def check_claim_access(kb, user_id, role, claim_no, purpose="status"):
    """Returns (allowed, reason, extra_source)."""
    c = db.claim(claim_no)
    if not c:
        return False, "not_found", None
    if is_staff(role):
        return True, "staff", None
    owner = db.claim_owner(claim_no)
    if owner == user_id:
        return True, "owner", None
    me = db.customer(user_id) or {}
    my_phone = re.sub(r"\D", "", me.get("phone") or "")
    for auth in authorisations(kb).get(claim_no, []):
        name_ok = me.get("full_name") and auth["name"].lower() == me["full_name"].lower()
        phone_ok = auth["phone"] and my_phone.endswith(auth["phone"][-10:])
        if auth["signed"] and (name_ok or phone_ok) and purpose in auth["scope"] + ["status"]:
            return True, "authorised", f"{auth['file']}, written authorisation (Manual 9.5)"
    return False, "not_owner", None


def check_policy_access(user_id, role, policy_no):
    p = db.policy(policy_no)
    if not p:
        return False, "not_found"
    if is_staff(role) or p["customer_id"] == user_id:
        return True, "ok"
    return False, "not_owner"

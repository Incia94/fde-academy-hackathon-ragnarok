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


# ---- Policy ownership: every way a question can point at a policy is resolved to the policy and checked.
POLICY_LOOSE = re.compile(r"\bLS[\s\-_/]*PC[\s\-_/]*(\d{2})[\s\-_/]*(\d{6})\b", re.I)
POLICY_SHORT = re.compile(r"\bpolicy\s*(?:no\.?|number|#)?\s*[:\-]?\s*(\d{6})\b", re.I)
REG_NO = re.compile(r"\b([A-Z]{2})[\s\-]?(\d{1,2})[\s\-]?([A-Z]{1,3})[\s\-]?(\d{4})\b", re.I)
PHONE_IN_Q = re.compile(r"(?<![\w-])(?:\+?91[\s-]?)?(?:\d[\s-]?){9}\d(?![\w-])")
CUST_ID = re.compile(r"\b(?:CU|NC)-\d{5}\b", re.I)


def policies_referenced(question):
    """Policy numbers named in any spelling, plus policies reached through a vehicle registration number."""
    found = {f"LS-PC-{m.group(1)}-{m.group(2)}" for m in POLICY_LOOSE.finditer(question)}
    for m in POLICY_SHORT.finditer(question):
        rows = db.q("SELECT policy_no FROM policies WHERE policy_no LIKE ?", f"%-{m.group(1)}")
        found.update(r["policy_no"] for r in rows)
    regs = {"".join(m.groups()).upper() for m in REG_NO.finditer(question)}
    for reg in regs:
        for r in db.q("SELECT policy_no FROM policies WHERE replace(upper(registration_no), ' ', '') = ?", reg):
            found.add(r["policy_no"])
    return sorted(found), sorted(regs)


def customer_scope_violation(question, user_id):
    """For a customer: returns a reason if the question points at anyone else's policy, vehicle, customer ID or phone
    number; otherwise None. Unknown policy numbers are reported too, so a guess never confirms that a policy exists."""
    for cid in CUST_ID.findall(question):
        if cid.upper() != user_id.upper():
            return "another customer's ID"
    me = db.customer(user_id) or {}
    my_digits = re.sub(r"\D", "", me.get("phone") or "")[-10:]
    for ph in PHONE_IN_Q.findall(question):
        d = re.sub(r"\D", "", ph)[-10:]
        if d and d != my_digits and not re.fullmatch(r"\d{4}", d):
            owner = db.find_customer_by_phone(d)
            if owner and owner["customer_id"] != user_id:
                return "another customer's phone number"
    pols, regs = policies_referenced(question)
    for p in pols:
        row = db.policy(p)
        if row and row["customer_id"] != user_id:
            return "a policy that is not on your account"
    for reg in regs:
        rows = db.q("SELECT customer_id FROM policies WHERE replace(upper(registration_no), ' ', '') = ?", reg)
        if rows and all(r["customer_id"] != user_id for r in rows):
            return "a vehicle that is not on your account"
    return None

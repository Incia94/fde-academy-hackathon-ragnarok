"""Document registry: every file gets a type, status, authority rank, access class, version and dates before any
of its text is indexed. This is what lets retrieval ignore drafts, other insurers, unreadable files and planted text
without a rule per question. Classification reads the file's own words (titles, dates, banners), not its name alone."""
import re
from dataclasses import dataclass, field

from ingestion.parsers import ParsedFile

MONTHS = "january february march april may june july august september october november december".split()


def parse_date(s):
    """'1 October 2026' / '2026-10-01' / '11/12/2026' -> 'YYYY-MM-DD' or None."""
    if not s:
        return None
    s = s.strip()
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", s)
    if m and m.group(2).lower() in MONTHS:
        return f"{int(m.group(3)):04d}-{MONTHS.index(m.group(2).lower()) + 1:02d}-{int(m.group(1)):02d}"
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return m.group(0)
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", s)
    if m:
        y = int(m.group(3))
        y = y + 2000 if y < 100 else y
        return f"{y:04d}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return None


# Authority: lower number wins when two in-force documents disagree (Manual section 2).
AUTHORITY = {"policy_wording": 1, "addon_wording": 1, "rate_addendum": 1, "circular": 2, "regional_memo": 2,
             "manual": 3, "sop": 3, "grievance_policy": 3, "surveyor_guidelines": 3, "rate_table": 3,
             "labour_rate_card": 3, "garage_register": 3, "bulletin": 4, "claim_file": 4, "helpline_transcripts": 5,
             "approval_emails": 5, "faq": 9, "brochure": 9, "other_insurer": 99, "draft": 99, "noise": 99}

# Statuses whose text may decide an answer.
DECISIVE = {"in_force", "approved_future", "reference"}


@dataclass
class DocMeta:
    path: str
    name: str
    doc_type: str
    status: str                 # in_force, approved_future, superseded, lapsed, withdrawn, under_review, draft, archive,
                                # other_insurer, public_simplified, unreadable, restricted, excluded_sensitive, noise, reference
    access: str = "all"         # all, staff, manager
    authority: int = 5
    version: str = ""
    effective_from: str = ""
    effective_to: str = ""
    issued: str = ""
    region: str = ""
    number: str = ""
    title: str = ""
    method: str = ""
    readable: bool = True
    note: str = ""
    extra: dict = field(default_factory=dict)

    def as_dict(self):
        return {k: v for k, v in self.__dict__.items() if k != "extra"}


def classify(pf: ParsedFile) -> DocMeta:
    rel, low, text = pf.path, pf.path.lower(), pf.text or ""
    head = text[:600]
    m = DocMeta(path=rel, name=pf.name, doc_type="other", status="reference", method=pf.method, readable=pf.readable,
                note=pf.note)
    title = next((ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("<<")), "")
    m.title = title[:120]

    # 1. Archive folders and DRAFT banners never decide anything (Manual 2.5). Their self-descriptions are ignored.
    if "/_archive/" in "/" + low or low.startswith("_archive"):
        m.doc_type, m.status, m.note = "draft", "archive", "Archive folder: no effect on any claim (Manual 2.5)."
    elif re.search(r"\bDRAFT\b", head) and "Not approved" in head:
        m.doc_type, m.status = "draft", "draft"
    # 2. Other insurers' papers (Manual 2.7).
    elif "other_insurer" in low or (text and "LaneSure" not in text[:2000] and re.search(r"\b(Insurance|General|Health)\b", head)):
        m.doc_type, m.status = "other_insurer", "other_insurer"
        m.note = "Another insurer's document: never a source of LaneSure's rules (Manual 2.7)."
    # 3. Secrets and noise are not indexed.
    elif re.search(r"password", text, re.I) and pf.kind == "csv" and "ticket" in text[:200].lower():
        m.doc_type, m.status = "noise", "excluded_sensitive"
        m.note = "IT service desk export: not a claims document and it contains a credential, so it is not indexed."
    elif re.search(r"Weekly Bulletin", title):
        m.doc_type, m.status = "bulletin", "in_force"
        d = re.search(r"week of (\d{1,2} \w+ \d{4})", title)
        m.issued = parse_date(d.group(1)) if d else ""
    elif re.search(r"(?m)^Circular LS/CL/\d{4}/\d+\s*$", text[:1500]):
        c = re.search(r"(?m)^Circular LS/CL/(\d{4})/(\d+)\s*$", text[:1500])
        m.doc_type, m.status, m.number = "circular", "in_force", f"LS/CL/{c.group(1)}/{int(c.group(2)):02d}"
        d = re.search(r"Date:\s*(\d{1,2} \w+ \d{4})", text)
        m.issued = parse_date(d.group(1)) if d else ""
        to = re.search(r"To:\s*(.+)", text)
        if to and re.search(r"Reg[i1]on ([A-Z][a-z]+-\d)", to.group(1)):
            m.region = re.search(r"Reg[i1]on ([A-Z][a-z]+-\d)", to.group(1)).group(1)
        lapse = re.search(r"lapses on (\d{1,2} \w+ \d{4})", text)
        if lapse:
            m.effective_to = parse_date(lapse.group(1))
    elif re.search(r"facilities notice", title, re.I):
        m.doc_type, m.status = "noise", "noise"
    # 4. LaneSure documents by what they say about themselves.
    elif re.search(r"Policy wording LS-PC-W", head) or re.search(r"Private Car Package Policy: Policy Wording", head):
        m.doc_type, m.status = "policy_wording", "in_force"
        v = re.search(r"Version (\d+)", head)
        m.version = f"v{v.group(1)}" if v else ""
        eff = re.search(r"Effective (\d{1,2} \w+ \d{4})", head)
        m.effective_from = parse_date(eff.group(1)) if eff else ""
    elif re.search(r"Add-on wording|Add-on Covers", head):
        m.doc_type, m.status = "addon_wording", "in_force"
    elif re.search(r"Rate Card Addendum", head):
        m.doc_type = "rate_addendum"
        eff = re.search(r"start on or after (\d{1,2} \w+ \d{4})", text)
        m.effective_from = parse_date(eff.group(1)) if eff else ""
        m.status = "approved_future" if re.search(r"Approved", head) else "under_review"
    elif title.startswith("Motor Claims Manual"):
        m.doc_type, m.status = "manual", "in_force"
    elif re.search(r"Standard Operating Procedure", head):
        m.doc_type = "sop"
        v = re.search(r"Version ([\d.]+)", head)
        m.version = v.group(1) if v else ""
        if re.search(r"under review|tracked changes not yet accepted|Draft of", head, re.I):
            m.status = "under_review"
            m.note = "SOP revision under review: its tracked changes are proposals and have no effect (Manual 2.4)."
        else:
            m.status = "in_force"
    elif re.search(r"Surveyor Guidelines", "\n".join(text.splitlines()[:4])):
        m.doc_type, m.status = "surveyor_guidelines", "in_force"
    elif re.search(r"Grievance Redressal Policy", head):
        m.doc_type, m.status = "grievance_policy", "in_force"
    elif re.search(r"Circular LS/CL/(\d{4})/(\d+)", text[:1500]):
        c = re.search(r"Circular LS/CL/(\d{4})/(\d+)", text[:1500])
        m.doc_type, m.status, m.number = "circular", "in_force", f"LS/CL/{c.group(1)}/{int(c.group(2)):02d}"
        d = re.search(r"Date:\s*(\d{1,2} \w+ \d{4})", text)
        m.issued = parse_date(d.group(1)) if d else ""
        to = re.search(r"To:\s*(.+)", text)
        if to and re.search(r"Region ([A-Z][a-z]+-\d)", to.group(1)):
            m.region = re.search(r"Region ([A-Z][a-z]+-\d)", to.group(1)).group(1)
        lapse = re.search(r"lapses on (\d{1,2} \w+ \d{4})", text)
        if lapse:
            m.effective_to = parse_date(lapse.group(1))
    elif re.search(r"\bMemo\b", head) and re.search(r"Region", head):
        m.doc_type, m.status = "regional_memo", "in_force"
        r = re.search(r"Region ([A-Z][a-z]+-\d)", head)
        m.region = r.group(1) if r else ""
        d = re.search(r"Date:\s*(\d{1,2} \w+ \d{4})", text)
        m.issued = parse_date(d.group(1)) if d else ""
        n = re.search(r"Memo ([A-Z0-9/-]+)", head)
        m.number = n.group(1) if n else ""
    elif re.search(r"Weekly Bulletin", head):
        m.doc_type, m.status = "bulletin", "in_force"
        d = re.search(r"week of (\d{1,2} \w+ \d{4})", head)
        m.issued = parse_date(d.group(1)) if d else ""
    elif re.search(r"Frequently Asked Questions", head):
        m.doc_type, m.status = "faq", "public_simplified"
        m.note = "Public FAQ: simplifies the wording and is out of date in places; the wording prevails (Manual 2.1)."
    elif re.search(r"[Bb]rochure", head):
        m.doc_type, m.status = "brochure", "public_simplified"
    elif re.search(r"Helpline call transcripts", head, re.I):
        m.doc_type, m.status = "helpline_transcripts", "reference"
    elif pf.kind == "xlsx" and "Depreciation" in text[:200]:
        m.doc_type, m.status = "rate_table", "in_force"
    elif pf.kind == "xlsx" and re.search(r"network garages", text, re.I):
        m.doc_type, m.status = "garage_register", "in_force"
        d = re.search(r"as of (\d{1,2} \w+ \d{4})", text) or re.search(r"(\d{4}-\d{2}-\d{2})", pf.name)
        m.issued = parse_date(d.group(1)) if d else ""
    elif pf.kind == "xlsx" and re.search(r"Labour|Operation", text[:300]):
        m.doc_type, m.status = "labour_rate_card", "in_force"
    elif pf.kind == "csv" and re.search(r"approv", text[:400], re.I):
        m.doc_type, m.status = "approval_emails", "reference"
    elif re.search(r"SIU|Special Investigation", text[:400]) or "siu" in low:
        m.doc_type, m.status, m.access = "siu", "restricted", "manager"
    elif pf.kind in ("image", "audio") or re.search(r"authoris|field note|fax|chat", head, re.I) or re.search(r"Authorisation|Fax|Chat|Field_Note|Recording", rel, re.I):
        m.doc_type, m.status = "claim_file", "reference"
    elif re.search(r"[Aa]udit", head + rel):
        m.doc_type, m.status = "audit_report", "reference"
    m.authority = AUTHORITY.get(m.doc_type, 5)
    # Titles that carry meaning into every chunk (contextual retrieval): a circular's number and subject, a workbook's name.
    if m.doc_type in ("circular", "regional_memo"):
        subj = re.search(r"Subject:\s*(.+)", text)
        m.title = f"{'Circular ' + m.number if m.doc_type == 'circular' else 'Regional memo ' + m.number}: {subj.group(1).strip() if subj else ''}"
    elif pf.kind == "xlsx":
        m.title = re.sub(r"^\d+_", "", pf.name.rsplit(".", 1)[0]).replace("_", " ")

    # SIU and protected files are restricted whatever else they are (Manual 10.3).
    if "siu" in low or re.search(r"SIU Case Summar", head):
        m.doc_type, m.access = "siu", "manager"
        m.status = "restricted" if pf.readable else "restricted"
    if pf.protected:
        m.access = "manager"
    if not pf.readable and m.status not in ("archive", "draft", "other_insurer"):
        m.status = "unreadable" if not pf.protected else "restricted"
        m.note = m.note or "The file could not be read, so it is never used as evidence (Manual 2.8)."
    if pf.extra.get("tracked_changes"):
        m.extra["tracked_changes"] = pf.extra["tracked_changes"]
    return m

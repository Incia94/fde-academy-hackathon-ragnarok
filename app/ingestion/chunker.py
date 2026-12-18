"""Clause-aware chunking. Each chunk is one clause, section, schedule, paragraph or bullet, and carries the exact
locator that a citation needs ("clause F1", "section 7.3", "Annexure C, endorsement E-07", "para 2")."""
import re
from dataclasses import dataclass, field

NOISE = re.compile(r"^(Fictional document created.*|LaneSure General Insurance Limited$|Page \d+ of \d+$|"
                   r"Policy wording LS-PC-W V\d$|Add-on wording LS-PC-AO \d$|Guideline LS-SV-G \d$|Policy LS-GR \d$|"
                   r"Brochure LS-PC-B \d+$|<<page \d+>>$|General Insurance is not a real company\.?$|Insurance is not a real company\.?$)")


@dataclass
class Chunk:
    id: str
    file: str            # file name as cited
    path: str
    locator: str         # e.g. "clause F1"
    clause: str          # e.g. "F1", "7.3", "Schedule A", "E-07"
    text: str
    meta: dict = field(default_factory=dict)

    @property
    def citation(self):
        return f"{self.file}, {self.locator}" if self.locator else self.file


def _lines(text):
    out = []
    for ln in text.splitlines():
        s = ln.strip()
        if s and not NOISE.match(s):
            out.append(s)
    return out


HEADING = re.compile(r"^(Part [A-H]\. .+|.+ add-on \(code [A-Z]+\)|\d{1,2}\. [A-Z][\w ,-]+|Section [IVX]+.*)$")


def _segment(lines, start_re, label, heading_re=None):
    """Group lines under headings matched by start_re. label(m) -> (clause_id, locator). Section headings found by
    heading_re are carried into every following chunk (contextual chunking), so N2 'Tyres ... are not covered by this
    add-on' still knows it belongs to the Nil Depreciation add-on."""
    segs, cur, buf, heading = [], None, [], ""
    for ln in lines:
        if heading_re is not None and heading_re.match(ln) and not start_re.match(ln):
            heading = ln
            continue
        m = start_re.match(ln)
        if m:
            if cur or buf:
                segs.append((cur, buf))
            cur, buf = label(m), [ln[m.end():].strip()] if ln[m.end():].strip() else []
            if heading:
                cur = (cur[0], cur[1], heading)
        else:
            buf.append(ln)
    if cur or buf:
        segs.append((cur, buf))
    return segs


def chunk_document(meta, pf):
    dt, name = meta.doc_type, meta.name
    text = "\n".join(t for _, t in pf.pages) if pf.pages else pf.text
    lines = _lines(text)
    segs = []
    if dt in ("policy_wording", "addon_wording", "grievance_policy", "surveyor_guidelines", "draft"):
        start = re.compile(r"^(?:([A-Z]\d{1,2}A?)\s*$|([A-Z]\d{1,2}A?)\s+(?=[A-Z])|(Schedule [A-Z])\b:?)")

        def lab(m):
            cid = m.group(1) or m.group(2) or m.group(3)
            return (cid, cid if cid.startswith("Schedule") else f"clause {cid}")
        segs = _segment(lines, start, lab, HEADING)
    elif dt == "manual":
        start = re.compile(r"^(?:(\d{1,2}\.\d{1,2})\s*(?=\S|$)|(Annexure [A-E])\b:?|(\d{1,2})\. (?=[A-Z][a-z]))")

        def lab(m):
            if m.group(1):
                return (m.group(1), f"section {m.group(1)}")
            if m.group(2):
                return (m.group(2), m.group(2))
            return (m.group(3), f"section {m.group(3)}")
        segs = _segment(lines, start, lab)
    elif dt == "sop":
        start = re.compile(r"^(\d{1,2})\. (?=[A-Z])")
        segs = _segment(lines, start, lambda m: (m.group(1), f"section {m.group(1)}"))
    elif dt in ("circular", "regional_memo"):
        start = re.compile(r"^(\d)\. ")
        segs = _segment(lines, start, lambda m: (f"para {m.group(1)}", f"para {m.group(1)}"))
        segs = [(c, [ln for ln in b]) for c, b in segs]
    elif dt == "bulletin":
        segs = [((f"item {i}", f"item {i}"), [ln[2:]]) for i, ln in enumerate([l for l in lines if l.startswith("- ")], 1)]
    elif dt in ("faq",):
        start = re.compile(r"^\*\*(.+)\*\*$")
        segs = _segment(lines, start, lambda m: (m.group(1)[:40], f"question '{m.group(1)}'"))
    elif dt == "helpline_transcripts":
        start = re.compile(r"^## (Call \d+)")
        segs = _segment(lines, start, lambda m: (m.group(1), m.group(1)))
    elif dt == "approval_emails":
        rows = text.splitlines()
        header = rows[0] if rows else ""
        segs = [((f"rows {i + 1}-{i + 10}", f"rows {i + 1}-{i + 10}"), [header] + rows[1 + i:11 + i]) for i in range(0, max(0, len(rows) - 1), 10)]
    else:
        segs = [((loc, loc), _lines(t)) for loc, t in (pf.pages or [("document", text)])]

    chunks = []
    header_text = " ".join(segs[0][1])[:300] if segs and segs[0][0] is None else ""
    for i, (lab, body) in enumerate(segs):
        if lab is None:
            lab = ("header", "header")
        cid, loc = lab[0], lab[1]
        heading = lab[2] if len(lab) > 2 else ""
        body_text = " ".join(b for b in body if b).strip()
        if not body_text and dt not in ("policy_wording",):
            continue
        # Clause text is prefixed with the document title so short clauses keep their context in retrieval.
        prefix = f"[{meta.title}{' > ' + heading if heading else ''}] " if meta.title else ""
        chunks.append(Chunk(id=f"{meta.path}#{i}", file=name, path=meta.path, locator=loc, clause=str(cid),
                            text=f"{prefix}{cid}: {body_text}" if cid not in ("header", "document") else f"{prefix}{body_text}",
                            meta=meta.as_dict()))
    # Endorsement register rows become their own chunks so they can be cited by number.
    if dt == "manual":
        for c in list(chunks):
            if c.clause == "Annexure C":
                for m in re.finditer(r"E-\s*(\d{2})\s+(\S+(?: [A-Z])?)\s+(.+?)\s+(\d{1,2} \w+ \d{4})\s+(Approved|Proposed, not\s+approved|Withdrawn on \d{1,2} \w+ \d{4})",
                                     c.text):
                    eno = f"E-{m.group(1)}"
                    chunks.append(Chunk(id=f"{meta.path}#{eno}", file=name, path=meta.path,
                                        locator=f"Annexure C, endorsement {eno}", clause=eno,
                                        text=f"[{meta.title}] Endorsement {eno} amends {m.group(2)}: {m.group(3)} "
                                             f"Effective {m.group(4)}. Status: {m.group(5)}.", meta=meta.as_dict()))
    return chunks

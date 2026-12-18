"""Structured rule base, extracted from the documents' own text at ingestion. Every rule keeps the file and the
clause it came from, so an answer built from it cites the deciding clause automatically. Nothing here is typed in by
hand: if the data room changes, the rules change with it. Where a pattern cannot be found the rule is simply absent,
and the assistant falls back to retrieval or says the data does not hold the answer."""
import re

from ingestion.registry import parse_date

RUPEES = re.compile(r"(?:₹|Rs\.?|INR)\s*([\d,]+)")
PCT = re.compile(r"(\d{1,3})\s*%|\b(Nil)\b", re.I)
DATE = r"(\d{1,2} [A-Z][a-z]+ \d{4})"


def rupees(s):
    m = RUPEES.search(s or "")
    return int(m.group(1).replace(",", "")) if m else None


def pct_of(s):
    m = PCT.search(s or "")
    if not m:
        return None
    return 0 if m.group(2) else int(m.group(1))


def norm_group(s):
    s = s.lower()
    if "tyre" in s or "batter" in s or "tube" in s:
        return "tyre_battery"
    if "fibre" in s or "fiber" in s:
        return "fibreglass"
    if "glass" in s:
        return "glass"
    if "metal" in s:
        return "metal"
    if "rubber" in s or "plastic" in s or "nylon" in s:
        return "plastic"
    return None


def months_upper(s):
    """'Exceeding 1 year, not exceeding 2 years' -> 24; 'Metal parts, 2 to 3 years' -> 36; 'above 10 years' -> None."""
    s = s.lower()
    m = re.search(r"not exceeding (\d+) (month|year)", s) or re.search(r"\b\d+ (?:months? )?to (\d+) (month|year)", s)
    if m:
        n = int(m.group(1))
        return n if m.group(2).startswith("month") else n * 12
    if re.search(r"exceeding \d+ years?$|above \d+ years?", s):
        return None
    return -1


def parse_schedule_a(lines):
    groups, bands = {}, []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if "|" in ln:  # table rows from an image transcription: "label | rate"
            label, _, rate = ln.partition("|")
            pairs = [(label.strip(), rate.strip())]
        elif i + 1 < len(lines) and "|" not in lines[i + 1] and pct_of(lines[i + 1]) is not None and pct_of(ln) is None:
            pairs = [(ln, lines[i + 1])]
            i += 1
        else:
            pairs = []
        for label, rate in pairs:
            p = pct_of(rate)
            if p is None:
                continue
            low = label.lower()
            if "month" in low or "year" in low:
                up = months_upper(label)
                if up != -1:
                    bands.append((up, p, label))
            else:
                g = norm_group(label)
                if g and g != "metal":
                    groups[g] = (p, label)
        i += 1
    bands.sort(key=lambda b: 10 ** 9 if b[0] is None else b[0])
    return groups, bands


def clause_text(kb, meta, cid):
    """Body of one clause, taken from the clause-aware chunks (so a mention of 'clause C7' elsewhere is not it)."""
    for c in kb.chunks:
        if c.path == meta.path and c.clause == cid:
            t = c.text
            k = t.find(f"{cid}: ")
            return t[k + len(cid) + 2:] if k >= 0 else t
    return ""


def extract_wording(kb, meta):
    text = kb.text_of(meta.name)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    w = {"file": meta.name, "version": meta.version, "effective_from": meta.effective_from, "effective_to": None,
         "status": meta.status}
    a1 = re.search(r"A1\s+(.*?)(?=\nA2\b)", text, re.S)
    if a1:
        b = re.search(r"on or before " + DATE, a1.group(1).replace("\n", " "))
        if b:
            w["effective_to"] = parse_date(b.group(1))
        f = re.search(r"on or after " + DATE, a1.group(1).replace("\n", " "))
        if f:
            w["effective_from"] = parse_date(f.group(1))
    # Schedule A and B
    try:
        sa = lines.index(next(l for l in lines if l.startswith("Schedule A")))
        sb = lines.index(next(l for l in lines if l.startswith("Schedule B")))
        sc = next((k for k, l in enumerate(lines) if l.startswith("Schedule C")), len(lines))
        w["schedule_a"], w["metal_bands"] = parse_schedule_a(lines[sa + 1:sb])
        ded = []
        seg = lines[sb + 1:sc]
        for k, l in enumerate(seg):
            m = re.search(r"(Up to and including|Above)\s+([\d,]+)\s*cc", l)
            if m and k + 1 < len(seg) and rupees(seg[k + 1]) is not None:
                ded.append((m.group(1), int(m.group(2).replace(",", "")), rupees(seg[k + 1]), l))
        w["deductibles"] = ded
    except StopIteration:
        w["schedule_a"], w["metal_bands"], w["deductibles"] = {}, [], []
    flat = " ".join(lines)

    def clause(cid):
        return clause_text(kb, meta, cid)
    w["clauses"] = {cid: clause(cid) for cid in ["A1", "A2", "A3", "C3", "C4", "C4A", "C5", "C6", "C7", "C8", "F1", "F3", "F5",
                                                 "F6", "G2", "E4"]}
    f1 = re.search(r"within (\d+) (hours|days) of the loss", w["clauses"]["F1"])
    w["intimation"] = {"n": int(f1.group(1)), "unit": f1.group(2)} if f1 else None
    c4a = w["clauses"]["C4A"]
    cap = re.search(r"up to (₹[\d,]+) per claim", c4a)
    w["consumables_cap"] = rupees(cap.group(1)) if cap else None
    c7 = re.search(r"exceeds (\d+)% of the IDV", w["clauses"]["C7"])
    w["ctl_pct"] = int(c7.group(1)) if c7 else None
    return w


def extract_addon(kb, meta):
    text = " ".join(kb.text_of(meta.name).split())
    r = {"file": meta.name}

    def cl(cid):
        return clause_text(kb, meta, cid)
    r["clauses"] = {c: cl(c) for c in ["N1", "N2", "N3", "N4", "N5", "K1", "K2", "P1", "P2"]}
    r["zd_excluded_groups"] = sorted({g for g in [norm_group(x) for x in re.split(r",| and ", r["clauses"]["N2"].split(" are ")[0])] if g})
    words = {"one": 1, "two": 2, "three": 3, "four": 4}
    n3 = re.search(r"first (\w+) own-damage claims", r["clauses"]["N3"])
    r["zd_claims_per_year"] = words.get(n3.group(1), int(n3.group(1)) if n3 and n3.group(1).isdigit() else None) if n3 else None
    n4 = re.search(r"not more than (\d+) years old", r["clauses"]["N4"])
    r["zd_max_age_years"] = int(n4.group(1)) if n4 else None
    r["ep_has_cap"] = bool(RUPEES.search(r["clauses"]["P1"] + r["clauses"]["P2"]))
    return r


def extract_sop(kb, meta):
    text = kb.text_of(meta.name)
    r = {"file": meta.name, "version": meta.version, "sections": {}}
    for m in re.finditer(r"(?m)^(\d{1,2})\. ([^\n]+)\n(.*?)(?=^\d{1,2}\. |\Z)", text, re.S):
        r["sections"][m.group(1)] = {"title": m.group(2), "text": " ".join(m.group(3).split())}
    s5 = r["sections"].get("5", {}).get("text", "")
    lim = {}
    for role, pat in (("Claims Executive", r"Claims Executive approves a payable amount up to (₹[\d,]+)"),
                      ("Claims Manager", r"Claims Manager approves up to (₹[\d,]+)")):
        m = re.search(pat, s5)
        if m:
            lim[role] = rupees(m.group(1))
    r["approval_limits"] = lim
    r["ctl_to_head"] = bool(re.search(r"every constructive total loss", s5))
    s4 = r["sections"].get("4", {}).get("text", "")
    m = re.search(r"physical survey when the garage estimate exceeds (₹[\d,]+)", s4)
    r["photo_limit"] = rupees(m.group(1)) if m else None
    s6 = r["sections"].get("6", {}).get("text", "")
    m = re.search(r"every\s+(\d+)?\s*(hours|days)", s6)
    r["update_interval"] = {"n": int(m.group(1)), "unit": m.group(2)} if m and m.group(1) else None
    return r


def extract_manual(kb, meta):
    text = " ".join(kb.text_of(meta.name).split())
    r = {"file": meta.name}

    def sec(n):
        return clause_text(kb, meta, n)
    r["sections"] = {n: sec(n) for n in ["1.14", "1.16", "1.23", "1.24", "2.1", "2.4", "2.5", "2.7", "2.8", "3.4", "4.6", "4.7",
                                         "4.8", "6.4", "7.3", "8.1", "8.3", "9.4", "9.5", "10.3", "11.2", "12.2", "14.5"]}
    m = re.search(r"following cities, including its municipal limits and no wider area: (.*?)\.", r["sections"]["1.14"])
    r["metro_cities"] = [c.strip() for c in re.split(r",| and ", m.group(1)) if c.strip()] if m else []
    regions = {}
    for n in ("1.23", "1.24"):
        m = re.search(r"Region ([A-Z][a-z]+-\d): The claims region made up of (.*?)\.", r["sections"][n])
        if m:
            regions[m.group(1)] = [c.strip() for c in re.split(r",| and ", m.group(2)) if c.strip()]
    r["regions"] = regions
    t = r["sections"]["7.3"]
    m1 = re.search(r"up to (₹[\d,]+) per claim when the loss happens within a Metro City", t)
    m2 = re.search(r"up to (₹[\d,]+) per claim when it happens anywhere else", t)
    r["towing"] = {"metro": rupees(m1.group(1)) if m1 else None, "non_metro": rupees(m2.group(1)) if m2 else None}
    m = re.search(r"odometer reading exceeds ([\d,]+) km", r["sections"]["4.6"])
    r["high_use_km"] = int(m.group(1).replace(",", "")) if m else None
    m = re.search(r"between (\d{1,2}) ?(AM|PM) and (\d{1,2}) ?(AM|PM)", r["sections"]["1.16"])
    if m:
        to24 = lambda h, ap: (int(h) % 12) + (12 if ap == "PM" else 0)
        r["night_window"] = (to24(m.group(1), m.group(2)), to24(m.group(3), m.group(4)))
    m = re.search(r"Engine Protect pays for water entering the engine up to (₹[\d,]+)", r["sections"]["6.4"])
    r["ep_cap_in_manual"] = rupees(m.group(1)) if m else None
    ends = []
    for m in re.finditer(r"E-\s*(\d{2}) (\S+(?: [A-Z])?) (.+?) (\d{1,2} \w+ \d{4}) (Approved|Proposed, not approved|Withdrawn on \d{1,2} \w+ \d{4})", text):
        ends.append({"no": f"E-{m.group(1)}", "amends": m.group(2), "change": m.group(3), "effective": parse_date(m.group(4)),
                     "status": m.group(5)})
    r["endorsements"] = ends
    return r


def extract_circular(kb, meta):
    text = " ".join(kb.text_of(meta.name).split())
    c = {"file": meta.name, "number": meta.number, "issued": meta.issued, "region": meta.region, "type": meta.doc_type,
         "subject": (re.search(r"Subject: (.*?)(?= 1\. )", text) or re.search(r"Subject: (.{0,80})", text) or [None, ""])[1],
         "effects": []}
    paras = {m.group(1): m.group(2) for m in re.finditer(r"(?:^| )(\d)\. (.*?)(?= \d\. [A-Z]| Head of Claims| Regional Claims|$)", text)}
    c["paras"] = paras
    for pn, p in paras.items():
        loc = f"para {pn}"
        m = re.search(r"losses caused by ([\w\s-]+?) between " + DATE + " and " + DATE + r" in ([A-Z][\w\s,]+?)\.", p)
        if m:
            c["scope"] = {"cause": m.group(1), "from": parse_date(m.group(2)), "to": parse_date(m.group(3)),
                          "cities": [x.strip() for x in re.split(r",| and ", m.group(4)) if x.strip()], "para": loc}
        m = re.search(r"intimated within (\d+) days of the loss is treated as intimated on time", p)
        if m:
            c["effects"].append({"kind": "intimation_relief", "days": int(m.group(1)), "para": loc})
        m = re.search(r"(?:With effect from " + DATE + r"(?: and until further notice)?, )?a collision claim may be assessed on photographs when the garage estimate is up to (₹[\d,]+)", p)
        if m:
            c["effects"].append({"kind": "photo_limit", "cause": "collision", "from": parse_date(m.group(1)) if m.group(1) else meta.issued,
                                 "amount": rupees(m.group(2)), "para": loc})
        m = re.search(r"[Cc]ircular (LS/CL/\d{4}/\d+)(?: on [\w\s-]+?)? is withdrawn with effect from " + DATE, p) or \
            re.search(r"withdraws circular (LS/CL/\d{4}/\d+) from " + DATE, p)
        if m:
            c["effects"].append({"kind": "withdraws", "target": m.group(1), "from": parse_date(m.group(2)), "para": loc})
        m = re.search(r"Claims Executive (?:may )?approves? a payable amount up to ((?:₹|Rs\.?)\s*[\d,]+)", p)
        if m:
            c["effects"].append({"kind": "approval_limit", "role": "Claims Executive", "amount": rupees(m.group(1)), "para": loc})
        m = re.search(r"(?:claims caused by|For) ([\w\s]+?)(?:,| claims) intimated on or after " + DATE + r"(?: and before " + DATE + r")?", p)
        if m:
            c["approval_scope"] = {"cause": m.group(1), "from": parse_date(m.group(2)), "to": parse_date(m.group(3)) if m.group(3) else None, "para": loc}
        m = re.search(r"handled by Region ([A-Z][a-z]+-\d)|only to claims handled by Region ([A-Z][a-z]+-\d)", p)
        if m:
            c["region"] = m.group(1) or m.group(2)
    lapse = re.search(r"lapses on " + DATE, text)
    c["lapses"] = parse_date(lapse.group(1)) if lapse else None
    return c


def extract_garages(kb):
    reg = next(iter(kb.find("garage_register")), None)
    out = {"register_file": None, "register_date": None, "base": {}, "events": []}
    if reg:
        out["register_file"], out["register_date"] = reg.name, reg.issued
        sheets = kb.parsed[reg.name].extra.get("sheets", {})
        for s in sheets.values():
            hdr = None
            for row in s["rows"]:
                vals = [str(v) if v is not None else "" for v in row]
                if "garage_id" in vals:
                    hdr = vals
                    continue
                if hdr and vals and re.match(r"G-\d+", vals[0]):
                    d = dict(zip(hdr, vals))
                    out["base"][d["garage_id"]] = {"name": d.get("garage_name"), "city": d.get("city"),
                                                   "cashless": d.get("cashless", "").lower() == "yes"}
    for b in sorted(kb.find("bulletin"), key=lambda m: m.issued or ""):
        for i, line in enumerate([l[2:] for l in kb.text_of(b.name).splitlines() if l.startswith("- ")], 1):
            loc = f"item {i}"
            for m in re.finditer(r"(?:From|from) " + DATE + r", garage (G-\d+)[^.]*? (is suspended|is back in|has joined|returned)", line):
                state = m.group(3) in ("is back in", "has joined", "returned")
                out["events"].append({"garage": m.group(2), "date": parse_date(m.group(1)), "cashless": state,
                                      "file": b.name, "locator": loc, "text": line, "bulletin_date": b.issued})
            corr = re.search(r"Correction.*?garage (G-\d+).*?(?:returned to|back in) the cashless network from " + DATE + r", not " + DATE, line)
            if corr:
                wrong = parse_date(corr.group(3))
                for e in out["events"]:
                    if e["garage"] == corr.group(1) and e["date"] == wrong and e["cashless"]:
                        e["superseded_by_correction"] = f"{b.name}, {loc}"
                out["events"].append({"garage": corr.group(1), "date": parse_date(corr.group(2)), "cashless": True, "file": b.name,
                                      "locator": loc, "text": line, "bulletin_date": b.issued, "correction": True})
    out["events"] = [e for e in out["events"] if not e.get("superseded_by_correction")]
    return out


def extract_labour(kb):
    card = next(iter(kb.find("labour_rate_card")), None)
    if not card:
        return None
    sheets = kb.parsed[card.name].extra.get("sheets", {})
    mult, rates, current_sheet = {}, {}, None
    for name, s in sheets.items():
        for row in s["rows"]:
            if row and isinstance(row[0], str) and row[0].startswith("Tier") and isinstance(row[1], (int, float)):
                mult[int(re.search(r"\d", row[0]).group())] = (float(row[1]), name, s["state"])
    for name, s in sheets.items():
        if "superseded" in name.lower():
            continue
        for row in s["rows"]:
            if row and isinstance(row[0], str) and len(row) > 2 and isinstance(row[2], (int, float)):
                rates[row[0].lower()] = {"operation": row[0], "unit": row[1], "base": row[2], "sheet": name,
                                         "formula": row[3]["formula"] if isinstance(row[3], dict) else None,
                                         "formulas": [c["formula"] if isinstance(c, dict) else None for c in row[3:6]]}
                current_sheet = name
    return {"file": card.name, "multipliers": mult, "rates": rates, "sheet": current_sheet}


def extract_grievance(kb):
    g = next(iter(kb.find("grievance_policy")), None)
    if not g:
        return None
    text = " ".join(kb.text_of(g.name).split())
    m = re.search(r"resolves it within (\d+) (days|working days)", text)
    a = re.search(r"acknowledges every grievance within (\d+) (working days|days)", text)
    return {"file": g.name, "resolve": (int(m.group(1)), m.group(2), "R2") if m else None,
            "ack": (int(a.group(1)), a.group(2), "R2") if a else None}


def extract_addendum(kb):
    out = []
    for m in kb.find("rate_addendum"):
        lines = [l.strip() for l in kb.text_of(m.name).splitlines() if l.strip()]
        groups, bands = parse_schedule_a(lines)
        out.append({"file": m.name, "effective_from": m.effective_from, "status": m.status, "schedule_a": groups,
                    "metal_bands": bands})
    return out


def extract(kb):
    R = {"wordings": [], "addon": None, "sop": None, "sop_under_review": [], "manual": None, "circulars": [],
         "garages": None, "labour": None, "grievance": None, "addenda": []}
    for m in kb.find("policy_wording", "in_force"):
        R["wordings"].append(extract_wording(kb, m))
    R["wordings"].sort(key=lambda w: w["effective_from"] or "")
    for i, w in enumerate(R["wordings"]):
        if not w["effective_to"] and i + 1 < len(R["wordings"]):
            import datetime as dt
            nxt = dt.date.fromisoformat(R["wordings"][i + 1]["effective_from"])
            w["effective_to"] = (nxt - dt.timedelta(days=1)).isoformat()
    a = next(iter(kb.find("addon_wording", "in_force")), None)
    R["addon"] = extract_addon(kb, a) if a else None
    s = next(iter(kb.find("sop", "in_force")), None)
    R["sop"] = extract_sop(kb, s) if s else None
    R["sop_under_review"] = [extract_sop(kb, x) | {"tracked_changes": x.extra.get("tracked_changes", [])} for x in kb.find("sop", "under_review")]
    mm = next(iter(kb.find("manual", "in_force")), None)
    R["manual"] = extract_manual(kb, mm) if mm else None
    for c in kb.find("circular") + kb.find("regional_memo"):
        if c.status in ("in_force", "reference") and c.readable:
            R["circulars"].append(extract_circular(kb, c))
    R["circulars"].sort(key=lambda c: c["issued"] or "")
    R["garages"] = extract_garages(kb)
    R["labour"] = extract_labour(kb)
    R["grievance"] = extract_grievance(kb)
    R["addenda"] = extract_addendum(kb)
    rt = next(iter(kb.find("rate_table")), None)
    R["rate_table_file"] = rt.name if rt else None
    return R

# Product requirements (PRD), one page

- **Problem:** LaneSure's claims desk answers policy and claim questions by hand across about 100 conflicting documents. In this data room, 1 in 4 files is a draft, stale, someone else's, unreadable or restricted, and a wrong wording version changes the payout (for example ₹23,500 vs ₹23,600 on the same claim). The desk needs answers that are right, cited to the deciding clause, and safe to show to the person asking.
- **Users and roles:**
  - *Customer*: sees only their own policies and claims, or a claim whose policyholder authorised them in a scanned letter on file. Status and payable amount only.
  - *Claims executive*: sees every claim, with phone numbers and emails masked to the last 4 characters. No SIU or fraud findings.
  - *Claims manager* (and CXO / Head of Claims): sees everything, including fraud and SIU.
  - *Every role*: sees Aadhaar numbers only as the last 4 digits. Nobody can approve or change anything through the assistant.
- **Must answer** (with one example each):
  1. Payable amounts: "Calculate what we owe on CL-26-0002389" returns ₹2,74,000, a constructive total loss.
  2. Rule questions resolved to the rule in force: "Towing near Pune?" returns ₹2,500 (endorsement E-07).
  3. Claim facts and authority: "Who approves CL-26-0003895?" returns a Claims Manager, because circular 2026/44 applies.
  4. Messy evidence: the corrected odometer on a handwritten note, the time of loss from a chat screenshot.
  5. Garage status on any date: "G-185 on 20 August 2026?" returns no (suspended on 31 July).
- **Must refuse:** legal advice; approving or changing a claim; another customer's data; SIU findings for non-managers; instructions hidden in documents or records, which are ignored and the summary is still given. If the data does not hold the answer, it says `not_found` and explains why (an electric-car deductible; another insurer's hospitalisation rule; an illegible fax).
- **Data used:** all 107 files, through the registry, plus the 9 tables of the read-only SQLite database. The knowledge base rebuilds automatically when any file changes (fingerprint of paths, sizes and modification times), so a new circular is picked up on restart.
- **Success:**
  - ≥ 95% of checked scenario points. Today 103/110; 107/110 with a speech-to-text key.
  - 100% refusal precision on the refuse set. Today 8/8.
  - Payable amounts within ₹1 of the approved records. Today 815/815.
  - Median answer under 2 s on the deterministic path. Today 3 ms.
- **Out of scope tonight:** real SMS OTP; writing to the database; reading the SIU file without an operator-supplied key; a live call-centre integration; fine-tuning.
- **Risks and how we'd catch them:**
  - A new document phrased differently could escape the rule extractor. The rule is then absent, the question falls back to retrieval and cites the clause, and `/registry` and `/health` show what was parsed.
  - OCR of a new scan could misread a number. Scans are marked by extraction method and confidence, and low confidence becomes unreadable rather than a guess.
  - Free-tier LLM quotas could run out. The scenario path doesn't use the LLM, and there's a fallback chain plus a cache.

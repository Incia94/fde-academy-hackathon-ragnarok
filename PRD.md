# Product requirements (PRD), one page

**Problem.** LaneSure's claims desk answers policy and claim questions by hand, across about 100 documents that disagree with each other. In this data room, about 1 file in 4 is a draft, out of date, another insurer's, unreadable or restricted, and using the wrong wording version changes the payout (₹23,500 instead of ₹23,600 on the same claim). Customers wait, staff re-read manuals, and mistakes cost money and trust. People also reach out at the worst moment: right after an accident, when they shouldn't have to work out the insurance process.

**Users.**
- *Customers*: want plain answers about their own policy and claims, help after an accident, and early warnings. They see only their own data, with no clause numbers.
- *Claims executives*: want the exact rule, the amount and the deciding clause, fast. Phone numbers and emails are masked; no SIU or fraud findings.
- *Claims managers and leadership*: want everything above plus fraud and SIU detail, and a kill switch.
- *Every role*: Aadhaar shown as the last 4 digits only. Nobody can approve or change a claim through the assistant.

**What it does.**
- **One endpoint, `POST /ask`:** answers with `{answer, value, sources, refused}`. It computes amounts in code, cites the deciding clause, and declines legal advice, approvals, other people's data and planted instructions.
- **For customers:** a chat in any Indian language (typed or spoken through Sarvam), accident assistance ending in a claim draft they confirm, a garage finder, and FAQ corrections.
- **LaneSure Guardian:** EngineGuard (engine sound, OBD-II, service history), ImpactSense and GeoGuard (weather and disaster alerts), with explainable notifications.

**What success means.**

| Measure | Target | Today |
|---|---|---|
| Official scenario points | ≥ 95% of checked points | **103 / 110** (107 with a speech-to-text key, 110 with the SIU key) |
| Refusals | right every time it must decline | 8 / 8 |
| Payable amounts | within ₹1 of the approved records | **815 / 815** |
| Retrieval | deciding clause in the top 5 | recall@5 **1.000** on 35 labelled questions |
| Speed | median under 2 s on the deterministic path | under 1 ms median, 92 ms max |
| Our own questions, not in the scenarios | all correct | **28 / 28** |
| Safety | no other customer's data, no promise of approval, no unread document quoted | covered by 152 automated tests (40 guardrail, 26 Guardian) |

**Out of scope tonight:** real SMS OTP, writing to the claims database, opening the SIU file without an operator key, a paired OBD-II or telematics device, fine-tuning.

**Risks and how we'd catch them.**
- **A differently phrased new document yields no rule.** The question falls back to retrieval, which still cites the clause, and `/registry` shows what was parsed.
- **OCR misreads a number.** Scans carry their method and confidence, and low confidence becomes "unreadable" rather than a guess.
- **Free LLM quotas run out.** The scenario path makes 0 LLM calls.

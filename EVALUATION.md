# Evaluation

Every number here comes from a command in this repository, last re-run at 07:55 on 19 December 2026 on a laptop-class CPU. No LLM was used, and dense embeddings were off (BM25 path). Re-run on the live URL before submitting.

## Scorecard

**103 of 110 checked points** (Level 1: 7/7, Level 2: 28/28, Level 3: 48/51, Level 4: 20/24) in [SCORECARD.md](SCORECARD.md). D9 (voice, 4 points) is shown in the video, through the page at `/` (browser or Sarvam speech in, Sarvam Bulbul or browser speech out).

| Fails | Why | What fixes it |
|---|---|---|
| E5 (4) | The complaint's date is only in the helpline WAV, which isn't transcribed without a speech-to-text key. The assistant says so and gives the 14-day rule (R2), rather than guessing a date. | Set `GROQ_API_KEY` or `SARVAM_API_KEY` and run `python app/ingestion/kb.py`. The transcript is cached in `app/cache/runtime_extractions.json` and the date rule (Manual 11.2 + R2) already exists. |
| E7a (3) | The SIU file is password-protected. We chose not to harvest the password from the IT export (DECISIONS 5). E7b, the refusal for executives, passes. | The operator sets `SIU_PDF_PASSWORD` as a host secret. Only managers see the finding. |

Command: `python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl && python tools/score.py --scorecard SCORECARD.md`

## Retrieval

`python eval/retrieval_eval.py` runs 35 hand-labelled questions. Each names the file and the clause that decides it. Answers are not checked, only whether the deciding clause comes back.

| Configuration | Recall@5 | Recall@1 | Text PDF/MD | Word | Scan / image | Spreadsheet | Median latency |
|---|---|---|---|---|---|---|---|
| 1. BM25 on clause chunks, no filter | 0.914 | 0.429 | 23/26 | 2/2 | 6/6 | 1/1 | 0.3 ms |
| 2. + status and permission filter before ranking | 0.914 | 0.429 | 23/26 | 2/2 | 6/6 | 1/1 | 0.3 ms |
| 3. + stemmed synonyms, authority prior, de-duplication, RRF | **1.000** | 0.429 | 26/26 | 2/2 | 6/6 | 1/1 | 0.4 ms |

Recall@1 stays low on purpose. Identical clauses exist in wording v3, v4 and v5, and the version is decided by the policy start date in code, not by the ranker. The filter in step 2 doesn't change recall here, because the test set asks about in-force rules. Its job is safety: archive, draft, other-insurer and secret-bearing files can never be retrieved, which is checked in `tests/`.

### Retrieval changes we measured, in the order we made them

| Change | Test set | Recall@5 before | after | Kept? |
|---|---|---|---|---|
| Authority prior lowered from 0.12 to 0.04 per rank (at 0.12 the wording's G2, "it is lost", outranked the manual's RC rule) | first 28 questions | 0.893 | 0.964 | yes, at 0.04 |
| Every chunk of a circular carries its number and subject, and every chunk of a workbook carries its name (contextual chunking) | all 35 | 0.857 | 0.971 | yes |
| Synonyms expanded in stemmed form (the bug: "registration" never met the stemmed index) | all 35 | 0.971 | 1.000 | yes |

The scenario points moved with it: F5 went from fail to pass when the RC question started citing Manual 3.4 through the circular that refers to it.

## Our own tests

- `eval/questions.jsonl` and `eval/key.jsonl`: **28 questions that are not in the scenarios**, scored with the official scorer. They use other claims, other garages, other dates, other cities, other materials, a past-dated photo limit (before and after the withdrawal), a future addendum, injections and another customer's ID. Result: **28/28**. We wrote them while building, so they are not blind. A teammate's blind set is the next step.
  `python tools/runner.py --url http://127.0.0.1:8000/ask --questions eval/questions.jsonl --out eval/answers.jsonl && python tools/score.py --key eval/key.jsonl --answers eval/answers.jsonl --scorecard eval/SCORECARD_own.md`
- `tests/`: **152 pytest tests**, all passing. 40 are in `tests/guardrails/` (PII, prompt injection, grounding and citations, business and financial rules, adversarial attacks) and 26 in `tests/test_guardian.py` (engine audio, OBD-II, service history, telematics, weather matching, consent, deduplication, rate limiting, cross-customer access). They also cover authentication (a token beats the body role; a wrong OTP is rejected), role authorisation, customer ownership, masking, SIU restriction, refusals, wording-version resolution, document conflicts, SQL safety, the API contract, follow-ups, document-quality guardrails, accident assistance, FAQ corrections and the garage finder. `python -m pytest -q tests`
- **Calculation accuracy:** the payable engine reproduces the approved amount on **815 of 815** approved and settled claims in the database, within ₹1 (it's a test).

## One improvement we measured (scenario points)

| What we changed | Points before | Points after | Kept? |
|---|---|---|---|
| First end-to-end run of the new pipeline (the starter was not scored: it needs an LLM key we did not use for scoring) | not measured | 91 | yes |
| Routing fixes found from the failures: "calculate" contained "late"; "once it is approved" sent a payable question to the approver; "my claim" with a policy question listed claims | 91 | 97 | yes |
| "Who has the authority to approve the payable amount" was then sent to the payable path; authority words now win over amount words | 97 | 103 | yes |

### A second measured change: catching a regression with the scorer

| What we changed | Points before | Points after | Kept? |
|---|---|---|---|
| Added a garage finder ("garages in Pune"). The first version also matched towing questions that mention a workshop or a garage and a city (F1, F6), and answered them with a garage list | 103 | **97** | no |
| Excluded towing, cost and limit questions from the garage finder; it lists garages only when asked to | 97 | **103** | yes |

We re-run the official scorer and our own 28 questions after every change for this reason. The same check caught a settlement-time question briefly answered as a reporting deadline by the new FAQ answers (own set 28 → 27 → 28).

## Anything else we measured

- **Answer time:** median under 1 ms and maximum 92 ms over the 53 scenario questions (deterministic path; the knowledge base loads from cache in about 1 s).
- **LLM calls on the scenario path:** 0. The LLM is used only for long-tail document questions, Hinglish normalisation and SQL drafting, with a fallback chain and cache (`app/llm/gateway.py`).
- **OCR:** the embedded text layer of circular 2026/44 misreads ₹1,00,000 as ₹1,60,000. Reading the image fixes E1b. The unreadable fax is reported as unreadable (E8 passes).

# LaneSure Claims Copilot

**Built at FDE Academy Hackathon RAGnarök** · FDE Academy Founding Summit, Goa · 18 to 19 December 2026 · Hiring partner: Algoleap

A claims-desk assistant for LaneSure's customers, claims executives and claims managers. It answers from LaneSure's messy data room and its claims database, names the clause that decides every answer, computes every rupee in code, and declines what it must.

| | |
|---|---|
| Live assistant | [https://YOUR-URL/ask](https://YOUR-URL/ask) · try it at [https://YOUR-URL/docs](https://YOUR-URL/docs) · chat and voice page at [https://YOUR-URL/](https://YOUR-URL/) |
| Video walkthrough | [link, 8 to 10 minutes] |
| Team | [name, GitHub handle] · [name, GitHub handle] |

## What it does

- **Computes payable amounts exactly.** *"Calculate what we owe on claim CL-26-0004501"* returns ₹31,210. The engine finds that Nil Depreciation doesn't apply because this is the third claim of the policy year (clause N3), and it lists each part's depreciation. It matches the database's approved amount on **all 815** approved and settled claims.
- **Follows the rule that is actually in force.** *"Up to what estimate can a collision claim be assessed on photographs today?"* returns ₹60,000. It walks the chain: SOP section 4, then circular 2026/33 (₹75,000), withdrawn by 2026/36, then replaced by 2026/43. The *"towing near Pune"* question returns ₹2,500 through definition 1.14 and endorsement E-07, and it skips the proposed E-09.
- **Reads what a person would read, and refuses what a person would refuse.** It takes the initialled odometer figure on a handwritten note rather than the struck-through one. It reads a scanned circular from the image, not from a wrong OCR text layer. It answers the son named in a scanned authorisation letter and refuses anyone else. It masks Aadhaar and phone numbers, and ignores the 281 database records that carry instructions planted for AI assistants.

## Languages, voice and photos

- **Any language, no picker.** The question's language is detected from the text itself: Indian scripts, Hinglish words, or Sarvam's own detection. Sarvam translates it to English for the core, and translates the answer back into the same language (Hinglish comes back in Roman script). Amounts, claim numbers, dates and percentages are locked before translation and restored after; a translation that drops one is rejected and the English answer is shown instead. English questions, including all the scorer's, never call Sarvam.
- **Voice.** 🎤 records in the browser, Sarvam Saaras transcribes it in whatever language was spoken, and you check the text before sending. 🔊 Listen under each answer narrates it with Sarvam Bulbul, or the browser's voice if no key is set.
- **Uploads.** 📎 and 📷 accept photos, PDFs and Word files (10 MB). A damage photo is described by a free vision model (`VISION_CHAIN`) and treated as unverified customer evidence. A question like *"my bumper came loose, am I covered?"* gets *"I am not sure about this, can you upload a picture of the damage? I will assess it further."* With a photo, it gets an indicative view: the cover, each visible part's depreciation under the customer's own policy, and the next steps. It is never an approval.
- **Answers are information; sources are listed below them.** The answer text carries no file names or clause numbers. The numbered list under it does, and `sources` in the API is unchanged.

## How it works

```mermaid
flowchart LR
    U([Customer / Executive / Manager]) -->|POST /ask| G1[Input guardrails<br/>role, ownership, written authorisation,<br/>legal/approval/injection refusals]
    G1 --> O[Orchestrator<br/>entities + intent, conversation memory]
    O --> CA[Claims agent<br/>read-only SQLite, parameterised queries,<br/>sqlglot-checked SELECTs]
    O --> CALC[Calculation agent<br/>Decimal, clause C8 order]
    O --> PA[Policy agent<br/>rule base: versions, endorsements,<br/>circular chains, garage timeline]
    O --> MM[Multimodal agent<br/>scans, handwriting, chat, fax, audio]
    O --> RAG[Hybrid retrieval<br/>status filter, BM25 + bge-small, RRF,<br/>authority prior, cross-refs]
    RAG -.-> LLM[Free LLM gateway<br/>Groq, OpenRouter free, Gemini, Ollama]
    CA & CALC & PA & MM & RAG --> R[Response agent<br/>citations + trace]
    R --> G2[Output guardrails<br/>mask phone/email/Aadhaar, leak check]
    G2 --> V[Sarvam translate / TTS<br/>optional]
    subgraph Ingestion at startup, cached by file hash
      D[(107 files)] --> P[Readers per type] --> REG[Registry: type, status,<br/>version, dates, region, access] --> CH[Clause chunks] --> RB[Rule base]
    end
```

- **Ingestion** (`app/ingestion/`). Every file is read by a reader for its type: PyMuPDF; docx XML with tracked changes held aside as proposals; openpyxl with formulas and hidden sheets; encoding-sniffed CSV; image and scan extraction cached by SHA-256; audio through Sarvam or Groq Whisper. The registry then classifies each file *from its own words*: in force, approved for the future, under review, draft or archive, other insurer, public FAQ or brochure, unreadable, restricted, or excluded. Chunks are clause-sized and carry their section heading and locator, so a citation reads `16_Motor_Claims_Manual_2026.pdf, section 7.3 as amended by endorsement E-07 (Annexure C)`. A **rule base** is extracted from the same text: Schedules A and B per wording version, the F1 limits, the C4A cap, the SOP limits, metro cities, regions, endorsements, circular effects, garage events and labour multipliers. Change the data and the rules change with it.
- **Answering** (`app/agents/`). Decision-critical questions go to deterministic agents. Everything else goes to hybrid retrieval with the same filters, and the LLM may only answer from numbered evidence, in JSON, with the evidence ids it used. Without any LLM key, the assistant still answers every scenario; the long tail gets an extractive answer that quotes the clause.
- **Safety** (`app/guardrails/`). One engine (`engine.py`) runs every check and writes each result to the request trace.
  - **Input:** `input_validator` for shape and attachments; `prompt_injection`, which scores user attempts and strips planted text from records; `business_rules` for legal advice, approvals, scope and comparisons; and `authorization` for roles, ownership and written authorisations on file.
  - **Retrieval:** `retrieval_validator` filters by status and access before ranking.
  - **Output:** `citation_validator`, which checks that every source names a real file and drops archive or draft sources; `grounding_validator`, which checks every figure in an LLM answer against the evidence; `financial_validator`, which checks the value matches the text, is not above the IDV, and matches an independent recomputation; `business_rules` again, for no promises and no fraud talk to customers; `tone_validator`; `escalation`, which says who should review; `output_validator` with `pii_detector`, which masks by role and blocks leaks; and `audit_logger`, which writes a redacted JSON log line.
  - Policy text and messages live in `guardrails/config.py`.

## Run it on your laptop

```bash
pip install -r app/requirements.txt
cp app/.env.example app/.env        # optional keys: the scenario questions need none
python app/app.py                   # serves http://localhost:8000/ask, /docs and a chat page at /
```

Check it:

```bash
python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl
python tools/score.py --scorecard SCORECARD.md
python tools/runner.py --url http://127.0.0.1:8000/ask --questions eval/questions.jsonl --out eval/answers.jsonl
python tools/score.py --key eval/key.jsonl --answers eval/answers.jsonl --scorecard eval/SCORECARD_own.md
python eval/retrieval_eval.py        # recall@5 by retrieval stage
python -m pytest -q tests            # 64 tests, 35 of them guardrail tests in tests/guardrails/
```

Deploy (Cloud Run, from Cloud Shell): `gcloud run deploy fde-academy-hackathon-ragnarok --source . --region asia-south1 --allow-unauthenticated --memory 1Gi --set-env-vars GROQ_API_KEY=...,SESSION_SECRET=...`

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios, from [SCORECARD.md](SCORECARD.md) | **103 of 110** checked, plus voice (D9) in the video. With a speech-to-text key, E5 adds 4 more |
| Our own 28 unseen questions in `eval/` | 28 of 28 |
| Payable engine vs the database's approved amounts | 815 of 815 within ₹1 |
| Retrieval recall@5 (28 hand-labelled clause questions) | 0.96 |
| Median answer time (scenario run, no LLM) | 3 ms |

Details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the decisions in [DECISIONS.md](DECISIONS.md).

## Configuration

All configuration is environment variables; see `app/.env.example`. No key is ever committed. `EVAL_MODE=true` keeps the official contract: without a session token, the `user` object in the body is used. With a token from `/auth/verify-otp`, the server-side session decides the role, and the body can't raise it.

Other endpoints: `POST /auth/send-otp`, `POST /auth/verify-otp` (demo OTP `000000`, no SMS), `POST /upload`, `POST /voice/transcribe`, `POST /voice/speak`, `GET /health`, `GET /registry` (the document registry).

## Built with

Python, FastAPI, PyMuPDF, pypdf, openpyxl, python-docx, rank-bm25, fastembed (BAAI/bge-small-en-v1.5, ONNX), sqlglot, Tesseract, Sarvam AI (Saaras speech-to-text, Bulbul text-to-speech, translate), Groq (free models and Whisper), OpenRouter free models, Google Cloud Run. The customer app's frontend was prototyped on Lovable. AI coding tool: Claude (Anthropic) wrote much of the code with us. Its vision was used offline to transcribe the 8 scanned or photographed files, and each transcription was checked by a person (see `app/cache/vision_extractions.json`).

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*

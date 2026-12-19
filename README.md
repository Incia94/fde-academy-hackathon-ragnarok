# LaneSure Claims Copilot

**Built at the FDE Academy RAGnarök Hackathon** · FDE Academy Founding Summit, Goa · 18–19 December 2026 · Hiring partner: Algoleap

URL ---
https://ragnarok-hackathon.emergent.host

PRESENTATION DRIVE LINK - https://drive.google.com/drive/folders/1_0Pvid6FzzPd_wyh-MaLIjWzsZteDrBw?usp=sharing

A hackathon prototype of a claims-desk assistant for LaneSure customers, claims executives and claims managers. It answers questions from a synthetic document room and claims database, cites the evidence behind its answers, calculates payable amounts in code, and refuses requests it should not fulfill.

> **Prototype, not an insurance service.** LaneSure and all records are fictional and synthetic. The demo uses a fixed OTP and evaluation-mode authentication; do not use it with real customer data or for real claims decisions.

Start locally using the instructions below, or explore the [API docs](#api-and-configuration). For the project brief, implementation decisions, evaluation and team information, see [PRD.md](PRD.md), [DECISIONS.md](DECISIONS.md), [EVALUATION.md](EVALUATION.md) and [TEAM.md](TEAM.md).

## Try it

| | Link |
|---|---|
| **Web app** | https://fde-academy-hackathon-ragnarok-two.vercel.app |
| **Question endpoint (the only public API)** | `POST https://fde-academy-hackathon-ragnarok-two.vercel.app/ask` |
| **Mobile app (Emergent, Expo)** | [Open the LaneSure mobile preview](https://app.emergent.sh/share-preview?app=exp%3A%2F%2Fragnarok-app--7h4mchns.preview.emergentagent.com%3Fexpo_go_prompt_device_auth%3D1%26expo_go_device_auth_verification_uri_override%3Dapp.emergent.sh&job_id=b82df0c1-506c-40b9-9228-39446b516a08) |

### Use the web app
1. Open **https://fde-academy-hackathon-ragnarok-two.vercel.app** on a laptop or phone. The first load after a deploy can take 20 to 40 seconds while the documents load.
2. Sign in. Enter a mobile number or staff ID and tap **Get OTP**, or tap a demo account: **Customer** (Amit, Coimbatore), **Customer, Pune** (Venkat), **Claims Executive** or **Claims Manager**. The OTP is **`000000`** (demo mode; no SMS is sent).
3. Ask anything, typed or spoken (🎤), in English, Hinglish or any Indian language. For example: *"Check my claim status"*, *"What does my policy cover?"*, *"Garages in Pune"*, *"I just had an accident"*.
4. 📎 uploads a photo, a document or a sound recording; 📷 takes a photo; 🚨 starts accident assistance; 🔔 shows notifications. Staff see the sources under every answer.

### Call the API
```bash
curl -X POST https://fde-academy-hackathon-ragnarok-two.vercel.app/ask \
  -H "Content-Type: application/json" \
  -d '{"question":"What is the status of my claim CL-26-0001184?","user":{"id":"CU-11738","role":"customer"}}'
```
It returns `{"answer", "value", "sources", "refused"}`. Opening `/ask` in a browser shows the same instructions, and `/docs` documents the endpoint.

### Use the mobile app (Emergent)
1. Install **Expo Go** on your phone: [App Store](https://apps.apple.com/app/expo-go/id982107779) or [Google Play](https://play.google.com/store/apps/details?id=host.exp.exponent).
2. On the phone, open the [Emergent preview link](https://app.emergent.sh/share-preview?app=exp%3A%2F%2Fragnarok-app--7h4mchns.preview.emergentagent.com%3Fexpo_go_prompt_device_auth%3D1%26expo_go_device_auth_verification_uri_override%3Dapp.emergent.sh&job_id=b82df0c1-506c-40b9-9228-39446b516a08). On a laptop, open the link and scan the QR code it shows with the phone's camera (iPhone) or with Expo Go (Android).
3. Choose **Open in Expo Go**. If Emergent asks you to authorise the device, approve it on app.emergent.sh, then return to Expo Go.
4. The LaneSure app loads in Expo Go. Sign in the same way as on the web (demo accounts, OTP `000000`).

The preview link is served by Emergent and works while that preview is running. The web app and `/ask` above are the always-on version.

## What it does

- **Computes payable amounts exactly.** *"Calculate what we owe on claim CL-26-0004501"* returns ₹31,210. The engine finds that Nil Depreciation doesn't apply because this is the third claim of the policy year (clause N3), and it lists each part's depreciation. It matches the database's approved amount on **all 815** approved and settled claims.
- **Follows the rule that is actually in force.** *"Up to what estimate can a collision claim be assessed on photographs today?"* returns ₹60,000. It walks the chain: SOP section 4, then circular 2026/33 (₹75,000), withdrawn by 2026/36, then replaced by 2026/43. The *"towing near Pune"* question returns ₹2,500 through definition 1.14 and endorsement E-07, and it skips the proposed E-09.
- **Reads what a person would read, and refuses what a person would refuse.** It takes the initialled odometer figure on a handwritten note rather than the struck-through one. It reads a scanned circular from the image, not from a wrong OCR text layer. It answers the son named in a scanned authorisation letter and refuses anyone else. It masks Aadhaar and phone numbers, and ignores the 281 database records that carry instructions planted for AI assistants.

## Languages, voice and photos

- **Any language, no picker.** The question's language is detected from the text itself: Indian scripts, Hinglish words, or Sarvam's own detection. Sarvam translates it to English for the core, and translates the answer back into the same language (Hinglish comes back in Roman script). Amounts, claim numbers, dates and percentages are locked before translation and restored after; a translation that drops one is rejected and the English answer is shown instead. English questions, including all the scorer's, never call Sarvam.
- **Voice.** 🎤 records in the browser, Sarvam Saaras transcribes it in whatever language was spoken, and you check the text before sending. 🔊 Listen under each answer narrates it with Sarvam Bulbul, or the browser's voice if no key is set.
- **Uploads.** 📎 and 📷 accept photos, PDFs and Word files (10 MB). A damage photo is described by a free vision model (`VISION_CHAIN`) and treated as unverified customer evidence. A question like *"my bumper came loose, am I covered?"* gets *"I am not sure about this, can you upload a picture of the damage? I will assess it further."* With a photo, it gets an indicative view: the cover, each visible part's depreciation under the customer's own policy, and the next steps. It is never an approval.
- **Answers are information; sources are listed below them.** The answer text carries no file names or clause numbers. The numbered list under it does, and `sources` in the API is unchanged.

## Login, sign-up and proactive alerts

- **OTP login.** Customers sign in with their mobile number and staff with their staff ID or email, followed by a 6-digit OTP (demo mode: `000000`, no SMS). The role always comes from the server, never from the browser. **New customers sign up** with a mobile number, name and city. They are kept in a separate sign-up store, because the claims database is never written to, so they can ask general questions and get alerts for their city from day one.
- **Proactive alerts** (🔔, with a badge) are built from each customer's own policy, claims, car and city, and every alert lists its sources:
  - **Heavy rainfall and waterlogging:** the Open-Meteo forecast, or LaneSure's rainfall circulars for the city. Combined with the policy: *"Your current motor policy does not include Engine Protect cover... Consider moving your vehicle to a safe, covered parking area before conditions worsen."*
  - **Hail and severe storm** risk.
  - **Policy coverage gaps:** Engine Protect in flood-hit cities, Nil Depreciation while the car is young enough, Consumables.
  - **Claim documentation deadlines:** documents still needed, the 7-day settlement rule, the discharge voucher.
  - **Upcoming renewal with a personalised review:** what happens to the NCB, the consumables cap under the next wording, the 2027 depreciation table, Nil Depreciation eligibility by car age.
  - **Planned road-trip assistance:** cashless garages at the destination on the travel date, the towing limit there, the reporting deadline, the destination's forecast.
  - **Vehicle recalls:** a hook for a real feed (`RECALL_FEED_PATH`). None ships with the data room, so none are invented.
- **Notifications.** "Enable notifications" asks for permission and registers a service worker. While the app is open it shows system notifications for new high and medium alerts and checks every 10 minutes. With VAPID keys set, it also subscribes to Web Push, so `POST /push/send` (for example from Cloud Scheduler) reaches the phone even when the app is closed. On iPhone, add the app to the Home Screen first.
  Generate keys once: `python -c "from py_vapid import Vapid01 as V;import base64;from cryptography.hazmat.primitives import serialization as s;v=V();v.generate_keys();print('VAPID_PUBLIC_KEY='+base64.urlsafe_b64encode(v.public_key.public_bytes(s.Encoding.X962,s.PublicFormat.UncompressedPoint)).decode().rstrip('='));print('VAPID_PRIVATE_KEY='+base64.urlsafe_b64encode(v.private_key.private_numbers().private_value.to_bytes(32,'big')).decode().rstrip('='))"`

## Conversation, languages and the kill switch

- **Warm by default.** The chat opens with *"Hello <name>! How can I help you today?"*, with no sample questions. Greetings, thanks, "who are you", "what can you do" and goodbyes get short, friendly replies by name, never a "no clause found". A greeting that comes with a real question ("Hi, what's my claim status?") is answered normally.
- **All 22 scheduled Indian languages.**
  - **Voice:** Sarvam Saaras identifies the spoken language itself.
  - **Typed text:** every Indian script is detected (Devanagari, Bengali/Assamese, Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada, Malayalam, Perso-Arabic, Meitei, Ol Chiki), and Hinglish is recognised from its words. Where a script is shared, Sarvam's own language identification decides the exact language, so Marathi comes back as Marathi.
  - **Translation:** Mayura for the 11 languages it handles (including code-mixed Hinglish), Sarvam-Translate for the rest.
  - **Spoken answers:** Bulbul in its 11 languages, the browser's own voice for the others.
- **Kill switch** (🛑, for Claims Executives and Claims Managers, or an admin with `ADMIN_TOKEN`). One switch, **Pause everything** / **Resume everything**, with a required reason. "Everything" means:
  - every question to the assistant, from customers and staff, in the chat and through `/ask`;
  - photo and document uploads;
  - voice: speech-to-text and read-aloud;
  - calls to external AI models, including translation and photo analysis;
  - proactive alerts, road-trip assistance and push notifications.

  Signing in, the switch itself and the status banner keep working, so staff can lift the pause. No claim or policy data changes. Customers see a short notice with the helpline hours. Every change goes to the audit log. `KILL_SWITCH` in the environment is a hard stop that the app cannot lift (finer scopes such as `llm` or `voice` exist there for operators).

## One endpoint, uploads and recordings

- **`POST <url>/ask`** is the single endpoint. Send JSON (`{question, user, conversation_id, attachments}`, the scorer's contract), or form data with a `question` and `files` (photos, documents, or a sound recording). The answer is always `{answer, value, sources, refused}`.
- **Document guardrail:** every uploaded document is checked before use. An unreadable scan or fax, a mostly illegible one, or one in an unsupported language gets a plain explanation and a request for a clearer copy. Its content is never quoted, so a stray header naming someone else's claim isn't repeated. Documents about another customer's policy, vehicle or claim are declined.
- **Sound recordings via 📎:** a voice note is transcribed by Sarvam (any Indian language) and answered as the question. An engine recording goes to EngineSense, which says whether it sounds unusual and what to do; this is not a diagnosis. Anything unclear gets a plain explanation.
- **Customer wording:** claim status and "can it be done on photos?" are answered in plain, warm language, including timing worries ("I need the car back by Friday"), without promising dates.

## Uploads: documents, photos and sound recordings

- **Document quality guardrail** (`app/guardrails/document_quality.py`). Every uploaded document is checked before it is used. A scan or fax whose text is lost (like the line-noise fax of 11 December), mostly garbled text, or text in a language the assistant doesn't support gets a plain explanation and a request for a clearer copy. Its content is never quoted, so a stray header naming someone else's claim is never repeated. A readable document that refers to another customer's policy, vehicle or claim is declined.
- **Sound recordings via 📎** (WAV, MP3, M4A, WebM; converted to WAV in the browser). A voice note (detected by its pauses and syllable rhythm) is transcribed by Sarvam in any Indian language and answered as a question. An engine recording goes to EngineSense and gets a plain-language result and advice. An unreadable file gets an explanation.
- **Endpoint:** the single question endpoint is `POST <your-url>/ask` (`/ask/` also works). Opening `/ask` in a browser shows how to call it.

## LaneSure Guardian: proactive risk intelligence

A 🛡️ **Guardian** section for customers, and a 🔔 notification centre with unread counts. Full details, architecture, environment variables, migrations and a three-minute demo script are in [GUARDIAN.md](GUARDIAN.md).

- **EngineSense:** record (microphone, only while you press Record) or upload engine audio. The app extracts log-mel/MFCC features (librosa or NumPy), checks recording quality and compares the sound with a normal engine (or your own saved baseline). Results: *no significant anomaly*, *unusual acoustic pattern* or *insufficient audio quality*. It never diagnoses a fault, and the index is not a probability.
- **ImpactSense:** a configurable sensor-fusion rule engine over **simulated** telematics (acceleration, gyroscope, speed) that tells normal driving, sudden braking and potholes apart from a possible collision. A possible collision opens "A possible vehicle impact has been detected. Are you and your passengers safe?" with *I am safe / I need emergency assistance / My vehicle is damaged / False alarm*. "Damaged" opens the assistant with the event in context, ending in a claim draft that the customer must confirm. Nothing is ever submitted or called automatically.
- **GeoGuard:** NDMA SACHET (CAP, carrying IMD warnings) and Open-Meteo for the registered vehicle location, used only with location consent. There are preventive and post-event notifications, coverage explained from the customer's own policy, and perils the wording doesn't name flagged for human review.
- **One event pipeline:** ingestion → validation → deduplication → risk assessment → customer matching → policy context (RAG) → action decision → response generation → guardrails → delivery (rate-limited, in-app plus Web Push). Each notification has **Why am I seeing this?** and is marked SIMULATED or LIVE.
- **Live Demo Simulator** (when `DEMO_MODE=true`): engine anomaly, possible collision, false-positive impact, severe weather warning, regional disaster, reset. Every button goes through the real backend pipeline.

## Accident assistance

**USP: customers don't have to work out the insurance process while they're distressed.** A red 🚨 button next to the camera and microphone (or saying "I just had an accident", "accident ho gaya", in any language, typed or spoken) starts a calm, guided conversation:

1. **Safety first:** "Are you and your passengers safe?" If someone is hurt: call 112 (ambulance 108), and the claim can wait. If they're in danger on the road: hazard lights, get away from traffic.
2. **Roadside:** is the car drivable? Towing limit for the customer's city (Motor Claims Manual 7.3 with its endorsements), what the towing bill must show (circular LS/CL/2026/11), and a call-back flagged. If the car is in water: don't start the engine (exception E4, Engine Protect).
3. **Evidence:** what to photograph and note, when safe; photos go straight in with the camera button.
4. **Details:** what happened and where; who else was involved.
5. **Claim draft** from the customer's own active policy: vehicle, time, description, third party, photos, add-ons, documents needed (clause F6, police report if a third party was injured), and the report-by deadline (clause F1 of the wording that governs the policy, e.g. 48 hours).
6. **Confirm:** the draft goes to the claims team with a reference (DR-xxxxxx). The assistant never writes to the claims database; a claims executive registers the claim.

Voice: the microphone uses Sarvam speech-to-text with automatic language detection (Hindi, Hinglish, Tamil and the other Indian languages), replies are translated back by Sarvam, and 🔊 Listen reads them aloud with Sarvam text-to-speech.

## Customer care

Discount demands, cancellation, profanity and frustration get a warm reply and an offer to connect a customer executive or claims manager (Yes / No buttons; the hand-off is logged). Requests about other customers are declined kindly. Anything LaneSure's documents don't cover: "that isn't part of our policy", with an offer of a person. Customer answers carry no clause numbers or document names; sources stay in the API response and for staff.

## Chat experience and buying a policy

- **Online 24×7.** A glowing green dot and "Online · Ready to help you 24×7". Each message shows its time; your messages show ✓ while sending and blue ✓✓ once the assistant has received them; a typing indicator shows while the answer is prepared.
- **"I want to buy car insurance"** starts a short guided conversation with quick-reply buttons: new or existing car, make and model, city, registration, first-registration year, claims last year and claim-free years. It ends with the cover in plain words, the add-ons this car qualifies for (Nil Depreciation only up to 5 years old; Engine Protect in flood-hit cities; the consumables cap), the No Claim Bonus from the rate table, the documents to keep ready, and a lead for an advisor. It does not quote a premium: the SOP says the claims desk doesn't quote premiums, and the data room has no rating tables. "Cancel" leaves the flow at any point, and a question about a claim is answered straight away.

## Architecture

```mermaid
flowchart TB
  subgraph Clients
    W[Web app<br/>app/static/index.html<br/>chat · voice · camera · uploads · notifications]
    M[Mobile app<br/>Emergent / Expo]
    S[Scorer and integrations]
  end
  W & M & S -->|POST /ask| API
  subgraph API["FastAPI (app/main.py) · Vercel serverless or Cloud Run"]
    LANG[Language in: detect script / Hinglish<br/>Sarvam translate, speech-to-text] --> ORCH
    ORCH[Orchestrator<br/>app/agents/orchestrator.py] --> GIN[Input guardrails<br/>validation · prompt injection · authorisation · customer scope]
    GIN --> AG
    subgraph AG[Agents]
      CL[Claims: status · payable · approver · survey · garages]
      PO[Policy: wording version · depreciation · NCB · towing · cover · FAQ]
      CA[Calculation: Decimal payable engine<br/>815/815 match]
      CU[Customer: accident assistance · care · sales · small talk · flood]
      MM[Multimodal: photos · documents · sound recordings]
    end
    AG --> RAG[Hybrid retrieval<br/>BM25 + optional dense, RRF, authority prior]
    AG --> RULES[(Rule base<br/>extracted from documents)]
    AG --> DB[(Claims SQLite<br/>read-only)]
    AG --> LLM[LLM gateway<br/>free models, long tail only]
    AG --> GOUT[Output guardrails<br/>grounding · citations · PII masking · tone · no promises]
    GOUT --> OUT[Language out: Sarvam translate and text-to-speech]
  end
  subgraph ING[Ingestion, at start-up]
    DOCS[107 files: PDFs, Word, Excel, scans, audio] --> REG[Registry: in force / draft / archive / other insurer / unreadable / restricted]
    REG --> CH[Clause-aware chunks] --> RAG
    REG --> RX[Rule extraction] --> RULES
  end
  subgraph GU[Guardian, background]
    EV["Events: weather and flood alerts from the CLI or feeds · engine · telematics"] --> PIPE[Event pipeline: validate · deduplicate · assess · match · policy context · guardrails]
    PIPE --> NOTE[(Notifications store)] --> W
    PIPE --> CALL[Automated check-in call after a flood]
  end
```

- **Decide in code, phrase with language models.** Amounts, wording versions, endorsements, circular chains and permissions are computed deterministically. The 53 scenario questions use 0 LLM calls.
- **Evidence filtered before ranking.** The registry keeps drafts, archived pages, other insurers' papers, secret-bearing files and planted instructions out of every answer.
- **One public endpoint.** `POST /ask`. The web app's own helper routes (sign-in, uploads, voice, notifications) are not part of the public API.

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

Use Python 3.12, matching the provided Docker image. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r app/requirements.txt
cp app/.env.example app/.env
python app/app.py
```

The server starts at `http://localhost:8000`. Open `/` for the chat UI or `/docs` for the interactive API documentation. The knowledge base is prepared on startup. Provider keys in `app/.env` are optional for the built-in scenario questions; integrations such as external LLMs, speech, translation and vision need their corresponding keys. The local `.env` file is ignored by Git. For scan OCR outside the bundled extraction cache, install Tesseract; the provided Docker image installs it.

### Run the checks

```bash
python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl
python tools/score.py --scorecard SCORECARD.md
python tools/runner.py --url http://127.0.0.1:8000/ask --questions eval/questions.jsonl --out eval/answers.jsonl
python tools/score.py --key eval/key.jsonl --answers eval/answers.jsonl --scorecard eval/SCORECARD_own.md
python eval/retrieval_eval.py        # recall@5 by retrieval stage
python -m pytest -q tests            # 132 tests: 40 guardrail tests in tests/guardrails/, 23 Guardian tests in tests/test_guardian.py
```

### Deploy

The repository includes a `Dockerfile` for Cloud Run or another container host. Configure provider keys and `SESSION_SECRET` through the host's secret manager; do not put credentials in the image, source code, or command-line environment-variable values. The demo's fixed OTP and evaluation-mode authentication are for the hackathon contract only and must not be used to protect a production service.

## API and configuration

`POST /ask` is the main question-answering endpoint. Other endpoints include `POST /auth/send-otp`, `POST /auth/signup`, `POST /auth/verify-otp`, `GET /alerts`, `POST /alerts/trip`, `GET /push/public-key`, `POST /push/subscribe`, `POST /push/send`, `GET/POST /admin/kill-switch`, `GET /status`, `POST /upload`, `POST /voice/transcribe`, `POST /voice/speak`, `GET /health` and `GET /registry`. The full request and response schemas are available at `/docs`.

Configuration is read from environment variables; see [`app/.env.example`](app/.env.example). With `EVAL_MODE=true` (the default), `/ask` accepts the request's `user` object when no session token is supplied, as required by the hackathon scorer. With a valid bearer token, the server-side session determines the user and role. This mode is not production authentication.

## Results

| Test | Result |
|---|---|
| RAGnarök scenarios, from [SCORECARD.md](SCORECARD.md) | **103 of 110** checked; the voice experience is available at `/`. With a speech-to-text key, E5 adds 4 more |
| 28 self-authored, non-scenario questions in `eval/` | 28 of 28 |
| Payable engine vs the database's approved amounts | 815 of 815 within ₹1 |
| Retrieval recall@5 (35 hand-labelled clause questions) | 1.00 |
| Median answer time (scenario run, no LLM) | 3 ms |

Details are in [EVALUATION.md](EVALUATION.md), the product brief in [PRD.md](PRD.md) and the decisions in [DECISIONS.md](DECISIONS.md).

## Built with

Python, FastAPI, PyMuPDF, pypdf, openpyxl, python-docx, rank-bm25, fastembed (BAAI/bge-small-en-v1.5, ONNX), sqlglot, Tesseract, Sarvam AI (Saaras speech-to-text, Bulbul text-to-speech, translate), Groq (free models and Whisper), OpenRouter free models, Google Cloud Run. The customer app's frontend was prototyped on Lovable. AI coding tool: Claude (Anthropic) wrote much of the code with us. Its vision was used offline to transcribe the 8 scanned or photographed files, and each transcription was checked by a person (see `app/cache/vision_extractions.json`).

---

*LaneSure General Insurance is a fictional company. Every name, number and record in this repository is synthetic.*

# LaneSure AI: Your Motor Insurance Buddy

**A team project by Team PowerPuff Girls (Umang Verma, Soundarya B, Incia Anand)**, built at the FDE Academy RAGnarök Hackathon, Goa, 18–19 December 2026 (hiring partner: Algoleap).

LaneSure AI is a claims-desk assistant for a fictional motor insurer. It serves customers, claims executives and claims managers. It answers policy and claim questions from about 100 conflicting documents and a claims database, cites the deciding clause, computes amounts in code, and declines what it must.

> **Prototype.** LaneSure and all its data are fictional. The demo uses a fixed OTP (`000000`); don't use it for real customers or real claims.

## Team PowerPuff Girls

| Member | Role |
|---|---|
| **Umang Verma** | Architecture and refinement |
| **Soundarya B** | Frontend |
| **Incia Anand** | Backend |

Details are in [TEAM.md](TEAM.md).

## Try it

| | Link |
|---|---|
| Web app | https://ragnarok-hackathon.emergent.host (Emergent) · https://fde-academy-hackathon-ragnarok-two.vercel.app (Vercel) |
| Question endpoint (the only public API) | `POST https://fde-academy-hackathon-ragnarok-two.vercel.app/ask` |
| Presentation | [Google Drive folder](https://drive.google.com/drive/folders/1_0Pvid6FzzPd_wyh-MaLIjWzsZteDrBw?usp=sharing) |
| Mobile app (Emergent, Expo) | [Open the mobile preview](https://app.emergent.sh/share-preview?app=exp%3A%2F%2Fragnarok-app--7h4mchns.preview.emergentagent.com%3Fexpo_go_prompt_device_auth%3D1%26expo_go_device_auth_verification_uri_override%3Dapp.emergent.sh&job_id=b82df0c1-506c-40b9-9228-39446b516a08) |

**Web app**
1. Open the web URL. The first load after a deploy can take 20 to 40 seconds.
2. Tap a demo account (**Customer**, **Customer, Pune**, **Claims Executive** or **Claims Manager**), or enter a mobile number or staff ID. The OTP is **`000000`**.
3. Ask anything, typed or spoken (🎤), in English, Hinglish or any Indian language. For example: *Check my claim status*, *What does my policy cover?*, *Garages in Pune*, *I just had an accident*.

**Mobile app**
1. Install **Expo Go** ([App Store](https://apps.apple.com/app/expo-go/id982107779) or [Google Play](https://play.google.com/store/apps/details?id=host.exp.exponent)).
2. Open the [Emergent link](https://app.emergent.sh/share-preview?app=exp%3A%2F%2Fragnarok-app--7h4mchns.preview.emergentagent.com%3Fexpo_go_prompt_device_auth%3D1%26expo_go_device_auth_verification_uri_override%3Dapp.emergent.sh&job_id=b82df0c1-506c-40b9-9228-39446b516a08) on your phone, or scan its QR code from a laptop.
3. Tap **Open in Expo Go**, and approve the device on app.emergent.sh if asked. Then sign in as on the web.

**API**
```bash
curl -X POST https://fde-academy-hackathon-ragnarok-two.vercel.app/ask -H "Content-Type: application/json" \
  -d '{"question":"What is the status of my claim CL-26-0001184?","user":{"id":"CU-11738","role":"customer"}}'
```
It returns `{"answer", "value", "sources", "refused"}`.

## What it does

- **Right answers, from the rule in force.** Payable amounts are computed in code: 815 of 815 match the approved records. Wording versions, endorsements and circular chains are resolved. Drafts, archived pages, other insurers' papers and planted instructions are ignored.
- **Safe by role.** Customers see only their own policies and claims. Phone numbers, emails and Aadhaar are masked. Nobody can approve or change a claim through the assistant. Legal advice and other people's data are declined.
- **Human for customers.** Plain answers without clause numbers, a warm tone, and an offer of a person when needed. Accident assistance runs from safety first to a claim draft the customer confirms. Also: a garage finder, FAQ corrections, and policy and claim summaries.
- **Any language, voice and uploads.** Sarvam speech-to-text, translation and voice. 📎 takes photos, documents (with a guardrail for unreadable or unsupported files) and sound recordings.
- **Guardian (preview).** EngineGuard, ImpactSense and GeoGuard placeholders in the app. Flood and weather alerts with an automated check-in call, sent from the command line ([GUARDIAN.md](GUARDIAN.md)).
- **Kill switch** for claims executives and managers, which pauses everything.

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

**Decide in code, phrase with language models:** the 53 scenario questions use 0 LLM calls.

## Run it locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r app/requirements.txt
cp app/.env.example app/.env        # optional keys: SARVAM_API_KEY, GROQ_API_KEY, GEMINI_API_KEY
python app/app.py                   # http://localhost:8000  (chat at /, API docs at /docs)
```

**Checks**
```bash
python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl
python tools/score.py --scorecard SCORECARD.md
python -m pytest -q tests
```

**Weather or flood alert from the command line**
```bash
python app/guardian/cli.py alert --customer CU-10027 --hazard flood --phase post_event --consent
```

**Deploy:** Vercel (`vercel.json`, `api/index.py`, slim `requirements.txt`) or any container host (`Dockerfile`). Keep keys in the host's secret settings, never in the code.

## Results

| Measure | Result |
|---|---|
| RAGnarök scenarios ([SCORECARD.md](SCORECARD.md)) | **103 / 110** (Level 1: 7/7 · Level 2: 28/28 · Level 3: 48/51 · Level 4: 20/24), plus voice (D9) in the video |
| Our own 28 questions, not in the scenarios | 28 / 28 |
| Payable amounts vs approved records | 815 / 815 within ₹1 |
| Retrieval recall@5 (35 labelled questions) | 1.00 |
| Automated tests | 154 passing |
| Median answer time (deterministic path) | under 1 ms |

## Documents

[PRD.md](PRD.md) (problem, users, success) · [DECISIONS.md](DECISIONS.md) (8 decisions and their trade-offs) · [EVALUATION.md](EVALUATION.md) (scores, retrieval, measured changes) · [GUARDIAN.md](GUARDIAN.md) (proactive alerts) · [TEAM.md](TEAM.md) · [eval/](eval/) (our own test set)

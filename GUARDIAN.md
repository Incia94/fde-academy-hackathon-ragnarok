# LaneSure Guardian: proactive risk intelligence

Guardian turns LaneSure from a chatbot you go to into a companion that comes to you. It:
- spots risks to the customer's car,
- warns them before damage happens,
- explains what their own policy says,
- when something does happen, hands them to the assistant, which prepares a claim draft for them to confirm.

It lives inside the existing app. Customers open it with the 🛡️ **Guardian** button, and the 🔔 bell (with an unread count) is now the notification centre. There are no separate dashboards.

## What is real and what is simulated

| Part | Real in this build | Simulated or mocked |
|---|---|---|
| **EngineGuard: OBD-II data** | Rule checks on diagnostic trouble codes (SAE J2012 groups), coolant temperature, idle RPM, battery voltage, oil pressure, fuel trim and the check-engine light. Readings come from a compatible OBD-II reader or app (`POST /guardian/obd`), or the customer types them in. | No device is paired in this prototype. |
| **EngineGuard: service history** | Overdue checks by kilometres and months since the last service, plus LaneSure's own repair records (claims on this car) and recurring non-accident problems (`POST /guardian/service-history`). | Nothing. |
| **EngineGuard: engine sound** (EngineSense) | Microphone recording and uploads (WAV and MP3, other browser formats converted to WAV in the browser). Log-mel/MFCC features (librosa, or an equivalent NumPy path). Quality checks, comparison with a reference or the customer's own baseline, and the three outcomes. | The **demonstration samples** are synthesised engine sounds and are labelled "demonstration". The generic reference is synthetic. |
| **ImpactSense** (crash detection) | The sensor-fusion rule engine (acceleration, gyroscope, speed change) with configurable thresholds, the four classes, and validation. | **All telematics readings are simulated** (four scripted drives). The web app is **not** a continuous crash-detection system, and the UI says so. |
| **GeoGuard** (weather and disasters) | NDMA SACHET CAP RSS feed (which carries IMD warnings) and the Open-Meteo forecast, matched to the registered city or state, with location consent. | When live feeds are off or unreachable, alerts come only from the demo simulator and are labelled "simulated". IMD's direct APIs need IP whitelisting, so IMD is reached through SACHET. |
| **Event pipeline** | All 10 stages run for every event, real or simulated (see the diagram). | Nothing. Simulated events take the same path. |
| **Notifications** | Stored notifications, read/unread, actions, "Why am I seeing this?", rate limiting, deduplication, 5-second polling, the impact pop-up, browser notifications, and Web Push when VAPID keys are set. | Nothing. |
| **Claims** | The accident flow ends with a **claim draft** that the customer must confirm. | Nothing is submitted to the claims database, which stays read-only. |
| **Emergency** | The app shows 112 and 108. | LaneSure **never calls anyone** automatically. |

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    A[EngineSense<br/>mic / upload / demo sample]:::s
    B[ImpactSense<br/>simulated telematics]:::s
    C[GeoGuard live<br/>NDMA SACHET, Open-Meteo]:::s
    D[Live Demo Simulator<br/>DEMO_MODE only]:::s
    E[POST /events/ingest<br/>operator or integration]:::s
  end
  subgraph Pipeline["Proactive intelligence engine (app/guardian/pipeline.py)"]
    P1[Ingestion] --> P2[Validation] --> P3[Deduplication] --> P4[Risk assessment<br/>deterministic rules] --> P5[Customer matching<br/>consent + registered location]
    P5 --> P6[Policy context<br/>customer's policy + clauses + hybrid RAG] --> P7[Action decision<br/>actions, escalation] --> P8[Response generation<br/>templates, optional LLM rephrase] --> P9[Guardrails<br/>no promises, no probabilities, no diagnosis] --> P10[Delivery<br/>rate limit, in-app, Web Push]
  end
  A & B & C & D & E --> P1
  P10 --> N[(Guardian store<br/>SQLite: events, notifications,<br/>consents, baselines)]
  N --> UI[🔔 Notification centre<br/>impact pop-up, Why am I seeing this?]
  UI -->|customer taps an action| R[POST /notifications/id/respond]
  R --> CHAT[Assistant conversation<br/>event, vehicle and policy in context<br/>accident flow → claim draft to confirm]
  CHAT --> RAG[(Existing hybrid RAG,<br/>guardrails, Sarvam voice)]
  classDef s fill:#f3fbe0,stroke:#6d8a00
```

**How it decides.**
- Risk classification is deterministic: thresholds in `telematics.py` and `audio.py`, hazard severity in `pipeline.py`.
- Severity is one of informational, low, moderate or high. It only orders attention; it is never a probability of damage or of a claim.
- Notification text comes from templates grounded in the customer's own policy. An LLM may rephrase the policy explanation only when `GUARDIAN_LLM=true`, and the rephrase is thrown away if it adds a number or a clause reference.

## Endpoints

All of them need a signed-in session. A customer only sees and acts on their own data.

| Method and path | What it does |
|---|---|
| `GET /guardian/status` | Consents, vehicle, policy, unread count, demo mode, live-feed state |
| `POST /guardian/consent` | `{location, microphone, notifications}`: explicit opt-in, each on its own |
| `POST /guardian/audio/analyze` | multipart `file` (WAV/MP3) or `sample=normal|unusual`; optional `save_as_baseline` |
| `GET /guardian/audio/samples` | The demonstration samples |
| `POST /guardian/telemetry` | `{scenario}` (normal, hard_braking, pothole, collision) or `{readings:[...]}` |
| `GET /guardian/weather-alerts` | Live alerts for the registered location (needs location consent) |
| `POST /events/ingest` | Any event. Customers: own vehicle only. Staff or `X-Admin-Token`: area events. |
| `GET /notifications` | The caller's notifications and unread count |
| `PATCH /notifications/{id}/read` | Mark as read (404 for someone else's) |
| `POST /notifications/{id}/respond` | `{action}`: closes the notification, shows emergency numbers, or opens a contextual chat |
| `POST /guardian/obd` | OBD-II readings: `{dtc_codes, coolant_temp_c, idle_rpm, battery_v, oil_pressure_kpa, fuel_trim_pct, check_engine_light}` |
| `POST /guardian/service-history` | `{odometer_km, last_service_date, last_service_km}` |
| `GET /demo/scenarios`, `POST /demo/trigger` | Live Demo Simulator (only when `DEMO_MODE=true`; 404 otherwise). In the app the panel is hidden unless the URL has `?demo=1`. |

## Environment variables (all optional)

| Variable | Default | Purpose |
|---|---|---|
| `DEMO_MODE` | `true` | Shows the Live Demo Simulator and enables `/demo/*`. **Set `false` in production.** |
| `DEMO_CUSTOMER_ID` | `CU-10027` | The demo customer when a staff member runs the demo (Venkat, Pune, Kia Sonet MH12ZS2004, policy LS-PC-26-004132, no Engine Protect) |
| `GUARDIAN_DB` | `/tmp/lanesure_guardian.db` | Guardian's SQLite store. Point it at a persistent volume in production. |
| `GUARDIAN_LIVE_FEEDS` | `true` | Use NDMA SACHET and Open-Meteo |
| `SACHET_RSS_URL` | the all-India CAP RSS feed | A state feed can be used instead |
| `GUARDIAN_MAX_PER_HOUR` | `6` | Rate limit per customer. High-severity notifications are never rate-limited, but they are still deduplicated. |
| `GUARDIAN_IMPACT_RULES` | built-in | JSON overriding ImpactSense thresholds, e.g. `{"collision_g": 4.5}` |
| `ENGINESENSE_THRESHOLD` | `1.0` | Anomaly-index threshold |
| `GUARDIAN_LLM` | `false` | Allow an LLM to rephrase the policy explanation (checked; discarded if it adds facts) |
| `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` | none | Web Push when the app is closed (existing) |

## Database migrations

The claims database is never written to. Guardian keeps its own SQLite file (`GUARDIAN_DB`), and `app/guardian/store.py` applies numbered migrations on first use, recording them in `schema_version`:
1. `events`, `notifications`, `consents`
2. `baselines` (a customer's own "normal engine" profile)
3. `events.area`

No manual step is needed. To start fresh, delete the file.

## Setup and deployment

```bash
pip install -r app/requirements.txt      # includes librosa; without it EngineSense uses the NumPy path
python app/app.py                         # http://localhost:8000 → sign in as "Customer, Pune" → 🛡️ Guardian
python -m pytest -q tests                 # 121 tests, 23 of them in tests/test_guardian.py
```

- **Docker / Cloud Run:** unchanged. The Dockerfile installs `app/requirements.txt`. Set `DEMO_MODE` and `GUARDIAN_DB` as needed.
- **Vercel:** unchanged. The slim `requirements.txt` has no librosa, so the NumPy path is used, and `/tmp` holds the Guardian store, which resets on cold starts (fine for a demo).
- **The demo WAVs** are in `app/static/guardian/`. They are regenerated on first use if missing.

## Responsible AI and security

| Requirement | How |
|---|---|
| Explicit consent | Three separate toggles: location, microphone, notifications. Weather alerts need location consent, analysing a customer's own recording needs microphone consent, and push needs notification consent. |
| No background recording | The microphone is on only between Record and Stop (15 s maximum). There is no always-on listening. |
| Customer isolation | Every endpoint checks the session. Another customer's notification returns 404, and ingesting an event for another customer returns 403. |
| Real and simulated kept apart | `simulated`/`live` flags are stored on every event and notification, with SIMULATED / LIVE / DEMONSTRATION badges in the UI. |
| No invented cover | Coverage lines are built only from what the wording names (clause C1 perils, E4, E5, F1, C5/C6). Every citation is checked to exist in the corpus. A hazard the wording doesn't name (hail, landslide) is flagged for human review instead of being called covered. |
| No guarantees, probabilities or diagnoses | A guardrail strips them (`pipeline.BANNED` plus the existing business-rules check). EngineSense never names a fault. |
| False positives | ImpactSense tells hard braking and potholes apart from a possible collision, and "False alarm" is recorded. |
| Human escalation | "Request assistance" logs a call-back. Missing policies and unnamed perils are marked for review. |
| Confirmation before a claim | The accident flow ends with a draft and **Confirm and send**. Guardian never submits anything. |
| Rate limiting and deduplication | Per-customer hourly limit; a duplicate event within its window gives no second notification. |
| PII in logs | Pipeline logs mask the customer ID (`CU-***`) and never log readings, audio or names. |
| Kill switch | "Pause everything" also stops Guardian. |

## Three-minute demo

Open the app with **`?demo=1`** at the end of the address (this shows the Live Demo Simulator), sign in with **Customer, Pune** (Venkat; Kia Sonet; no Engine Protect) and open 🛡️ **Guardian**.

The engine notification now reads like this: **LaneSure EngineGuard** · *Inspection recommended* · **Unusual engine sound detected** · "Your recent engine recording differs from its previous baseline. This does not confirm a mechanical fault, but a professional inspection may be appropriate." Its buttons are **Find a garage** and **Check engine protection cover**.

1. **0:00 to 0:30: the idea.** "LaneSure doesn't wait for a claim. Guardian listens to the engine, feels the drive and watches the weather, and tells you what your own policy means." Point at the three cards and the consent toggles: nothing works without consent.
2. **0:30 to 1:10: EngineSense.**
   - Tap **▶ Unusual sounds**. The waveform appears, then "Unusual acoustic pattern detected", labelled DEMONSTRATION RESULT, with an anomaly index that is not a probability.
   - Tap **▶ Normal idle** to show "No significant anomaly". Optionally record your own voice or a fan for "insufficient quality".
   - Open 🔔. The notification says to arrange an inspection. Open **Why am I seeing this?**: mechanical breakdown isn't covered, so prevention matters.
3. **1:10 to 2:10: ImpactSense.**
   - In the **Live Demo Simulator**, tap **Trigger false-positive impact**. It is classified as a pothole: low severity, no alarm. Point at the 10 pipeline stages lighting up.
   - Tap **Trigger possible vehicle collision**. The red pop-up asks "Are you and your passengers safe?"
   - Tap **My vehicle is damaged**. The assistant opens with the event, the car and the cover, then: towing (₹2,500 for Pune), what to photograph, what happened, and a **claim draft** with a **Confirm and send** button. Nothing is submitted until the customer confirms.
4. **2:10 to 2:45: GeoGuard.**
   - Tap **Trigger severe weather warning** while location is off: no alert, because consent is required.
   - Turn on 📍 and trigger it again: "Heavy rainfall is forecast near your registered vehicle location…". The Why panel says the car has no Engine Protect.
   - Tap **Trigger confirmed regional disaster exposure**, then **My vehicle was affected**. The flood guidance comes in plain language, with "don't start the engine" and the 48-hour report time.
5. **2:45 to 3:00: the safeguards.** Point at the SIMULATED/LIVE badges, no guarantees, no probabilities, deduplication (trigger the same event twice), the kill switch, and **Reset demo**.

## Generating alerts from the command line, and automated check-in calls

`app/guardian/cli.py` sends an alert through the same event pipeline as everything else (validation, deduplication, consent and location matching, policy context, guardrails, delivery). The notification appears in the customer's 🔔 Notifications within 5 seconds.

```bash
# bad-weather warning for one customer (grant location consent first, for a demo)
python app/guardian/cli.py alert --customer CU-10027 --hazard thunderstorm --consent
# flood warning for everyone in Pune who allowed location alerts
python app/guardian/cli.py alert --city Pune --hazard flood --phase preventive
# flooding has happened: post-event alert plus an automated check-in call
python app/guardian/cli.py alert --city Pune --hazard flood --phase post_event
python app/guardian/cli.py notifications --customer CU-10027
python app/guardian/cli.py calls                # what was (or would be) said, to whom, when
python app/guardian/cli.py calls-due            # place queued calls whose time has come (run every 15 min)
python app/guardian/cli.py reset --customer CU-10027
```

Hazards: `heavy_rainfall`, `flood`, `hailstorm`, `cyclone`, `landslide`, `thunderstorm`. Alerts are marked simulated unless you pass `--live` (an operator relaying a real official warning).

**Automated call after a flood** (`app/guardian/calls.py`). A post-event flood, heavy-rain or cyclone notification queues one call to the policyholder's registered number. The call:
- greets them by name, says where flooding was reported and that LaneSure hopes they're safe;
- tells them not to start the engine, and how to report damage (app or helpline, 8 AM to 10 PM);
- offers "press 1" for an executive to call back.

The rules:
- At most one call per customer per event, and at most one every 12 hours.
- No calls between 9 PM and 8 AM: they wait for the morning.
- Only customers who allowed location alerts are ever called.
- The call never asks for personal details or discusses amounts.

With `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_FROM` set, the call is placed through Twilio, a paid service and optional. Without them, the call is recorded as "queued (no telephony provider configured)" with its full script, and nothing is dialled.

## One public endpoint

The only API in `/docs` and `/openapi.json` is `POST /ask`. The web app's own helper routes (sign-in, uploads, voice, notifications) still work, but they are not part of the public API.

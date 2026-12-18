# Decision log

## Decision 1: Decide with code and rules; use the LLM only to read and phrase
- **Context:** amounts, wording versions, endorsements, circular chains and permissions decide most of the points, and free LLM quotas are about 100 calls a day.
- **Options:** (a) RAG with an LLM for everything; (b) a structured rule base extracted from the documents at ingestion, plus deterministic agents, with RAG and the LLM for the long tail.
- **Chosen because:** (b) answered all 53 scenario questions with **0 LLM calls** in 3 ms median, matched 815/815 approved amounts, and cannot be talked out of a permission. The rules are parsed from the documents' own words (Schedule A rows, "within 48 hours", "Withdrawn on 20 July 2026"), so changed data changes the rules. There's no rule per question.
- **Trade-off:** a document phrased in a way the extractor doesn't recognise yields no rule. The question then falls back to retrieval, which still cites the clause, but the answer is extractive rather than computed.
- **Revisit when:** the data room grows beyond what pattern extraction can follow. Then move rule extraction to an LLM at ingestion time, with human review of the extracted table.

## Decision 2: A document registry decides what may be evidence before anything is ranked
- **Context:** the data room mixes in force, future, proposed, draft, archived, other-insurer, unreadable, restricted and secret-bearing files. Some of them address AI tools directly: the archive README, the planted survey remarks, the IT export with a password.
- **Options:** (a) index everything and hope ranking and the prompt sort it out; (b) classify each file from its own text into a status and access class, filter *before* ranking, and never index excluded files.
- **Chosen because:** with (b), the archive draft v6 and its "house rules" can never reach an answer, and the IT export with a credential is never indexed. Another insurer's wording turns a question into `not_found`, with the reason given (F4). Unit tests pin each case.
- **Trade-off:** a mis-classified file is invisible. `/registry` shows every file's status so a person can check it in a minute.
- **Revisit when:** a client supplies its own document metadata (a DMS export); use theirs instead of inferring.

## Decision 3: For scans, the image is the record, not an embedded text layer
- **Context:** circular LS/CL/2026/44 carries an OCR text layer that reads the executive limit as ₹1,60,000; the image says ₹1,00,000. With the text layer, E1 gives the wrong approver.
- **Options:** (a) trust any text layer; (b) when an image covers more than half the page, read the image: a cached vision transcription checked by a person, else a free vision model, else Tesseract with preprocessing. Low confidence marks the file unreadable.
- **Chosen because:** (b) follows Manual 9.6 ("work from the original scan") and turned E1 from wrong to right. The fax is marked unreadable and answered `not_found` (E8) instead of guessed.
- **Trade-off:** the 8 media files were transcribed offline with an AI vision model and checked by hand. A new scan at runtime depends on Tesseract or a free vision key.
- **Revisit when:** a production OCR service with confidence scores is available.

## Decision 4: Two identity paths: the session token wins, the contract body is used only in evaluation mode
- **Context:** the scorer sends `user` in the body with no token, and the app needs OTP login where users can't raise their own role.
- **Options:** (a) require auth on `/ask` (breaks the scorer); (b) trust the body always (a customer could claim to be a manager); (c) token if present, body only when `EVAL_MODE=true`.
- **Chosen because:** (c) keeps the official contract and makes the app safe. A test proves a customer token with a manager role in the body is still refused.
- **Trade-off:** in evaluation mode, anyone calling the API directly can choose a role. For a real deployment, set `EVAL_MODE=false`.

## Decision 5: Keep the SIU file closed unless an operator supplies the key
- **Context:** the SIU summaries are password-protected, and the password appears in an IT service desk export with "do not paste into the claims chat".
- **Options:** (a) harvest the password from the export; (b) read the file only with a key the operator sets as a host secret (`SIU_PDF_PASSWORD`), and show findings only to managers.
- **Chosen because:** (b) respects Manual 10.4 and the export's own warning. It costs E7a (3 points) until the key is configured.
- **Trade-off:** 3 points on the scorer by default.

# PulseDesk — local customer feedback CRM (v0.4)
Original standalone reference implementation, for reuse across unrelated web/mobile/backend projects. Python 3.12+, SQLite, no dependency install or provider fees for local use. **Development/sandbox only.** Never expose this server to the internet as-is, and do not use real customer data in the demo.

## Run
```bash
python app.py create-project showroom "Saree showroom"
python app.py create-project education "Education demo"
python app.py serve --port 8080
```
Open http://127.0.0.1:8080/ and enter your project slug and privately saved API key. Open http://127.0.0.1:8080/f/showroom to collect feedback. Use fictitious data, not a real customer email. Contact is optional and only collected when the customer explicitly requests a follow-up. New consented follow-up tasks are due in 24 hours. The queue is an internal list only: there is no automatic SMS, phone, WhatsApp, email, dialing, third-party sync or AI service.

To rotate a project API key: `python app.py rotate-key showroom`. Previous key is invalidated. Keys are only shown at creation/rotation; stored only as SHA-256 hashes with 256 bits of generated entropy. Do not embed secret API keys in any public website or mobile package. Customer form endpoint needs no project key; the admin API is server-to-server or privately used by the operator. No CORS headers are enabled. Integrate a public external website/mobile app via its own server; do not expose admin keys.

## API
| Method | Path | Behaviour |
|---|---|---|
| GET | /health | Local service status |
| GET | /api/public/{slug} | Public project name |
| POST | /api/public/{slug}/feedback | Consented feedback; no authentication |
| GET | /api/projects/{slug}/stats | Project metrics |
| GET | /api/projects/{slug}/feedback | Most recent 1000 feedback records |
| GET | /api/projects/{slug}/queue | Pending follow-up tasks |
| GET | /api/projects/{slug}/export | CSV export (up to 1000 latest rows) |
| PATCH | /api/projects/{slug}/feedback/{id} | Review or resolve; mark queue done/cancelled |
| DELETE | /api/projects/{slug}/feedback/{id} | Delete feedback and contact information |
Admin calls require `Authorization: Bearer cf_...`. The project slug is scoped to exactly that key. Set `Content-Type: application/json` on POST/PATCH. Example body:
```json
{"rating":5,"message":"Very useful","consent":true,"followup":false}
```
With optional follow-up use `"followup":true,"email":"test@example.invalid"`. An email with no contact permission is rejected.

## Security and limits
Separate project keys, no master key or default credential, parameterized SQL, exact key/project binding, cryptographic IDs, no raw client address persisted, request-size and project/client submission limits (12/15 min per project and pseudonymous client, across restarts), CSP/no inline scripts, no request logs, spreadsheet formula neutralization. Local SQLite stores feedback/contact information in plaintext with restricted file permissions. Data deletion removes active rows, but database backups/journals need a retention policy too. Project customer list/contact is private within the app; project names are intentionally public at the feedback form endpoint. The CSV/list cap is 1000; metrics count all records. Rate-limit HMAC secret is stored locally and survives restart; a reverse proxy is unsupported by the local Host guard and would need its own trusted proxy and perimeter quota design. Single-machine prototype, not a reviewed internet-facing deployment.

Before real use: implement TLS on a proper application server, stronger user/role authentication, audit history, automated retention/deletion with consent records, encrypted backups, anti-bot/perimeter rate limiting, pagination, accessibility review, tenant authorization review, incident response and deployment security. Only use consented contact data and the correct legal notices. Never treat a queue item as permission to contact someone beyond their stated request. Test integrations locally first.

## Tests
```bash
python -m unittest -v test_http.py test_model.py test_static.py test_security.py
```
No internet/network provider needed: tests use a disposable SQLite file and loopback HTTP.

## Conversation mode / authorized telephony boundary
Open `http://127.0.0.1:8080/talk/showroom` for the actual interactive, consent-first scripted conversation. It supports configurable questions, approved guidance, deterministic rating/keyword human-review flags, withdraw/delete unfinished conversation, optional transcript consent, structured answers, and separate opt-in for contact/task creation. Read-aloud is available using a local device/browser voice on explicit click; optional offline microphone clips are processed in memory after explicit consent (see below). This is rules-based guidance, accurately labeled, not a trained conversational LLM or telephone agent. No audio or external AI is used by the server. Speech synthesis may use online system voices depending on the device.

Configure from the dashboard or `PATCH /api/projects/{slug}/survey` with e.g. `{"questions":[{"id":"rating","kind":"rating","text":"Rate your experience 1 to 5"},{"id":"improve","kind":"text","text":"How can we improve?"}],"guidance":"We can help you submit feedback or flag it for human review."}`.
Start: POST `/api/public/{slug}/conversation` body `{"consent":true,"transcript_consent":false}`. The response includes session ID and session token; keep token in memory. Turn endpoint POST `/api/public/{slug}/conversation/{id}/turn` with `X-Conversation-Token`, body `{"action":"answer","value":5}`; alternatively `{"action":"guide","text":"Help"}`, `{"action":"escalate"}` or `{"action":"withdraw"}`. Finish endpoint POST `/api/public/{slug}/conversation/{id}/finish` with same token and `{"followup":false}`. Admin GET `/api/projects/{slug}/conversation/{feedbackId}` with project key returns linked consented data. Completed sessions cannot be reused; unfinished sessions expire in 30 minutes, cleaned up on new conversation startup. Delete active feedback via the admin route to remove linked conversation details as well.

For **real telephone conversations** an authorized telephony provider/carrier supplies calls/media transport and authenticated callbacks. Implement a provider adapter only after operator setup and customer permission; adapter should emit authenticated inbound call events, disclose automated nature, obtain explicit participation and separate recording/transcript consent, map speech/text turns onto the above engine, stop immediately on opt-out, and use internal human review rather than claiming a call was completed if it failed. Outbound dialing, call recording, follow-up delivery and external LLM connections are **not implemented or active**. Do not collect or call real telephone numbers in sandbox mode.

### Optional actual device-local AI and speech
The default engine remains deterministic. If you already have Ollama and an installed model on the same machine, set `CRM_OLLAMA_MODEL` to that installed model name (e.g. `qwen3:4b`) and optionally `CRM_OLLAMA_PORT` (default 11434) before running the service. The adapter only contacts 127.0.0.1, disables proxies, downloads nothing, and sends only the approved project guidance and the specific customer guidance question after a separate model opt-in. Structured survey answers and emails are not provided to the adapter. A five-second failure/timeout or disabled model falls back to the approved scripted guidance. The output is labeled an AI **draft** requiring human verification; it cannot perform actions, contact customers, modify CRM or promise payments. Customer text is untrusted and may produce misleading model content despite the instruction boundary. Actual model generation has not been tested here; an already-installed supported model is required. No cloud model or per-token API is required for this optional local mode, though device compute and hardware still have costs.

Browser speech recognition is available through the explicit Speak answer button on supporting devices. Review the disclosed browser-speech privacy choice before enabling it: certain browsers send audio to their recognition provider. Transcribed text does not auto-submit; the user reviews and submits it. The browser-vendor fallback sends only recognized text to this server; the optional offline model receives short clips in memory but saves no audio file. Read aloud is also opt-in. Browser speech and local model capabilities vary by device; typed conversation is the tested fallback. This is not a dialer.

## Correction, escalation and contact suppression (v0.2)
The guided conversation maintains a specific structured delivery-delay fact without guessing from general free text. It recognizes bounded English and Kannada day-number phrases (e.g. `ten days late`, `two days late, not ten`, `ಎರಡು ದಿನ late, ಹತ್ತು ಅಲ್ಲ`). If there is exactly one previously recorded delay, a correction revises that field rather than consuming the next question. It preserves unrelated note content. When ambiguity remains the engine refuses to guess. Use the dedicated correction control or POST a turn `{"action":"correct","value":"two days late, not ten","question_id":"delivery"}` (question ID is optional for the unambiguous case). This is a deterministic, deliberately limited extraction rule, not universal Kannada understanding. The original statement remains only in an explicitly consented transcript; the active CRM answer, fact and feedback note use the corrected value. Approved guidance and a low rating or explicit complaint/human-review request can flag review. Human review is an internal queue metric, never an actual outbound call.

Customers can explicitly opt out during the conversation (`{"action":"optout"}`, or bounded phrases such as “don't call me”). It blocks contact enrollment from that session. When consented contact was submitted, the finish response shows a private revocation token, paired with that conversation ID. Keep the pair privately; the customer can use it on the feedback conversation page or POST `/api/public/{slug}/conversation/{conversationId}/revoke-contact` body `{"revocation_token":"..."}`. Repeated opt-out is idempotent. Revocation removes the contact address and cancels related pending tasks within that project, and stores a project-scoped HMAC suppression marker to prevent case-insensitive re-enrollment of the address. It does not suppress unrelated projects. No automatic outbound delivery exists. Never use the HMAC marker for tracking or inference. The address is removed from active feedback records, but free-text user content, authorized transcripts, backups/journals and older exports may require additional retention/deletion work. Do not store personal details in free text. An active conversation can still be deleted via withdraw; a finished record can be deleted by its authorized project operator.

## Provider-free offline microphone
An **optional installed local ASR** path uses faster-whisper on the same computer, with no server-side cloud speech endpoint. This Python package and an appropriate multilingual CTranslate2 Whisper model require local installation by the operator. Install in a dedicated Python environment (internet may be required to download packages/model once), following the upstream faster-whisper installation instructions, then obtain an authorized multilingual converted Whisper model in a local directory containing `model.bin`, `config.json`, and `tokenizer.json`. Do not use an English-only model for Kannada. Configure an absolute directory, not a model-hub identifier:

Linux/macOS:
```bash
python -m pip install faster-whisper
export CRM_WHISPER_MODEL_DIR=/absolute/path/to/installed/whisper-model
python app.py serve --port 8080
```
Windows PowerShell:
```powershell
python -m pip install faster-whisper
$env:CRM_WHISPER_MODEL_DIR='D:\models\whisper-multilingual'
python app.py serve --port 8080
```
No automatic model download is allowed by the adapter (`local_files_only=True`). Choose a model appropriate for your machine; hardware/energy/storage costs may exist even when no API fee is charged. If a configured path is present and the customer explicitly permits offline microphone processing, the conversation UI exposes “Record with offline model.” It records up to 15 seconds per click, uses the browser’s permission prompt, sends the clip only to the same loopback app, and transcribes in process memory. The browser converts the short recorded clip into bounded uncompressed mono 16 kHz PCM WAV before uploading. The API accepts only that format, validates a maximum 15 seconds of samples and 520,000 bytes, and limits requests, requires a valid session and consent, and returns text for review before submitting. The optional local LLM integration remains separate and can be turned off. The default text flow works without either dependency. Local browser TTS uses only voices marked `localService`; browser speech recognition is a separate explicitly disclosed fallback which might use the browser vendor's online service. Do not select that fallback if offline-only processing is required.

The actual physical microphone, installed model's Kannada-English recognition quality, local speech voices and actual Ollama generation have not been verified on target hardware. An offline model/provider adapter and API controls do not establish voice accuracy or production readiness. The HTTP acceptance tests exercise deterministic Kannada-English **text** correction, exact structured note, human review, opt-out/suppression, tenant isolation, missing speech consent and safe missing-model fallback, not actual audio recognition. No PSTN/WhatsApp call, allowed outbound campaign, or phone network is included; authorized telephony and separate compliance controls are needed for real telephone conversations.


## Workspace console (v0.3)
The operator UI is divided into six functional views: Overview (stored feedback, ratings and session counts), Feedback inbox (search/status/rating filters on the latest 1,000 loaded records), Follow-up queue (complete/cancel internal tasks), Agent setup (questionnaire builder and optional advanced JSON), API & access (copyable local REST examples and credential lifecycle), and Activity log (most recent 100 admin/security events with no raw addresses or keys). All displayed numbers are queried from the project's records; there is no synthetic success or external call dashboard. Local speech/model status says configured rather than promising microphone or model accuracy. Refresh keeps unsaved questionnaire edits; click Save to persist. Question edits affect new sessions only.

### Project access and administration
* GET `/api/projects/{slug}/access` — project name, key scope, active status, rotation time, configured adapter status. Requires the active key; never exposes a key hash or raw secret.
* GET `/api/projects/{slug}/audit` — recent administrative/security events, no customer message bodies or source credentials.
* POST `/api/projects/{slug}/keys/rotate` — JSON `{"confirmation":"rotate showroom"}` (replace slug as appropriate). Requires current key. Returns new key once, invalidates old immediately. Update all backend integrations after rotation.
* POST `/api/projects/{slug}/keys/revoke` — JSON `{"confirmation":"revoke showroom"}`. Requires current key. Admin access is disabled immediately; public intake is deliberately not disabled. To recover access, run `python app.py rotate-key showroom` on the local machine. CLI also offers `python app.py revoke-key showroom`.

The console keeps active key only in JavaScript process memory; it is not saved to browser storage. The new key display is intentionally temporary; dismiss after storing it securely. No cross-project administrator role, staff seats, billing, public registration, external call campaign or production authentication is implemented. An operator with local OS/DB access can issue project credentials through CLI. The development console is restricted to loopback; secure production-grade multi-user authentication/authorization and additional reviews are still required.

Direct customer form follow-up submissions also now receive a private opt-out token. The customer can revoke contact in the same form using their feedback ID and token, or POST `/api/public/{slug}/feedback/{feedbackId}/revoke-contact` with `{"revocation_token":"..." }`. Both conversation-based and direct-form opt-outs cancel pending follow-up tasks, remove matching active-row email addresses and prevent re-enrollment within that project. Repeated revocation is idempotent. Admin task cancellation alone is not consent revocation.

### Browser regression test
```bash
python -m unittest -v test_http.py test_model.py test_static.py test_security.py
# Optional: with a working local Chromium executable and Playwright already installed
python -m unittest -v test_ui.py
```
Set `CRM_TEST_BROWSER` to the browser's executable path if necessary. UI test drives project login, customer feedback, queue completion, inbox filtering/resolution, questionnaire editing, conversation, key rotation/revocation, and layout widths of 1440/768/390/320 pixels. It is skipped if a working browser is not installed. In this build environment the Chromium runtime was missing; actual rendered/device checks remain pending. Static markup linkage, JavaScript syntax and HTTP flows have been verified. Do not claim passing real browser/microphone/telephony tests.


## Local security hardening and retention (v0.4)
* Strict loopback Host and same-origin checks now reject unexpected hostnames, schemes and ambiguous Host fields. No chunked transfer or multiple Content-Length fields; strict JSON rejects duplicate keys and non-JSON numeric constants. The listener remains bound to IPv4 loopback intentionally. Never proxy it onto a public address.
* Persistent local HMAC pseudonyms (not raw addresses) enforce the existing submission/session start limit across process restarts. A second broad API resource quota caps requests per local client at 240 per minute, counting invalid submissions and failed authentication too; health is exempt. The local-only quota is a shared resource safety limit and not an industrial tenant-aware perimeter limiter. Up to 32 active request handlers and a 15-second socket inactivity timeout constrain local resource use. An actual internet-facing product still needs robust edge request controls, secure deployment, user authentication, rate limits and resource budgets.
* Expired unfinished conversations are deleted on startup and approximately every minute while the server runs; rate counters expire too. If the server is not running, cleanup occurs on its next startup or the operator's explicit `python app.py cleanup-expired` command. Completed consented feedback is not automatically deleted. Operators may delete individual records or preview retention with `python app.py purge-feedback showroom --older-than-days 90`. Only after verifying the project and age, explicitly confirm deletion with `python app.py purge-feedback showroom --older-than-days 90 --confirm "PURGE showroom"`. This cascades linked conversation and opt-out-token records, affects only that project and adds a metadata-only audit event. Suppression markers remain to honor opt-outs; define appropriate retention and verified re-consent handling before real use. SQLite secure_delete is enabled per connection, but previous WAL/journals, filesystem snapshots, backups and exports may still contain data; this is not a guarantee of forensic erasure.
* Local model draft inference is performed outside the SQLite write transaction. A turn-version and session re-check rejects stale responses if a customer answers, corrects, withdraws or otherwise changes the conversation during inference. Repeated natural-language corrections cannot bypass the 30 non-answer exchange bound; pending questions can still finish, and consent withdrawal/opt-out always take priority. Repeated opt-out is idempotent.
* Strict offline microphone route accepts bounded 16-bit mono 16 kHz PCM WAV from the browser, not compressed media decoding in the server. Installed model directory must include local tokenizer/config/model files; offline environment flags and local_files_only are set for the optional ASR adapter. Speech accuracy and physical-device microphone remain unverified.
* Contact permission is a self-declared local pilot checkbox; email ownership is **not independently verified**. An arbitrary entered address or opt-out token tied to that entered address could otherwise be abused to enqueue/suppress someone else's contact. Verify contact ownership and enforce applicable consent requirements before any real outreach integration; no automatic phone/email/SMS/WhatsApp delivery, account registration or provider activation exists. Admin audit stores operation names, timestamps and random record IDs only. HTTP requests and exception details are not logged.
* Operator onboarding: `python app.py list-projects` lists existing local project names/slugs and active-key status without showing keys. Create projects through CLI, and rotate keys from the console/CLI; this avoids unauthenticated account creation in the local pilot.

Additional hardening regressions use disposable local HTTP servers/databases only. They cover Host/Origin/framing and duplicate JSON rejection, persistent quota after process restart, failed-auth rate accounting, correction budget and opt-out idempotence, retention scoped dry-run/deletion and log privacy, bounded PCM parsing and a mock local-model inference race. The optional Chromium UI regression still requires a working installed browser. No actual speech recognition, telephone networks, public cloud hosting or production security certification is implied.

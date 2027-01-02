# G177 — Logging, FSM, AI Provider and External Data Boundary Audit

**Status:** documentation-only static audit  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review date:** 2026-12-23  
**Basis:** exact source files fetched from the branch; no runtime logs, provider console, hosting dashboard, Telegram account or production environment accessed.

## 1. Executive result

The source contains several useful privacy controls, but the inspected repository cannot establish the complete lifecycle of data outside its relational database.

Confirmed from source:
- the dispatcher uses aiogram `MemoryStorage`, so FSM state is process-memory storage rather than a configured Redis/database backend;
- `app/safe_logging.py` deliberately logs an exception type without exception message, traceback or local variables;
- the startup banner prints process/runtime metadata (PID, host, Python and aiogram versions), not user financial answers;
- the AI adapter builds provider messages from a system prompt, a profile summary and the user's question, with an 800-character question cap and 300-token output cap;
- the Yandex provider request includes `x-data-logging-enabled: false`;
- the source does not configure a central application log sink, platform retention, provider retention, or deletion of external copies.

These controls do not prove that Telegram, the AI provider, the hosting platform, dependency/framework logs, crash reports, backups or support channels retain no personal data.

## 2. Source snapshot

| File | Blob SHA | Relevant evidence |
|---|---|---|
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | `MemoryStorage`, startup, stdout prints |
| `app/safe_logging.py` | `09730645078efb5e48dcade5e5c418f22b3c771b` | exception-safe logging helper |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | provider configuration, request payload and headers |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | AI flow, exception logging, FSM use |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | router logging and FSM handlers |
| `requirements.txt` | `60842bd69634423677b4516fc6a3909af859ce7a` | declared AI SDK dependency |

## 3. Logging and diagnostic output

### 3.1 Safe exception helper

`app/safe_logging.py::log_exception_safely` obtains the active exception only to determine its type name and logs the supplied static message plus `exception_type`. It intentionally excludes:
- exception message;
- traceback;
- stack-frame local variables.

This is a positive control for callsites that use this helper. It does not automatically sanitize all logs emitted by aiogram, Python, the hosting platform, dependencies or future code.

### 3.2 Direct logging and stdout

- `bot.py` configures `logging.basicConfig(level=logging.INFO)`.
- `main.py` prints a startup banner with PID, hostname, Python version and aiogram version.
- A source scan found direct `logging.error` callsites in `commercial.py` that generally log exception types in formatted messages, while many handlers use the safe helper.
- The inspected files do not configure a dedicated structured log pipeline, redaction filter, log destination, retention period, access policy, or deletion procedure.

**Boundary:** source-level absence of a log configuration is not evidence that the deployment platform stores no logs. The platform may collect stdout/stderr and framework logs independently.

### 3.3 Required follow-up evidence

1. Inventory all direct `logging.*`, `print`, exception and HTTP-client logging callsites across the full repository.
2. Inspect actual Infrlo logging settings and retention through a separately approved read-only review; do not contact support or change settings without approval.
3. Identify who can read runtime logs and whether user IDs, charge IDs, prompts, callback payloads or message text can appear.
4. Define a redaction and retention policy before production launch.
5. Verify that errors from Telegram and the AI SDK are never logged with request bodies, authorization headers or raw provider references.

## 4. FSM state and temporary financial drafts

### 4.1 Runtime configuration

`main.py` creates the dispatcher with `Dispatcher(storage=MemoryStorage())`. No RedisStorage or persistent FSM backend is configured in the inspected startup path.

The bot uses FSM states for:
- the 10-step diagnostic;
- account-delete and privacy-revoke confirmations;
- expense-analysis wizard;
- debt-repayment wizard;
- savings-plan wizard;
- AI interaction and other multi-step flows.

The paid financial wizard drafts include values such as income, expenses, debt names/balances/minimums/rates/overdue flags, savings target and monthly contribution. The current design keeps these drafts in FSM state rather than a dedicated persistent table.

### 4.2 What this establishes and what it does not

Established:
- the configured FSM storage is in-process memory;
- a process restart loses this FSM state;
- the current account-delete handler clears the current FSM state before entering the confirmation state, and the final delete response describes the active draft as removed.

Not established:
- whether platform crash dumps, memory snapshots or diagnostic tooling capture process memory;
- whether multiple worker instances are possible in the actual deployment configuration;
- whether platform logs include update payloads or message text;
- whether every user command clears every possible state on every failure path.

Do not describe FSM drafts as cryptographically erased or as deleted from every platform copy. The supported claim is narrower: the configured FSM backend is memory-only and does not create a durable FSM database record in the inspected startup configuration.

## 5. AI provider data boundary

### 5.1 Request construction

`ai_assistant.py::_messages` builds a provider request containing:
- a fixed system prompt describing cautious financial-assistant behavior;
- `profile_summary`, stringified and described in source as anonymized budget metrics;
- the user's question, truncated to at most 800 characters.

The adapter requests at most 300 output tokens. The returned answer is truncated to 2,500 characters before returning to the caller.

The source-level label “обезличенные показатели” is not a proof of anonymization. Exact amounts, combinations of metrics, free-text question content or indirect identifiers may still be sensitive. This audit did not inspect the caller's full profile-summary construction path end-to-end.

### 5.2 Provider configuration and headers

Provider configuration is environment-driven:
- `AI_PROVIDER`;
- `AI_API_KEY`;
- `AI_MODEL`;
- `AI_PROJECT_ID` for Yandex;
- `AI_BASE_URL`.

The default provider selector in source is `yandex`; the configured model and credentials are runtime environment values and were not inspected.

For Yandex requests, the adapter sets `x-data-logging-enabled: false`. This is a request header, not proof that all provider-side processing, security logging, billing metadata, abuse monitoring, backups or legally required records are disabled or erased. No equivalent provider-side retention setting is established for the OpenAI-compatible branch.

### 5.3 Cost and request metadata

The local `ai_requests` and `ai_usage` tables store request lifecycle, token counts, reserves and costs, but their DDL does not include prompt or answer text. This does not establish that no other component stores such content.

The current adapter has a 20-second HTTP timeout and zero automatic SDK retries. Timeout/settlement uncertainty is handled in the separate AI request lifecycle. Provider-side outcome and retention remain external evidence requirements.

### 5.4 Required closure evidence

- exact provider entity, region, account/project, endpoint and contractual role;
- provider's current data processing terms, logging, abuse-monitoring and retention documentation;
- confirmation whether request/response content is used for model training or product improvement;
- deletion and support-request mechanism, if any;
- exact data sent per request, including the complete profile-summary call path;
- redaction of free text and prevention of accidental identifiers;
- approved AI consent text and withdrawal behavior for in-flight requests.

Do not infer “no provider retention” from the header alone.

## 6. Telegram and hosting boundaries

The bot processes private-chat messages and Telegram updates. The application cannot delete Telegram's own message history by deleting its local database rows; the user-facing account deletion text already discloses this limitation.

The inspected startup code does not define hosting-log retention, backup retention, crash reporting, process memory capture or access roles. These require platform configuration evidence, not source assumptions.

The application should maintain a clear distinction between:
1. application-owned relational data;
2. process-memory FSM state;
3. Telegram-controlled chat/payment records;
4. AI-provider request data;
5. hosting/runtime logs and backups;
6. GitHub source and CI artifacts.

Each boundary needs its own purpose, access, retention, deletion and incident-response owner.

## 7. Risk register

| ID | Finding | Severity | Required closure |
|---|---|---|---|
| G177-F01 | FSM drafts are memory-only in current startup config, but process-memory capture and platform diagnostics are unverified. | MEDIUM | Platform evidence and deployment configuration review |
| G177-F02 | AI request sends a user question and financial profile summary; “anonymized” is a source comment/label, not verified anonymization. | HIGH | End-to-end payload review, minimization, consent and provider review |
| G177-F03 | Yandex request includes data-logging opt-out header, but provider-side retention/abuse/billing behavior is not established. | HIGH | Current provider contract/docs and written account configuration evidence |
| G177-F04 | No application-defined log sink, retention, access control or deletion policy was found in inspected startup/helper files. | HIGH | Hosting configuration review and owner-approved policy |
| G177-F05 | Safe exception helper is not a global guarantee; direct framework/dependency/platform logs remain outside its scope. | MEDIUM | Full callsite scan and platform log review |
| G177-F06 | User-facing deletion cannot remove Telegram chat history or external provider/hosting copies. | HIGH | Clear notice, processor inventory and external deletion request procedures |
| G177-F07 | Multiple data planes have separate lifecycles; current G34 deletion ledger does not yet orchestrate them. | HIGH | G34/O-113 decision and lifecycle implementation after approval |

## 8. Crosswalk to G176 and owner decisions

G177 supplements G176:
- G176 covers source-defined relational fields and current DB deletion behavior.
- G177 covers runtime FSM, logging and AI-provider payload boundaries.
- Neither document inspects actual production data, provider consoles, hosting settings or backups.

Relevant unresolved decisions remain:
- D-01: processor/hosting jurisdiction and residency;
- D-02: integrity/HMAC key storage and rotation;
- D-05: AI in-flight requests, provider data and cost settlement;
- D-09: backup/restore and deletion-ledger replay;
- D-10: legal, tax, consumer and operator model;
- O-113-01..10: qualified legal review of purposes, lawful basis, retention and deletion;
- G34-O1..O5: lifecycle procedure, state, retry, immutable graph, notification and quarantine.

Previously approved O150-01..08, G148 Option A, D-03 model C, A2 and B3 are not reopened or expanded by this audit.

## 9. Next safe sequence

1. Perform a full repository source scan for logging, message serialization, HTTP middleware, FSM state writes and provider payload construction.
2. Map each outbound data field to an approved purpose and consent.
3. Obtain the actual platform/provider configuration evidence through read-only review only.
4. Feed the confirmed external data planes into the O-113/G34 lifecycle matrix.
5. Request explicit approval before any source changes, tests, provider calls, platform setting changes or retention implementation.

## 10. Explicit non-actions

This generation changed documentation only. No source or tests were edited; no compile or tests were run; no provider or Telegram API was called; no runtime logs, hosting dashboards, environment variables, secrets, production database or backups were inspected; no service, setting, workflow, deployment, merge or PR was changed.

**Conclusion:** G177 narrows the external data boundary without overstating what source inspection proves. Provider and hosting retention remain unknown until their actual configurations and contractual evidence are reviewed.

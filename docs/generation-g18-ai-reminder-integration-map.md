# G18 — AI и напоминания: статическая карта интеграции Generation Foundation

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: source-based design/audit only. Runtime handlers/workers, adapters, schema and provider calls are unchanged.

## 1. Reviewed source snapshot

- `commercial.py`: `ask_ai` and `reminder_worker`.
- `ai_assistant.py`: `answer_financial_question`, provider configuration and OpenAI-compatible client call.
- `commercial_storage.py`: `begin_ai_request`, `_finish_ai_request`, `get_due_reminders`, `is_reminder_due`, `advance_reminder`, task-reminder equivalents.
- `main.py`: single-process polling + reminder worker supervision.
- `docs/generation-g14-external-side-effect-audit.md` and `docs/generation-external-side-effect-manifest.json`.

This is a static source map, not a proof of complete runtime call graph.

## 2. Current AI flow — observed

1. `/ask` checks privacy consent, subscription, separate AI consent, global budget/request limits, provider configuration and plan quota.
2. It loads the user's completed profile, calculates a diagnostic summary, redacts the question and estimates a maximum cost.
3. `begin_ai_request(user_id, limit, reserve_kopecks, period)` atomically reserves quota/budget and creates a durable `ai_requests.request_id`.
4. The handler calls `answer_financial_question(safe_question, summary)`.
5. `ai_assistant.py` creates an AsyncOpenAI client and calls `chat.completions.create` with model/messages; it has no request ID, provider idempotency key or correlation ID.
6. On provider exception, the reservation remains reserved for manual reconciliation. On success, the handler settles by request ID, then sends the answer to Telegram.

The current durable AI request ID is a local reservation/accounting identity. It is not currently propagated to the provider call. The AI reservation ledger and global monthly spend accounting must remain authoritative for quota/cost; the generic external-operation journal is a separate lifecycle/recovery layer and must not double-count usage.

## 3. AI target integration contract

### 3.1 Immutable context and request identity
- Capture one immutable `UserDataContext` after consent/subscription checks and before building provider input.
- Profile read, question preparation, AI reservation, provider call authorization, result settlement and answer delivery must all refer to this same captured generation; never fetch a new active generation halfway through the request.
- Allocate a stable operation UUID before reservation. If the existing `ai_requests.request_id` is reused as the operation ID, standardize one canonical UUID representation and pass it into `begin_ai_request` as an explicit optional request ID. Do not generate two independent identities and assume they match.
- Keep the existing reservation row and AI monthly aggregate as the source of truth for reserved/settled cost and quota. Add an exact one-to-one correlation to the external operation journal, with transactional consistency or a recoverable reconciliation rule.
- Fingerprint only safe metadata (operation type, provider/model identifier, tariff/quota class, generation identity). Never fingerprint/store question, prompt, profile summary, provider body or answer.

### 3.2 Provider boundary
- Persist/claim operation and durable RUNNING/send intent before the provider call.
- Pass operation ID as a provider correlation/idempotency key only where the provider explicitly supports it. Current source does not establish such support. Do not add a made-up header or claim provider-side idempotency.
- Timeout, connection reset or process crash after request may have been accepted => UNKNOWN; keep conservative reservation and reconcile through provider usage/request logs if authoritative lookup exists. If no authoritative lookup exists, route to NEEDS_REVIEW and do not blindly repeat.
- A known pre-send failure may become RETRYABLE_FAILURE and release reservation only when absence of provider side effect is proven.
- Provider success + DB settlement failure must retain the existing conservative reservation and enter reconciliation; never deliver answer before settlement is confirmed.
- Before Telegram answer delivery, perform a final generation/consent fence. A stale generation must not receive the answer. Delivery itself can time out after Telegram accepted it; record delivery as separate notification/send operation and do not re-run the paid AI call merely to resend an answer.

### 3.3 Consent and cancellation
- `/ai_revoke` must serialize against AI request authorization using the same lifecycle mutex.
- New provider-call intents after revoke commit are blocked.
- In-flight provider calls require an explicit policy: allow already-authorized calls to finish and suppress delivery, or attempt cancellation where supported. Current provider adapter exposes no cancellation/idempotency contract.
- User-facing response after revoke must not imply the external provider erased data already sent. Retention/deletion request to provider is a separate processor/legal workflow.

## 4. Current reminder flow — observed

- `get_due_reminders` returns only `user_id`; it does not carry generation identity.
- `get_due_task_reminders` returns `task_id`, `user_id`, title and due date; it also lacks generation identity.
- Worker re-checks privacy consent, active subscription and due/enabled status immediately before send.
- Daily reminder calls Telegram `send_message`, then advances next time. On exception it also advances to avoid tight retries.
- Task reminder checks consent/subscription/open task/due state, sets `delivery_attempted`, sends, then advances. On failure it advances only if a send was attempted.
- These checks reduce stale sends but are not an atomic fence with privacy revoke, generation close, task completion or reminder disable. The race between final check and Telegram HTTP remains.

## 5. Reminder target integration contract

### 5.1 Queue identity and generation
- Due queries must return immutable `generation_id`, `generation_no`, consent version and exact reminder/task identity from the same DB snapshot. No worker-side late lookup of "current generation".
- Task reminder identity: generation + task ID + scheduled `next_at` occurrence. Daily reminder identity: generation + reminder schedule occurrence. Use deterministic operation UUID/idempotency key for each occurrence; repeated polling must resolve to the same operation.
- Keep reminder settings and task ownership generation-scoped after migration. User-only reminder rows cannot be considered safely isolated until legacy backfill/quarantine and generation key migration pass.

### 5.2 Send lifecycle
1. Fetch bounded due candidates with immutable generation context.
2. In one UoW acquire lifecycle lock, verify exact generation ACTIVE, current privacy consent, paid entitlement, reminder enabled, task still open/due, and create/claim a PRODUCT operation.
3. Persist a send-intent state and audit; commit.
4. Perform one Telegram send outside DB transaction.
5. On confirmed success, finalize exact operation under lease/fencing token and advance the exact reminder occurrence atomically with its audit.
6. On definite pre-send rejection, retry only under policy. On timeout/unknown response, mark UNKNOWN and do not blindly resend; duplicate-risk policy/reconciliation is required.
7. Re-check generation before any follow-up message. A message payload must not be reconstructed from a newer generation.

### 5.3 Revocation race and owner decision
A DB fence can prevent a new send intent after revoke has committed, but it cannot atomically cancel an HTTP request already authorized and committed before the revoke. The app must define the linearization policy for an in-flight reminder: either an already-committed send intent is considered started before revoke and may still reach Telegram, or revoke waits/reconciles and reports an in-flight operation. This is D-06 and must be approved before live integration. Do not hold a DB lifecycle lock over Telegram HTTP.

## 6. Startup and worker supervision

Current `main.py` initializes SQLite/PostgreSQL app storage and runs polling plus one reminder worker in the same process under `run_workers`. Before introducing journal workers, startup order must become:
1. schema/read-only integrity readiness;
2. operation journal and key availability checks;
3. deletion ledger restore replay;
4. classify expired leases/UNKNOWN;
5. allow safe polling and due workers only after required gates;
6. supervise reminder, AI reconciliation and outbox workers without starting duplicate senders.

A startup failure must fail closed for affected data-bearing operations; it must not silently fall back to user_id-only queries.

## 7. Required test cases

### AI
- generation changes/revoke before reservation;
- revoke between reservation and provider intent;
- provider timeout after request accepted → UNKNOWN and reservation retained;
- provider success then settlement failure → no answer delivery;
- stale generation after provider response → answer suppressed;
- duplicate handler/retry uses same operation identity and does not issue duplicate billable provider call without verified safe retry;
- provider lacks idempotency/read-after-write support → no invented retry;
- global AI spend accounting remains single-counted.

### Reminders
- queue carries exact generation and scheduled occurrence;
- same due occurrence polled twice creates one operation;
- revoke/close wins before send-intent commit → no Telegram send;
- send-intent wins before revoke → behavior follows approved D-06 policy;
- task completed/rescheduled/disabled between fetch and claim → no stale send;
- Telegram timeout → UNKNOWN, no blind duplicate;
- stale lease cannot advance reminder schedule;
- generation changes after send → no result is written into new generation;
- task/daily reminder parity across SQLite and PostgreSQL.

### Cross-cutting
- no HTTP inside UoW;
- operation and audit atomicity;
- provider response/result and local accounting reconciliation;
- restore replay precedes all data-bearing workers;
- no prompt, financial answer, Telegram ID or charge ID in generic journal/audit/logs.

## 8. Blockers and non-changes

- D-01/D-02/D-03/D-05/D-06/D-07/D-08/D-09/D-10 remain unresolved as recorded in G9; G18 particularly depends on D-02 key custody, D-03 consent evidence, D-05 AI in-flight policy, D-06 reminder unknown-send policy and D-07 legacy mapping/quarantine.
- No handler, provider adapter, worker, schema, DB or runtime code was changed in G18.
- No runtime tests, GitHub Actions, provider API, Telegram API, DB, Neon, Infrlo, production, secrets, deployment or payment settings were touched.

## 9. Next slice

G19: source-based integration design for generation-aware diagnosis/profile, plans/tasks/calendar and paid expense/debt/savings flows. Then consolidate all package maps into one implementation sequence with explicit migration dependencies. No runtime tests/Actions until authorized.

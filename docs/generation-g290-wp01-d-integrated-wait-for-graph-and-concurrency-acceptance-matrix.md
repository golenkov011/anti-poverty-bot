# G290 — WP01-D: integrated wait-for graph and concurrency acceptance matrix

Дата: 2026-12-24  
Репозиторий: `golenkov011/anti-poverty-bot`  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `d06bacc570181aae2b5a97e9230f4724d781b08d` (G289 correction)  
Тип работы: documentation-only, static source reconciliation.

## 0. Назначение и ограничения

G290 сводит G287–G289 в единую модель текущих SQL lock edges, legacy transaction boundaries, внешних эффектов и будущих concurrency acceptance criteria. Документ специально разделяет:

- **Observed SQL/source fact** — конкретный SQL statement или вызов в текущем коде;
- **Conditional wait edge** — ожидание возможно только при совпадении идентификатора ресурса и перекрытии транзакций;
- **Conditional deadlock candidate** — цикл потенциально реализуем по текущему порядку SQL, но не воспроизведён;
- **Race / TOCTOU** — отсутствие общей сериализации или атомарной проверки, не обязательно deadlock;
- **Target contract** — утверждённое архитектурное требование, которое текущий runtime ещё не доказывает.

В этом документе нет утверждения, что какой-либо deadlock уже воспроизведён. Ни один тест не запускался. Не выполнялись compile, SQL/Neon операции, Telegram/provider calls, deployment, merge или production changes.

## 1. Baseline и source fingerprints

Все перечисленные исходники повторно прочитаны из ветки G289 HEAD; fingerprints совпадают с фактически полученными blob SHA:

| Файл | Blob SHA | Использование |
|---|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` | SQL writers, transactions, locks |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | AI, admin reconciliation, reminders, payment handlers |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | privacy revoke, account deletion, diagnostic caller |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | entrypoint |
| `app/polling.py` | `7d5a01fedcbc110ea265987812608f8cdf103ac7` | polling lifecycle |

Historical documents reconciled:
- G287: `docs/generation-g287-wp01-d-wait-for-graph-and-lock-cycle-proof-register.md`, SHA `6afd3bf05dc2db4934d34f9be5450f48c5137e2f`.
- G288: `docs/generation-g288-wp01-d-source-to-edge-traceability-and-current-path-corrections.md`, SHA `8dd105a80d2c13d440b0f6de5c6e44553aec10b3`.
- G289: `docs/generation-g289-wp01-d-full-ai-payment-reminder-writer-and-reconciliation-inventory.md`, corrected SHA `2b3cf17a7cb2cc4e1cdfa3a0ca64f94e4fd42125`.

## 2. Concrete resource map

| Logical resource | Current physical resource / key | Current lock primitive | Important limitation |
|---|---|---|---|
| AI request Rq | `ai_requests.request_id` | PostgreSQL `SELECT ... FOR UPDATE` in settle/fail and reconciliation | Some admin prepare paths lock request; legacy writers do not share a global manager |
| AI confirmation Ac | `ai_request_reconciliation_confirmations.request_id` | PostgreSQL `SELECT ... FOR UPDATE` in reconciliation; UPDATE/DELETE in other paths | Revoke/delete remove rows through subquery; no shared fence |
| AI usage U | `ai_usage(user_id,period)` | PostgreSQL `SELECT ... FOR UPDATE` in reconciliation; UPDATE in settlement | Reservation uses monthly advisory lock; exact advisory key/row relationship is a separate resource |
| AI consent C | `ai_consents.user_id`; privacy consent `privacy_acceptances.user_id` | ordinary SELECT/DELETE/UPSERT, no fence row lock in current caller | Reads are separate from provider dispatch |
| Payment serialization P | `payment_user_locks.user_id` | insert-if-absent + PostgreSQL `SELECT ... FOR UPDATE` | Not acquired by account deletion and some auxiliary intent/review mutations |
| Payment confirmation Pc | `payment_recovery_confirmations.charge_id` | SELECT/UPDATE; PostgreSQL FOR UPDATE in final recovery | prepare/claim/delete boundaries are separate from final entitlement write |
| Subscription S | `subscriptions.user_id` | UPDATE/UPSERT; no consistent explicit FOR UPDATE shown in all writers | Account deletion updates S without P |
| Subscription chain Ch | `telegram_subscription_chains.initial_charge_id` | UPDATE/INSERT; usually inside P-locked payment mutation | Some chain cancellation/provider operations are multi-step |
| Payment inbox Evt | `telegram_payment_events.charge_id` | unique key / conditional UPDATE; payment finalization takes P | Event receive/review can happen outside P; finalization re-reads under P |
| Reminder settings M | `user_reminders.user_id` | UPSERT/UPDATE; no claim lease | `set_reminders(False)` is an UPSERT, not a pure disable-if-present |
| Task T | `action_tasks(task_id,user_id)` | UPDATE with status/due_at CAS predicates; no common row lock protocol | task functions use legacy get_db transactions |
| Task reminder Rt | `task_reminders.task_id` | UPDATE/UPSERT; no occurrence lease in active worker | worker reads then sends, then advances |
| Generation G | generation repository contract (no proven mapping in current legacy worker) | target repository/UoW only | G34 decisions and concrete adapter/schema remain open |
| Authorization fence F | approved target UserAuthorizationFence record | no universal runtime wiring proven in legacy paths | approved architecture is not equivalent to current SQL lock |

The logical labels are now tied to known current table/key candidates. This does not yet prove the exact PostgreSQL lock mode acquired by every UPDATE/DELETE under every query plan, nor a globally enforced ordering.

## 3. Integrated current wait-for graph

### 3.1 AI admin reconciliation versus privacy revoke/account deletion

Observed SQL order:

**T_reconcile**
1. `SELECT ... FROM ai_requests WHERE request_id=? FOR UPDATE` — locks Rq.
2. `SELECT ... FROM ai_request_reconciliation_confirmations WHERE request_id=? FOR UPDATE` — locks Ac.
3. `SELECT ... FROM ai_usage WHERE user_id=? AND period=? FOR UPDATE` — locks U.
4. Updates U, Rq, Ac and commits.

Source: `commercial_storage.py:3131-3205`.

**T_revoke / T_delete**
1. Delete Ac rows for request IDs selected from ai_requests for the user.
2. Delete U rows.
3. Delete Rq rows.
4. Commit.

Source: `commercial_storage.py:3432-3482`.

Potential graph for the same request/confirmation/usage keys:

`T_reconcile holds Rq; waits Ac held by T_delete`  
`T_delete holds Ac; later waits Rq held by T_reconcile`

Graph: `T_reconcile → T_delete → T_reconcile`.

The U resource may add another wait edge, but the minimal candidate cycle already exists at Rq/Ac if DELETE acquires the matching confirmation row before the later request-row delete and both transactions overlap. The exact DELETE execution/lock timing must be confirmed on the supported PostgreSQL version. Therefore this is a **source-supported conditional deadlock candidate**, not a proven deadlock.

**Additional prepare path:** `prepare_ai_request_reconciliation` locks Rq first and then upserts Ac. It must be included in the same Rq/Ac contention matrix, even though its transaction is shorter.

**Required invariant:** all reconciliation and deletion/revoke operations that touch the same request graph must use one enforced order or a fence/ownership protocol that prevents overlap. Merely changing the order in one function is insufficient if another legacy writer remains.

### 3.2 AI settlement versus privacy revoke/account deletion

**T_settle**
- locks Rq using `FOR UPDATE`;
- updates U;
- updates Rq;
- commits.

**T_delete/T_revoke**
- deletes Ac, then U, then Rq.

Potential graph: settlement holds Rq and waits on U held by deletion; deletion later waits on Rq. This remains a **conditional candidate** and overlaps the G288 finding. It must not be collapsed into the Rq/Ac reconciliation cycle: both share the same family of rows but have different edge sequences and test schedules.

### 3.3 Payment activation/recovery/refund versus account deletion

**T_payment**
- acquires P (`payment_user_locks.user_id` FOR UPDATE);
- validates and updates payment intent/payment/subscription/chain/event rows;
- commits.

**T_delete**
- deletes payment intents and payment recovery confirmations;
- updates S (`subscriptions.user_id`);
- does not acquire P.

This is a confirmed **serialization coverage gap / state race**, not a deadlock cycle by itself. T_delete does not request P, so the simple P↔S inversion cycle is not present in the observed path. A race can still produce outcomes such as deletion cancelling a just-activated subscription, payment recovery losing its confirmation, or a stale handler reporting a result inconsistent with the final subscription state. The exact outcome depends on statement ordering and constraints.

**Payment recovery subcase:** final recovery reads a confirmation, then acquires P, then re-reads the confirmation FOR UPDATE. Account deletion can delete that confirmation without P. This should fail closed if the re-read sees no confirmation, but the entire admin workflow is not serialized by P. No cycle is established unless a separate deletion statement waits on a resource held by recovery in reverse order; current reviewed delete path does not request P.

**Payment event subcase:** event receive uses the unique charge key; finalization acquires P and re-reads the event. This is stronger than an unlocked check-then-write, but event receive/review status updates do not all use P. Their intended precedence must be tested with activation/refund/reconciliation.

### 3.4 Reminder dispatch versus revoke/disable/task mutation

**T_worker**
1. materializes due-user/task lists;
2. separately checks privacy consent, subscription and due state;
3. calls Telegram `send_message`;
4. advances reminder schedule.

No claim row, shared F check, or ExternalOperation marker is present in this active legacy path.

**T_revoke**
- deletes user/task reminder rows as part of a transaction.

**T_worker stale-list edge**
- if the worker has already fetched a due user ID and privacy revoke deletes `user_reminders`, the worker may subsequently observe missing consent and call `set_reminders(user_id, False)`;
- `set_reminders` performs INSERT ... ON CONFLICT, so it can recreate the deleted settings row with enabled=0.

This is a **deletion-resurrection race**, not a deadlock. It does not itself authorize a send, but it violates the expectation that deletion leaves no user_reminders row.

**Send TOCTOU**
- revoke/disable/task completion/reschedule may commit after the worker's last eligibility check but before Telegram send.
- This is a **provider-effect authorization race**. It is not fixed by advancing the reminder after send or by adding only a ReminderOccurrence claim.

**Required invariant:** fence/version, consent, entitlement, task state/revision, occurrence revision and ExternalOperation marker must be checked/written atomically in one UoW before Telegram I/O, per O246-04/O246-05 and O282-03/O282-04. After marker commit, uncertain send must reconcile; it must not blindly retry.

### 3.5 Task mutation versus generation lifecycle

Current legacy task methods mutate T and Rt in separate statements within get_db transactions. Generation repository remains a separate contract; no source evidence establishes that current legacy task writers and generation lifecycle share a concrete G row/session. Therefore a G↔T deadlock is **not source-confirmed**. Keep it as an architecture/composition proof obligation, not a present-day deadlock claim.

## 4. Consolidated classification

| Workflow pair | Current finding | Deadlock? | Main acceptance criterion |
|---|---|---|---|
| AI reconciliation ↔ revoke/delete | Rq→Ac→U versus Ac→U→Rq | Conditional candidate | deterministic common lock order or proven non-overlap; two-session reproduction attempt |
| AI settle ↔ revoke/delete | Rq→U versus U→Rq | Conditional candidate | same; assert terminal request and usage aggregate remain consistent |
| Payment activation/recovery/refund ↔ delete | P-locked writers vs delete without P | Race / serialization gap | delete and payment transition have one approved precedence; final state deterministic |
| Reminder worker ↔ revoke | check→send vs revoke/delete | TOCTOU + row resurrection | no send marker after fence close; no row recreation after delete |
| Reminder worker ↔ task complete/reschedule | stale task snapshot→send | TOCTOU | task revision/state and occurrence revision validated atomically with marker |
| Task mutation ↔ generation lifecycle | separate contracts; shared lock map absent | Unproven | G/T mapping, common session, deterministic order after G34 |
| Payment refund ↔ subscription cancellation | provider cancellation, refund_pending, provider refund, local finalization are split | external-effect uncertainty | one ExternalOperation identity/lease; no duplicate effect; reconciliation is idempotent |

## 5. Concurrency acceptance matrix — future tests, not executed

These are test specifications only. They are **not authorization to create or run tests**. Each case requires separate explicit approval for test authoring/execution and a working isolated PostgreSQL test environment. No production DB or Telegram bot may be used.

| ID | Two-session schedule / injected pause | Required invariant / assertion | Evidence expected |
|---|---|---|---|
| G290-AI-01 | Session A locks request Rq; Session B begins revoke/delete and reaches Ac deletion; A attempts Ac lock; B proceeds to request deletion | Either the implementation enforces one order and one session waits without a cycle, or the test demonstrates current deadlock candidate | SQLSTATE/deadlock diagnostic, lock wait graph, final row state |
| G290-AI-02 | A locks Rq and Ac in reconciliation; B begins delete of same user's Ac/U/Rq | No partial settlement; request, confirmation and usage either all reach one valid terminal state or deletion wins before reconciliation starts | row snapshots before/after; transaction outcomes |
| G290-AI-03 | A executes _finish_ai_request through Rq lock; B deletes matching U then Rq | no stranded reservation, negative/duplicated usage, or request terminal state without matching aggregate update | request+usage invariants; SQLSTATE |
| G290-AI-04 | prepare reconciliation locks Rq while revoke/delete targets same request | prepare either commits a complete valid confirmation before revoke or fails cleanly; no orphan confirmation for deleted request | anti-orphan query and state assertions |
| G290-PAY-01 | A activates first payment under P; B deletes account and updates S concurrently | one explicit precedence: deletion closes account after payment, or payment is rejected/compensated; no active entitlement survives an acknowledged completed deletion unless policy explicitly says so | final payment/intent/subscription/chain/inbox state |
| G290-PAY-02 | A recovers renewal under P and confirmation lock; B deletes the confirmation/account | recovery re-reads confirmation and fails closed if deletion wins; no subscription extension from missing/stale confirmation | confirmation, payment, subscription, chain state |
| G290-PAY-03 | A reserves refund_pending; pause before Telegram refund; B cancels/changes subscription or deletes account; resume A | one provider effect identity; no blind second refund; local ledger matches provider evidence or remains UNKNOWN/NEEDS_REVIEW | ExternalOperation state + payment/subscription rows |
| G290-PAY-04 | payment event received/reviewed while activation or refund finalizes under P | immutable charge identity is preserved; event cannot be marked processed without exact entitlement/refund evidence | event/payment/intent/chain consistency |
| G290-REM-01 | worker fetches due list; revoke deletes reminder rows; worker resumes before consent check and executes disable path | deletion remains deletion; worker must not upsert a new settings row | no user_reminders/task_reminders rows |
| G290-REM-02 | worker completes final auth check; revoke commits before dispatch marker | no Telegram call may begin | no ExternalOperation marker and no provider call |
| G290-REM-03 | dispatch marker commits; revoke begins before Telegram result is known | operation is preserved as in-flight/unknown and reconciled; no blind resend | fence version, marker, lease and reconciliation state |
| G290-REM-04 | worker reads task due revision; user completes/reschedules task; worker resumes | stale task revision cannot produce a send | task state/revision and absence of dispatch marker |
| G290-TASK-01 | task mutation and generation close target same generation/task | common order/session or non-overlap is proven; no lost task update or stale active generation | generation/task revision and SQL lock evidence |

### 5.1 Test harness requirements

Before any of the above can be meaningful:
- use a disposable PostgreSQL instance matching the supported production major version and transaction isolation;
- use two independently controlled connections and deterministic barriers, not sleep-only timing;
- set lock_timeout/deadlock_timeout only in the isolated test session and capture PostgreSQL diagnostics;
- seed exact matching request/confirmation/usage/payment/subscription/task rows;
- record transaction begin, each lock statement, wait start/end, commit/rollback and SQLSTATE;
- assert both absence of partial writes and correctness of the final business state;
- test SQLite separately for writer serialization/busy behavior; do not treat SQLite results as PostgreSQL deadlock evidence;
- keep provider calls mocked behind an adapter and assert invocation count/order; never call live Telegram/provider APIs;
- avoid asserting a deadlock solely because one session times out. Distinguish lock timeout, statement timeout, serialization failure and PostgreSQL deadlock detection.

## 6. Required invariant set before implementation acceptance

### I-01 — one authorization fence
Every provider-dispatch path and every close/revoke path that can invalidate its authorization uses the same durable per-user fence with monotonic version/block state. Legacy paths that bypass it must be removed, adapted or explicitly quarantined.

### I-02 — one owner per lock
PaymentTransactionCapability is the sole owner of P. ExternalOperation caller-owned methods must not reacquire P. No nested UoW or hidden commit.

### I-03 — one physical transaction for composed checks
Fence, consent, entitlement, task/occurrence revision and ExternalOperation invocation marker share one physical connection/session and transaction. Provider network I/O occurs only after commit.

### I-04 — canonical provider-effect lease
ExternalOperation is the only provider-effect lease/fencing authority. ReminderOccurrence identifies the scheduled occurrence/revision and points to the operation; it is not a second independent lease.

### I-05 — deterministic AI row order and quota policy
AI reconciliation, settlement, revoke and account deletion use one reviewed row order and explicit terminal accounting policy. O203-06 must be decided before final Q/B composition. Legacy aggregate-only writers must not bypass the request lifecycle.

### I-06 — payment close precedence
Account deletion, payment activation, renewal recovery, cancellation and refund share the approved close/payment precedence. Deletion may not mutate S outside the chosen serialization protocol.

### I-07 — no reminder resurrection
A worker handling a stale due list may not recreate a settings/occurrence row after revoke/delete. Disable-if-present and delete semantics must be distinct; stale authorization must fail closed.

### I-08 — task/generation lifecycle
Task and generation writers use a documented shared transaction/lock mapping and version/CAS semantics after G34 lifecycle decisions are resolved.

### I-09 — uncertain external result
Any provider call whose outcome is unknown remains UNKNOWN/NEEDS_REVIEW and is reconciled from complete authoritative evidence. No automatic retry of UNKNOWN.

### I-10 — privacy/retention correctness
Deletion and revoke row set, payment ledger retention, confirmation records, audit data and provider-side history follow approved legal/retention decisions. No indefinite retention is assumed.

## 7. Architecture approvals and unresolved decisions

The following approved decisions remain the target contract and are not changed by G290: O246-01..05; O282-01..05; O203-01..05; G148 Option A; O150-01..08.

G290 does **not** close:
- G34 O1..O5 lifecycle/retry/graph/worker/legacy quarantine decisions;
- O203-06 AI quota and global budget ordering;
- O-113-01..10 legal/retention decisions;
- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10;
- concrete schema/adapter and physical session mapping;
- provider refund/recurring subscription semantics;
- global lock-order proof and runtime concurrency evidence.

No new owner decision is silently inferred. G290 is an analysis/acceptance packet, not an implementation approval.

## 8. WP01-D status

**Status: not closed.**

G290 completes a consolidated source-based classification and a future concurrency acceptance matrix. It does not establish:
- absence of all deadlocks;
- successful PostgreSQL concurrency behavior;
- exact-once Telegram delivery;
- atomic revoke/close dispatch semantics in current runtime;
- payment/delete serialization;
- task/generation lock compatibility.

Closure requires complete source/adapters/schema mapping, resolution of the listed owner decisions, implementation under separately approved scopes, and executed isolated concurrency evidence.

## 9. Next documentation-only step

G291 should create a bounded remediation/dependency sequence that maps each invariant I-01..I-10 to the exact approved work packages, prerequisite owner decisions, schema gates, tests, and rollout gates. It must preserve the no-production/no-live-provider rule and avoid starting implementation until each exact scope is separately approved.

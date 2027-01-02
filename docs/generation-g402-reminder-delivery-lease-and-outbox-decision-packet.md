# G402 — Reminder delivery lease and outbox decision packet

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G349, G399-C, G400 and source snapshot at d34247d6e85cd9234e3e3b6d3f48889da49a5606
Scope: source-derived delivery contract, schema alternatives and owner decision packet. No code, tests, DDL, database access or runtime changes.

## 1. Status

**Status: DESIGN_AND_OWNER_DECISION_PACKET — NOT APPROVED FOR IMPLEMENTATION.**

G402 defines one durable delivery lifecycle for both user-level financial-plan reminders and task-specific reminders. It identifies the additive schema direction and delivery semantics that require explicit owner approval before implementation.

This packet does not reduce or remove reminder functionality. Both reminder types, timezone and interval preferences, paid-access gating, privacy-consent gating, task completion/rescheduling behavior and the existing user-facing commands remain in scope.

## 2. Current source behavior verified

### 2.1 Two reminder sources

The current schema has two source tables:

- `user_reminders`: one row per user, with `enabled`, `next_at`, `updated_at`, `interval_hours`, `timezone_name` and `daily_time`.
- `task_reminders`: one row per task, with `task_id`, `user_id`, `enabled`, `next_at` and `last_sent_at`.

Task reminder candidates are selected only when the task is open and both the task reminder and user-level reminders are enabled. The task message content is fetched separately after current privacy/paid-access authorization.

### 2.2 Current worker sequence

The worker in `commercial.py::reminder_worker` runs in the same process as Telegram polling and wakes every 60 seconds.

For user-level reminders:
1. Read due user IDs using `get_due_reminders()`.
2. Check current paid-follow-up authorization.
3. Re-check that the reminder is due.
4. Call Telegram `send_message`.
5. Advance `next_at`.

For task reminders:
1. Read due task/user identifiers using `get_due_task_reminder_candidates()`.
2. Check current paid-follow-up authorization.
3. Read the task delivery snapshot through the USER_DATA UoW.
4. Call Telegram `send_message`.
5. Advance the task reminder schedule and set `last_sent_at`.

### 2.3 Observed failure windows

The current worker does not persist a delivery claim before sending.

- Two worker processes can read the same due row and both send it.
- A process can crash after Telegram accepts the message but before `advance_reminder` or `advance_task_reminder` commits. The same occurrence can then be sent again.
- A Telegram timeout can mean either that Telegram did not accept the message or that it accepted it but the response was lost.
- User-level reminder handling currently advances the schedule after any exception, including an exception during delivery. This avoids tight retries but can silently skip a reminder after a definite pre-send failure.
- Task reminder handling advances after a send attempt, even if the outcome is ambiguous; if the process crashes before that advance, a duplicate remains possible.
- A database failure while advancing after a successful Telegram send can leave the occurrence eligible for another send.

The existing 24-hour task backoff is a schedule workaround, not a durable delivery state or concurrency lock.

## 3. Product and safety invariants

Any implementation must preserve all of the following:

1. Both reminder types remain available.
2. Current privacy consent and active paid entitlement are rechecked before dispatch.
3. Task content is not fetched before the required authorization checks.
4. Disabled user reminders, disabled task reminders, completed tasks and closed accounts cannot be newly dispatched.
5. The Telegram call occurs outside a database transaction.
6. A delivery occurrence is claimed atomically; two workers cannot own the same occurrence.
7. Only the current lease token and fencing version can finalize an occurrence.
8. A stale worker cannot overwrite a newer claim or schedule.
9. No provider timeout or process crash is interpreted as proof of non-delivery.
10. No automatic replay occurs for an occurrence whose provider outcome is UNKNOWN unless the owner explicitly selects an at-least-once policy.
11. No message body, personal finance details or raw Telegram error text is copied into a delivery ledger unless separately justified and approved.
12. The delivery mechanism must work with SQLite first and have a deliberate PostgreSQL implementation; SQLite locking assumptions are not mechanically copied to PostgreSQL.

## 4. Proposed common delivery lifecycle

Use one logical delivery protocol for both source types, with a source discriminator and source identity. The reminder source tables remain authoritative for user preferences, schedule and task state; the delivery ledger records each individual scheduled occurrence.

### 4.1 Occurrence identity

A delivery occurrence is uniquely identified by:
- source kind: `USER` or `TASK`;
- source ID: user ID for user-level reminders, task ID for task reminders;
- canonical scheduled occurrence timestamp.

A stable unique `delivery_key` is derived from these immutable occurrence fields. Retries of the same occurrence reuse the same key. A later scheduled occurrence gets a different key. The key must not be regenerated per attempt.

The database must enforce uniqueness for the occurrence identity. A read-then-insert check without a unique constraint is not an acceptable claim mechanism.

### 4.2 State model

Proposed states:

| State | Meaning | Automatic action |
|---|---|---|
| `PENDING` | Occurrence recorded, no active owner | Eligible for atomic claim |
| `CLAIMED` | Worker owns a short lease; provider call has not been authorized to start | May be reclaimed after lease expiry, because dispatch has not begun |
| `DISPATCHING` | Final authorization passed; provider call may have begun | Never blindly reclaimed for another send |
| `DELIVERED` | Telegram returned a successful message result and DB finalization committed | Terminal success |
| `FAILED_DEFINITE` | Telegram returned a definitive rejection, or a failure is proven to have occurred before provider dispatch | No automatic retry for permanent rejection; bounded retry only for explicitly classified transient pre-dispatch failure |
| `UNKNOWN` | Provider may have accepted the message, but no reliable result was committed | No automatic resend |
| `NEEDS_REVIEW` | An operator or reconciliation path must resolve the ambiguous occurrence | No automatic resend |
| `CANCELLED` | Occurrence became ineligible before dispatch | Terminal; no send |

The exact status names are proposed. Do not collapse `UNKNOWN` into `FAILED_DEFINITE`.

### 4.3 Dispatch protocol

1. **Materialize occurrence:** In a short transaction, record the due occurrence idempotently from the current source schedule. Preserve the exact scheduled timestamp used for identity.
2. **Claim:** Atomically claim one `PENDING` occurrence, assigning a random lease token, monotonically increasing fencing version, bounded lease expiry and incremented attempt number. Commit.
3. **Authorize and snapshot:** Recheck source eligibility, current privacy consent, active paid entitlement, task-open state where relevant, and obtain the minimal message snapshot. Use the existing Authorization Fence ordering and typed USER_DATA capabilities.
4. **Mark dispatch boundary:** In a short transaction, compare-and-set `CLAIMED -> DISPATCHING` using the exact lease token and fencing version. Recheck that the source is still enabled/current. Commit before the Telegram call.
5. **Call Telegram:** Send outside every database transaction.
6. **Finalize:**
   - confirmed Telegram success -> `DELIVERED` and update the source's next schedule / task `last_sent_at` atomically with the delivery row;
   - definitive Telegram API rejection -> `FAILED_DEFINITE`, with a safe error category only;
   - proven pre-dispatch failure -> return to `PENDING` with bounded backoff or mark permanent failure as appropriate;
   - timeout, connection loss, cancellation or process failure after the dispatch boundary -> `UNKNOWN`; never assume non-delivery.
7. **Recover stale work:**
   - expired `CLAIMED` can return to `PENDING` only if no `DISPATCHING` transition committed;
   - expired `DISPATCHING` becomes `UNKNOWN` or `NEEDS_REVIEW`, not `PENDING`;
   - a stale worker's later completion is rejected unless its lease token and fencing version still match.

The `DISPATCHING` transition is intentionally conservative. A crash immediately after it commits but before the network call may produce a missed reminder. That is the cost of the at-most-once policy proposed below; it prevents blind duplicate sends.

### 4.4 Schedule update atomicity

A confirmed delivery and the schedule advancement must commit in one transaction. If the DB finalization fails after Telegram success, the occurrence remains `DISPATCHING`/unknown and must not be sent again automatically.

The schedule advancement must be calculated from the source's current preferences and the intended occurrence semantics, not from an unbounded retry timestamp. For task reminders, preserve the current interval-based next occurrence and `last_sent_at` behavior unless a separate product decision changes it.

### 4.5 Consent and disable races

The worker must perform the final consent/entitlement/source eligibility check after claiming and immediately before the dispatch boundary. If the user disabled reminders, revoked consent, lost paid entitlement, closed the task or closed the account before the dispatch boundary, mark the occurrence `CANCELLED` and do not call Telegram.

A revocation or disable action that commits after the final authorization/dispatch boundary cannot recall an already in-flight Telegram request. This is the same unavoidable external-call race already documented for AI dispatch. The implementation must preserve the Authorization Fence linearization and must not hold a DB transaction open across Telegram.

## 5. Delivery guarantee decision

Telegram message sending and the application's database cannot be committed atomically. Telegram sendMessage does not provide an idempotency key for this flow. Therefore exactly-once delivery cannot be guaranteed.

Two policies are possible:

### Option A — at-most-once after dispatch boundary (recommended)

- Once `DISPATCHING` is committed, no automatic resend is allowed unless a definitive non-delivery result is received.
- Ambiguous outcomes become `UNKNOWN` / `NEEDS_REVIEW`.
- Avoids duplicate reminders and repeated unsolicited messages.
- A crash between the dispatch marker and the actual Telegram call can cause a missed reminder.

### Option B — at-least-once retry

- Ambiguous outcomes are retried after a delay.
- Improves eventual delivery probability.
- Can send duplicate reminders when Telegram accepted the first message but the response was lost.
- Requires a bounded retry count, backoff and explicit duplicate-tolerance policy.

**G402 recommendation:** Option A for routine financial reminders. A missed reminder is undesirable, but an automatic duplicate can be confusing or spam-like; users can still open the bot and access the plan. This is a product trade-off, not a technical fact, and requires owner confirmation.

A definitive Telegram rejection is different from a timeout: a structured Bot API rejection can be classified as non-delivery; a transport timeout or lost response remains ambiguous.

## 6. Schema direction decision

Two schema directions were evaluated.

### Option S1 — add lease and delivery columns to both source tables

Candidate fields on `user_reminders` and `task_reminders`:
- delivery state;
- lease token and lease expiry;
- fencing version;
- attempt count;
- last delivery error category;
- last delivery result timestamp.

Advantages:
- fewer joins;
- no new ledger table;
- source and worker state live together.

Disadvantages:
- duplicates the same lifecycle fields in two tables;
- mixes user preference/schedule data with transport-attempt history;
- one source row cannot naturally preserve multiple occurrences or a durable history;
- changing intervals, disabling reminders and completing tasks must carefully reconcile in-flight state;
- future channels or notification types would need another copy of the same fields.

### Option S2 — dedicated `reminder_deliveries` ledger/outbox (recommended)

Keep `user_reminders` and `task_reminders` as source-of-truth schedules. Add one dedicated delivery table with:
- stable delivery key and source kind/source ID;
- user ID and canonical scheduled occurrence;
- state;
- lease token, lease expiry and fencing version;
- attempt count;
- safe failure category;
- created/updated/dispatch/delivered timestamps;
- optional bounded message-template version/hash, not message content.

Advantages:
- one delivery lifecycle for both reminder types;
- uniqueness per scheduled occurrence;
- supports audit and investigation of duplicates/missed reminders;
- separates schedule preferences from delivery mechanics;
- supports future channels without changing source tables;
- makes stale-lease recovery explicit.

Disadvantages:
- one additional table and indexes;
- requires a cleanup/retention policy;
- occurrence materialization and source-schedule advancement must be carefully transactional;
- PostgreSQL migration and adapter work are larger than S1.

**G402 recommendation:** S2. It best isolates delivery state from reminder preferences and supports both current reminder streams without duplicating lease logic.

### 6.1 Why not reuse G395 external_operation_notifications

Do not repurpose `external_operation_notifications` as the reminder outbox in this increment.

G395's notification table belongs to ExternalOperation notification delivery and its state/ownership semantics. G399-B found that the current SQLite ExternalOperation adapter does not implement the notification writer/claim/ack methods. Reusing it would couple unrelated lifecycles and create a false impression that the existing adapter already supports it.

Keep the G395 notification table dormant until its own adapter contract is approved and implemented. A future shared low-level delivery primitive may be considered, but it must not merge reminder and ExternalOperation business states.

## 7. Data minimization and retention

The delivery ledger should contain only operational metadata needed to enforce uniqueness, leases, audit and recovery.

Do not store:
- reminder message bodies;
- financial plan details or task titles;
- raw Telegram response payloads;
- bot tokens or credentials;
- full exception strings that may contain personal data.

Store a bounded error category and safe diagnostic code. Retention period, cleanup behavior and whether delivered rows can be compacted are unresolved owner decisions. Do not delete `UNKNOWN` / `NEEDS_REVIEW` rows as ordinary cleanup.

## 8. Required tests before implementation acceptance

1. Two workers racing to claim one occurrence produce exactly one lease owner.
2. Same source occurrence cannot be inserted twice.
3. A later scheduled occurrence receives a different delivery key.
4. Expired `CLAIMED` can be safely reclaimed.
5. Expired `DISPATCHING` becomes `UNKNOWN`, never automatically `PENDING`.
6. Stale lease token/fencing version cannot finalize or advance the schedule.
7. Telegram success and source schedule advancement commit atomically.
8. Telegram success followed by DB finalize failure does not trigger an automatic duplicate.
9. Definitive Telegram rejection is not treated as an ambiguous timeout.
10. Network timeout/lost response becomes `UNKNOWN`.
11. Crash before dispatch boundary can be retried; crash after boundary cannot be blindly retried.
12. User reminder still honors timezone, daily time and interval.
13. Task reminder still honors open task, enabled state, interval and `last_sent_at`.
14. Completed/rescheduled/disabled task cannot be dispatched from stale candidate data.
15. User disabling reminders before dispatch cancels the occurrence.
16. Privacy revoke, paid entitlement loss and account-close fences prevent new dispatch.
17. Consent/entitlement check occurs after claim and before dispatch, with no DB transaction held across Telegram.
18. Both reminder types preserve existing Russian message content and commands unless separately approved.
19. SQLite concurrency and rollback tests.
20. PostgreSQL 17 row-lock, unique-claim, compare-and-set and rollback parity tests before PG use.
21. Unknown and review rows are excluded from automatic cleanup/replay.
22. Worker restart and two-process operation do not produce concurrent duplicate claims.

These are future required tests; none were run or authored by G402.

## 9. Implementation phases after owner decision

1. Approve S1 or S2 and the delivery guarantee (A or B).
2. Approve a retention/cleanup rule for terminal and unresolved rows.
3. Author a versioned schema migration artifact and static schema tests under a separate explicit scope.
4. Implement SQLite repository and typed capability contracts.
5. Implement occurrence materialization, atomic claim, dispatch marker, finalization and recovery.
6. Migrate user-level reminders and task reminders one at a time behind behavior-preserving tests.
7. Add operational visibility for `UNKNOWN` / `NEEDS_REVIEW` and a safe manual resolution workflow.
8. Implement PostgreSQL adapter only after target/namespace/role gates and separate approval.
9. Verify multi-process operation, crash windows, full suite and production readiness before enabling multiple workers.

No step in this list is authorized by this decision packet.

## 10. Owner decisions required

Please confirm the following before G402 implementation:

- **Schema:** S1 (add fields to both existing tables) or S2 (dedicated `reminder_deliveries` ledger/outbox; recommended).
- **Delivery guarantee:** A (at-most-once after dispatch boundary; ambiguous results are not auto-retried; recommended) or B (at-least-once; retry ambiguous results with duplicate risk).
- **Retention:** leave unresolved for a separate decision, or approve a specific retention period after legal/privacy review.

A recommendation is not an approval. No schema direction or delivery policy is assumed until explicitly confirmed.

## 11. Explicit non-actions

No application code changed; no tests authored or executed; no DDL or migration changed; no SQLite/Neon/PostgreSQL connection or data inspection; no database, branch, schema, role or credential created; no worker or outbox implemented; no runtime configuration, Telegram polling or payment flags changed; no merge, PR or deployment.

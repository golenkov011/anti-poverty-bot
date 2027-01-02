# G402-A — Reminder delivery S2 + A implementation and migration plan

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G402 at 8785941d3ddd7e1a3a81370a60226bcbd877cd94
Owner decision: S2 + A confirmed on 2026-12-29
Scope: implementation and migration plan only. No application code, tests, DDL, database access or runtime changes.

## 1. Status and authority boundary

**Status: PLAN_ONLY — OWNER-APPROVED DESIGN DIRECTION; IMPLEMENTATION NOT AUTHORIZED BY THIS DOCUMENT.**

The owner confirmed:
- **S2:** one dedicated `reminder_deliveries` ledger/outbox for user-level and task-level reminder occurrences;
- **A:** at-most-once after the durable `DISPATCHING` boundary. An ambiguous provider outcome must not be automatically resent.

This approval resolves the two G402 design choices. It does not authorize executable SQL/DDL, schema migration artifacts, application code, tests, database or Neon inspection, migration execution, runtime configuration, worker activation, merge, PR or deployment. Each implementation slice must have its own explicit scope approval.

Retention remains unresolved. In particular, no cleanup may remove `UNKNOWN` or `NEEDS_REVIEW` records. A terminal-row retention period must be decided separately after legal/privacy review.

## 2. Goals and preserved product behavior

Implement one durable delivery lifecycle for both existing reminder streams without reducing functionality:

1. User-level financial-plan reminders continue to honor enabled state, interval, timezone and daily-time preferences.
2. Task reminders continue to honor task ownership, open/completed state, task reminder enabled state, user-level reminder enabled state, interval and `last_sent_at` semantics.
3. Existing paid-follow-up authorization and privacy-consent requirements remain mandatory.
4. Existing Russian message content, user commands and preference controls remain unchanged unless separately approved.
5. Telegram calls remain outside database transactions.
6. Both SQLite and PostgreSQL 17 must eventually have deliberate, behaviorally equivalent implementations. SQLite assumptions must not be mechanically copied into PostgreSQL SQL or locking.

The ledger is operational delivery state, not a replacement for `user_reminders` or `task_reminders`. Those source tables remain authoritative for preferences and schedules.

## 3. Approved delivery semantics

### 3.1 Occurrence identity

One occurrence is defined by:
- source kind: `USER` or `TASK`;
- source identity: user ID for a user reminder, task ID for a task reminder;
- the exact canonical scheduled occurrence timestamp.

A deterministic `delivery_key` is derived from these immutable fields. The same occurrence always reuses the same key; a later scheduled occurrence has a different key. The database unique constraint, not a read-before-insert check, is the final duplicate-occurrence fence.

Do not derive identity from message text, attempt number, current wall-clock time at retry, or mutable reminder preferences.

### 3.2 State transitions

The implementation must preserve the G402 state model:

- `PENDING -> CLAIMED`: atomic claim assigns a fresh lease token, incremented fencing version, expiry and attempt number.
- `CLAIMED -> PENDING`: allowed only for a proven pre-dispatch failure or safe expiry before the dispatch boundary.
- `CLAIMED -> CANCELLED`: source becomes ineligible before dispatch.
- `CLAIMED -> DISPATCHING`: compare-and-set with exact lease token and fencing version, after final authorization; this transition commits before the Telegram call.
- `DISPATCHING -> DELIVERED`: Telegram success is confirmed and delivery state plus source schedule advancement commit atomically.
- `DISPATCHING -> FAILED_DEFINITE`: a structured provider response proves non-delivery.
- `DISPATCHING -> UNKNOWN`: timeout, connection loss, cancellation, process crash or database finalization failure leaves provider acceptance uncertain.
- `UNKNOWN -> NEEDS_REVIEW`: explicit review escalation; never automatic replay.
- Stale workers cannot finalize any state or advance a schedule after losing their lease/fencing version.

An expired `CLAIMED` row may be reclaimed only after proving that no `DISPATCHING` transition committed. An expired `DISPATCHING` row is moved to `UNKNOWN`/review, never back to `PENDING`.

### 3.3 At-most-once boundary

After `DISPATCHING` commits, the system must not automatically call Telegram again for that occurrence unless a definitive non-delivery result is available and the state machine explicitly permits a retry. Ambiguous outcomes are not retryable.

This deliberately accepts a possible missed reminder if the process crashes after committing `DISPATCHING` but before the network call. Exactly-once delivery is not claimed or promised.

## 4. Logical ledger data contract

The migration design must provide, at minimum, the following logical data. Exact SQL types, constraint names, index definitions, foreign-key choices and timestamp representation must be pinned in a separate migration artifact after the current schema is inspected under an approved scope.

| Logical field | Purpose |
|---|---|
| delivery ID | Stable internal row identity |
| delivery key | Deterministic identity of one scheduled occurrence; unique |
| source kind | `USER` or `TASK` |
| source ID | User or task that owns the occurrence |
| user ID | Authorization, ownership and operational lookup |
| scheduled occurrence | Canonical timestamp used in occurrence identity |
| state | State-machine value |
| lease token | Unpredictable token for the current claim |
| lease expiry | Bounded claim lease |
| fencing version | Monotonically increasing stale-worker fence |
| attempt count | Number of claims/attempts, bounded by policy |
| safe error category | Bounded enum/code only; no raw exception text |
| created / updated timestamps | Operational audit |
| dispatch-started timestamp | Durable at-most-once boundary |
| delivered timestamp | Confirmed success timestamp |
| template version/hash (optional) | Bounded message-template reference, never message body |

The schema must enforce:
- uniqueness of occurrence identity;
- allowed source kinds and states;
- valid positive/non-negative counters and fencing versions;
- coherent lease fields for claim/dispatch states;
- no raw message body, financial details, task title, Telegram response payload, credential or unrestricted exception text;
- no cascade behavior that could erase unresolved delivery evidence without an explicit reviewed data-lifecycle decision.

Foreign keys to existing source tables are not assumed. Their suitability, deletion behavior and interaction with account close must be verified against actual schema and lifecycle rules before DDL is authored.

## 5. Transaction and worker protocol

### Phase 1 — materialize occurrences

- Read due source schedules using bounded batches.
- Derive the canonical occurrence identity from the source's scheduled timestamp, not from the time the worker happens to run.
- Insert the occurrence idempotently; rely on the unique constraint to resolve competing materializers.
- Do not advance the source schedule merely because an occurrence row was materialized.
- Define how a schedule edit/disable interacts with an already materialized but not dispatched occurrence; the final eligibility check remains authoritative.

### Phase 2 — claim

- Claim one or a bounded batch of `PENDING` rows atomically.
- Assign lease token, expiry, incremented fencing version and attempt count in the same transaction.
- Commit before performing authorization reads or external calls.
- A competing worker must not obtain the same live lease.
- Claim recovery must use compare-and-set conditions, not read-then-write logic.

### Phase 3 — authorize and build minimal message snapshot

- Re-read current source eligibility after claim.
- Recheck privacy consent, active paid entitlement and the relevant Authorization Fence using typed USER_DATA capabilities.
- For task reminders, recheck task ownership/open status and user/task reminder enablement before fetching message details.
- Build only the minimal message snapshot needed for the send.
- If the source is disabled, task closed, account closed, consent revoked or paid entitlement absent before dispatch, transition to `CANCELLED`.
- Do not hold a database transaction open while calling Telegram.

### Phase 4 — commit dispatch boundary

- In a short transaction, compare-and-set `CLAIMED -> DISPATCHING` using the exact lease token and fencing version.
- Revalidate the source and authorization state at the final boundary in the required lock order.
- Commit the dispatch marker before sending.
- If the compare-and-set fails, the worker must not call Telegram.

### Phase 5 — provider call and finalization

- Call Telegram outside the database transaction.
- On confirmed success, finalize `DELIVERED` and advance the corresponding source schedule in one transaction. Task reminders also update `last_sent_at` in that same transaction.
- On a structured definitive Bot API rejection, record `FAILED_DEFINITE` with a safe bounded category.
- On timeout, transport loss, cancellation, process crash or a failed/unknown DB commit after provider success, preserve the ambiguous state as `UNKNOWN`/review. Do not retry automatically.
- If a provider result is known successful but the DB finalization cannot be confirmed, do not repeat the Telegram call. Recovery must reconcile database state only; it must not infer that the message was not sent.

### Phase 6 — recovery and operations

- A recovery worker may reclaim expired `CLAIMED` rows only when the dispatch marker is absent.
- Expired `DISPATCHING` rows are moved to `UNKNOWN` or `NEEDS_REVIEW`.
- Manual resolution must record the operator decision and evidence category; it must not fabricate a provider success or non-delivery proof.
- `UNKNOWN` and `NEEDS_REVIEW` are excluded from automatic resend and ordinary cleanup.
- Operational views must show counts/age by state and safe identifiers, not personal finance content.

## 6. Implementation work packages and gates

| Work package | Deliverable | Required gate |
|---|---|---|
| WP1 — source/schema inspection | Exact current SQLite table definitions, indexes, callers, account-close behavior and migration conventions | Read-only source inspection only |
| WP2 — schema artifact | Versioned SQLite migration and static structural tests for `reminder_deliveries` | Separate explicit approval for DDL/migration authoring |
| WP3 — SQLite repository contract | Typed capability/interface, state transition rules, transaction ownership and compare-and-set semantics | Separate implementation approval |
| WP4 — SQLite adapter | Atomic materialization, claim, dispatch marker, finalization, recovery and rollback handling | Separate implementation approval |
| WP5 — worker integration | Migrate user reminders, then task reminders, preserving messages and preferences | Separate implementation approval per integration slice |
| WP6 — concurrency/crash tests | Two-worker race, process-crash windows, ambiguous provider outcomes, stale leases, schedule atomicity and privacy/paid-access fences | Tests must be authored and executed when test execution is available |
| WP7 — PostgreSQL 17 design/adapter | PG-specific transaction, row-lock and compare-and-set implementation | Blocked by G397 target/namespace/role gates and separate approval |
| WP8 — operational review | Safe UNKNOWN/NEEDS_REVIEW inspection and manual resolution procedure | Separate owner review; no automatic replay |
| WP9 — rollout | Controlled single-worker rollout, observation, then multi-worker eligibility only after parity evidence | Separate production approval |

No WP is implemented by this planning document.

## 7. Required verification matrix

Before accepting the SQLite implementation:
1. Concurrent materializers create one occurrence.
2. Two workers racing to claim an occurrence yield exactly one lease owner.
3. A stale token or fencing version cannot finalize or advance schedules.
4. Expired `CLAIMED` is safely reclaimable; expired `DISPATCHING` is not.
5. Telegram success and schedule advancement are atomic.
6. A crash or DB failure after the dispatch boundary never causes automatic resend.
7. Definitive provider rejection is distinguished from timeout/transport ambiguity.
8. User reminders preserve timezone, daily time and interval semantics.
9. Task reminders preserve task-open, enabled, interval and `last_sent_at` semantics.
10. Disable, privacy revoke, paid-access loss and account-close fences prevent new dispatch before the boundary.
11. Existing Russian copy, commands and user settings remain behaviorally unchanged.
12. Restart and multi-process tests prove lease fencing and no concurrent duplicate claim.
13. UNKNOWN/NEEDS_REVIEW cannot be selected by automatic replay or cleanup.

Before enabling PostgreSQL:
- repeat concurrency, rollback and stale-worker tests on PostgreSQL 17;
- prove same-user Authorization Fence lock ordering;
- prove row-lock/unique-claim behavior with two independent connections;
- prove no external call occurs inside a transaction;
- pass the separately approved schema structural and security readiness checks.

Tests listed here are requirements, not claims that tests have been authored or run.

## 8. Retention and deletion decision remains open

The owner approved S2 + A but did not choose a retention period. Therefore:
- retain `UNKNOWN` and `NEEDS_REVIEW` until explicit resolution and a separately approved retention rule;
- do not cascade-delete unresolved delivery rows on task/user/source deletion;
- do not implement a cleanup job in the initial delivery slice;
- preserve only the minimum metadata required for operational evidence;
- bring terminal-row retention, anonymization and account-close interaction back as a separate owner decision after legal/privacy review.

This is intentionally conservative and avoids silently inventing a retention period or deleting evidence.

## 9. Explicitly out of scope

This plan does not authorize:
- executable SQL, DDL, migrations or manifest/checksum changes;
- SQLite or PostgreSQL adapter implementation;
- test authoring or execution;
- database/Neon inspection, connection, schema creation, migration execution or data changes;
- reminder worker, polling, Telegram token or production configuration changes;
- payment flags, billing, terms, privacy text or legal representations;
- merge, PR, deployment or production activation.

It also does not authorize reuse of G395 `external_operation_notifications`; that table remains a separate ExternalOperation concern.

## 10. Completion criteria for the planning stage

G402-A is complete when:
- the owner-approved S2 + A choices are recorded;
- occurrence identity and state transitions are explicit;
- the transaction/dispatch boundary and failure handling are explicit;
- both reminder streams and their existing product behavior are preserved;
- SQLite-first and PostgreSQL 17 parity gates are sequenced;
- retention remains visibly unresolved rather than guessed;
- all implementation and production actions remain behind separate approvals.

**Result:** the approved architecture is ready to be decomposed into separately authorized implementation slices. No code or database behavior has changed.

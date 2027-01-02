# G469 — Approved reminder occurrence + ExternalOperation contract

Date: 2026-12-29
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 80b77f460b2e105b1d60330ec8dd959bf5b5c199
Status: OWNER-APPROVED ARCHITECTURE RECONCILIATION; documentation-only contract.
Owner confirmation: 2026-12-29 — retain S2 reminder_deliveries occurrence/outbox table; ExternalOperation is the sole owner of provider dispatch lease, RUNNING boundary, Telegram outcome and recovery.
Supersedes: conflicting provider-attempt ownership fields/state transitions in G402/G402-A and the independent ReminderLease/ReminderDeliveryState ownership in reminder_repository.py. It does not discard S2 or A.
Related: G248/G251 (O246-02/03/04/05), G402/G402-A, G463, G468.
Scope: freeze the approved logical ownership contract and implementation sequence. No application source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

## 1. Decision

The owner has explicitly approved this reconciliation:

1. Keep one dedicated `reminder_deliveries` table for durable reminder occurrence identity and schedule/outbox projection.
2. Keep one canonical `ExternalOperation` for each occurrence that reaches provider dispatch preparation.
3. `ExternalOperation` alone owns the provider-effect lifecycle:
   - provider lease token, expiry and fencing version;
   - CLAIMED and RUNNING transitions;
   - durable provider invocation boundary;
   - terminal/uncertain result (SUCCEEDED, RETRYABLE_FAILURE, UNKNOWN, NEEDS_REVIEW, CANCELLED);
   - provider evidence, audit and recovery authority.
4. `reminder_deliveries` does not own a competing send attempt, lease, fencing version, DISPATCHING marker, Telegram result, UNKNOWN state or retry/recovery state.
5. The G402-A at-most-once boundary is the commit of the linked ExternalOperation's RUNNING transition. The old reminder-domain word DISPATCHING is a description of that same commit, not a second write.
6. Telegram network I/O remains outside database transactions.

This is an approved architecture decision, not approval to create DDL, migrations, source code, tests, inspect/change a database, activate a worker, merge or deploy. Those execution permissions remain separate.

## 2. Ownership map

| Concern | Sole owner | Allowed representation |
|---|---|---|
| One scheduled reminder occurrence | reminder_deliveries | Stable occurrence ID, delivery_key, source identity, scheduled_at |
| User/task schedule revision | Source schedule + occurrence snapshot | schedule_revision; task_revision for task reminders |
| Occurrence eligibility | Reminder occurrence service / source rows | ACTIVE, SUPERSEDED or CANCELLED occurrence-domain state |
| Link to provider effect | reminder_deliveries | One nullable-then-immutable external_operation_id |
| Provider-effect identity | ExternalOperation | Canonical operation identity/fingerprint; no raw sensitive payload |
| Provider claim/lease | ExternalOperation | lease token, owner, expiry and fencing version |
| At-most-once invocation boundary | ExternalOperation | RUNNING transition committed before Telegram call |
| Telegram outcome | ExternalOperation | SUCCEEDED, definitive RETRYABLE_FAILURE, UNKNOWN or NEEDS_REVIEW |
| Provider evidence and audit | ExternalOperation | Minimal typed evidence and append-only operation audit |
| Retry/recovery decision | ExternalOperation coordinator | Exact state/fencing proof; never inferred from occurrence row |
| Schedule advancement | Source schedule rows, in the same finalization UoW | Advance only the exact expected schedule revision after confirmed success |

A value may be copied into an in-memory authorization DTO to bind a call to its operation lease. Such a copy does not make the reminder row a second lease owner and must not become a second persistent state machine.

## 3. reminder_deliveries logical contract

### 3.1 Fields retained

The occurrence/outbox row may persist only the occurrence and schedule projection fields needed to identify and materialize one reminder:

- stable internal occurrence ID;
- deterministic unique delivery_key;
- source_kind: USER or TASK;
- source_id: user ID or task ID;
- user_id for ownership/fence lookup;
- canonical scheduled_at;
- schedule_revision;
- task_revision for TASK occurrences;
- external_operation_id, nullable until the operation is prepared, then immutable;
- occurrence_state limited to ACTIVE, SUPERSEDED or CANCELLED;
- created_at and updated_at;
- optional bounded template version/hash, never message body.

The exact physical schema, column types, indexes, constraints and FK behavior are not approved here.

### 3.2 Fields explicitly not owned here

Do not persist these as reminder_deliveries authorities:

- lease_token, lease_owner or lease_expires_at;
- provider fencing_version;
- provider attempt_count or retry_count;
- dispatch_started_at / DISPATCHING;
- delivered_at or Telegram message receipt;
- FAILED_DEFINITE, UNKNOWN, NEEDS_REVIEW or provider retry state;
- raw Telegram request/response, message body, financial profile, task title or exception text.

If an operations screen needs to show delivery status, read it from the linked ExternalOperation. Do not write a mirrored status into reminder_deliveries.

### 3.3 Occurrence identity

`delivery_key` is deterministic over immutable occurrence identity:
- source kind;
- source identity;
- canonical scheduled_at;
- schedule_revision;
- task_revision when source kind is TASK.

The same schedule revision and timestamp always resolve to the same occurrence. A changed schedule revision creates a new occurrence. Do not derive identity from message text, attempt count, worker time or mutable user preferences.

The unique constraint is the final idempotency guard; a read-before-insert check is not sufficient.

## 4. ExternalOperation contract

- Use the existing ExternalOperation aggregate and coordinator; do not create a second reminder delivery journal for provider effects.
- A single operation is linked to exactly one reminder occurrence.
- Operation type must be a fixed, bounded reminder-send operation kind; no prompt, task title, message body, raw Telegram response or user financial data in identity/fingerprint.
- The provider is Telegram.
- The operation's user scope must match the occurrence's user_id.
- Operation creation, claim, RUNNING and finalization must use a caller-owned composed UoW.
- The reminder worker may not use standalone coordinator wrappers that open an unrelated transaction.
- No raw Telegram response payload or credentials are persisted. Store only the minimum typed success evidence needed by the product and operational reconciliation.

### 4.1 Domain and UoW constraint

The existing coordinator currently routes a user-scoped OPERATIONAL operation through product-generation context. Reminder dispatch is user-fenced but does not inherently have a product generation ID.

Therefore:
- do not fabricate a generation_id to fit the existing scoped OPERATIONAL route;
- do not misuse PAYMENT domain;
- do not add a new ExternalOperation domain enum merely to bypass lock composition;
- design a narrow reminder-dispatch composed UoW/capability that acquires and validates the Authorization Fence first, then exposes the exact occurrence and ExternalOperation capabilities in the same transaction;
- adapt the existing coordinator's typed in-transaction path to accept this legitimate fence-first reminder scope, or provide the smallest equivalent typed extension;
- retain one ExternalOperation aggregate, one lease and one provider outcome state machine.

The exact interface names and concrete SQLite adapter are implementation work, not additional owner decisions. The implementation must prove fence-first ordering rather than rely on a caller comment.

## 5. Authorization and transaction protocol

### Phase A — materialize

1. Read bounded due source schedules.
2. Build immutable occurrence identity using the exact scheduled timestamp and source revision.
3. Insert-or-resolve the occurrence using its unique delivery_key.
4. Do not advance the source schedule during materialization.
5. Do not create a provider operation until the occurrence is claimed for a real dispatch path.

### Phase B — prepare/claim the provider operation

Within one write UoW:
1. Acquire Authorization Fence first; fail closed if missing or blocked.
2. Lock the exact reminder occurrence.
3. Verify current source schedule_revision and task_revision.
4. Recheck reminder opt-in, current privacy consent, paid entitlement and source eligibility.
5. If no longer eligible, mark the occurrence CANCELLED and commit without creating or dispatching an operation.
6. Resolve/create exactly one ExternalOperation for this occurrence.
7. Claim the operation through ExternalOperation coordinator and obtain its sole lease/fencing token.
8. Persist the immutable external_operation_id link on the occurrence.
9. Commit.

The exact row-lock sequence must be reconciled with G463/G215's complete wait-for graph before adapter code. The required precedence is Authorization Fence before occurrence, operation and source-schedule locks.

### Phase C — final authorization and RUNNING boundary

Within a short write UoW:
1. Acquire Authorization Fence first and recheck current consent/lifecycle.
2. Lock the occurrence and exact source rows.
3. Verify occurrence ID, schedule_revision and task_revision still match.
4. Verify the linked ExternalOperation ID, CLAIMED status, lease token and fencing version.
5. Verify the lease is current and the operation has no prior RUNNING boundary.
6. Atomically mark the ExternalOperation RUNNING and persist any minimal dispatch authorization needed by the worker.
7. Commit before calling Telegram.

The commit of RUNNING is the only DISPATCHING/at-most-once boundary. If the fence, source revision, operation state or lease check fails, the worker must not call Telegram.

### Phase D — Telegram call

- Call Telegram outside all DB transactions and locks.
- A successful response yields a typed success receipt.
- A structured response proving non-delivery may yield a definitive retryable failure according to the ExternalOperation transition rules.
- Timeout, transport loss, process cancellation/crash or uncertain provider acceptance yields UNKNOWN.
- Never repeat the Telegram call merely because local finalization failed or the worker restarted.

### Phase E — finalization

Within a new write UoW:
1. Acquire Authorization Fence first. For an already-started operation, this is evidence completion, not new dispatch authorization.
2. Lock the exact occurrence, linked ExternalOperation and expected source schedule revision in the approved order.
3. Verify operation ID, lease/fencing version and typed provider result.
4. Transition ExternalOperation exactly once.
5. On confirmed success, update the exact occurrence projection if required and advance the exact source schedule revision atomically.
6. On UNKNOWN, preserve the operation evidence and do not advance the schedule as if delivered.
7. A stale worker cannot finalize or advance a newer schedule.

A blocked lifecycle fence may permit only exact evidence-only completion of a previously committed RUNNING operation under the approved lifecycle contract. It never permits a new send, a new operation, consent restoration or entitlement mutation.

## 6. State semantics after reconciliation

### Occurrence state

- ACTIVE: occurrence remains valid for its captured schedule revision; it may be materialized or linked to an operation.
- SUPERSEDED: source schedule revision changed; no new dispatch may start for this occurrence.
- CANCELLED: source was disabled, task closed, user opted out, consent/entitlement gate failed before RUNNING, or owner-approved lifecycle policy cancelled the occurrence.

Occurrence state never means Telegram was sent or not sent.

### ExternalOperation state

- PREPARED / CLAIMED: operation exists but no provider call may have started.
- RUNNING: durable boundary committed; provider call may have started. No blind resend.
- SUCCEEDED: provider success confirmed; exact schedule advancement can commit.
- RETRYABLE_FAILURE: typed evidence proves non-delivery; retry only through the ExternalOperation state machine and same occurrence/operation identity, subject to explicit retry policy.
- UNKNOWN: provider may have accepted the send; no automatic retry.
- NEEDS_REVIEW: exact operator reconciliation is required; no automatic retry.
- CANCELLED: operation was safely cancelled before RUNNING.

An expired CLAIMED operation may be released/reclaimed only with the ExternalOperation's proof that the provider invocation did not start. An expired RUNNING operation becomes UNKNOWN/review, never back to a reminder-owned PENDING state.

## 7. Contract changes required before worker implementation

The current reminder_repository.py Protocol conflicts with the approved mapping because it defines:
- ReminderLease with its own lease ID, owner, expiry and fence_version;
- ReminderDeliveryAuthorization bound to that separate lease;
- ReminderDeliveryState values CLAIMED, DELIVERED, UNKNOWN and NEEDS_REVIEW;
- repository methods claim_occurrence, mark_delivered, mark_unknown and release_confirmed_unsent.

These are currently pure interfaces, not an active adapter. During implementation they must be replaced with occurrence-only contracts:
- occurrence identity and schedule revision;
- immutable link to ExternalOperation;
- typed final dispatch authorization bound to the ExternalOperation lease and Authorization Fence version;
- occurrence materialization and source-revision cancellation/supersession operations;
- no separate reminder claim/finalize/recovery API.

Do not delete the old Protocol or rewrite tests before the TDD gate is available. The first implementation slice must add tests proving the new contract has no second provider lease/state owner, then migrate callers and tests atomically.

## 8. Implementation slices and acceptance gates

| Slice | Work | Acceptance gate | Separate permission still required |
|---|---|---|---|
| R0 — contract freeze | This G469 contract; reconcile G402-A and ReminderQueueRepository ownership | One occurrence table + one ExternalOperation provider lifecycle; no duplicate lease/status | Completed by this owner confirmation |
| R1 — type contract | Replace independent ReminderLease/ReminderDeliveryState interfaces with occurrence + operation-link DTOs | Types cannot express a second provider lease or outcome authority; focused tests | Source/test implementation approval |
| R2 — UoW composition | Add a reminder-dispatch purpose/capability with fence-first ordering and caller-owned ExternalOperation operations | Tests prove fence is locked before occurrence/operation/source rows; blocked fence fails closed | Source/test implementation approval |
| R3 — schema artifact | Add occurrence-only reminder_deliveries schema with unique delivery_key and external_operation_id link | Structural migration tests; no duplicate lease/result columns | Explicit DDL/migration approval |
| R4 — SQLite adapter | Idempotent materialization, occurrence revision checks, operation link and atomic schedule finalization | Two-worker, stale lease, crash and transaction rollback tests | Source/test implementation approval |
| R5 — user reminder worker | Migrate financial-plan reminders while preserving settings, timezone, interval and Russian copy | End-to-end SQLite tests; no duplicate send after RUNNING | Source/test implementation approval |
| R6 — task reminder worker | Migrate task reminders with ownership/open-state/revision/last_sent_at semantics | End-to-end SQLite tests; stale task revision cannot send or advance | Source/test implementation approval |
| R7 — operations/recovery | Read operation-backed queue state and exact manual review; no automatic UNKNOWN resend | UNKNOWN/NEEDS_REVIEW excluded from automatic dispatch and cleanup | Source/test implementation approval; retention decision separate |
| R8 — PostgreSQL 17 | Independent PG adapter and parity tests | Two independent sessions prove locks, uniqueness, CAS and rollback | Separate PG implementation and DB approval |
| R9 — rollout | Controlled worker activation and observation | SQLite/PG gates, monitoring, rollback and no unresolved unsafe operation | Explicit production approval |

No slice is implemented by this document.

## 9. Required tests

At minimum:
- same source revision and scheduled timestamp produce one occurrence;
- changed schedule_revision produces a distinct occurrence;
- task_revision change supersedes the stale task occurrence;
- two workers materializing one occurrence produce one row;
- two workers cannot claim/start two provider operations for one occurrence;
- occurrence row has no independent lease/fencing/attempt/outcome authority;
- ExternalOperation is the sole lease and provider state authority;
- Authorization Fence is acquired before occurrence, operation and source locks;
- opt-out/revoke/close/task completion/reschedule before RUNNING prevents Telegram call;
- no Telegram call occurs before RUNNING commit;
- timeout/crash after RUNNING becomes UNKNOWN and is never automatically resent;
- definitive non-delivery is distinguishable from timeout;
- confirmed success and exact source schedule advancement are atomic;
- stale worker cannot finalize or advance a newer schedule revision;
- blocked fence after RUNNING allows only exact evidence completion, not another send;
- user reminder timezone, daily time and interval semantics are preserved;
- task reminder ownership, open state, interval and last_sent_at semantics are preserved;
- SQLite two-worker tests pass; PostgreSQL two-session parity passes before PG enablement.

Tests are acceptance criteria only. No tests were authored or run by this document.

## 10. Explicit non-goals and retained gates

- No second reminder-specific provider lease, outbox-attempt journal or recovery engine.
- No new third-party dependency.
- No fabricated product generation ID for reminder dispatch.
- No PAYMENT-domain reuse.
- No exact-once delivery claim.
- No automatic resend after UNKNOWN.
- No raw message body, financial context or Telegram payload in delivery evidence.
- No retention duration guessed; UNKNOWN/NEEDS_REVIEW evidence is not cleaned up by this contract.
- No automatic deletion/cascade of unresolved operations on task/account deletion.
- No changes to user-facing reminder copy or preferences.
- No PostgreSQL enablement until its own adapter and independent-connection proof exist.

Open separate decisions remain: terminal occurrence retention/anonymization, lifecycle treatment of already RUNNING reminders, exact definitive Telegram non-delivery classification, and production rollout. They do not reopen the approved single-owner mapping.

## 11. Non-actions

No application source, tests, SQL, schema or migrations changed. No tests, compile, lint or Actions were run. No SQLite/PostgreSQL/Neon database was opened. No AI provider or Telegram API was called. No production, service, PR, merge or deployment action was performed.

**Conclusion:** the owner-approved S2 table stores one immutable reminder occurrence and its schedule revision; the linked ExternalOperation alone owns the Telegram effect. The single RUNNING commit is the at-most-once boundary. This preserves the dedicated occurrence ledger and eliminates the competing reminder lease/state machine.

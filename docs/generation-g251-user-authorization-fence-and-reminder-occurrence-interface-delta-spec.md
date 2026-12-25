# G251 — UserAuthorizationFence and ReminderOccurrence Interface Delta Specification

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: source-free pure-interface specification; no implementation authorized.

## 1. Purpose and approved basis

G251 translates approved O246-01..05 into a precise candidate interface delta for:
- UserAuthorizationFence;
- ReminderOccurrence schedule revision;
- operational TransactionManager/UoW capability;
- one canonical ExternalOperation lease and RUNNING marker.

This is a contract proposal, not source approval. No method, DTO, Protocol, schema or runtime wiring is changed by this document.

Approved basis:
- O246-01: separate durable per-user fence, monotonic version, dispatch-block state; G34 separate.
- O246-02: one generic ExternalOperation owns provider effect; ReminderOccurrence references it.
- O246-03: one canonical lease/fencing authority.
- O246-04: final authorization and RUNNING marker commit atomically.
- O246-05: close/revoke before marker prevents send; marker first preserves in-flight evidence; no blind retry.

## 2. Design invariants

1. Fence identity is exactly one application user identity; no raw provider secret or personal financial data is stored in the fence.
2. authorization_version is monotonic and never reset/reused when lifecycle generations rotate.
3. dispatch_block_state is a minimal state/flag indicating whether new dispatch is permitted; it is not a duplicate G34 lifecycle state machine.
4. Every successful authorization mutation increments authorization_version in the same transaction as the consent/opt-in/close transition it protects.
5. Every dispatch marker records the exact authorization_version it validated.
6. A version mismatch, blocked state or missing current consent/entitlement rejects dispatch.
7. ReminderOccurrence identity is stable across retries of the same scheduled occurrence; a changed schedule creates a new revision/occurrence.
8. The provider effect's canonical lease/fence is owned by ExternalOperation only. ReminderQueueRepository may expose a read/claim projection but cannot independently authorize a competing provider lease.
9. ExternalOperation RUNNING is durable before Telegram call.
10. No database lock is held during Telegram I/O.
11. An ambiguous Telegram result becomes UNKNOWN and is never automatically resent.
12. Schedule mutation after RUNNING cannot rewrite the already-authorized occurrence; final schedule update uses expected revision CAS.
13. Read-only operations do not mutate the fence.
14. Payment UoW must retain payment-only domain capabilities and gain fence-first composition explicitly; no hidden generation/product lock.
15. SQLite/PostgreSQL adapters must have equivalent observable state transitions.

## 3. Candidate pure DTOs

### 3.1 UserAuthorizationFence

Candidate immutable DTO fields:
- user_id: positive integer / canonical internal user key;
- authorization_version: positive monotonic integer;
- dispatch_blocked: boolean;
- block_reason: enum-like non-sensitive reason code (e.g. PRIVACY_REVOKED, ACCOUNT_CLOSING, ACCOUNT_CLOSED), not free text;
- updated_at: timezone-aware UTC timestamp;
- row_version: positive CAS version, if distinct from authorization_version is needed for non-authorization metadata changes.

Do not store consent text, financial answers, chat content, Telegram raw charge IDs, tokens, API keys or secrets in this record.

Open schema decision: whether block_reason belongs in the durable fence or only in the lifecycle/consent domain record. The minimum fence invariant is version + blocked/unblocked state. No retention period is assumed.

### 3.2 AuthorizationFenceSnapshot

Candidate immutable snapshot returned by a read/lock:
- user_id;
- authorization_version;
- dispatch_blocked;
- lifecycle_context (optional opaque UserDataContext/generation identity);
- captured_at.

Snapshot is evidence for one transaction only. It must not be cached and reused after commit for a later dispatch transaction.

### 3.3 ReminderOccurrence

Candidate immutable domain DTO:
- occurrence_id: stable UUID;
- user_id;
- kind: DAILY_OVERVIEW or TASK;
- resource_id: stable user-reminder identity or task_id;
- schedule_revision: positive monotonic integer;
- scheduled_at: timezone-aware UTC instant;
- timezone_name: IANA zone used to derive a local-calendar occurrence where relevant;
- cadence_kind: LOCAL_CALENDAR or ELAPSED_INTERVAL;
- external_operation_id: opaque reference to the canonical generic ExternalOperation;
- task_revision: required for TASK occurrence;
- state: domain projection such as READY, SUPERSEDED, CANCELLED, DELIVERED, UNKNOWN, NEEDS_REVIEW.

The domain projection does not become a second provider-effect journal. Provider attempt/lease/result state remains in ExternalOperation.

### 3.4 ReminderDispatchAuthorization

Candidate immutable evidence:
- occurrence_id;
- schedule_revision;
- user_id;
- authorization_version;
- lifecycle_context identifier/version if applicable;
- external_operation_id;
- operation_fence_token/version;
- authorized_at;
- authorization_expires_at or marker deadline, if needed by lease policy.

The authorization evidence is created only inside the same transaction that persists ExternalOperation RUNNING. It is not a bearer token for an arbitrary later dispatch; the dispatcher may call Telegram only immediately after the transaction commits and only once for that claimed RUNNING attempt.

## 4. Candidate repository contracts

### 4.1 UserAuthorizationFenceRepository

Candidate methods:
- lock_for_update(user_id) -> UserAuthorizationFence
  - Must be the first acquired user-scoped serialization resource in a write/dispatch transaction.
  - Creates missing fence row atomically using a deterministic initial version.
  - SQLite and PostgreSQL semantics must be equivalent.
- get_read_only(user_id) -> UserAuthorizationFence | None
  - Does not acquire a write lock or mutate.
- advance_version(user_id, expected_version, blocked_state, reason_code) -> UserAuthorizationFence
  - Compare-and-set; rowcount must be exactly one.
  - Called in the same transaction as the consent/opt-in/close mutation.
  - A stale expected version fails closed.
- assert_dispatch_allowed(user_id, expected_version) -> UserAuthorizationFence
  - Verifies exact current version and unblocked state under the already-held fence lock.
  - Must not silently acquire the fence after another domain lock.

Do not add an independent method that sends messages or invokes a provider.

### 4.2 ReminderOccurrenceRepository / ReminderQueueRepository

Candidate methods:
- list_due_occurrences(now, limit) -> read-only candidate list.
- get_occurrence_for_update(occurrence_id) -> ReminderOccurrence.
- supersede_occurrence(occurrence_id, expected_revision, reason_code) -> bool.
- authorize_and_mark_running(occurrence_id, expected_revision, lease_token, authorization_snapshot, external_operation_id) -> ReminderDispatchAuthorization.
  - This is a composed application-service/UoW operation, not a repository method allowed to acquire locks in an arbitrary order.
  - It verifies the current fence and occurrence revision, then writes the canonical ExternalOperation RUNNING marker in the same transaction.
- mark_delivered(occurrence_id, expected_revision, external_operation_id, receipt) -> bool.
  - Stores minimal receipt and updates schedule only if expected revision still matches.
- mark_definitive_failure(occurrence_id, expected_revision, external_operation_id, typed_evidence) -> bool.
- mark_unknown(occurrence_id, expected_revision, external_operation_id, reason_code) -> bool.
- reconcile_unknown(external_operation_id, verified_evidence) -> terminal/review result.
  - Delegates provider-effect truth to the generic ExternalOperation verifier/coordinator.
- release_claimed_not_started(external_operation_id, proof) -> bool.
  - Allowed only with durable proof that provider invocation did not begin.
- expire_running_to_unknown(external_operation_id, now) -> bool.
  - Never changes UNKNOWN to READY automatically.

The reminder repository must not create an independent lease owner/token if ExternalOperation already owns the provider-effect lease.

## 5. Candidate operational UoW and TransactionManager delta

Current TransactionManager Protocol exposes payment_unit_of_work and readiness_unit_of_work; the generic ExternalOperation UoW exposes generation/product and payment scope locks. There is no concrete reminder-capable operational manager in the reviewed runtime.

Candidate additional capability:
- operational_unit_of_work(user_id, purpose) -> OperationalUnitOfWork

Candidate OperationalUnitOfWork methods:
- lock_user_authorization_fence(user_id);
- lock_lifecycle_context_if_required(user_context);
- lock_external_operation(operation_identity);
- lock_reminder_occurrence(occurrence_id);
- lock_task_if_required(task_id);
- commit();
- rollback();
- close().

Contract:
- lock_user_authorization_fence must be the first lock acquisition for user-scoped mutation/dispatch.
- The API should preferably expose a composed method that acquires resources in canonical order, rather than allowing callers to arbitrarily call lock methods.
- Payment UoW remains separate and can compose with the fence first, then payment_user_locks and payment-owned rows.
- Readiness UoW remains genuinely read-only.
- No nested UoW and no legacy helper that commits its own connection inside this UoW.
- Provider calls are prohibited inside the UoW.

Open design point: whether OperationalUnitOfWork is one unified capability or a narrow ReminderDispatchUnitOfWork layered on a shared fence-first TransactionManager. Decide after full callsite/lock graph; do not proliferate broad capability objects without need.

## 6. Canonical dispatch use case

Candidate application service sequence:
1. Read-only due scan returns candidate occurrence IDs only.
2. Start operational UoW.
3. Acquire UserAuthorizationFence first.
4. Verify current version, dispatch not blocked, consent, entitlement, opt-in and applicable lifecycle state.
5. Lock and verify occurrence ID + schedule_revision.
6. For task reminders, lock and verify task state/revision and due identity.
7. Prepare/claim or validate canonical ExternalOperation lease/fencing.
8. Persist RUNNING and ReminderDispatchAuthorization in the same commit.
9. Commit and close UoW.
10. Call Telegram once outside transaction.
11. Start a new UoW to persist success/definitive rejection/UNKNOWN using exact operation fence and expected schedule revision.
12. If schedule revision changed after step 8, preserve receipt for the old occurrence but do not update the new schedule.

## 7. Failure and recovery contract

| Failure point | Required result |
|---|---|
| Before fence acquired | No state change; safe to retry read/claim |
| Fence blocked/version mismatch | No RUNNING marker; no Telegram call |
| Consent/entitlement/opt-in/task check fails | No RUNNING marker; occurrence is cancelled/superseded according to domain policy |
| Occurrence revision mismatch | Reject stale worker; no Telegram call |
| Lease/fencing mismatch | Reject stale worker; no Telegram call |
| DB failure before RUNNING commit | No provider call |
| Process crash after RUNNING commit but before Telegram call | Conservative UNKNOWN unless durable pre-invocation proof exists |
| Telegram definitive rejection | Typed definitive failure; retry only under explicit policy/evidence |
| Telegram timeout/connection loss | UNKNOWN; no blind resend |
| Telegram success then DB failure | UNKNOWN/reconciliation; preserve exact operation identity |
| Telegram success and schedule revision changed | Store old receipt; schedule CAS fails; do not overwrite new schedule |
| Reconciliation incomplete | NEEDS_REVIEW; no retry |
| Verified provider non-acceptance | Retry only through a new authorized attempt under policy and canonical operation rules |

## 8. Required acceptance tests (not authorized by this document)

- F251-01: fence row bootstrap is race-safe on SQLite and PostgreSQL.
- F251-02: monotonic authorization_version under concurrent revoke/opt-in/close transitions.
- F251-03: stale version cannot authorize dispatch.
- F251-04: fence is first lock in every approved writer path.
- F251-05: dispatch marker and authorization evidence commit atomically.
- F251-06: no Telegram call occurs before RUNNING commit.
- F251-07: revoke/close wins before marker and prevents send.
- F251-08: RUNNING wins before revoke/close; evidence remains and later occurrences are blocked.
- F251-09: duplicate workers cannot claim same canonical operation.
- F251-10: stale fence/lease token cannot finalize.
- F251-11: task completion/reschedule/archive invalidates old occurrence revision.
- F251-12: schedule CAS cannot overwrite newer schedule after provider return.
- F251-13: ambiguous Telegram result becomes UNKNOWN and never auto-resends.
- F251-14: Telegram success plus local DB failure reconciles without duplicate send.
- F251-15: SQLite/PostgreSQL transition parity and rollback.
- F251-16: two-session PostgreSQL deadlock/race proof.
- F251-17: payment UoW remains payment-scoped and fence-first.
- F251-18: read-only readiness and query capabilities cannot mutate fence or provider operation.

These tests are acceptance requirements only; none were authored or run by G251.

## 9. Unresolved decisions and dependencies

- G34-O1..O5 remain OPEN.
- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10 remain OPEN.
- O-113-01..10 remain OPEN.
- Reminder product decisions R241-D01..D07 remain OPEN.
- Global lock order remains NOT PROVEN.
- Physical schema, bootstrap/backfill, indexes, key rotation and rollback remain unapproved.
- No exact source-file edit list is authorized.

## 10. Non-actions

G251 is documentation-only:
- no source/test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.

## 11. Next safe step

G252 should define the transaction capability and persistence/migration dependency design, explicitly separating pure contract approval from source, schema and test permissions. The exact method signatures in G251 remain proposed until reviewed against the complete current source tree and owner approval of the source change packet.

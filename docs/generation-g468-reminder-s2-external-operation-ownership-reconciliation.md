# G468 — Reminder S2 and ExternalOperation ownership reconciliation

Date: 2026-12-29
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 2ab8065fa6ef32222967c122c2f319c567093757
Status: source-backed architecture conflict audit and recommended reconciliation; documentation-only.
Related: G229, G233, G238–G251, G349, G355, G364–G365, G402/G402-A, G463–G467.
Scope: reconcile owner-approved reminder S2 + A with owner-approved O246-02/O246-03 and the current ReminderQueueRepository contract. No application source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

## 1. Executive conclusion

Two owner-approved design directions currently overlap in a way that cannot be implemented literally without duplicate provider-effect ownership:

- **O246-02/O246-03 (recorded in G248):** one generic ExternalOperation owns Telegram provider-effect identity, claim/fencing, RUNNING marker, terminal outcome and audit evidence. ReminderOccurrence owns schedule identity/revision and references that operation. There is one canonical provider lease/fencing authority; no independent competing reminder and ExternalOperation leases.
- **G402 + G402-A (owner-approved S2 + A on 2026-12-29):** a dedicated reminder_deliveries ledger/outbox for user/task reminder occurrences, with its own lease token, lease expiry, fencing version, attempt count, DISPATCHING/UNKNOWN lifecycle and at-most-once behavior after the dispatch boundary.

If both are implemented as written, the reminder row and ExternalOperation would each own a lease, dispatch marker and terminal/unknown provider outcome. That creates two authorities for one Telegram send, contrary to O246-03 and G251.

The decisions can be reconciled without abandoning S2 or A, but the ownership mapping must be explicit:

**Recommended interpretation:** keep the dedicated S2 reminder_deliveries table as the durable ReminderOccurrence/outbox projection, while ExternalOperation remains the sole owner of the provider-effect lease/fencing, RUNNING marker, Telegram outcome and operation audit. The reminder row stores stable occurrence/schedule identity and a unique reference to the canonical ExternalOperation; it must not create an independent competing provider lease or provider outcome state machine.

Under this mapping, the at-most-once boundary approved in G402-A is the commit of ExternalOperation RUNNING. G402's DISPATCHING is a reminder-domain name for that same commit, not a second independently mutable marker.

This is a recommended reconciliation, not a claim that the current G402-A physical field list already follows it. G402-A must be amended at the design-contract level before schema/adapter implementation.

## 2. Source snapshot

All files were re-read from the active branch at parent `2ab8065fa6ef32222967c122c2f319c567093757`.

| File | Blob SHA | Relevant contract |
|---|---|---|
| G402 | `b0407380a64f8140ed2662224057b3e82f16eff3` | S2 dedicated delivery ledger and A at-most-once after DISPATCHING; proposed independent lease/state fields. |
| G402-A | `ec594d11268aebfe162f9b7f9c293f353fefdbcb` | Owner-approved S2 + A plan; explicitly includes lease token/expiry/fencing/attempt and dispatch state in reminder_deliveries. |
| G248 | `7d48da884beef3f899670356922a090733208a96` | O246-02/03/04/05 approved: ExternalOperation is sole provider-effect owner and canonical lease authority. |
| G251 | `6e5e695e8405143c19ff94ad3aa6e81c6de15fa6` | ReminderOccurrence schedule revision and external_operation_id; reminder repository must not create an independent lease if ExternalOperation owns it. |
| G245 | `224d8f79d32217f6f186aaaf0b4a521c8fe73e16` | Current scoped OPERATIONAL ExternalOperation lock path does not yet compose Authorization Fence; no concrete reminder adapter. |
| reminder_repository.py | `f32e4bdf562262ff705390bd94c5e53ce21717ab` | Pure Protocol/DTO only; ReminderLease and ReminderDeliveryAuthorization currently define a separate lease/fence_version. |
| external_operation.py | `2e05591f9de8f427cd227d22ace19d49e714d3a0` | Current generic operation domain/status model; no concrete reminder domain mapping. |
| external_operation_coordinator.py | `690b3d61d71437d3961c8566cfad4012cf360907` | Current PRODUCT/scoped OPERATIONAL/PAYMENT lock routing; scoped OPERATIONAL requires product generation context. |
| sqlite_user_data_reminder_capability.py | `1a446da07b03eb67ac287b5cc3ff5952cc251a90` | Settings only; fence-first, no occurrence claim or delivery ledger. |
| commercial.py | `378d4abce44ebacb934621e87eede11be000097a` | Active legacy read-check-send-advance worker. |
| commercial_storage.py | `c54f0f7b7cc9a7c509678ff845f08cb102aa1abf` | Legacy due-list/check/advance helpers and source schedule rows. |

## 3. Exact ownership conflict

### 3.1 O246 ownership

G248 records the owner's explicit approval:
- O246-02: ExternalOperation owns provider-effect identity, claim/fencing, RUNNING marker, terminal outcome and audit evidence; ReminderOccurrence owns schedule identity/revision and references the operation.
- O246-03: one canonical lease/fencing authority; no independent competing reminder and ExternalOperation leases.
- O246-04: final authorization and RUNNING marker are committed atomically after checking fence, consent, entitlement, opt-in, task state/revision and exact occurrence identity.
- O246-05: close/revoke before RUNNING prevents send; RUNNING first preserves in-flight evidence; ambiguous sends are never blindly retried.

G251 makes this concrete: ReminderOccurrence has schedule_revision and external_operation_id; provider attempt/lease/result state remains in ExternalOperation. It expressly prohibits a reminder repository from creating an independent lease owner/token when ExternalOperation already owns the provider-effect lease.

### 3.2 S2 + A ownership as written

G402-A preserves S2 as a dedicated reminder_deliveries table and gives it:
- delivery key/source identity/scheduled occurrence;
- state;
- lease token, expiry and fencing version;
- attempt count;
- dispatch-started timestamp;
- delivered timestamp;
- transition CLAIMED → DISPATCHING → DELIVERED/UNKNOWN/NEEDS_REVIEW.

Those fields make reminder_deliveries a second provider-effect lifecycle if ExternalOperation also owns the operation lease and RUNNING/SUCCEEDED/UNKNOWN state.

### 3.3 Existing Protocol has the same unresolved overlap

Current reminder_repository.py defines:
- ReminderLease with lease_id, lease_owner, lease_expires_at and fence_version;
- ReminderDeliveryAuthorization bound to lease_id/fence_version;
- claim_occurrence(), authorize_delivery(), mark_delivered(), mark_unknown() and release_confirmed_unsent().

This is a pure interface only; no concrete adapter or active worker uses it. Its independent ReminderLease must be reconciled with O246-03 before any implementation.

### 3.4 Current runtime is not an implementation of either design

- SQLite reminder capability only reads/updates user preferences under the Authorization Fence.
- No reminder_deliveries table or occurrence adapter is present in the active runtime.
- The active worker reads due rows, checks eligibility, sends Telegram and advances schedules in separate operations.
- No durable ExternalOperation is currently created for reminder sends.
- The current ExternalOperation coordinator cannot safely be reused via scoped OPERATIONAL by inventing a generation_id; that path acquires product context, not a reminder-specific user fence.

## 4. Recommended compatible S2 + A mapping

Keep the dedicated reminder_deliveries table, but make it the durable occurrence/outbox projection, not a second provider-effect journal.

### 4.1 reminder_deliveries / ReminderOccurrence owns

- stable occurrence ID;
- deterministic delivery_key unique across source kind + source ID + canonical scheduled timestamp + schedule revision;
- source kind: USER or TASK;
- source ID and user ID;
- canonical scheduled_at;
- schedule_revision;
- task_revision for TASK occurrences;
- one unique external_operation_id reference once an operation is prepared;
- minimal occurrence/materialization metadata;
- optional domain projection state limited to scheduling/eligibility, such as READY, SUPERSEDED or CANCELLED.

It must not own:
- provider lease token or lease expiry;
- independent fencing version for Telegram dispatch;
- independent attempt/retry authority;
- independent DISPATCHING marker;
- authoritative DELIVERED/FAILED/UNKNOWN provider outcome;
- provider receipt or operation audit that duplicates ExternalOperation.

If a denormalized display status is required for operations, it must be a read-only projection of the referenced ExternalOperation, never a second write authority.

### 4.2 ExternalOperation owns

- canonical Telegram send operation identity;
- provider lease/claim token and fencing version;
- PREPARED/CLAIMED/RUNNING state;
- durable RUNNING invocation marker;
- provider result: SUCCEEDED, definitive failure, UNKNOWN or NEEDS_REVIEW;
- minimal Telegram receipt/evidence;
- operation transition audit;
- stale worker fencing and recovery authority.

The reminder occurrence links to exactly one ExternalOperation for that scheduled occurrence. A later schedule revision creates a new occurrence and new operation identity.

### 4.3 At-most-once mapping

G402-A's DISPATCHING boundary is represented by ExternalOperation RUNNING:
- before RUNNING commit, a claim can be released/reclaimed only with proof that no provider invocation started;
- after RUNNING commit, no automatic resend;
- timeout, crash or uncertain DB finalization becomes ExternalOperation UNKNOWN;
- confirmed Telegram success makes ExternalOperation SUCCEEDED and the occurrence/schedule projection update commits atomically;
- definitive Bot API rejection may be terminal or retryable only under a typed, explicit non-delivery policy;
- the occurrence table cannot independently transition back to READY after operation RUNNING/UNKNOWN.

This preserves S2's dedicated occurrence table and A's at-most-once guarantee while maintaining one provider-effect owner.

## 5. Required transaction and lock sequence

For a reminder occurrence:

1. Materialize occurrence idempotently from the current source schedule. The occurrence unique constraint prevents duplicate materialization.
2. Open one reminder-dispatch UoW.
3. Acquire UserAuthorizationFence first and capture authorization version.
4. Lock the exact ReminderOccurrence row and verify schedule_revision/task_revision.
5. Validate current privacy consent, active paid entitlement, reminder opt-in, task-open state and source schedule.
6. Prepare/claim the one canonical ExternalOperation and its provider lease/fencing version.
7. In the same transaction, persist ExternalOperation RUNNING plus ReminderDispatchAuthorization bound to:
   - user authorization version;
   - occurrence ID and schedule revision;
   - task revision when applicable;
   - external_operation_id;
   - operation lease/fencing token.
8. Commit before Telegram I/O.
9. Send Telegram outside every transaction/lock.
10. In a new UoW, acquire the same first-lock hierarchy and finalize ExternalOperation outcome. For confirmed success, update the occurrence projection and source schedule/last_sent_at atomically with the operation receipt.
11. For ambiguous outcome, set ExternalOperation UNKNOWN; do not advance the schedule as if delivered and do not automatically resend.
12. Recovery inspects ExternalOperation lease/status. It does not create an independent reminder lease or replay authority.

Candidate local order:
`UserAuthorizationFence → ReminderOccurrence → ExternalOperation → source schedule/task rows → operation audit and occurrence/schedule projection`.

The exact row order must be reconciled with G463/G215 full wait-for graph before adapter code. No provider network call occurs while a transaction is open.

## 6. Schedule revision and occurrence identity gap

Current ReminderOccurrence DTO has only occurrence_id, UserDataContext, kind, due_at and optional task_id. It lacks:
- explicit schedule_revision;
- task_revision;
- external_operation_id.

G251 requires these fields. G402-A's identity uses source kind/source ID/scheduled timestamp but does not yet fully encode schedule revision or task revision.

A revision is needed because:
- daily time/timezone/interval may change after a due-list read;
- user may disable reminders or revoke consent;
- task may be completed, archived, carried forward or rescheduled;
- an old successful Telegram send must not advance a newer schedule;
- a stale occurrence must not send old task title/due date.

The schedule revision must be monotonic and updated atomically with the source schedule mutation. Do not invent it from mutable message text or current wall-clock time. Exact physical location and increment rules need source-level contract plus migration approval.

## 7. ExternalOperation domain/UoW gap

The approved ownership mapping does not yet have a compatible runtime adapter:
- current ExternalOperation domains are PRODUCT, PAYMENT and OPERATIONAL;
- scoped OPERATIONAL requires user_id + generation_id and locks product context;
- reminder sends are user-scoped and must lock Authorization Fence first;
- no reminder-capable TransactionPurpose or UoW exists;
- no concrete ExternalOperation adapter is wired for the current runtime;
- no PostgreSQL adapter exists.

Do not:
- fabricate generation_id for a reminder;
- use PAYMENT for Telegram reminders;
- add a second reminder-specific provider-effect journal;
- create a new domain enum or schema without a separately approved source contract.

A narrow ReminderDispatch UoW or a carefully extended generic operation UoW may be designed, but it must expose one provider lease and prove fence-first lock ordering. The choice is not made by this audit.

## 8. Migration plan after ownership confirmation

1. Amend G402-A's field/state ownership table to match the confirmed S2 occurrence + ExternalOperation mapping.
2. Freeze ReminderOccurrence schedule_revision/task_revision/external_operation_id DTO and stable delivery_key.
3. Define the reminder ExternalOperation envelope/domain/fingerprint without fabricated product context.
4. Define one ReminderDispatch UoW: fence → occurrence → ExternalOperation → source rows; no nested legacy get_db helpers.
5. Add versioned schema artifacts only after separate DDL/migration approval.
6. Implement SQLite occurrence materialization and ExternalOperation adapter with two-worker/failure-injection tests.
7. Migrate overview reminders first, then task reminders, preserving current Russian copy, commands, timezone/interval and task due-date behavior.
8. Implement PostgreSQL 17 adapter and independent-connection parity before enabling PG.
9. Keep UNKNOWN/NEEDS_REVIEW and their linked operation evidence outside ordinary cleanup; retention remains unresolved.
10. Roll out only after separate production approval.

## 9. Required acceptance tests

- Same source revision/time produces one delivery_key; changed schedule revision produces a new occurrence.
- Two workers materializing/claiming one occurrence cannot obtain two provider leases.
- Only ExternalOperation owns the provider lease/fencing version.
- Fence is acquired before occurrence and operation resources.
- Opt-out/revoke/close/task completion/reschedule before RUNNING prevents Telegram send.
- RUNNING committed before revoke preserves exact in-flight evidence and blocks subsequent occurrences as approved.
- No Telegram call before RUNNING commit.
- Timeout/crash after RUNNING becomes UNKNOWN and is never automatically resent.
- Confirmed success atomically marks ExternalOperation SUCCEEDED, stores minimal receipt and advances only the exact expected schedule revision.
- Stale worker cannot finalize operation or advance a newer schedule.
- Definitive non-delivery is distinguishable from timeout.
- No duplicate provider-effect state is stored as an independent authority in reminder_deliveries.
- Existing overview/task reminder message content and settings semantics remain unchanged.
- SQLite two-worker and PostgreSQL two-session parity tests pass before respective backend enablement.

Tests are requirements only; none were run.

## 10. Open owner/implementation gates

- S2 + A are approved as design direction, but G402-A's independent lease/state fields conflict with O246-02/O246-03.
- Recommended interpretation: keep S2 table as occurrence/outbox projection; ExternalOperation is sole lease/provider-state authority. Confirm before implementation.
- Exact ExternalOperation domain and reminder dispatch UoW mapping remain open.
- G34 close/revoke integration and full lock-order proof remain open.
- Schedule/task revision physical schema remains open.
- Timezone/DST/opt-out/re-enable edge decisions from G239/G240 remain open.
- Retention duration and cleanup policy remain open.
- PostgreSQL adapters and concurrency proof remain open.
- No implementation or production permission is implied.

## 11. Non-actions

No application source, tests, SQL, schema or migrations changed. No tests, compile, lint or Actions were run. No SQLite/PostgreSQL/Neon database was opened. No AI provider or Telegram API was called. No production, service, PR, merge or deployment action was performed.

**Conclusion:** S2 can coexist with O246 only if reminder_deliveries owns occurrence/schedule identity while ExternalOperation owns the single provider lease, RUNNING boundary, result and audit. Implementing two independent lease/state machines is not acceptable. The exact mapping must be confirmed before any reminder adapter or schema work.

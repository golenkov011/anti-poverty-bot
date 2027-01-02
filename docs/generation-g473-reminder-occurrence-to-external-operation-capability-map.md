# G473 — Reminder occurrence to ExternalOperation capability map

Date: 2026-12-30
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline HEAD: 93c8b0de89f46a372798fecfc31a1d87e0481c48
Status: read-only implementation mapping; no new owner decision requested.
Related approved contract: G469.
Scope: map existing reminder preference/task capabilities, reminder Protocol, ExternalOperation repository contract and transaction composition to the approved single-owner delivery design. No code, tests, SQL, schema, database, Actions, Telegram, merge or deployment changes.

## 1. Executive conclusion

The repository already has a fenced SQLite capability for reminder preferences, and task reminder delivery content is read through the paid-follow-up capability. These are not delivery-queue/dispatch adapters.

The current reminder_repository.py is a pure Protocol and DTO layer. It defines an independent ReminderLease, ReminderDeliveryState and delivery finalization/recovery methods. G469 explicitly supersedes that ownership model. No concrete ReminderQueueRepository or ReminderDeliveryGateway adapter was found in the active source tree.

The existing transaction manager can compose USER_DATA (including reminder settings) and PAYMENT (including the PAYMENT-only ExternalOperation adapter), but it has no REMINDER_DISPATCH purpose/UoW. The reminder settings capability must remain in USER_DATA for preference management; it must not be stretched into dispatch or occurrence storage.

## 2. Existing reminder-related capabilities and their proper roles

### 2.1 SQLiteUserDataReminderSettingsCapability

Source: sqlite_user_data_reminder_capability.py, blob 1a446da07b03eb67ac287b5cc3ff5952cc251a90.

It:
- reads and updates user_reminders preferences;
- requires an active caller-owned transaction;
- requires the same user's Authorization Fence to have been locked first;
- validates current privacy consent and paid access for preference operations;
- computes next daily reminder time and validates interval/timezone/time fields;
- adjusts task_reminders.next_at when reminder interval settings change.

It does not:
- materialize durable reminder_deliveries occurrences;
- own a dispatch worker lease;
- create or claim ExternalOperation;
- cross the RUNNING boundary;
- record Telegram delivery result or reconcile UNKNOWN.

Keep this capability in USER_DATA. Do not repurpose its settings API as a queue API.

### 2.2 SQLiteUserDataPaidFollowupCapability

Source: sqlite_user_data_capabilities.py, blob 4ab47c1ffdb3b70d88c1a43fc26f3c3f369aefe4.

Its get_task_reminder_delivery_snapshot() reads task reminder content only for a currently due task, enabled reminder settings, open task and paid access, within the caller's USER_DATA transaction. Task completion/rescheduling methods update task reminder schedule fields.

This is source/content eligibility and task schedule behavior, not provider dispatch. Reuse eligibility rules and exact source-revision semantics, but do not grant the reminder worker the entire broad paid-follow-up capability set. Extract the minimum typed read/lock operations into the narrow reminder UoW only if the implementation proves they are needed.

### 2.3 reminder_repository.py

Source: reminder_repository.py, blob f32e4bdf562262ff705390bd94c5e53ce21717ab.

It is interface-only. It currently defines:
- ReminderOccurrence (occurrence ID, generation context, kind, due_at, optional task ID);
- ReminderLease (independent lease ID/owner/expiry/fence version);
- ReminderDeliveryAuthorization bound to that separate lease;
- ReminderDeliveryState including CLAIMED, DELIVERED, UNKNOWN, NEEDS_REVIEW and CANCELLED;
- ReminderQueueRepository methods claim_occurrence, authorize_delivery, mark_delivered, mark_unknown and release_confirmed_unsent;
- ReminderDeliveryGateway.send().

The lease, provider outcome state and retry/recovery methods conflict with G469 and must be replaced as part of the source/test migration. Do not change them piecemeal while callers still depend on the old Protocol.

### 2.4 ExternalOperation repository and SQLite payment implementation

The generic ExternalOperationUnitOfWork Protocol contains the state-machine persistence operations needed for provider-effect ownership: get/resolve identity, prepare-or-get, claim, transition, release only proven-not-started CLAIMED, expire RUNNING to UNKNOWN, reconcile UNKNOWN with verified evidence and append audit.

The concrete SQLiteExternalOperationRepository is PAYMENT-only. It requires PaymentTransactionCapability to have acquired the same user's payment lock and rejects non-PAYMENT records. It must not be reused by reminders or widened to silently accept reminder operations.

The reminder path should reuse the ExternalOperation domain model and coordinator's in-transaction methods, while exposing a purpose-specific, least-privilege reminder capability backed by the same canonical tables.

## 3. Existing transaction composition

Source contracts:
- transaction_uow.py, blob 3a3e417fcc79e1b6a903679839a2e17c51df3426;
- transaction_manager.py, blob ef934fd8fc6e466353b9788d2d3de1381ff8b031;
- SQLite reminder settings capability, blob 1a446da07b03eb67ac287b5cc3ff5952cc251a90;
- PostgreSQL transaction session, blob b1a713353d8bea847523b85c6d75e9037fa5b3a5.

Observed:
- USER_DATA UoW includes reminder_settings, privacy consent, AI and paid-follow-up capabilities.
- PAYMENT UoW includes PaymentTransactionCapability and the PAYMENT-only ExternalOperation capability.
- There is no REMINDER_DISPATCH enum/purpose, composed UoW type, backend-session method or TransactionManager factory.
- PostgreSQL session delegates to an injected capability builder and has no reminder-dispatch capability method or in-tree concrete ExternalOperation adapter/builder.
- Existing lock-order tracker is designed around the currently composed fence/payment/product locks. A reminder composition must explicitly extend the order tracker; merely calling lock_authorization_fence() does not prove subsequent occurrence/operation/source lock ordering.

## 4. Minimal target capability surface

Do not implement a generic all-purpose ExternalOperation repository just to satisfy reminders. The narrow reminder UoW should expose only these logical capabilities, all sharing one transaction and one lock-order tracker:

1. Authorization Fence:
   - lock exact user fence first;
   - expose current version/reason/dispatch-blocked state;
   - prevent any dispatch authorization if missing or blocked.

2. Reminder occurrence:
   - list/materialize deterministic occurrence identity;
   - lock exact occurrence;
   - insert-or-resolve unique delivery_key;
   - read immutable source identity/revisions;
   - set immutable external_operation_id link once;
   - mark only occurrence lifecycle ACTIVE/SUPERSEDED/CANCELLED.
   - No lease, attempt, dispatch-start, Telegram receipt, UNKNOWN or recovery methods.

3. Source eligibility:
   - revalidate user reminder opt-in/current privacy consent/paid entitlement;
   - revalidate exact user_reminders schedule revision;
   - for task reminders, revalidate task ownership/open status/task revision and interval semantics;
   - keep content retrieval minimal and only after eligibility is proven.

4. ExternalOperation:
   - prepare-or-get one operation for one occurrence;
   - claim and return the canonical lease/fencing version;
   - commit RUNNING as the only at-most-once boundary;
   - record typed success/definitive failure/UNKNOWN;
   - reconcile only with verified evidence;
   - append audit atomically.
   - All transitions are caller-owned *_in methods in the same composed UoW; no nested standalone UoW.

5. Schedule finalization:
   - on confirmed success only, advance the exact expected source schedule revision atomically with ExternalOperation SUCCEEDED;
   - stale worker cannot advance a newer schedule;
   - UNKNOWN/NEEDS_REVIEW never advances as delivered and never auto-resends.

The exact public class/type names are implementation details. The least-privilege boundary and lock order are not.

## 5. Required transaction phases

| Phase | Same-transaction work | External work |
|---|---|---|
| Materialize | Read bounded schedules; insert-or-resolve occurrence by unique delivery_key | None |
| Prepare/claim | Fence → occurrence → source eligibility → prepare/get operation → claim → immutable link | None |
| Dispatch authorization | Fence → occurrence/source revalidation → verify exact operation lease → transition operation to RUNNING | None |
| Provider effect | No DB transaction remains open | Telegram send |
| Finalize | Fence/evidence rules → occurrence/source revision → exact operation transition → schedule advancement on confirmed success | None |

The complete wait-for graph and database-specific lock mechanics must be reviewed before implementation. The required precedence remains Fence first, then occurrence, ExternalOperation, then source schedule rows. No network call may occur while locks/transactions are held.

## 6. Migration order and TDD gates

R1. Add focused type/contract tests that prove occurrence records cannot express provider leases or outcomes, and that ExternalOperation is the only provider-state authority.

R2. Add the narrow REMINDER_DISPATCH purpose, composed UoW contract and backend-session/manager methods. Tests must prove Fence-first ordering and capability non-leakage; blocked/missing fence fails closed.

R3. Add SQLite occurrence-only adapter and schema artifact only under the separate DDL approval gate. Tests cover unique delivery_key, immutable operation link, source revision checks and transaction rollback.

R4. Add reminder-facing ExternalOperation capability by extracting/reusing common persistence mechanics without weakening PAYMENT boundaries. Prove CLAIMED/RUNNING CAS, lease fencing, audit atomicity and UNKNOWN no-resend.

R5. Migrate user reminders and task reminders one at a time, preserving current timezone, daily time, interval, paid-access, task-open and last_sent_at semantics.

R6. Add SQLite two-worker/concurrency tests. PostgreSQL adapter and two-session parity remain separate implementation and database approval gates.

Do not remove the legacy Protocol/tests until the new focused contract tests exist and all callers are migrated. Tests cannot be reported as passing until actually executed. GitHub Actions availability must be rechecked after quota reset; no workflow was run during this audit.

## 7. Risks and open details

- Existing generation context on ReminderOccurrence must not be used to fabricate an ExternalOperation product generation ID. G469 expressly prohibits that shortcut.
- Reminder settings revision and task schedule revision need stable, explicit source revision values. If current source tables do not have a revision counter, determine a deterministic revision strategy before writing the occurrence adapter; do not infer a revision from mutable display text.
- The current task_reminders.last_sent_at field is schedule/product history, not provider lease or result authority. Preserve it only as a schedule semantic if required; update it only on confirmed ExternalOperation success.
- A Telegram success followed by DB finalization failure is not safe to resend. The operation must remain RUNNING/UNKNOWN/NEEDS_REVIEW according to the existing coordinator and evidence rules.
- Lifecycle evidence completion after a committed RUNNING operation must follow the already-approved evidence-only semantics; it must never authorize a new send.
- PostgreSQL DDL presence is not runtime readiness. G395 remains design-only/not execution-authorized.

## 8. Permissions and non-actions

G469 single-owner architecture is approved. This document does not approve implementation.

No source, test, SQL, schema, migration, database, Actions, provider, Telegram, service, merge or deployment changes were made. No tests, compile, lint or live database checks were run.

Conclusion: retain the existing USER_DATA reminder settings and task eligibility capabilities for their current responsibilities. Build a separate narrow REMINDER_DISPATCH composition that combines Authorization Fence, occurrence-only storage, exact source eligibility and the canonical ExternalOperation lifecycle in one caller-owned transaction. This is the smallest path that honors G469 without widening payment permissions or creating a second provider-state machine.

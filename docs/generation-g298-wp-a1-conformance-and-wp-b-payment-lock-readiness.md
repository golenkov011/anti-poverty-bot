# G298 — WP-A1 conformance review and WP-B payment-lock migration readiness

Date: 2026-12-24  
Target branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Reviewed source baseline:
- `external_operation_coordinator.py`: `61a3f60411e0f594513989d89664e53cc59e1920`
- `external_operation_repository.py`: `31341316a8b609f90304b8034ef9c4d74caeb3bd`
- `transaction_uow.py`: `eba13fe6c23536c163c6b1fdeb4efa266df6a330`
- `commercial_storage.py`: `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17`
- `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `bot.py`: `e1e035661546697cdfb589c70104fbf21d64ebe9`

This is a documentation/static-source review only. No source or test files were changed; no tests, compile, Actions, database, provider, Telegram, production, deployment, merge or PR workflow was run.

## 1. Executive result

WP-A1 implements the approved narrow ownership correction for the ExternalOperation subsystem:
- `PaymentTransactionCapability` is the only capability contract that exposes `lock_payment_scope`.
- `PaymentExternalOperationCapability` and `ExternalOperationUnitOfWork` no longer expose that lock.
- `ExternalOperationCoordinator._lock_scope` validates PAYMENT scope but no longer acquires P itself.
- Standalone PAYMENT wrappers fail closed; PAYMENT operation work must use a caller-owned composed UoW whose caller acquires P first.

This is consistent with the approved O282 single-owner rule for P and the O292 payment-precedence direction, as a bounded subsystem change.

**It does not establish the global invariant.** The current legacy payment storage still contains 13 independent P acquisition sites. No inspected live payment handler/storage path was found to compose those operations with `PaymentTransactionCapability` and ExternalOperation in one physical transaction. The common application builder and concrete ExternalOperation persistence adapter are still absent per G297.

Therefore:
- WP-A1: source-level contract change completed; runtime acceptance remains unverified.
- Global P single-owner invariant: OPEN.
- WP-B: implementation is **not ready to start** until the WP-A2 persistence/composition dependency is designed and separately approved.
- No claim is made about deadlock freedom, payment exact-once behavior, or production readiness.

## 2. WP-A1 conformance against approved architecture

### 2.1 P ownership

Current contract shape:
- `PaymentTransactionCapability.lock_payment_scope(user_id)` owns P.
- `PaymentExternalOperationCapability` provides payment-domain ExternalOperation operations but no P lock.
- `ExternalOperationUnitOfWork` provides the general operation contract but no P lock.
- PAYMENT branches in `ExternalOperationCoordinator._lock_scope` validate the absence of product context and presence of user_id; they do not acquire P.

This removes the duplicate P authority from the ExternalOperation contract. It matches the owner decision that ExternalOperation must not independently acquire P.

### 2.2 Caller-owned and standalone boundaries

The caller-owned `*_in` entrypoints still rely on their caller to acquire P before calling the coordinator for PAYMENT. That obligation is documented, but the coordinator cannot prove at runtime that the caller acquired the capability lock. This is an intentional composition responsibility, not proof that all callers comply.

Standalone PAYMENT wrappers reject the operation rather than opening an independent payment operation transaction. This is fail-closed at the API boundary. Some wrappers that identify an operation by ID open their repository UoW and read the record before the PAYMENT rejection; they do not acquire P or perform the requested transition. This detail should remain covered by future tests.

### 2.3 Scope deliberately not changed

The coordinator still owns product-context locking for PRODUCT and scoped OPERATIONAL operations through `_lock_scope`. WP-A1 is therefore **payment-lock-neutral**, not globally lock-neutral across every domain. Do not describe WP-A1 as completing all of WP-A from G296.

The common TransactionManager, concrete adapter/builder, application wiring, and same-session proof are outside WP-A1 and remain open.

## 3. Current legacy P acquisition inventory

A bounded scan of the current `commercial_storage.py` found 13 explicit `payment_user_locks` insert-and-lock sequences:

| # | Function | Current responsibility |
|---:|---|---|
| 1 | `create_payment_intent` | Create/expire a user's invoice intent |
| 2 | `claim_payment_intent_for_checkout` | Claim first-payment checkout |
| 3 | `activate_subscription` | Record first recurring payment or renewal |
| 4 | `record_confirmed_payment_for_review` | Persist confirmed payment needing review |
| 5 | `recover_confirmed_first_payment` | Apply confirmed first-payment recovery |
| 6 | `mark_telegram_payment_event_processed` | Finalize exact durable Telegram inbox event |
| 7 | `mark_subscription_cancelled` | Record cancellation against exact subscription charge |
| 8 | `sync_subscription_auto_renew` | Synchronize auto-renew state for exact charge |
| 9 | `mark_payment_refund_pending` | Reserve refund state before provider action |
| 10 | `mark_payment_refunded` | Finalize a reserved refund |
| 11 | `recover_confirmed_renewal_payment` | Apply confirmed renewal recovery |
| 12 | `record_orphan_star_payment_for_refund` | Record refund-only orphan Stars payment |
| 13 | `reconcile_payment_event_as_processed` | Reconcile stale inbox against existing entitlement |

These are separate legacy functions that open their own `get_db()` connection and acquire P internally. They do not accept a caller-owned `PaymentTransactionCapability` or the common transaction UoW. Migrating only a subset would leave multiple P owners and would not satisfy O282.

The inventory is based on explicit lock SQL in the current file. It is not a claim that every possible payment-related writer has been exhaustively proven; before WP-B implementation, repeat a whole-repository writer/caller search and inspect all schema and transaction paths.

## 4. Payment workflow entrypoints and integration gap

The current `commercial.py` contains live payment handlers and administrative reconciliation/recovery/refund flows. The inspected file does not import or call `ExternalOperationCoordinator`. The current `bot.py` account-delete confirmation path is also outside the ExternalOperation composition.

Consequently, the current architecture has not yet joined:
1. the legacy payment row changes;
2. P acquisition through `PaymentTransactionCapability`;
3. the ExternalOperation marker/lease/audit lifecycle;
4. one shared physical session and transaction;
5. the external Telegram/provider call after commit.

A static absence of direct coordinator references is not proof that no indirect path exists; it is a bounded result for the inspected runtime modules. WP-B must map every handler-to-storage call chain before editing.

## 5. Account deletion remains a separate cross-domain blocker

The current `delete_account_data(user_id)` in `commercial_storage.py`:
- opens its own database connection;
- deletes `payment_intents` and `payment_recovery_confirmations`;
- updates the user's subscription row to cancelled/auto-renew disabled;
- does not acquire `payment_user_locks` in the inspected function;
- retains the payment ledger.

This path is not a thirteenth/fourteenth P acquisition site; it is a separate writer that bypasses P. It must not be silently folded into the payment-only WP-B change. It remains a WP-C/WP-G close-precedence dependency under O292. WP-B cannot be declared globally accepted until that cross-domain boundary is handled in its proper package.

## 6. Dependency gate: WP-A2 must precede WP-B

G297 found:
- `ExternalOperationRepository` and `ExternalOperationUnitOfWork` are production Protocol contracts, with only an in-memory contract fake identified;
- no concrete SQLite/PostgreSQL ExternalOperation repository/UoW adapter was found in the inspected source;
- `SQLiteTransactionSessionFactory` and `DefaultTransactionManager` exist, but no concrete production capability builder/composition was found;
- `storage.get_db()` owns and closes its own connection and cannot simply be injected as the required session factory;
- `main.py` still uses legacy initialization and has no common manager/repository/capability wiring;
- no ExternalOperation/UserAuthorizationFence DDL was identified in the inspected storage modules.

Therefore a WP-B implementation cannot yet satisfy the required same-session payment + ExternalOperation transaction. First complete a separately scoped WP-A2 design/approval for the SQLite persistence adapter, capability builder, and composition seam. Any schema dependency must be explicitly surfaced and separately gated; do not assume schema neutrality.

## 7. WP-B candidate scope — not yet an implementation approval

After WP-A2 is completed and source fingerprints are refreshed, the likely bounded WP-B files are:

1. `commercial_storage.py` — convert the 13 P acquisition paths into caller-owned payment operations; preserve atomicity and exact evidence checks.
2. `commercial.py` — migrate payment handler, refund, recovery, renewal and reconciliation call chains to the common payment composition; provider calls remain outside the transaction.
3. `transaction_uow.py` — only if the approved payment capability contract needs a narrowly specified additive method.
4. `transaction_manager.py` and the WP-A2 builder/adapter module — only if required to construct the already approved payment composition; avoid a second manager or independent session.
5. Payment-specific tests — only under a separately explicit test-authoring permission.

Potentially affected `bot.py` account deletion and `delete_account_data` are excluded from WP-B and remain WP-C/WP-G. `external_operation_coordinator.py` should not need another P ownership change unless a refreshed audit finds a regression.

Before implementation, the owner packet must pin exact files, current SHAs, each payment caller, and whether test authoring is included. The 13 storage functions must be migrated as a coherent P-ownership set; do not leave a mixed old/new lock scheme.

## 8. Required WP-B acceptance and exclusions

Acceptance evidence required:
- exactly one P acquisition per payment composition, through `PaymentTransactionCapability`;
- payment rows and ExternalOperation rows use the same physical session/UoW;
- no legacy storage function opens a nested connection or reacquires P;
- all payment writers/callers, including admin recovery and refund paths, are accounted for;
- provider calls occur only after the durable invocation marker commits;
- concurrent intent/activation/renewal/refund/recovery/inbox cases preserve confirmed charges and prevent duplicate entitlement;
- no false claim of account-close precedence until WP-C/WP-G is complete.

Excluded unless separately approved:
- DDL/schema/migrations or Neon changes;
- provider/Telegram API calls or live refund/cancellation;
- Actions, test execution, compile, production, deployment, merge, PR workflow;
- account deletion/AuthorizationFence migration;
- AI, reminders, task/generation work;
- changes to payment policy, price, entitlement or recurring semantics.

Test authoring and test execution are separate permissions. No tests were run for this review.

## 9. Decision and next gate

**Decision:** WP-A1 is consistent with the approved P ownership contract within its narrow scope. The global invariant remains open because the 13 legacy P acquisitions, the account-deletion bypass, and the missing production adapter/composition remain.

**Next safe technical step:** WP-A2 feasibility/design packet for a concrete SQLite ExternalOperation repository and same-session capability builder. Do not begin WP-B source edits before that dependency is resolved and the owner explicitly approves the exact WP-B scope.

## 10. Verification record

- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Immediately before the G298 documentation commit, comparison from G296 baseline `e652980348c801857783d19d5afdffa7e3118e1e` showed 13 commits ahead, 0 behind. G298 is the subsequent documentation-only commit.
- That pre-G298 comparison included the G297 audit plus exactly the seven WP-A1 approved source/test files; no unrelated files were reported in that comparison.
- Current source readback fingerprints are listed at the top of this document.
- No tests, compile, Actions, DB/Neon, Telegram/provider, production, deployment, merge or PR workflow were performed.

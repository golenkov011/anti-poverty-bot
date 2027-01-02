# G442 — fenced payment recovery implementation and verification gates

Date: 2026-12-29  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Source HEAD reviewed: `a4f416b55d28b9880eff08e7b10844d7fd43f5e7`  
Scope: approved source-code and test changes for G433/G434 payment-recovery fencing, plus recurring-consent enforcement.  
Status: source implementation drafted; runtime verification remains pending.

## 1. Outcome

The first-payment and renewal administrative recovery write paths have been moved from direct SQL in `commercial_storage.py` into a purpose-bound payment-recovery unit of work.

The new route is intentionally SQLite-only. Any non-SQLite backend is rejected before a recovery connection is opened. No PostgreSQL adapter was introduced.

The implementation does not automatically create or unblock a missing authorization fence. Missing and blocked fences fail closed.

## 2. Architecture changes

### 2.1 Dedicated transaction purpose and narrow capability

Added `TransactionPurpose.PAYMENT_RECOVERY`, which is write-only and is not accepted by the general payment UoW.

Added:
- `PaymentRecoveryCapability`;
- `PaymentRecoveryComposedUnitOfWork`;
- `DefaultTransactionManager.payment_recovery_unit_of_work()`;
- `SQLiteTransactionSession.payment_recovery_capabilities()`;
- SQLite builder composition for exactly three capabilities: authorization fence, payment lock and recovery.

The recovery UoW deliberately does not expose payment-intent reservation, checkout, settlement, refund or ExternalOperation capabilities.

### 2.2 Storage/runtime routing

These storage entry points now use the same recovery UoW:
- `prepare_payment_recovery_confirmation`;
- `claim_payment_recovery_confirmation`;
- `release_payment_recovery_confirmation`;
- `recover_confirmed_first_payment`;
- `prepare_payment_renewal_recovery_confirmation`;
- `recover_confirmed_renewal_payment`.

The old direct-SQL recovery implementations and their now-unused duplicate candidate/state helpers were removed. The read-only operator queue remains separate.

The SQLite recovery connection uses the current configured storage path and `sqlite3.Row` mapping. The generic user-data transaction helper now also resolves the current storage path dynamically rather than capturing an earlier imported path value.

### 2.3 Fence-first order

Every recovery prepare, claim, release and finalization follows this order inside one write transaction:

1. Resolve the candidate owner only to obtain a lock key. A missing, NULL, non-integer or non-positive owner is rejected; no owner is inferred.
2. Lock and read that user's existing Authorization Fence.
3. Stop if the fence is blocked. A missing fence raises a fail-closed conflict.
4. Acquire the same user's payment scope.
5. Re-read the exact review, Telegram inbox event, intent, payment ledger, confirmation, subscription and chain evidence required by the selected recovery mode.
6. Apply the payment/entitlement/chain/review/inbox/confirmation changes in that same transaction.
7. Commit once through the UoW owner.

SQLite's `BEGIN IMMEDIATE` serializes writers while this transaction is active. This does not establish PostgreSQL locking parity.

## 3. Recurring-consent rule during recovery

The implementation distinguishes recovery of a payment already made from permission to charge again.

- A confirmed first payment or renewal may be restored for its exact paid period with `auto_renew=false`, even when legacy recurring-consent evidence is absent. This does not create consent.
- `auto_renew=true` is accepted only when valid recurring-consent evidence is present on the exact first-payment intent or retained original payment ledger row.
- For renewal recovery, the consent check is against the original first paid charge, not the renewal event or the administrator's observation.
- Existing retained payment consent is preserved if intent evidence is absent. Conflicting or malformed evidence is not overwritten.
- A missing or malformed consent record never becomes consent merely because Telegram currently reports an active subscription or an administrator selects `enabled`.
- The operator-facing rejection message explains the consent requirement only when `enabled` was selected.

This is consistent with G439: provider state and user consent are separate facts.

## 4. Lifecycle protection

The source tests now cover these sequential lifecycle cases:
- recovery confirmation prepared, then account-close fence set, then claim/finalization refused;
- recovery confirmation prepared, then privacy consent revoked, then claim/finalization refused;
- blocked fence refuses recovery;
- missing fence is not created by the recovery capability and remains blocked;
- an invalid legacy confirmation with no owner ID is not used to infer a user.

A deterministic SQLite concurrency test holds the account-close transaction after its fence transition, starts a recovery claim that blocks on `BEGIN IMMEDIATE`, then commits account close and verifies the claim is refused. PostgreSQL race tests remain blocked because the PostgreSQL recovery adapter does not exist.

## 5. Source tests added or updated

- UoW contract: recovery is a distinct write-only purpose and exposes only fence/payment/recovery capabilities.
- SQLite session/manager: recovery capability construction, one-shot boundary, commit and cleanup behavior.
- SQLite capability: fence-before-payment order, blocked fence, missing fence, and NULL legacy owner.
- Commercial storage: consent-present auto-renew recovery, consent-absent paid-period recovery with auto-renew disabled, malformed-consent rejection, retained payment-ledger consent fallback, privacy-revoke/account-close blocking, and PostgreSQL fail-closed behavior.
- Existing recovery fixtures now seed an explicitly valid test-only `authorized_restore` fence. This is test setup only; it is not production bootstrap logic.

Source-only regression tests added after the initial G442 commit cover malformed recurring-consent rejection and a deterministic SQLite recovery-versus-account-close race. **No tests were executed.** Source inspection and GitHub file/ref verification are not substitutes for pytest or runtime verification.

## 6. Important remaining blockers

### P0 — fence bootstrap is still unresolved

G306 explicitly states that a new fence starts blocked, missing fences are not authorization, and fence locking must not create rows. No production/bootstrap migration was added here.

Consequently, a legacy user without a valid fence row cannot use this recovery path until a separately approved and verified bootstrap/migration has covered that user. The tests create an authorized fence only inside their isolated test database. Do not copy that test setup into production.

### P0 — PostgreSQL adapter absent

The recovery service fails closed when `STORAGE_BACKEND=postgres`. Production recovery on PostgreSQL is unavailable until a separately designed and tested adapter implements the same transaction, row-lock and lifecycle ordering guarantees.

### P1 — operator observation is not durable evidence

The existing recovery confirmation stores the administrator, selected `auto_renew` boolean and timestamps. It does not durably distinguish an exact Telegram provider receipt from a manual operator observation, nor retain proof of that observation.

G436's hybrid policy and G438's evidence gap therefore remain only partially implemented. The current change prevents the administrator's boolean from substituting for user consent, but does not complete the provider-evidence provenance model. Do not claim that part of G436 is complete.

### P1 — retained consent legal policy

G440's decision to use the retained payment ledger for minimum consent evidence is reflected in the source flow, but lawful purpose, access policy, retention period and final disclosure wording still require legal/product review. No database migration or live data change was performed.

### Separate workstream

The G329 administrative payment-review bypass is a separate write boundary. This change does not claim that every admin payment surface now uses the same fenced service.

## 7. Verification and release gates

Before this work can be considered release-ready:

1. Confirm the GitHub Actions quota has actually reset; do not assume the expected date alone proves availability.
2. Run focused recovery/UoW/consent tests on this exact candidate SHA.
3. Run the complete test suite and inspect failures without weakening assertions.
4. Add and run actual concurrency tests for recovery racing with privacy revoke and account close.
5. Complete and independently review PostgreSQL recovery adapter parity, or keep recovery unavailable on PostgreSQL.
6. Resolve fence bootstrap for the exact target database through a separately approved migration plan.
7. Complete the durable provider-observation evidence design and implementation.
8. Complete legal/product approval for retained consent evidence and disclosure text.
9. Obtain separate approval before any migration, database access, Telegram live validation, payment enablement, merge or deployment.

## 8. Explicit non-actions

- No SQLite, PostgreSQL, Neon, Infrlo or production database was opened or modified. The test-only SQLite fixture DDL was authored but not run.
- No production/target database DDL was executed, and no production migration artifact was added. Test-only SQLite schema setup exists in isolated test fixtures but was not executed.
- No Telegram/provider API was called.
- No tests, compile, GitHub Actions or runtime checks were run.
- No payment settings, secrets, environment variables or deployment settings were changed.
- No PR was opened, no merge was performed and `main` was not changed.

## 9. Related decisions and artifacts

- G306 — Authorization Fence bootstrap source matrix.
- G328 — legacy payment locks and recovery fence audit.
- G329 — admin payment-review fenced-service bypass.
- G433 — admin payment surfaces lifecycle inventory.
- G434 — payment recovery Authorization Fence race contract.
- G435 — recovery fence test-gap inventory.
- G436–G439 — provider state versus recurring-billing consent.
- G440 — recurring consent implementation contract and retention gate.
- G441 — recurring consent implementation gap and release gates.

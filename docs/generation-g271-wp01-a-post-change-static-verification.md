# G271 — WP01-A Post-Change Static Verification and WP01-B Entry Gates

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Verified branch HEAD: fca5f86c1815788f94633c15d83df9a0930dd48a
Type: read-only source review after approved WP01-A edits; no tests or compile.

## 1. Scope and evidence

WP01-A was approved for exactly two source files:
- new user_authorization_fence.py;
- transaction_uow.py Protocol additions.

Final readback fingerprints:
- user_authorization_fence.py: c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a
- transaction_uow.py: 7f9e719ea0fbeb0f09560e136eb6cc6644f06432

The two files were fetched from the target branch after the commits. This document records source inspection only. No local execution is claimed.

## 2. Implemented contract

### user_authorization_fence.py
- Pure module: no SQL, database drivers, Telegram/provider/network calls, environment access, filesystem access, clocks or random IDs.
- Frozen, slotted dataclasses:
  - UserAuthorizationFenceRecord
  - AuthorizationFenceSnapshot
  - AuthorizationFenceTransition
- Bounded reason enum:
  - PRIVACY_REVOKE
  - AI_REVOKE
  - ACCOUNT_CLOSE
  - AUTHORIZED_RESTORE
- Positive integer user ID and non-negative signed-64-bit version validation.
- Version-zero record and snapshot are fail-closed: dispatch_blocked=True; initial record has no transition reason.
- Every transition binds user ID and exact expected version.
- Revocation/close reasons require dispatch_blocked=True; AUTHORIZED_RESTORE requires False.
- Accepted transition increments version exactly once.
- Stale version, mismatched user, exhausted version and invalid reason/state combination fail closed.
- Restore changes only the fence model; it does not restore privacy consent, AI consent, subscription entitlement or G34 lifecycle state.
- No helper creates a fence from a missing row; persistence must explicitly provision a blocked initial record.

### transaction_uow.py
- Added AuthorizationFenceCapability Protocol with lock, snapshot-read and expected-version transition methods.
- Added FencedPaymentComposedUnitOfWork as a narrow extension of PaymentComposedUnitOfWork.
- TransactionManager.payment_unit_of_work now advertises the fenced payment UoW return type.
- Existing PaymentComposedUnitOfWork remains defined; ReadinessComposedUnitOfWork remains separate and has no fence mutation capability.
- Added validate_payment_authorization_fence_purpose, which accepts only the existing four write-capable payment purposes and rejects READINESS/unknown purposes.
- No concrete adapter, raw connection, SQL or runtime wiring was added.

## 3. Static acceptance result

| Criterion | Static result |
|---|---|
| Exactly two approved source files changed | PASS — the two WP01-A commits touched only the approved paths |
| Pure fence model, immutable DTOs | PASS by source inspection |
| Expected-version transition and monotonic +1 | PASS by source inspection |
| Initial/missing fence fails closed at contract boundary | PASS at model/protocol contract; no persistent adapter exists yet |
| Restore does not restore other authorization dimensions | PASS by contract scope |
| READINESS has no fence mutation capability | PASS by Protocol separation |
| Payment UoW includes fence capability | PASS by Protocol extension |
| SQLite/PostgreSQL persistence and row-lock serialization | NOT IMPLEMENTED — WP01-B/C/D |
| Runtime callers acquire fence before domain locks | NOT IMPLEMENTED — runtime composition not approved |
| Rollback, race, concurrency and process-recovery behavior | NOT VERIFIED — no adapter/tests run |

Static PASS does not mean executable tests pass.

## 4. Important limitations

1. This is a pure model and Protocol layer. It does not provide cross-process safety by itself.
2. The signed 64-bit maximum is a domain portability guard; a later schema must use a compatible integer range or return for owner review.
3. The Protocol documents fence-first acquisition but cannot enforce lock order until a concrete UoW/adapter exists.
4. Current purpose whitelist is deliberately payment-only. Consent revoke, account close, AI and reminder purposes must not be smuggled into payment purposes; later purpose/capability extensions require their own exact scope.
5. The initial blocked fence provisioning, legacy-user backfill and missing-row behavior remain adapter/migration design work. Missing rows must fail closed.
6. No global lock order is proven. G266 proof obligations and PostgreSQL two-session evidence remain open.
7. G34-O1..O5, D-01/D-02/D-08/D-09 and O-113 legal/retention decisions remain prerequisites for lifecycle, key-management, schema and migration work.

## 5. WP01-B entry gates

Before concrete transaction-manager/adapter source implementation:
- confirm whether WP01-B is limited to backend-neutral transaction manager orchestration or includes schema-bound repositories; keep those as separate approvals;
- settle fence row provisioning/backfill and signed integer compatibility;
- settle the exact global lock order from the complete resource graph;
- define connection factory ownership and explicit begin/commit/rollback/close for SQLite and PostgreSQL;
- prohibit nested legacy get_db()/commit wrappers;
- define purpose/capability composition for payment first, while keeping AI, reminder, product and G34 adapters out until separately scoped;
- prepare separate test-authoring, compile, SQLite execution and isolated PostgreSQL/Neon permissions.

## 6. Permission and execution boundary

WP01-A approval has been fully used. It does not authorize WP01-B, additional source edits, test authoring, test execution, compile, schema/DDL/migrations, database/Neon operations, GitHub Actions, Telegram/provider calls, production changes, deployment, merge or PR workflow changes.

G271 performed no source/test edits, tests, compile, database/Neon access, Telegram/provider calls, Actions, production operations, deployment, merge or PR workflow changes.

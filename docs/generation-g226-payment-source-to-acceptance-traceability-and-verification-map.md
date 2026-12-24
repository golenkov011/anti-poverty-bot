# G226 — Payment source-to-acceptance traceability and verification map

**Status:** read-only source and test inventory; no tests executed  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Scope:** Telegram Stars checkout, first payment, renewals, event inbox, subscription cancellation, refunds, admin recovery and ExternalOperation integration.

## 1. Exact source baseline fetched from this branch

| File | Blob SHA | Role |
|---|---|---|
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | Telegram handlers, provider calls, user/admin orchestration |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` | payment intents, inbox, subscription/chain ledger, refunds and recovery persistence |
| `external_operation.py` | `d7afd92a65e29467398a275a87151cdcceb94f18` | pure ExternalOperation identity, evidence, lease and state model |
| `external_operation_repository.py` | `867adee80fe546f68f925e91ed4a977c47937eb0` | repository Protocols; no concrete SQL adapter shown by this file |
| `external_operation_coordinator.py` | `faa62ff875b5e3e972dd9346408c81e161e06ba3` | coordinator contract/orchestration surface |
| `transaction_uow.py` | `17bc1a32b33e597d9d50897866a68a82e83bed50` | typed transaction capability Protocols |
| `tests/test_commercial_storage.py` | `a79620fcdc5f456ae84ecab0b6ab106d29da63e7` | 123 test functions in current fetched file |
| `tests/test_postgres_integration.py` | `a5f09c7499cfe40c19d5d898bd32f70011e9590d` | 70 test functions in current fetched file |

The test-function counts include parameterized functions only once and are not counts of executed test cases.

## 2. Current handler map — `commercial.py`

| Function | Current source line | Responsibility | Main acceptance focus |
|---|---:|---|---|
| `_scan_unrecorded_paid_invoices` | 376 | Scan provider history for paid invoices absent from local ledger | pagination, exact payload/user/amount/currency, orphan guard |
| `_telegram_history_confirms_orphan_first_payment` | 442 | Verify candidate orphan first payment | authoritative history and exact identity |
| `_scan_multiple_paid_invoice_payloads` | 479 | Detect multiple paid payload chains | fail closed on ambiguity |
| `validate_pre_checkout` | 746 | Validate pre-checkout query | exact active checkout claim and metadata |
| `subscription_updated` | 792 | Sync Telegram subscription changes | exact existing entitlement and chain |
| `successful_payment` | 823 | Receive payment, record inbox event, activate/resolve entitlement, finalize inbox | durable inbox, idempotency, exact committed entitlement |
| `admin_chain_cancel_pending` | 1017 | List/inspect pending chain cancellation | read-only status and authorization |
| `admin_prepare_chain_cancellation` | 1056 | Prepare explicit admin cancellation | fresh confirmation and exact chain |
| `admin_confirm_chain_cancellation` | 1108 | Invoke confirmed chain cancellation | Telegram/local sync, ambiguity and recovery |
| `cancel_subscription` | 1191 | User auto-renew cancellation | read before provider call; exact local synchronization |
| `_find_telegram_invoice_payment_for_refund` | 1254 | Locate exact provider payment for refund | charge ID, amount and identity evidence |
| `_telegram_refund_confirmed` | 1298 | Determine refund confirmation from history | authoritative provider evidence |
| `admin_refund` | 1329 | Admin refund orchestration | reservation/order, cancellation saga, refund UNKNOWN/reconcile |
| `admin_payment_reconcile` | 1750 | Read-only payment reconciliation overview | no entitlement mutation from inspection |
| `admin_payment_review` | 1801 | Inspect payment review queue | exact identity and operator trace |
| `admin_payment_recovery_pending` | 1844 | List recovery candidates | no access grant from candidate alone |
| `admin_prepare_payment_recovery` | 1886 | Prepare first-payment recovery | fresh exact confirmation |
| `admin_confirm_payment_recovery` | 1954 | Confirm first-payment recovery | exact provider evidence and atomic local recovery |
| `admin_payment_events` | 2022 | Inspect durable inbox events | exact charge/event state |
| `admin_payment_event_review` | 2067 | Review event | review does not grant entitlement |
| `admin_subscription_chains` | 2126 | Inspect chain ledger | no chain inferred from ambiguous payload |
| `admin_subscription_audit` | 2162 | Read-only subscription audit | identify duplicate/ambiguous chains |
| `admin_prepare_payment_renewal_recovery` | 3714 | Prepare recurring-payment recovery | first-vs-renewal classification |
| `admin_confirm_payment_renewal_recovery` | 3756 | Confirm renewal recovery | exact chain and expiry extension |
| `admin_reconcile_chain_cancellation` | 3813 | Reconcile uncertain chain cancellation | no blind repeat |
| `admin_reconcile_payment_event` | 3879 | Reconcile inbox event | exact committed entitlement before processed state |

Line numbers are from the fetched blob above and will drift after edits.

## 3. Current storage map — `commercial_storage.py`

| Function | Current source line | Persistence responsibility |
|---|---:|---|
| `create_payment_intent` | 345 | Create pending intent |
| `claim_payment_intent_for_checkout` | 419 | Atomic checkout lease/claim |
| `activate_subscription` | 517 | Commit exact payment and entitlement/chain state |
| `record_confirmed_payment_for_review` | 733 | Preserve confirmed payment requiring review |
| `_payment_recovery_candidate` | 872 | Resolve exact recovery candidate |
| `prepare_payment_recovery_confirmation` | 947 | Create operator confirmation |
| `claim_payment_recovery_confirmation` | 1020 | Claim confirmation |
| `recover_confirmed_first_payment` | 1069 | Recover verified first payment |
| `record_telegram_payment_event` | 1283 | Durable payment event inbox |
| `mark_telegram_payment_event_review` | 1383 | Move exact event to review |
| `_has_exact_committed_payment_entitlement` | 1398 | Verify exact committed payment/intent/subscription/chain evidence |
| `mark_telegram_payment_event_processed` | 1528 | Guarded inbox finalization |
| `prepare_chain_cancel_confirmation` | 1640 | Prepare exact chain cancellation |
| `claim_chain_cancel_confirmation` | 1677 | Claim confirmation |
| `finish_chain_cancel_confirmation` | 1725 | Finish confirmation state |
| `mark_telegram_subscription_chain_cancelled` | 1740 | Persist chain cancellation |
| `get_subscription_for_cancellation` | 1787 | Read subscription before external call |
| `mark_subscription_cancelled` | 3484 | Persist confirmed cancellation for exact charge |
| `sync_subscription_auto_renew` | 3532 | Sync auto-renew state for exact payload/user |
| `get_payment_by_charge_id` | 3603 | Exact payment lookup |
| `mark_payment_refund_pending` | 3616 | Reserve refund-pending state |
| `mark_payment_refunded` | 3654 | Finalize refund state |
| `prepare_payment_renewal_recovery_confirmation` | 3878 | Prepare renewal recovery |
| `recover_confirmed_renewal_payment` | 3911 | Recover verified renewal |
| `has_unresolved_payment_activity` | 4032 | Block new checkout while unresolved activity exists |
| `record_orphan_star_payment_for_refund` | 4069 | Preserve unmatched paid invoice for refund |
| `reconcile_payment_event_as_processed` | 4114 | Admin reconciliation finalizer; must remain parity-checked against the ordinary exact finalizer |

## 4. Current test map — authored code, execution status separate

### 4.1 SQLite-oriented `tests/test_commercial_storage.py`

The current fetched file contains 123 test functions. Relevant payment coverage includes:
- one pending intent per user; parallel intent and checkout claims; stale checkout lease; second-subscription prevention;
- first payment activation after checkout/intent TTL;
- ambiguous payload/chain rejection; chain cancellation confirmation and rollback;
- confirmed payment conflict preservation; first-payment recovery, orphan recovery and confirmation lease;
- exact payment/intent linkage; renewal chain extension and expiry checks;
- cancellation exact atomic chain match; auto-renew sync;
- refund pending/finalization idempotency and concurrent refund finalization;
- durable Telegram inbox, idempotency and charge collision;
- unresolved payment and orphan refund checkout guards;
- stale inbox event reconciliation only when exact entitlement exists;
- account deletion payment-ledger retention and rollback.

**Execution:** no current run result for this entire file is recorded in this packet. Do not infer it passed from test presence.

### 4.2 PostgreSQL integration `tests/test_postgres_integration.py`

The current fetched file contains 70 test functions. Relevant payment coverage includes:
- test-target exact allowlisted host validation;
- PostgreSQL schema/money migration and rollback;
- first payment and renewal activation/recovery;
- chain cancellation and refund durability/idempotency;
- parallel intent/checkout claims;
- exact subscription webhook binding;
- durable payment inbox and collision rejection;
- first-payment and renewal recovery;
- exact cancellation and unresolved-payment guard;
- stale event reconciliation and refund-pending refusal;
- account deletion payment-audit retention.

**Execution:** no current PostgreSQL run result is recorded in this packet. Existing test functions do not prove the configured Neon test branch was used or that tests passed.

### 4.3 ExternalOperation pure tests

The seven P0 in-memory contract files previously recorded 64 passed / 0 failed on 2026-12-23. These validate pure contracts/fakes only. They do not prove that the payment handlers above use a concrete ExternalOperation adapter: current `external_operation_repository.py` exposes Protocols, and `transaction_uow.py` exposes capability Protocols.

## 5. Historical caller ledger caution

G132 previously classified 65 PAYMENT rows / 74 direct calls. Its source manifest inherits the historical `commercial.py` blob SHA `09f496b1bf98b6ab05451ef1773a2513f8d98253`, while the current fetched `commercial.py` SHA is `7b5fdc0f84917926f5acb73321ba3a35fba60907`.

Therefore:
- 65/74 is a historical G132 count, not a current-source-certified count;
- do not use G132 row IDs as final implementation approval references until G223 AST validation is executed and the manifest/G54/G132 are refreshed from actual output;
- this does not imply the old mapping is wrong; it means exact current-source proof is missing.

## 6. Payment-to-ExternalOperation acceptance crosswalk

| Payment phase | Existing local evidence | ExternalOperation integration still required | Acceptance proof |
|---|---|---|---|
| Invoice creation | Intent committed before Telegram invoice-link request | Decide and persist invoice-link creation operation; distinguish definitive rejection from uncertain provider result | timeout-after-provider-acceptance, no blind duplicate invoice |
| Pre-checkout | Exact checkout claim/lease | Fence claim and checkout identity against stale/replayed query | duplicate query idempotency, stale lease cannot override newer claim |
| First payment | Inbox event, payment, intent, subscription and chain | Operation evidence must not independently grant entitlement; exact local transaction remains authoritative | delayed event, exact metadata, duplicate, conflict and rollback |
| Renewal | Payment event and exact chain/expiry logic | Stable operation identity and provider evidence for recurring effect | ambiguous chain fails closed; only exact extension accepted |
| User/admin cancellation | Telegram API + local auto-renew/chain sync | One canonical operation identity for the same provider effect; admin confirmation is authorization only | provider success + local sync failure -> durable UNKNOWN/reconcile; paid access preserved |
| Refund | Refund pending/refunded state, possibly auto-renew cancellation first | Two separate correlated operations for cancellation and refund; reserve identities before first external effect | refund timeout/history ambiguity -> UNKNOWN; no blind retry or duplicate refund |
| Recovery | Operator confirmation and provider history scans | Trusted verifier-issued evidence and auditable operation reconciliation | incomplete history never authorizes entitlement/refund retry |
| Inbox finalization | Exact committed entitlement helper | Same transaction composition as payment/operation evidence when approved | cannot mark processed without exact committed payment/intent/subscription/chain |

## 7. Critical unresolved payment acceptance gaps

1. Concrete SQLite/PostgreSQL ExternalOperation persistence and composed Payment UoW are not wired into the runtime.
2. Trusted Telegram provider-history verifier and durable claim-not-started proof issuer are not established as runtime trust boundaries.
3. Global lock order and payment-vs-account-close serialization remain unproven; `delete_account_data()` historically updates subscription state without the payment mutex.
4. Refund saga still requires durable reservation of both cancellation and refund effects before the first external action, plus recovery after any uncertain stage.
5. Current source has an admin inbox reconciliation function that must be checked for exact parity with the normal finalizer.
6. Payment integration tests have not been executed against the named disposable PostgreSQL branch in the evidence available here.
7. Legal/operator, refund/consumer, retention, key custody and deletion-ledger decisions remain open.

## 8. Required execution order after exact permissions

1. Complete G223 current-source AST validation and refresh G54/G132 from actual output.
2. Close Telegram payment semantics and owner/legal decisions affecting evidence, refund and retention.
3. Approve exact source/schema scope for concrete ExternalOperation persistence and composed Payment UoW.
4. Approve focused test execution; run isolated SQLite payment tests and record full result.
5. Confirm D-08 disposable PostgreSQL target, then run only approved PostgreSQL integration tests with target guard intact.
6. Run two-session concurrency and failure-injection tests for checkout, activation, inbox finalization, cancellation, refund and account-close races.
7. Complete security/privacy/recovery review and only then request separate production approval.

## 9. Non-actions

This is a source-to-acceptance map only. No tests, compile, GitHub Actions, schema, migration, database/Neon, Telegram API, provider API, production, deployment, merge or PR workflow was executed or changed while preparing G226. No payment readiness claim is made.

# G410 — Admin payment-event review implementation report

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 9e7acaeb735fbf1609c3f578c72b0fe0429a9a35
Status: SOURCE-ONLY IMPLEMENTATION SLICE COMPLETE; FOCUSED TESTS AUTHORED BUT NOT EXECUTED; NOT READY FOR POSTGRESQL OR PRODUCTION USE.

## 1. Scope authorized

Implements the G409 owner-approved candidate G:
- administrative promotion of one exact durable Telegram payment inbox event to manual review;
- source code and focused tests only;
- preserve the existing Telegram admin allow-list;
- no database schema, Neon, PostgreSQL, API, worker, deployment or payment configuration changes.

The action remains a local review transition. It must not grant or extend entitlement, issue a refund, cancel a subscription, create a payment or call Telegram provider APIs.

## 2. Important source finding

The legacy `review_telegram_payment_event` path uses `SQLitePaymentSettlementCapability._review`. That routine has broader settlement-recovery behavior: depending on the event and invoice intent, it can create an unmatched/paid payment row and a review-required subscription-chain row while parking the event.

That behavior is used by existing payment receipt/conflict and blocked-settlement paths and was deliberately left unchanged. It is not sufficiently narrow for the approved administrative review-only action.

G410 therefore adds a separate typed capability and service path. The admin command no longer calls the legacy broad review helper.

## 3. Implementation

### 3.1 Typed contract

Added `PaymentEventReviewStatus` in `transaction_uow.py`:
- `REVIEW_RECORDED`
- `ALREADY_IN_REVIEW`
- `ALREADY_PROCESSED`
- `ALREADY_REFUNDED`
- `NOT_FOUND`
- `NOT_REVIEWABLE`

Added `PaymentSettlementCapability.record_admin_payment_event_review(...)` as a narrow capability contract. The method is purpose-bound to the caller-owned payment UoW.

### 3.2 SQLite capability

Added `SQLitePaymentSettlementCapability.record_admin_payment_event_review`.

Transaction and evidence behavior:
1. Requires an active payment UoW and the existing same-user Authorization Fence first, then payment-scope lock.
2. Re-reads the exact payment event and payment status inside the transaction.
3. Rejects wrong-owner or inconsistent event/review identities.
4. Returns terminal typed outcomes for processed and refunded payments; does not reopen them.
5. Treats an existing exact review as idempotent and preserves its original reason.
6. Inserts one `confirmed_payment_reviews` row and transitions the matching `telegram_payment_events` row from `received` to `needs_review` in the same transaction.
7. Uses compare-and-set on the event status; a failed transition raises and rolls back the review insert.

The new method does not insert or update:
- `payments`;
- `payment_intents`;
- `subscriptions`;
- `telegram_subscription_chains`.

It does not invoke Telegram or any other provider.

### 3.3 Service boundary

Added `promote_telegram_payment_event_to_review` to `payment_confirmation_service.py`. It opens the existing FINALIZE payment UoW, locks Authorization Fence first, locks payment scope second, and delegates to the narrow capability.

Added `admin_payment_event_review_service.py`, which is independent of aiogram message types. It:
- validates the exact charge reference and bounded Telegram actor/request identifiers;
- reads the durable event to resolve its user, then relies on the fenced capability to re-read and validate the event under lock;
- creates domain-separated HMAC-SHA-256 references for the administrator and originating Telegram message using the existing versioned payment HMAC keyring;
- passes only those bounded references in the persisted review reason;
- returns the typed capability outcome.

The caller must authenticate and authorize `actor_id`; the service treats it as an attribution input, not an authorization credential.

The HMAC references are stored in the existing `confirmed_payment_reviews.reason` and `telegram_payment_events.failure_reason` text fields. Raw actor ID, chat/message ID and charge ID are not copied into those reason fields. This is bounded attribution within the existing schema, not a new immutable audit ledger.

### 3.4 Telegram handler

Refactored `commercial.py::admin_payment_event_review`:
- retains the existing `ADMIN_TELEGRAM_ID` allow-list check;
- passes charge ID, actor ID and message identity to the service;
- renders each typed result accurately;
- distinguishes an already-refunded payment from a new review;
- does not make provider calls or perform SQL directly.

The old `review_telegram_payment_event` import remains because other existing payment receipt/conflict paths still use it. Those paths were not changed by G410.

## 4. Tests authored

New file:
- `tests/test_admin_payment_event_review_service.py`: 15 focused test functions.

Coverage includes:
- malformed actor/request identity;
- missing event;
- already processed and already refunded outcomes;
- exact existing review and duplicate request idempotency;
- HMAC actor/request references without raw identifiers;
- no payment, intent, subscription or chain creation;
- refunded payment remains unchanged and is not promoted;
- missing HMAC keyring fails closed;
- failed inbox transition rolls back the review insert;
- missing Authorization Fence blocks the write;
- original audit reference is preserved on a duplicate review request.

Updated:
- `tests/test_commercial_handlers.py`: four focused handler tests cover admin-only access, successful typed-service invocation, processed/refunded outcomes and fail-closed refusal.

**Execution status:** tests were authored but not executed. No pytest result, CI result or passing status is claimed. The source and test files were fetched again from the active branch for static inspection; this does not replace execution.

## 5. Verification and limitations

Verified from the active branch:
- all implementation and test files exist at the expected paths;
- the admin handler calls the new typed service;
- the new service calls the new fenced payment capability;
- the SQLite adapter implements the extended capability contract;
- the old broad review helper remains separate and unchanged.

Not verified:
- pytest execution;
- GitHub Actions;
- PostgreSQL adapter or PG17 behavior;
- Neon schema or live database state;
- production Telegram behavior;
- deployment or commercial payment readiness.

The payment service currently fails closed for non-SQLite backends. There is no PostgreSQL implementation of the new review-only capability. G410 therefore does not make this action deployable on PostgreSQL.

The HMAC attribution is persisted in the existing mutable reason fields. It is not tamper-proof append-only audit evidence. A future recovery-request service still needs its own durable request identity and audit lifecycle under G405/G406.

## 6. Final review corrections

A final handler review made two wording corrections so responses match durable outcomes:
- An already-refunded payment is reported as unchanged and not promoted to manual review; the handler no longer implies the event was closed.
- An exception/unknown result is reported as unconfirmed, with an instruction to inspect the event queue before repeating the action.

The corresponding source correction is in commit `19b492d4b4f52ef0354768af08381d8c9566de35`; the handler regression assertion is in `295ebfee46825275fc6aff0653fbb19d6d6b916a`.

## 6. Explicit non-actions

No SQL/DDL, migration, schema manifest or database change was created or executed. No Neon/PostgreSQL/SQLite live database was inspected or modified. No role, grant, credential, API, worker, queue or service deployment was created. No Telegram provider action, refund, cancellation, entitlement activation, payment flag, runtime setting, PR, merge or deployment was performed.

## 7. Result and next gate

The source-only administrative payment-event review slice is implemented. Its allow-list is still not part of the G405 recovery API, because that API and worker do not exist yet. No other recovery action is approved by G410.

Before selecting another recovery action, the owner must approve a separate scope. PostgreSQL adapter work, durable recovery request/API/worker implementation, append-only audit design and production activation remain separate gates.

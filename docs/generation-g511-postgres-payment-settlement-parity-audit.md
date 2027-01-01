# G511 — PostgreSQL payment-settlement parity audit

Date: 2027-01-02  
Repository: golenkov011/anti-poverty-bot  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Parent documentation: G426, G422, G507, G510  
Scope: source-only static audit. No application source, tests, SQL, database, Actions, runtime, merge, or deployment changed.

## 1. Executive result

The PostgreSQL work now contains narrow source adapters for:
- payment scope locking and PAYMENT-domain ExternalOperation persistence;
- payment-intent reservation/checkout claim;
- durable Telegram payment-event receipt (G427 report);
- review-only payment-event transition (G507).

It still does **not** contain a complete PostgreSQL `PaymentSettlementCapability`, a PostgreSQL capability builder, or the PostgreSQL commercial schema artifact for the payment/USER_DATA tables.

**Verdict: PostgreSQL payment settlement and subscription activation remain unavailable.** The G507 review-only adapter must not be used as a substitute for settlement or the broader SQLite review helper. SQLite remains the only supported runtime path.

## 2. Source inspected

- `transaction_uow.py`: `PaymentSettlementCapability`, `PaymentSettlementResult`, `PaymentSettlementStatus`, `PaymentEventReviewStatus`, `PaymentEventReconciliationStatus`.
- `sqlite_payment_capabilities.py`: `SQLitePaymentSettlementCapability`, including `_consume_refunded_payment_event`, `_review`, `record_confirmed_payment_review`, `record_admin_payment_event_review`, `mark_payment_event_processed_from_existing_entitlement`, `create_premium_plan`, and `settle_confirmed_payment`.
- `commercial_storage.py`: source table declarations and legacy payment/subscription callers; explicit PostgreSQL fail-closed boundaries.
- `payment_confirmation_service.py`: fence-first settlement orchestration and service return contracts.
- `payment_entitlement_evidence.py`: exact existing-entitlement verification used for safe reconciliation.
- `docs/generation-g426-postgres-payment-subscription-schema-mapping-proposal.md`;
- `docs/generation-g372-postgres-user-data-schema-sql-mapping.md`;
- `docs/generation-g510-postgres-user-data-revision-column-mapping-proposal.md`;
- `docs/generation-g422-postgres-capability-composition-and-uow-parity-audit.md`;
- `docs/generation-g507-postgres-payment-event-review-source-report.md`.

This is a static source review. No tests were run and no live schema was inspected.

## 3. Complete settlement contract and dependencies

The existing settlement capability is not one insert. It is a single caller-owned transaction that may read or mutate:

| Concern | Required tables / evidence | Required behavior |
|---|---|---|
| Durable inbox | `telegram_payment_events` | Exact charge/user ownership; immutable receipt identity; status transitions guarded by prior state |
| Invoice intent | `payment_intents` | Exact payload, user, currency, amount, plan, intent state and recurring-consent evidence |
| Payment ledger | `payments` | Charge identity, exact immutable payment fields, paid/refunded status and consent provenance |
| Subscription entitlement | `subscriptions` | First activation or exact active-chain renewal; exact latest charge and expiry |
| Provider chain | `telegram_subscription_chains` | Initial charge identity, payload, plan/currency/amount, last charge, expiry, provider state and auto-renew state |
| Manual review | `confirmed_payment_reviews` | Immutable review identity, reason, status and resolution timestamp |
| Premium follow-up | G372 USER_DATA tables plus G510 revision columns | Exact latest paid premium charge and current consent; atomic plan replacement, task/reminder revision increments and history |

The existing protocol methods are:
1. `settle_confirmed_payment(charge_id,user_id,now)`;
2. `record_confirmed_payment_review(charge_id,user_id,reason,now)`;
3. `record_admin_payment_event_review(charge_id,user_id,reason,now)`;
4. `mark_payment_event_processed_from_existing_entitlement(charge_id,user_id,now)`;
5. `create_premium_plan(user_id,charge_id,privacy_version,task_titles,due_days,now)`.

A future PostgreSQL settlement implementation must satisfy the full runtime protocol, not merely one or two of these methods.

## 4. Critical state-machine invariants

### 4.1 First recurring payment

Activation is permitted only when:
- the durable event is for the exact user and charge;
- currency is XTR, recurring is true, first-recurring is explicitly 0 or 1 as required by the source contract, and expiry exists;
- the exact invoice intent matches user, currency, amount and an allowed plan;
- recurring-consent evidence is complete, current and valid;
- the first-payment intent is in an allowed payable state;
- no conflicting active auto-renewing/unexpired subscription exists.

Within one transaction, source behavior inserts the payment with the exact consent provenance, changes the intent to paid with an exact one-row result, creates/updates the subscription entitlement, creates the initial provider chain, and marks the durable event processed. A partial write must roll back.

### 4.2 Renewal

Renewal is not a new independent subscription. It must prove:
- the original first charge is still the exact paid charge for the same payload/user;
- the original payment carries valid recurring-consent evidence;
- the latest payment belongs to the same chain and matches plan/currency/amount;
- the active subscription and provider chain agree on initial charge, last charge, expiry and auto-renew state;
- the new expiry advances beyond the current expiry;
- chain identity is unique and consistent.

A renewal must update the existing entitlement and exact provider chain atomically. It must not replace the original charge identity or revive a cancelled/refunded/ambiguous chain.

### 4.3 Duplicate and late events

An existing payment row is not sufficient proof to mark an event processed. The source verifies the exact current entitlement and chain, distinguishing the current charge from an earlier charge in the same valid chain.

A late event for an already refunded charge may be consumed only when immutable event/payment identity matches. A mismatch remains review-required; it must never restore entitlement.

### 4.4 Review is not settlement

Two different source contracts must remain distinct:

- `record_admin_payment_event_review` is review-only. It may move a received inbox event to `needs_review`, but must not create payment, subscription, chain or entitlement evidence. G507 implements only this narrow slice.
- `record_confirmed_payment_review` / internal `_review` is a broader reconciliation path. Depending on exact invoice/event evidence it may create a payment ledger row, first-recurring chain evidence, or an unmatched XTR payment record before writing the review and changing inbox state. It also has special handling for refunded events.

The G507 review-only adapter is therefore intentionally not protocol-complete and cannot stand in for the broader settlement/review behavior.

### 4.5 Existing-entitlement reconciliation

`mark_payment_event_processed_from_existing_entitlement` requires immutable event/review identity equality and delegates to `verify_existing_paid_entitlement`. Only verified existing paid entitlement evidence can resolve the review and mark the inbox event processed. Conflict, missing proof, wrong state, or ownership mismatch must remain non-success.

### 4.6 Premium-plan creation

Premium plan creation requires a current unblocked Authorization Fence, exact current privacy consent, exact paid premium charge, active non-expired premium subscription, and matching latest payment charge.

It must preserve:
- deterministic plan identity derived from user + exact charge;
- idempotent retry for identical plan content;
- conflict on reuse of the plan identity for different content;
- snapshot of the previous plan and counts;
- archival of prior open/done tasks;
- task and reminder revision increments as specified in G510;
- creation of new tasks/reminders at revision 1;
- one `action_plan_revisions` row in the same transaction.

This operation cannot be considered ready until the G372/G510 USER_DATA schema and all required capability adapters are complete.

## 5. PostgreSQL-specific mapping and adapter gaps

1. G426 is a logical mapping proposal, not an installed schema. It explicitly records that PostgreSQL DDL for the nine commercial payment/subscription tables is absent.
2. G372 records that the PostgreSQL USER_DATA schema is incomplete, including the Authorization Fence/bootstrap and adapter gaps.
3. G510 now maps the three revision columns needed by premium-plan replacement and reminder scheduling. This does not create physical DDL.
4. G507 implements only `record_admin_payment_event_review`; it does not implement `settle_confirmed_payment`, `record_confirmed_payment_review`, `mark_payment_event_processed_from_existing_entitlement`, or premium-plan creation.
5. The narrow G506 payment-intent adapter does not provide the full `PaymentIntentCapability` protocol, which also includes premium-plan creation; it is not exposed by a complete PostgreSQL builder.
6. G422 found no concrete PostgreSQL capability builder. The PostgreSQL session/factory is an injected composition seam, not a complete runtime adapter set.
7. Column representation must be explicit per table: `telegram_payment_events` recurring flags are proposed native BOOLEAN; `confirmed_payment_reviews` flags remain INTEGER in the G426 mapping; `subscriptions.auto_renew` remains an integer flag unless separately decided; `telegram_subscription_chains.auto_renew` is a TEXT tri-state value. Do not bind bool/int interchangeably.
8. The caller must acquire the same user's Authorization Fence before the persistent payment lock and perform every read/write on the same active UoW connection. No independent `get_db()`, inner commit, or provider call is allowed.

## 6. Recommended dependency-ordered next slices

These are implementation recommendations, not new authorization to cross existing approval boundaries.

1. Complete a source-to-SQL parity matrix for the five settlement protocol methods and the exact payment/plan evidence helpers.
2. Resolve and approve the physical PostgreSQL schema artifact covering G426 payment tables, G372 USER_DATA tables and G510 revision columns. Keep migration authoring/execution as separate gates.
3. Implement settlement's read/validation core with fake-driver tests, without entitlement writes.
4. Implement first-payment activation as one independently reviewable transaction slice.
5. Implement renewal chain advancement and duplicate/late-event reconciliation.
6. Implement broad `record_confirmed_payment_review` separately from G507's review-only operation.
7. Implement exact existing-entitlement reconciliation.
8. Implement premium-plan creation only after the G372/G510 USER_DATA schema and full required adapters are available.
9. Add a complete purpose-bound PostgreSQL builder only when every required capability is present; partial composition must continue to fail closed.
10. Add PostgreSQL 17 integration tests for exact ownership, first-payment/renewal concurrency, duplicate replay, rollback, refunded late events, review conflicts, BIGINT revision boundaries and commit uncertainty. Run only against a separately approved isolated target.

## 7. Non-actions

- No application source or test files changed.
- No DDL, migration, manifest, checksum or database object changed.
- No database, Neon, SQLite or Infrlo accessed.
- No payment, Telegram or provider call made.
- No GitHub Actions run.
- No runtime wiring, environment/configuration change, merge, PR completion or deployment.

## 8. Verdict

PostgreSQL settlement is **NOT READY**. G506/G507 are useful narrow adapter increments, not evidence of payment activation capability. Keep PostgreSQL settlement fail-closed and SQLite as the sole runtime path until the full schema, adapters, composition and PostgreSQL 17 acceptance evidence exist.

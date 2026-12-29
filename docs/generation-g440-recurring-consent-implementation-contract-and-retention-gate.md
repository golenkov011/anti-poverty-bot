# G440 — recurring billing consent: implementation contract and retention gate

Дата: 29.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Базовый HEAD: 91f54aa555cd889a769f57ce5c6b2b4c414cce11
Статус: owner approved the distinct recurring-consent step; implementation contract and evidence-retention gate only.

## 1. Owner approval recorded

The owner approved adding a distinct, affirmative recurring-billing consent step to the mandatory subscription purchase flow.

This approval authorizes the product/technical direction:
- the recurring disclosure is separate from general service terms;
- the user must take a dedicated affirmative action;
- the disclosure must describe the actual selected tariff, amount in Telegram Stars (XTR), 30-day renewal interval, automatic recurring charge, and cancellation method;
- the evidence must be checked before invoice creation and independently again at Telegram pre-checkout;
- provider state, administrator observation, and user consent remain separate facts.

This approval does not approve legal wording, real tariff prices, retention periods, post-revocation legal basis, production sales flags, or production database operations.

## 2. Current source facts

Static source inspection on the active integration branch confirmed:

1. `PLANS` defines the Helper and Premium product names and descriptions.
2. `_plan_price(plan)` reads the actual XTR amount from `PLAN_HELPER_STARS` or `PLAN_PREMIUM_STARS`; prices are not hardcoded in the purchase handler.
3. `SUBSCRIPTION_PERIOD_SECONDS` is exactly 30 days.
4. `_buy()` creates a Telegram invoice link with `subscription_period=SUBSCRIPTION_PERIOD_SECONDS`.
5. The current invoice delivery message says only that the user can subscribe for 30 days; it does not explicitly disclose automatic renewal, recurring amount, or cancellation instructions.
6. `_buy()` checks only the general `TERMS_VERSION` acceptance before invoice creation.
7. `validate_pre_checkout()` independently checks general terms acceptance, XTR currency, and the exact payment intent, but no recurring-consent artifact.
8. The first recurring payment settlement creates the local subscription with `auto_renew=1`; this is provider/payment state, not consent evidence.
9. `payment_intents` already contains the order identity fields `payload`, `user_id`, `plan`, `currency`, `amount`, and lifecycle timestamps/status. Its reservation and checkout claim already run inside the shared payment UoW under the payment-user lock.
10. The retained `payments` ledger already stores the paid charge, payload, user, plan, currency, amount, status, and creation time.
11. There is no generic commercial consent/audit-event table in the inspected commercial schema. ExternalOperation audit events are operation lifecycle evidence and must not be repurposed as a user-consent ledger by stuffing consent data into unrelated fields.
12. The lifecycle deletion allowlists include `payment_intents` in both privacy-revoke and account-close product cleanup, while `payments` is deliberately retained with financial/payment evidence. The fixed cleanup allowlist explicitly excludes payment records and ExternalOperation evidence.

These are source-code findings only. No production environment, live Telegram UI, live database, or real user payment was inspected.

## 3. Proposed minimal purchase flow

### 3.1 Disclosure screen

The tariff selection must not immediately create an invoice.

Instead:
1. The user selects Helper or Premium.
2. The bot reads the current configured XTR price for that plan.
3. The bot displays a separate recurring-billing disclosure containing:
   - the selected plan;
   - the exact current amount in XTR for the first and each subsequent renewal;
   - automatic renewal every 30 days;
   - the fact that Telegram will charge the same amount again while renewal remains active;
   - the command `/cancel_subscription` as the cancellation method;
   - the fact that cancellation stops future renewal but does not erase the already-paid access period (subject to the final approved product/legal wording).
4. The user must press a dedicated button such as «Согласен на автопродление и продолжить».
5. Displaying the disclosure, opening it, selecting a tariff, accepting general service terms, or pressing the later Telegram payment button does not count as recurring consent.

The actual configured price must be read at the time the disclosure is generated. No price hypothesis or default amount may be substituted.

### 3.2 Stale disclosure protection

The callback must be bound to the exact disclosure shown:
- plan code;
- configured XTR amount;
- 30-day period;
- recurring-disclosure version;
- exact rendered disclosure text/hash.

If the configured price, plan, period, or disclosure version changed after the screen was sent, the old callback must not create an invoice. The bot must show the current disclosure again and request a new affirmative action.

A callback from a non-private or foreign chat must be rejected, using the existing private-chat ownership guard pattern.

### 3.3 Order-bound evidence

Candidate minimal evidence for one purchase intent:

- existing `payment_intents.user_id`;
- existing `payment_intents.payload` as the order/invoice correlation key;
- existing `payment_intents.plan`, `currency`, and `amount`;
- recurring period in days (30);
- recurring-disclosure version;
- SHA-256 hash of the exact disclosure text shown;
- timezone-aware UTC acceptance timestamp;
- opaque Telegram callback action identifier (or its one-way digest).

The evidence must be bound to the exact invoice intent, not stored as a reusable global boolean for the user. A consent for Helper at one price cannot authorize Premium, a changed price, a different interval, or a later unrelated order.

### 3.4 Pre-checkout enforcement

The final pre-checkout claim must reject unless, in the same payment UoW and under the existing payment-user lock, it verifies all of the following:

- exact payload and user;
- exact plan, XTR currency, amount, and 30-day period;
- non-empty recurring-consent version;
- exact currently accepted disclosure version and expected disclosure hash;
- valid UTC acceptance timestamp and action evidence;
- invoice operation identity/fingerprint still matches the same order.

The general `TERMS_VERSION` check remains independent. Neither consent replaces the other.

A missing, malformed, stale, conflicting, or unavailable consent record is a hard rejection. There is no fallback to `auto_renew`, Telegram active state, prior purchase, or admin attestation.

## 4. Recommended persistence boundary

### 4.1 Do not invent a generic audit table

The existing ExternalOperation audit trail records external-operation lifecycle and actor references. It is not a suitable user-consent journal and must not be overloaded with unrelated semantics.

The smallest coherent transaction boundary already exists:
- reserve the exact payment intent;
- persist the consent evidence with that intent;
- prepare the matching invoice ExternalOperation;
- commit both atomically before calling Telegram.

The existing PaymentIntent capability and payment UoW are the natural pre-checkout enforcement point. No new standalone consent service or new table is justified before the persistence/retention decision is settled.

### 4.2 Retention conflict that must be resolved

A material lifecycle conflict prevents choosing the final storage implementation silently:

- `payment_intents` is the natural pre-payment location and is deleted by the current privacy-revoke and account-close cleanup.
- `payments` is retained payment evidence and is not included in those product-data deletion allowlists.
- A successfully paid order could therefore transfer the minimal consent evidence from its intent to the retained payment row in the same settlement transaction.
- An unpaid/abandoned intent would remain subject to the existing deletion policy.
- If the user revokes privacy consent or closes the account while an intent or payment is in flight, the existing Authorization Fence and payment transaction ordering must decide the outcome; no evidence or entitlement may be recreated after the fence wins.

This is a candidate design, not an approved retention/legal conclusion. Before adding evidence columns to `payments`, the owner/legal retention policy must identify the lawful purpose, access restrictions, and retention period for this minimum payment/consent evidence. The current project documents do not establish that legal basis or retention period.

## 5. Existing subscriptions and recovery

- Do not silently grandfather a subscription merely because Telegram currently reports `active` or the database says `auto_renew=1`.
- An existing subscription without an exact recurring-consent artifact must not be treated as having proved consent for a future automatic renewal.
- Provider receipt and administrator inspection continue to reconcile provider state only; they cannot create or replace user consent.
- Recovery must not enable `auto_renew=true` unless the exact paid order has valid recurring-consent evidence and the Authorization Fence permits the action.
- A confirmed provider `canceled` receipt may reconcile a disable-only state; it never creates consent.
- The treatment of any already-active subscriptions without evidence requires an explicit transition policy. The known project setup has no real customers or production payment history, but production data was not inspected in this work.

## 6. Required TDD acceptance matrix

Tests must be authored first and run on the exact candidate commit when the test environment is available.

### Disclosure and callback
1. The selected tariff screen shows the exact configured amount and 30-day recurring interval.
2. It explicitly states automatic recurring charges and the cancellation command.
3. Merely viewing the disclosure creates no consent.
4. Only the dedicated affirmative callback creates order-bound consent evidence.
5. Group, foreign-chat, malformed, or unsupported callback is rejected without creating an intent.
6. A stale callback after price/version/period change cannot create an invoice and instead requires fresh disclosure.
7. The persisted text hash matches the exact text rendered to the user.

### Order and pre-checkout
8. Consent is bound to one exact payload, user, plan, amount, currency, period, and disclosure version.
9. A valid exact consent allows the existing invoice reservation flow.
10. Missing consent blocks invoice creation.
11. Changed plan, amount, currency, period, version, or text hash blocks pre-checkout.
12. Another user's payload or consent cannot be replayed.
13. Duplicate callback/retry cannot create duplicate invoice operations or silently change the consent timestamp/evidence.
14. General terms acceptance remains a separate required check.
15. Storage failure at disclosure acceptance or pre-checkout fails closed.
16. Existing payment-intent lease, ExternalOperation identity, and unknown-outcome behavior remain unchanged.

### Settlement and recovery
17. Successful first recurring settlement transfers the exact consent evidence to retained payment evidence atomically with payment settlement.
18. Renewal settlement correlates to the original subscription order's consent evidence; it does not mint a new consent.
19. Missing or invalid consent routes a confirmed payment to review rather than silently granting recurring entitlement.
20. Admin `enabled` observation and provider `active` receipt cannot bypass missing consent.
21. Recovery cannot enable auto-renew without the exact consent evidence.
22. A canceled provider receipt can disable but cannot create consent.
23. Consent evidence cannot be transferred to a different charge, user, order, or subscription chain.

### Lifecycle and concurrency
24. Privacy revoke racing with consent acceptance/invoice reservation serializes through the approved lock order.
25. Account close racing with consent acceptance/invoice reservation cannot leave a post-close intent.
26. A fence that wins first prevents new invoice preparation and auto-renew enablement.
27. A payment already confirmed by Telegram but blocked from safe settlement is preserved for manual review; no automatic entitlement is granted.
28. Retained payment evidence remains available only through the approved narrow accounting/refund/recovery purposes, not ordinary product-data access.

### Backend parity
29. SQLite tests cover exact consent storage, atomic reserve, pre-checkout, settlement transfer, rollback, and lifecycle races.
30. PostgreSQL must fail closed until the corresponding Payment UoW adapter/schema migration is implemented and parity tests pass.
31. No test may claim production/Telegram behavior based only on mocks.

These are required future tests, not tests executed by this document.

## 7. Implementation order and gates

1. Resolve the minimum evidence retention/access decision and legal wording owner review.
2. Inspect exact SQLite and PostgreSQL payment schema ownership/migration conventions; do not add ad-hoc DDL.
3. Write failing focused tests for the consent disclosure, callback, intent, pre-checkout, settlement, recovery, and lifecycle boundaries.
4. Implement the smallest additive change using the existing PaymentIntent capability, Payment UoW, and settlement capability.
5. Add the minimum retained payment evidence only after the retention decision is approved.
6. Run focused tests, existing payment tests, and full suite on the exact candidate commit.
7. Re-run static caller/transaction/lock-order review and adversarial review.
8. Keep PostgreSQL production use fail-closed until adapter and schema parity are independently verified.
9. Only after code/test gates pass may separate owner approval be requested for production DB migration, payment flags, Telegram live validation, and deployment.

## 8. Explicit non-actions

This document does not change application code, tests, SQL/DDL, migrations, runtime flags, configured prices, Telegram messages in production, Neon/PostgreSQL data, Infrlo, CI, merge, or deployment.

No tests were run. The test/CI quota and local execution constraints remain unchanged. No legal conclusion is made.

## 9. Source references

- `docs/generation-g331-auto-renew-consent-evidence-audit.md`
- `docs/generation-g332-subscription-purchase-renewal-cancellation-flow-audit.md`
- `docs/generation-g337-recurring-consent-enforcement-audit.md`
- `docs/generation-g436-recovery-auto-renew-evidence-source-audit.md`
- `docs/generation-g437-hybrid-recovery-provider-evidence-feasibility.md`
- `docs/generation-g438-hybrid-recovery-tdd-test-plan-and-gates.md`
- `docs/generation-g439-provider-state-versus-recurring-consent-correction.md`
- `commercial.py`
- `commercial_storage.py`
- `payment_intent_service.py`
- `transaction_uow.py`
- `sqlite_payment_capabilities.py`
- `sqlite_user_data_capabilities.py`

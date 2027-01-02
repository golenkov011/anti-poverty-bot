# G439 — correction: provider auto-renew state is not user recurring consent

Дата: 29.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Базовый HEAD: fc730e7c2f0c08adcf0444638e1fef78da4ec32e
Режим: cross-audit of approved hybrid policy against prior recurring-consent audits; no code/schema/test changes.

## 1. Critical correction

The G436 hybrid decision and G437/G438 technical plans must be interpreted narrowly.

They describe how recovery determines the observed provider auto-renew state:
- provider-confirmed Telegram receipt, if exact and unambiguous;
- otherwise a documented operator inspection of the current Telegram state;
- ambiguity/conflict -> manual review.

They do not establish or create the user's legal/product consent to recurring billing.

Therefore neither:
- Telegram receipt with state='active';
- Telegram subscription chain auto_renew='enabled';
- an administrator's manual observation that Telegram currently shows auto-renew enabled;
- nor an administrator's enabled command argument

is, by itself, sufficient proof that the user separately saw and accepted recurring billing terms.

## 2. Existing source evidence

The earlier source audits remain applicable:
- G331 generation-g331-auto-renew-consent-evidence-audit.md;
- G332 generation-g332-subscription-purchase-renewal-cancellation-flow-audit.md;
- G337 generation-g337-recurring-consent-enforcement-audit.md.

Their findings:
- current terms acceptance is a general service-terms marker, not a separate recurring-billing consent;
- existing terms_acceptances does not contain a distinct recurring-consent artifact;
- current purchase/pre-checkout path does not enforce a separate recurring-consent record;
- current code does not retain the exact recurring disclosure text/version that the user accepted;
- Telegram's recurring payment/active state is provider/payment state, not proof of the user's informed acceptance of the recurring disclosure;
- administrator confirmation records an observation about Telegram's current state, not a user act of consent.

No live Telegram client or production database was inspected in these audits, so no claims are made about the exact warning/consent UI shown by Telegram itself or actual production records.

## 3. Corrected hybrid decision semantics

The approved hybrid is retained for reconciliation of provider state, with this required separation:

| Evidence | What it proves | What it does not prove |
|---|---|---|
| Exact Telegram active receipt | Provider-reported active state for exact bot/user/chain | User saw/accepted our recurring terms |
| Exact Telegram canceled receipt | Provider-reported canceled state for exact chain | Whether user consented earlier |
| Manual admin inspection | Admin observed current state in Telegram | User consent or historical consent wording |
| Existing auto_renew DB field | Previously stored application/provider state | Current provider state or consent |
| Explicit recurring-consent artifact bound to user/order/version | User accepted the exact recurring disclosure, if artifact is valid and applicable | Current provider state |

Rules:
1. Provider receipt wins over contradictory operator observation only for provider-state reconciliation.
2. Operator attestation is fallback only when no exact provider receipt exists; it must not override a conflicting/ambiguous receipt.
3. Enabling or restoring auto_renew=true requires a separately approved and verified user recurring-consent basis.
4. Until that consent basis exists and is enforced, recovery must not set or restore auto_renew=true solely from provider active or operator enabled.
5. If provider currently reports enabled but no valid recurring-consent artifact can be established, do not pretend provider state is disabled. Preserve the observed state as evidence, stop automatic enablement, and route the discrepancy to manual review/approved cancellation or refund handling.
6. A confirmed canceled provider receipt may reconcile a disable-only state; it cannot grant entitlement or imply consent.
7. Authorization Fence rules remain higher priority: blocked lifecycle state prohibits recovery entitlement and auto-renew enablement regardless of evidence.

## 4. Effect on G437/G438

G437's suggestion that operator attestation may serve as fallback for the enabled|disabled recovery choice is narrowed: it may attest to observed provider state, but it is not sufficient authorization to enable recurring billing.

G438 tests must therefore assert:
- provider active receipt does not bypass missing/invalid recurring consent;
- admin enabled observation does not bypass missing/invalid recurring consent;
- valid exact recurring-consent evidence is required before enabling;
- provider canceled may disable without creating consent;
- no receipt + admin disabled can conservatively preserve disabled state;
- conflict/ambiguity remains manual review;
- no auto-renew is re-enabled after PRIVACY_REVOKE or ACCOUNT_CLOSE blocked Fence.

The existing 31-test G438 list is a planning checklist, not tests that have been executed. It must be amended before TDD implementation.

## 5. Required owner decisions before implementation

1. Approve a distinct recurring-billing disclosure and consent step in the user purchase flow, including exact recurring interval, amount/price per period, and cancellation method, subject to legal review.
2. Approve the minimum durable consent evidence fields and retention/access policy. Reuse an existing suitable audit store if possible; no new table is assumed.
3. Decide whether current active subscriptions without an explicit retained recurring-consent artifact must be treated as no-consent for future automatic renewals, or require a separately reviewed transition policy. Do not silently grandfather them.
4. Decide how blocked recovery after PRIVACY_REVOKE / ACCOUNT_CLOSE is handled when payment is proven: manual review only, or an explicitly approved refund-only compensation path.

Until these decisions are made, the safe default is: do not automatically enable auto-renew during payment recovery. Preserve evidence and keep the case in manual review where provider state and consent basis diverge.

## 6. Scope and verification

This correction is a source-policy reconciliation only. It does not implement recurring consent, alter user-facing terms, change invoice/pre-checkout behavior, write tests, change schema, access production DB/Neon, call Telegram, run CI, merge or deploy.

Reviewed:
- G331, G332, G337;
- G436, G437, G438;
- commercial.py recovery handlers;
- commercial_storage.py recovery confirmation schema and finalizers;
- subscription_update_service.py T2 receipt application.

No tests executed.
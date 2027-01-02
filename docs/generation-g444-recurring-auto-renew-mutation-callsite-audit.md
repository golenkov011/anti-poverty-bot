# G444 — recurring auto-renew mutation callsite audit

Date: 2026-12-29  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Base HEAD: `93a2f1463f5e2a84e7707ccfcd902c3a2daa67a6`  
Scope: read-only audit of recurring auto-renew activation and synchronization paths after G440/G441/G443.  
Status: source callsite audit only; no runtime or test verification.

## 1. Executive result

The current production payment handler uses the fenced payment-settlement service. The audited live route does not call the older direct-storage `activate_subscription()` helper or `sync_subscription_auto_renew()` helper.

The current implementation therefore has a consent check on the primary first-payment and renewal settlement route, and on the subscription-update application route. The two older direct-storage helpers remain in the repository and should be treated as legacy-only until a separate cleanup/migration decision.

## 2. Live first-payment and renewal settlement

The Telegram successful-payment handler in `commercial.py` calls `settle_telegram_payment_event(charge_id, user_id)`.

`payment_confirmation_service.py` performs:
1. one `FINALIZE` payment UoW;
2. Authorization Fence lock;
3. payment-scope lock;
4. blocked-fence review instead of entitlement activation;
5. settlement capability invocation only when the fence permits it.

In `SQLitePaymentSettlementCapability.settle_confirmed_payment()`:
- first recurring settlement requires the exact recurring-consent artifact on the matching payment intent via `_has_recurring_consent(intent, now)`;
- renewal settlement requires valid recurring-consent evidence on the original paid payment;
- the consent evidence is copied to the retained payment row in the same transaction;
- subscription and chain auto-renew state are written only after these checks.

A failed or missing consent does not become an enabled subscription; the event is parked for review.

## 3. Telegram subscription-state updates

`subscription_update_service.apply_subscription_update()` acquires Authorization Fence before the payment lock and resolves one exact durable provider receipt against the matching subscription chain.

`SQLiteSubscriptionUpdateApplicationCapability.apply_update()` independently re-reads the exact payment, chain and active subscription. A provider `active` state without valid recurring-consent evidence on the original paid payment is moved to review; it is not applied as an auto-renew enablement.

The provider's observed state is therefore evidence about provider state, not a substitute for user consent.

## 4. Administrative recovery

The first-payment and renewal recovery handlers accept an operator's observed `enabled|disabled` state, but this is not treated as consent.

The recovery capability checks recurring-consent evidence:
- during claim when the operator selects `enabled`;
- again during final recovery, after the fence and payment locks have been acquired.

A stale or previously claimed confirmation cannot bypass the final consent check. Missing or malformed evidence prevents auto-renew enablement. Recovery with `disabled` remains distinct from enabling recurring billing.

## 5. Legacy direct-storage helpers

Two legacy helpers remain in `commercial_storage.py`:

- `activate_subscription()` directly writes the first recurring subscription with `auto_renew=1` and creates an enabled chain. It does not accept or validate the G440 recurring-consent artifact and does not use the fenced payment UoW.
- `sync_subscription_auto_renew()` directly changes the local subscription and chain flags under the legacy payment-user lock. It does not itself validate recurring-consent evidence or acquire the Authorization Fence.

The runtime handler modules reviewed for this audit do not import or call these two helpers. The current successful-payment handler calls the fenced settlement service instead. Existing tests use `activate_subscription()` as a convenient legacy fixture/setup helper.

**Disposition:** do not use either helper in new production paths. Do not delete or rewrite them in this audit: first migrate their test/setup callers to explicit fixtures or the current service, then remove or hard-disable them in a separately reviewed change. Until that is done, their presence is a maintenance hazard if a future handler starts calling them.

## 6. Residual release gates

1. Run the focused recurring-consent, settlement, subscription-update and recovery tests on the exact candidate SHA.
2. Run the complete test suite.
3. Review and remove or hard-disable the legacy direct-storage helpers after their test-only callers have been migrated.
4. Verify PostgreSQL behavior only after purpose-bound PostgreSQL adapters and parity tests exist.
5. Complete legal review of disclosure wording, consent evidence purpose, access and retention before accepting commercial payments.

## 7. Verification and non-actions

- Static source inspection only; no tests, compile, CI or production runtime checks were run.
- No PostgreSQL/Neon/SQLite production database was accessed or changed.
- No Telegram API was called.
- No payment settings, secrets, environment variables or deployment settings were changed.
- No merge, PR or deployment was performed.

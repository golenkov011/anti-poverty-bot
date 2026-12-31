# G490 — administrative queue and AI/payment recovery hardening

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Source HEAD before this document: `212d0ade60cf84e971f0e159d1e05584fc6d8ac9`

## Scope

Follow-up source review of the administrative payment and AI queues, based on the current integration branch. This document records narrow source changes and remaining lifecycle-policy boundaries. It is not a production or runtime verification report.

## Changes made

### 1. Payment event queue projection

The `list_pending_telegram_payment_events()` administrative projection no longer selects the raw Telegram invoice `payload`. The exact event getter used by payment evidence/reconciliation remains unchanged and still returns the payload where exact matching requires it.

The existing storage regression test asserts that queue rows do not contain the `payload` key. The handler test separately asserts that payload is not rendered.

### 2. Subscription chain list projection

`list_telegram_subscription_chains()` no longer uses `SELECT *`. It selects only the fields needed for chain diagnostics and the current admin output. Raw `invoice_payload` and internal `review_reason` are excluded from list results.

Exact chain lookup remains unchanged for code/tests that need the full row. Tests that inspect `review_reason` now use the exact chain getter rather than the list projection.

### 3. Payment recovery queue response bound

`/payment_recovery_pending` now caps its Telegram response at 3,900 characters, consistent with the other admin queue handlers. A regression test creates a large synthetic queue response and asserts the bound.

### 4. First-payment and renewal recovery preparation

Both preparation functions had an invalid reference to `bot_identity`, which is not an argument or module global in either function. They also loaded the payment HMAC keyring even though preparation does not consume provider evidence.

The invalid reference and unused keyring load were removed. Preparation still runs inside the existing Payment Recovery UoW and keeps the required order:
1. resolve the candidate user;
2. lock Authorization Fence;
3. stop when the fence blocks dispatch;
4. lock the payment scope;
5. prepare the exact first-payment or renewal confirmation.

Provider bot identity and HMAC keyring remain required in the later claim and recovery steps, where exact provider evidence is checked. This correction does not weaken the provider evidence gate.

The older G433 finding that recovery preparation/execution lacked a fence is superseded by the current first-payment and renewal source paths. Read-only recovery queue access is a separate matter and remains part of the unresolved admin lifecycle-read policy.

### 5. Legacy AI reconciliation evidence label

The current legacy AI reconciliation commands accept usage/cost values entered by an authenticated administrator after checking the provider console. The application does not independently receive or verify a provider receipt in this workflow.

The prepare and completion messages now explicitly label the action as **operator attestation**, and state that the entered values are not an independent provider receipt. The handler docstring and test name were aligned with this evidence type.

This is a presentation/semantics correction only. It does not add provider evidence, a new evidence column, a new UoW, or a lifecycle fence. The legacy AI reconciliation path remains a separate architecture gate described in G467.

## Administrative surfaces reviewed

| Surface | Current source-level observation |
|---|---|
| `/ops_status` | Aggregate counts and oldest ages only; no direct user/charge identifiers or amounts. |
| `/ops_external_pending` | Bounded operation metadata; no user IDs or provider payloads. |
| `/ai_requests_pending` | Request ID, user ID, period, reserve and creation time; no prompt, answer or financial profile. |
| `/payment_events` | Charge/user IDs, amount/currency, recurring marker, expiry, status, fixed diagnostic reason and received time; invoice payload excluded from storage projection. |
| `/payment_review` | Human-readable allowlisted reason labels; persisted HMAC audit references are not displayed. |
| `/payment_recovery_pending` | Charge/user/admin IDs, auto-renew selection, status and time; bounded response. |
| `/chain_cancel_pending` | Charge/user/admin IDs and review timestamps/status; read-only. |
| `/subscription_chains` | Chain/user identifiers and operational state; invoice payload and internal review reason excluded from list projection. |
| `/payment_reconcile` | Reads Telegram Stars history and shows bounded candidate charge/user IDs, plan, amount and date; no automatic activation. |
| `/subscription_audit` | Shows user ID, plan, amount, payment count and date; payload and sample charge IDs are not rendered. |

All reviewed message handlers check `ADMIN_TELEGRAM_ID` and are within the commercial router's private-chat message filter. These checks are not equivalent to a lifecycle read policy.

## Remaining open boundaries

1. **Admin lifecycle reads:** several read-only queues still expose retained user/payment identifiers without a unified purpose-bound read policy for `PRIVACY_REVOKE` and `ACCOUNT_CLOSE`. This remains an owner/legal decision; do not silently use `dispatch_blocked` as a universal read prohibition.
2. **Legacy AI reconciliation:** `prepare_ai_request_reconciliation()`, `claim_ai_request_reconciliation()` and `reconcile_ai_request()` still use direct storage transactions rather than the target fence-first AI_EVIDENCE UoW. G467 explains why legacy reserved rows are ambiguous and why they must not be automatically released or converted into provider-verified outcomes. The current manual path is visibly labeled as operator attestation, but it is not the final AI evidence architecture.
3. **Production parity:** source inspection cannot establish which commit is running in Infrlo or whether production settings match the integration branch.

## Verification limits and non-actions

- Source blobs and branch head were checked through GitHub.
- Tests were authored/updated but not executed; no test is reported as passing.
- No local pytest/compile run was available.
- GitHub Actions was not started; quota was not rechecked.
- No DB, Neon, Infrlo, Telegram, AI provider, payment provider, or production setting was accessed or changed.
- No migration, merge, PR retargeting, or deployment was performed.

This document records source-level corrections and open gates, not commercial launch approval.

# G483 — payment recovery provider-evidence provenance and exact receipt precedence

Date: 2026-12-30
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Reviewed HEAD: `382b59cf4912d2320d15d3cc5ab0433e2f06cc30`
Scope: source/schema decision packet only. No source implementation, migration, database, Telegram, CI, merge, or deployment action is authorized by this document.

## 1. Decision required

The approved G436 hybrid policy says an exact, unambiguous Telegram subscription-update receipt takes precedence over a manual operator observation. Manual observation is a fallback only when no exact receipt exists. A conflicting or ambiguous receipt must remain in manual review and must not silently fall back to the operator's choice.

Current recovery code does not yet enforce that precedence. The first-payment and renewal recovery confirmation flow stores an operator-selected `auto_renew` boolean, administrator ID, timestamp and status. It does not record whether the state came from an exact provider receipt or an operator observation, nor a receipt identity. The recovery capability does not currently query `telegram_subscription_update_inbox`.

This is a source-level gap, not evidence that a real payment was incorrectly recovered. No production data was inspected.

## 2. Relevant current contracts

- G436: exact provider receipt has priority for provider state; operator inspection is an explicit fallback; conflict or ambiguity means manual review.
- G439: provider-reported active state and operator observation do not establish user recurring-billing consent. Enabling auto-renew still requires the separate exact order-bound recurring-consent evidence.
- G440: recurring consent is stored with the payment intent and retained payment record; retention/legal purpose for that consent evidence remains a separate gate.
- G443: provider-observation provenance is still incomplete.
- Current `PaymentRecoveryCapability` already executes under one caller-owned `PAYMENT_RECOVERY` UoW after Authorization Fence and payment-scope locks.
- `telegram_subscription_update_inbox` already stores bot identity, update ID, user ID, HMAC payload digest, digest algorithm/key version, provider state, receipt time, status, chain initial charge ID and sequence epoch.
- `payment_recovery_confirmations` is already removed by the existing privacy-revoke and account-close product-data cleanup. It is a short-lived recovery workflow record, not the retained payment ledger.

## 3. Recommended implementation boundary

Implement provider-evidence lookup inside the existing fenced `PAYMENT_RECOVERY` UoW. Do not open a second connection or call a separate read service after the fence/payment lock has been acquired.

### 3.1 Exact matching

The recovery path should receive the current bot identity from the trusted Telegram runtime, then compare receipts only for the exact recovery user and candidate invoice payload.

- Recompute the payload digest using the receipt's stored HMAC algorithm/key version and the existing payment HMAC keyring.
- Never store or log the raw invoice payload as evidence.
- For first-payment recovery, match the receipt to the exact candidate intent/payment payload and user. A receipt may exist before a subscription chain is created.
- For renewal recovery, additionally require the exact existing chain's initial charge identity and matching payload digest.
- Reuse the current subscription-update sequence/epoch rules; do not invent a second ordering algorithm.
- Treat missing HMAC key, unsupported algorithm, conflicting update identity, multiple incompatible receipts, or a `needs_review` receipt as ambiguity. Do not fall back to manual attestation in those cases.

### 3.2 Evidence precedence

1. One exact, unambiguous provider receipt: its state determines the provider-observed `auto_renew` value. A contradictory operator value must be rejected, not substituted.
2. No exact receipt and no ambiguous/conflicting candidate: allow the existing explicit two-step operator observation fallback.
3. Ambiguous or conflicting receipt: keep the case unresolved for manual review.
4. Regardless of evidence source, `auto_renew=true` is allowed only with valid recurring-consent evidence on the exact original paid order.
5. A blocked Authorization Fence prohibits recovery/enablement regardless of receipt or operator observation.

A provider `failed` receipt is not evidence that auto-renew is enabled or disabled. It must not be coerced into either boolean.

### 3.3 Minimal provenance

Prefer extending the existing short-lived `payment_recovery_confirmations` row rather than adding a new table or overloading ExternalOperation audit events.

Candidate nullable columns:
- `evidence_source`: `provider_receipt` or `operator_attestation`;
- `provider_bot_identity`: populated only for `provider_receipt`;
- `provider_update_id`: populated only for `provider_receipt`.

The existing `auto_renew` field carries the observed provider state; the existing claim timestamp records when the operator completed the second step. The provider receipt's `received_at` remains in its canonical inbox row.

Constraints must enforce:
- pending confirmations have no claimed evidence source;
- operator attestation has no provider receipt identity;
- provider receipt source requires both bot identity and positive update ID;
- a provider receipt identity cannot be partially populated;
- evidence source and provider identity are immutable once the confirmation is claimed, except through the existing stale-claim reset path.

The fields remain subject to the existing lifecycle deletion of recovery confirmations. Do not copy this short-lived provenance into retained payment consent fields.

## 4. Required regression tests

Tests must be authored first and executed on the exact candidate before claiming RED/GREEN:

1. Exact matching provider `active` receipt overrides/rejects a contradictory operator `disabled` value.
2. Exact matching provider `canceled` receipt overrides/rejects a contradictory operator `enabled` value.
3. Provider `active` does not enable auto-renew without exact recurring user consent.
4. No exact receipt permits explicit operator attestation fallback.
5. A conflicting update identity or `needs_review` receipt blocks fallback.
6. Unsupported HMAC algorithm or unavailable key version blocks fallback.
7. Wrong bot identity or wrong user receipt is not used.
8. First-payment receipt matching works without an existing subscription chain.
9. Renewal receipt must match the exact initial chain identity.
10. Multiple incompatible exact receipts produce manual review.
11. A receipt arriving or changing to ambiguous after claim is revalidated before final recovery.
12. Provider evidence and recovery mutation roll back together on injected database failure.
13. Privacy revoke/account close winning the fence race prevents recovery and removes short-lived confirmation provenance.
14. Both SQLite and PostgreSQL paths fail closed until the corresponding backend adapter and parity tests exist.

## 5. Migration and compatibility boundary

This requires an additive, versioned schema change to `payment_recovery_confirmations` and an explicit migration/readiness contract. Do not add columns through ordinary startup DDL or silently extend the current migration runner without checking when the commercial table is created.

Before implementation:
- confirm the explicit migration runner can safely require the existing commercial table at the correct bootstrap stage;
- preserve pending/processing confirmation semantics for existing rows by leaving provenance NULL until a fresh confirmation is claimed;
- do not infer provider evidence for legacy rows;
- make old or incomplete evidence fail closed;
- keep normal startup read-only.

No migration should be applied to a database as part of this source-only work.

## 6. Owner approval requested

**O483-01 — approve option A**:

A. Approve the exact-receipt-first implementation described above, using the existing fenced `PAYMENT_RECOVERY` UoW, existing Telegram update inbox/HMAC keyring, and three nullable provenance columns on the existing short-lived `payment_recovery_confirmations` table. No new table, no raw payload storage, no new user consent semantics, and no production/database application.

Alternative B: keep operator attestation only and explicitly defer provider-receipt precedence. This would require revising the G436 hybrid policy and would leave the exact-receipt priority unimplemented.

Approval of option A would authorize source and test authoring plus the versioned migration artifact/readiness tests only. It would not authorize running the migration, touching any database, enabling payments, calling Telegram, merging, or deploying.

## 7. Verification and non-actions

- This packet is based on static source inspection at the reviewed branch HEAD.
- No tests, compile, CI, or runtime checks were run.
- No database or migration was executed.
- No Telegram/provider API was called.
- No payment settings, secrets, production environment, merge, or deployment were changed.

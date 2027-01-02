# G487 — Telegram subscription receipt and conflict retention audit

Date: 2026-12-30  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Reviewed source HEAD: `a50b04edca7e7fa5996e6754c12ddedd41696936`  
Scope: static review of Telegram subscription-update inbox/conflict data and privacy lifecycle deletion. Documentation only.

## 1. Finding

The G484 schema added two durable tables:

- `telegram_subscription_update_inbox`: bot identity, Telegram update ID, user ID, keyed invoice-payload digest, digest/key versions, provider state, received/processed timestamps, receipt status, chain initial charge ID, sequence epoch and bounded failure reason.
- `telegram_subscription_update_conflicts`: bot identity, update ID, user ID, incoming fingerprint and received timestamp.

The raw invoice payload is not stored in these two tables. However, the records are **not anonymous**: they retain a direct user ID and provider/chain identifiers, and the HMAC digest remains linkable through the application's keyring.

## 2. Current lifecycle behavior

The current `SQLiteUserDataLifecycleCapability` deletion allowlists explicitly exclude:

- `telegram_subscription_update_inbox`;
- `telegram_subscription_update_conflicts`;
- retained payment ledger and subscription-chain records;
- ExternalOperation records and audit evidence.

Privacy revoke and account-close do delete short-lived `payment_recovery_confirmations`, but they do not delete the new inbox/conflict rows. The behavior is consistent with the code comment that payment and operational evidence are retained, but G179 and the existing privacy inventory predate this G484 schema and do not yet describe these two tables at field level.

## 3. Risk

The retention purpose and duration for the two new tables are not defined by the schema or the lifecycle code. Without an explicit policy, the application may retain user-linked provider event metadata indefinitely, including conflict fingerprints that are not needed for every ordinary payment lookup.

Deleting all rows immediately on privacy revoke/account close could also remove evidence needed to resolve duplicate Telegram update identities, delayed delivery, or an uncertain subscription state. A blanket delete is therefore not recommended as an unreviewed code change.

## 4. Decision required before changing lifecycle behavior

The product owner and legal reviewer should decide:

1. Whether inbox receipts and conflict records are retained as payment/subscription operational evidence after privacy revoke and account close.
2. Whether the two tables need different retention periods: processed receipts, pending/needs-review receipts, and conflict fingerprints have different operational value.
3. Whether a bounded retention/compaction policy can preserve the minimum bot/update identity needed for replay/conflict prevention while removing user-linked fields after the dispute window.
4. Whether access to these tables must be restricted to a narrower admin/reconciliation role and whether access is audited.
5. How the privacy notice and `docs/privacy-data-inventory.md` should describe these exact fields, purposes, and retention periods.

Until these decisions are approved, preserve current behavior and do not add a cleanup job, cascade, or deletion to privacy revoke/account close.

## 5. Safe interim controls

- Keep raw invoice payloads out of the new inbox/conflict tables and all logs.
- Keep HMAC key material outside the database and restrict access to the keyring.
- Keep the existing bounded receipt scan fail-closed when it is truncated.
- Keep ambiguous/conflicting events in manual review rather than silently discarding them.
- Do not use the test-only or source-only state as evidence that production retention has been validated.

## 6. Verification and non-actions

- This is a static source/documentation audit.
- No tests, compile, CI or runtime checks were run.
- No SQLite, PostgreSQL, Neon, Infrlo or production database was opened or modified.
- No retention cleanup, migration, Telegram/provider API call, payment setting, merge or deployment was performed.
- No legal basis or retention duration is approved by this document.

## 7. Relationship to prior decisions

- G179: existing privacy notice/source/deletion conformance and unresolved retention decisions.
- G323/G324: lifecycle deletion boundaries, retained payment records and concurrency protections.
- G483/O483-01: provider receipt evidence and exact recovery precedence.
- G484/O484-01: durable Telegram subscription-update inbox/conflict schema.
- G487: records the new table-level retention gap without changing the approved lifecycle behavior.

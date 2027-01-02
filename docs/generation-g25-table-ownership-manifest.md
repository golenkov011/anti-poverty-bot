# G25 — provisional table-level ownership manifest

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: provisional static proposal derived from G11/G19/G24; not owner-approved and not executable.

## 1. Purpose

G24 showed that function classifications cannot be treated as table ownership. G25 creates a separate table-level proposal with one proposed primary owner class per table. It includes the 26 current manifest tables plus 8 Generation Foundation tables proposed by G5/G16/G17.

Machine-readable file: `docs/generation-g25-table-ownership-manifest.json`.

## 2. Key ownership proposals

**PRODUCT / generation-scoped:** user_answers, diagnostic_progress, financial_snapshots, action_plan_revisions, plan_diagnostic_links, action_tasks, task_schedule_events, task_reminders, user_reminders, expense_breakdowns. user_answers_v2 needs schema review before mapping.

**CONSENT_EVIDENCE / separate immutable ledger:** privacy_acceptances, ai_consents, terms_acceptances and proposed immutable_consent_evidence_ledger. Current tables are mutable projections; do not treat them as complete immutable evidence history.

**PAYMENT / independent bounded context:** payments, payment_intents, payment_recovery_confirmations, payment_user_locks, confirmed_payment_reviews, telegram_payment_events, telegram_subscription_chains, subscription_cancel_confirmations and subscriptions. Product features consume entitlement through a controlled projection; generation cleanup must not delete payment source of truth.

**MIXED_QUARANTINE:** ai_usage, ai_requests, ai_request_reconciliation_confirmations. No backfill until global spend, per-user quota, provider reservation and external-operation lifecycle responsibilities are split explicitly under D-05.

**OPERATIONAL / new Generation Foundation:** user_data_generations, generation_user_locks, generation_operations, generation_operation_steps, generation_operation_audit, generation_notification_outbox, external deletion ledger/tombstones.

**Separate external side-effect journal (OPERATIONAL):** external_operations, external_operation_audit, external_operation_notifications. This is distinct from the generation lifecycle journal: it supports PRODUCT/PAYMENT/OPERATIONAL side-effect domains, and PAYMENT operations have no product generation_id. It does not replace payment source-of-truth or AI usage accounting.

## 3. Important caveats

- The manifest is a proposed ownership boundary, not a confirmed physical schema. PK/FK details and actual DDL must be checked against a read-only schema profile in an authorized isolated DB.
- action_tasks, task_reminders and user_reminders have overlapping function labels because schema initialization is classified PAYMENT while product CRUD is PRODUCT. G25 proposes PRODUCT ownership, subject to schema/owner confirmation.
- subscriptions has PAYMENT/MIXED function labels; G25 proposes PAYMENT source of truth.
- AI tables remain MIXED_QUARANTINE until cost and data lifecycle are explicitly separated.
- Consent projections remain separate from product generation and require immutable evidence design.
- All existing product rows require D-07 mapping/quarantine. No legacy row is automatically assigned to a newly consented generation.

## 4. Owner approvals still required

D-01/D-02/D-03/D-04/D-05/D-07/D-08/D-09/D-10 remain open where applicable. A "confirmed" label here means the logical product/payment boundary is strongly supported by current code, not that the physical schema or owner has approved a migration.

## 5. No operational change

No DB schema was read or changed, no DDL/backfill ran, no tests/Actions were run, and production/Neon/Infrlo/Telegram/AI/payment settings remain untouched.


## G29 clarification — two operation journals

The G2 draft table name `generation_operation_intents` is superseded by `generation_operations` from G5; do not create duplicate lifecycle intent tables. The generic G16/G17 external side-effect journal is separate: `external_operations`, `external_operation_audit`, `external_operation_notifications`. G25 JSON now contains 37 logical entries. All new entries remain provisional and require schema/owner review; no DDL is approved.

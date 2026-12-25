# G24 — table ownership coverage gap report

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: static comparison of G11 machine-readable function/table manifest with G19 product ownership map; no schema inspection or DB access.

## 1. Source baseline

Read back `docs/generation-function-table-manifest.json` (blob 557acb4f11775682713730859655586932706a3d):
- storage.py: 17 module-level functions;
- commercial_storage.py: 102 module-level functions;
- 119 functions total;
- 26 distinct table names referenced in the manifest.

This is a function-to-table manifest. Its function classification is not an authoritative table ownership classification. Some entries are transitive/initializer references; absence of a direct SQL table name does not prove that a function has no storage effects.

## 2. Function-class groups observed

**PRODUCT-only labels:** action_plan_revisions, diagnostic_progress, expense_breakdowns, financial_snapshots, plan_diagnostic_links, task_schedule_events, user_answers, user_answers_v2.

**CONSENT_EVIDENCE-only labels:** ai_consents, privacy_acceptances, terms_acceptances.

**PAYMENT-only labels:** confirmed_payment_reviews, payment_intents, payment_recovery_confirmations, payment_user_locks, payments, subscription_cancel_confirmations, telegram_payment_events, telegram_subscription_chains.

**MIXED-only labels:** ai_request_reconciliation_confirmations, ai_requests.

**Overlapping labels requiring table-level review:** action_tasks, task_reminders, user_reminders, ai_usage, subscriptions.

These groups describe classifications of functions referencing the table, not a final table-level decision.

## 3. Material coverage gaps

1. **Schema initializer contaminates ownership labels.** init_commercial_db is classified PAYMENT and references product-owned task/reminder tables. This causes action_tasks, task_reminders and user_reminders to appear both PAYMENT and PRODUCT. Do not copy function labels into the table manifest.
2. **AI accounting split is unresolved.** ai_usage is labelled PAYMENT/MIXED; ai_requests and reconciliation rows are MIXED. Separate global monthly spend from generation-scoped user quota only through an explicit schema/service design; do not double-count reservations or make the generic operation journal a second billing ledger.
3. **Subscription is payment-owned.** subscriptions appears PAYMENT/MIXED. Payment/renewal/charge state remains authoritative in the payment bounded context. Product generation should consume a safe entitlement projection, not own or delete the payment source of truth.
4. **Generation foundation tables are not in the existing source manifest.** Generation registry/locks, operation/step journal, audit, outbox, deletion tombstones and immutable consent evidence require new DDL inventory and ownership rules.
5. **The manifest does not cover all runtime paths.** FSM MemoryStorage drafts, Telegram message delivery, AI provider calls, worker queue payloads, database constraints, dynamic SQL, backup/restore and deletion replay need separate coverage.

## 4. Required authoritative table manifest

Before adapter DDL/backfill, create a new table-level manifest with exactly one primary owner class per table:
- PRODUCT (generation-scoped);
- CONSENT_EVIDENCE (immutable consent lifecycle, separately governed);
- PAYMENT (charge/refund/subscription source of truth);
- OPERATIONAL (global service state);
- MIXED only as a temporary quarantine state with an explicit split plan.

Each table entry must specify PK, candidate composite PK/FK, owner scope, retention, writer functions, reader functions, worker paths, all joins/UPSERT/delete paths, indexes/constraints, backfill action and rollback rule.

## 5. Safe decision status

No table ownership ambiguity is silently resolved here. D-03, D-04, D-05, D-07, D-08 and D-09 remain relevant. No DB profiling, DDL, backfill, runtime tests or Actions were run.

Structured report: `docs/generation-g24-table-coverage-gap-report.json`.

# G84 — reconciliation of G83 SQL map with table ownership manifest

Дата: 23.12.2026  
Базовый commit исходников: `45600b52104ac3c98c5b31f0d63d092139820217`  
Предыдущий пакет: G83, commit `35103966b44159021de9b7a4088806e66979edd7`  
Источник ownership: `docs/generation-g25-table-ownership-manifest.json`, blob `d2ca5a3b53655f27f58bd1c3bd99ab20b9d7e355`  
Статус: статическая сверка; схема БД и данные не читались.

## 1. Цель и результат

G83 описал, какие функции выполняют SQL над таблицами. G25 задаёт отдельный уровень — предполагаемого владельца каждой таблицы. Это разные измерения: функция может обращаться к нескольким bounded contexts, но таблица должна иметь один согласованный owner class.

Сверка подтверждает общую маршрутизацию G83, но выявляет важные уточнения:
1. `user_reminders`, `task_reminders` и `expense_breakdowns` — PRODUCT generation-scoped tables. P2 является миграционным потоком внутри PRODUCT, а не самостоятельным owner class.
2. `ai_usage`, `ai_requests` и `ai_request_reconciliation_confirmations` — MIXED_QUARANTINE. AI1 — целевой implementation track, но нельзя считать эти таблицы готовыми к AI1 backfill до разделения quota, global provider accounting и external operation responsibilities по D-05.
3. `subscriptions` — PAYMENT source of truth, но её approval status в G25 — review (D-04). Product entitlement должен быть read-only projection.
4. `plan_diagnostic_links` — PRODUCT, но approval status review; schema/key semantics требуют отдельного решения.
5. `user_answers_v2` — промежуточная legacy migration table со статусом review; не является обычной пользовательской таблицей для автоматического backfill.

## 2. Таблица согласования G83 → G25

| Таблица | SQL-функции/поток из G83 | G25 owner class | G25 approval | Migration route | Обязательное условие |
|---|---|---|---|---|---|
| `user_answers` | `get_user`, save/finalize profile | PRODUCT | confirmed | P1 | composite owner key; D-07/D-08 |
| `diagnostic_progress` | save/get/delete progress, finalization | PRODUCT | confirmed | P1 | composite owner key; D-07/D-08 |
| `financial_snapshots` | snapshot create/read/prune | PRODUCT | confirmed | P1 | composite generation ownership |
| `action_plan_revisions` | plan revision history | PRODUCT | confirmed | P1 | composite generation ownership |
| `plan_diagnostic_links` | diagnostic↔plan link | PRODUCT | review | P1 | resolve key/FK and approve before DDL |
| `action_tasks` | task CRUD, plan, carry-forward, schedule | PRODUCT | confirmed | P1 | composite user/generation/task ownership |
| `task_schedule_events` | schedule audit | PRODUCT | confirmed | P1 | composite generation owner FK |
| `task_reminders` | task schedule/queue | PRODUCT | confirmed | P2 (within PRODUCT) | generation-bound queue and delivery fence |
| `user_reminders` | settings, due queue, user reminder delivery | PRODUCT | confirmed | P2 (within PRODUCT) | generation-bound settings and queue |
| `expense_breakdowns` | save/read/expiry/delete | PRODUCT | confirmed | P2 (within PRODUCT) | context-bound owner key |
| `ai_consents` | AI consent projection | CONSENT_EVIDENCE | confirmed | C1 | replace mutable projection with immutable evidence lifecycle |
| `privacy_acceptances` | primary consent projection | CONSENT_EVIDENCE | confirmed | C1 | immutable grant/revoke evidence |
| `terms_acceptances` | terms projection | CONSENT_EVIDENCE | confirmed | C1 | immutable versioned evidence |
| `payments` | paid charge/refund ledger | PAYMENT | confirmed | PAY1 | independent payment source of truth |
| `payment_intents` | invoice/checkout intent | PAYMENT | confirmed | PAY1 | do not delete as product data without explicit payment policy |
| `payment_recovery_confirmations` | operator payment recovery | PAYMENT | confirmed | PAY1 | preserve/reconcile payment evidence |
| `payment_user_locks` | payment concurrency mutex | PAYMENT | confirmed | PAY1 | not a substitute for generation_user_locks |
| `confirmed_payment_reviews` | unmatched/ambiguous payment review | PAYMENT | confirmed | PAY1 | exact charge evidence |
| `telegram_payment_events` | Telegram durable payment inbox | PAYMENT | confirmed | PAY1 | inbox processing/reconciliation |
| `telegram_subscription_chains` | recurring chain ledger | PAYMENT | confirmed | PAY1 | exact initial/latest charge chain |
| `subscription_cancel_confirmations` | chain cancellation workflow | PAYMENT | confirmed | PAY1 | operator workflow; preserve audit |
| `subscriptions` | entitlement/cancellation/refund projection | PAYMENT | review | PAY1 | D-04; PRODUCT receives read-only projection |
| `ai_usage` | per-user quota + aggregate cost | MIXED_QUARANTINE | blocked | AI1 only after split | D-05; no backfill now |
| `ai_requests` | provider reservation/request lifecycle | MIXED_QUARANTINE | blocked | AI1 + external operation split | D-05; no backfill now |
| `ai_request_reconciliation_confirmations` | operator AI outcome review | MIXED_QUARANTINE | blocked | AI1/external operation redesign | D-05; no backfill now |
| `user_answers_v2` | legacy SQLite staging/rebuild table | PRODUCT | review | S0/P1 inspect/quarantine | do not treat as stable production table |

The table above reproduces G25's provisional ownership proposal. A `confirmed` label is not a physical schema approval and does not override D-01–D-10.

## 3. Cross-domain SQL writes that require special treatment

### 3.1 Privacy revoke / account deletion

Current `revoke_privacy_consent` and `delete_account_data` loops delete across PRODUCT, CONSENT_EVIDENCE and MIXED_QUARANTINE, and also mutate PAYMENT tables:
- PRODUCT: profile, diagnostic progress, snapshots, plans/tasks, reminder settings, expense reports;
- CONSENT_EVIDENCE: current privacy/AI/terms projections;
- MIXED_QUARANTINE: AI usage/request rows and reconciliation metadata;
- PAYMENT: `payment_intents` and `payment_recovery_confirmations` are currently deleted; `subscriptions` may be marked cancelled by account deletion; `payments` and payment audit ledgers are retained.

**Required correction to the migration plan:** these are not one product-owned delete list. Each mutation must be reclassified and authorized by its owning bounded context. Payment intent/recovery cleanup must not be silently carried into a generation-close procedure. Subscription cancellation and payment retention must remain governed by PAY1 policy and exact payment evidence.

### 3.2 AI request reconciliation

`ai_request_reconciliation_confirmations` is keyed by request_id, not user_id. Current cleanup first resolves the user's request IDs through `ai_requests`, then deletes the dependent confirmation rows. Both tables are MIXED_QUARANTINE in G25. Do not assign generation IDs or backfill until D-05 settles ownership, accounting retention and deletion semantics.

### 3.3 Reminder and plan tables

`task_reminders` and `user_reminders` are PRODUCT-owned even though G75/G83 show them in initializer and reminder-worker SQL. Their queue functions cross into `action_tasks` and subscription entitlement checks. These joins must preserve PRODUCT ownership and consume entitlement through a controlled PAYMENT projection; they must not let reminder queue code own subscription rows.

### 3.4 Payment locks vs lifecycle locks

`payment_user_locks` serializes payment operations only. The new `generation_user_locks` is an OPERATIONAL lifecycle mutex with a different lock purpose. Reusing the payment lock for consent revoke/delete/AI/product mutations would create an undocumented cross-domain lock order and is not approved by G25.

## 4. Corrected bounded-context ownership map

- **S0:** migration runner, schema version receipts, connection factory, read-only runtime readiness. Not an owner of product/payment records.
- **C1:** consent evidence ledger and projections; append-only grant/revoke lifecycle.
- **P1:** diagnostic/profile/snapshot/plan/task and schedule history.
- **P2:** expense reports and reminder settings/queues, still PRODUCT-owned and generation-scoped.
- **PAY1:** all payment, invoice, refund, subscription and chain source-of-truth tables; no product generation foreign key by default.
- **AI1:** new AI quota/request/accounting implementation only after MIXED_QUARANTINE tables are split and D-05 is approved.
- **OPS1-F / OPS1-C:** lifecycle mutex, operation journal, deletion ledger, replay/close saga and operational audit. Not yet implemented as concrete DB adapters.

## 5. Migration ordering / explicit gates

1. S0 read-only schema preflight and versioned migration framework.
2. C1 consent evidence and OPS1-F lifecycle mutex/fence/deletion receipt foundations.
3. P1 migration only after generation identity/key strategy and D-07/D-08 owner choices.
4. P2 after P1 and reminder generation/delivery fences; retain PRODUCT owner classification.
5. PAY1 separately; resolve D-04 for subscriptions, preserve payment records and exact charge chain.
6. AI1 only after D-05 split and G42/G44 accounting/request contracts are implemented.
7. OPS1-C close saga/replay after all concrete context adapters are available.

No existing data may be automatically assigned to a new consent generation without the approved D-07 evidence/quarantine procedure. No old Infrlo SQLite data is in scope.

## 6. Findings requiring updates to the consolidated register

- G83 should be read with this ownership correction: P2 is a PRODUCT migration stream, not a table owner class.
- G83 AI1 function grouping is a target route only; all three current AI tables remain MIXED_QUARANTINE / blocked.
- G83's mention of deleting payment intents/recovery confirmations is a description of current code, not an endorsement of that deletion policy.
- G25 itself remains provisional; its `confirmed` statuses do not authorize DDL or data movement.
- G34 and D-01–D-10 remain OPEN. No owner decision is inferred.

## 7. Verification and restrictions

- G25 JSON and Markdown ownership proposal were read from the exact base commit; G83 was reconciled against that manifest.
- Static review only. No DB connection, schema/data read, DDL, DML, migration, tests, compile, Actions, runtime, Neon, Infrlo, Telegram, provider, production or deployment action.
- No secrets or PR workflow changes.
- No merge, retarget, close or draft-status change.
- Release remains **NO-GO** pending owner decisions and required implementation/test evidence.

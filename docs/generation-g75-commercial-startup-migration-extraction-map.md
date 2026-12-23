# G75 — карта извлечения startup DDL и backfill из commercial_storage

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический разбор исходника; никаких миграций, DDL/DML, тестов или подключений к БД не выполнялось.

## 1. Источник и границы проверки

Прочитан текущий commercial_storage.py, blob SHA b0a823cebfc5ed294a3828258175a1f857768c2e. Разобрана функция init_commercial_db целиком до следующего module-level def.

Статически обнаружено в этой функции:
- 23 CREATE TABLE IF NOT EXISTS;
- 14 ALTER TABLE statements across 6 table names;
- 9 CREATE INDEX IF NOT EXISTS statements;
- 1 INSERT INTO task_reminders ... SELECT ...;
- 2 UPDATE patterns: action_tasks.plan_id и subscriptions.last_payment_charge_id;
- один conn.commit() в конце функции.

Это source-level inventory, а не утверждение о фактическом состоянии какой-либо БД или о том, что все ветви миграции выполнялись.

## 2. Таблицы по bounded context

| Контекст | Таблицы, создаваемые initializer |
|---|---|
| PAYMENT | payment_intents, payment_user_locks, payments, telegram_subscription_chains, subscription_cancel_confirmations, confirmed_payment_reviews, telegram_payment_events, payment_recovery_confirmations, subscriptions |
| PRODUCT | financial_snapshots, action_tasks, task_schedule_events, action_plan_revisions, plan_diagnostic_links, user_reminders, task_reminders, expense_breakdowns |
| CONSENT_EVIDENCE | ai_consents, privacy_acceptances, terms_acceptances |
| MIXED / AI | ai_usage, ai_requests, ai_request_reconciliation_confirmations |

Initializer создаёт объекты нескольких bounded contexts и затем выполняет backfill/alterations над частью этих же объектов. Его нельзя считать PAYMENT-only initializer или переносить как единый неделимый migration.

## 3. Найденные startup data mutations и риски

### M-A — backfill task_reminders из открытых action_tasks

Исходный шаблон: INSERT INTO task_reminders ... SELECT task_id,user_id,1,due_at,NULL FROM action_tasks WHERE status='open' ON CONFLICT(task_id) DO NOTHING.

- Это не только DDL: при startup создаются строки очереди напоминаний для всех открытых задач.
- Наличие user-level opt-in как delivery gate не делает backfill безвредным: очередь получает записи до проверки generation-aware occurrence identity и D-06 unknown-send semantics.
- Нельзя запускать эту вставку в production как побочный эффект импорта/инициализации.
- Миграция должна быть отдельной, ограниченной и идемпотентной; перед backfill нужно подтвердить owner/generation связи, valid due_at и действующие настройки напоминаний. Во время backfill отправка сообщений запрещена.

### M-B — backfill action_tasks.plan_id по user_id + created_at

Исходный шаблон: UPDATE action_tasks SET plan_id='legacy-' || CAST(user_id AS TEXT) || '-' || created_at WHERE plan_id=''.

- Код использует общую created_at как grouping key для legacy задач без plan_id.
- Совпадение timestamp не доказывает, что задачи относятся к одному плану; разные планы могут иметь одинаковое время, а задачи одного плана могут иметь разное.
- Это конфликтует с безопасным правилом G52: не использовать timestamp grouping, если связь неоднозначна.
- Автоматический backfill этим правилом не разрешать. Сначала определить доказуемые группы; неоднозначные строки — quarantine/review. Никаких synthetic plan IDs для таких строк.

### M-C — backfill subscriptions.last_payment_charge_id

Исходный шаблон: для active subscriptions выбирается последний paid payments.charge_id по user_id ORDER BY created_at DESC LIMIT 1.

- Это обновляет PAYMENT entitlement metadata при startup.
- Порядок только по created_at может быть неуникальным; необходима точная политика tie-break и подтверждение, что charge принадлежит именно этой subscription chain/payload/plan.
- Нельзя считать последний paid charge эквивалентом исходного Telegram cancellation charge; исходный telegram_charge_id имеет отдельную роль для отмены recurring billing.
- Требуется отдельная payment migration с reconciliation против exact Telegram event/chain evidence и явным quarantine для неоднозначных случаев.

### M-D — additive ALTER для legacy схем

В функции обнаружены условные ALTER TABLE для:
- action_tasks: schedule_locked, plan_id, supersedes_task_id;
- user_reminders: interval_hours, timezone_name, daily_time;
- payment_recovery_confirmations: user_id, auto_renew;
- payment_intents: checkout_claimed_at, checkout_query_id;
- subscriptions: auto_renew, last_payment_charge_id;
- payments: status;
- ai_usage: input_tokens, output_tokens, cost_kopecks.

Риск: schema evolution скрыта в startup code и не имеет единого versioned migration ID/checksum/receipt в этой функции. Добавление колонки не доказывает корректность исторических значений и не заменяет профиль/классификацию старых строк.

## 4. Предлагаемое разделение на migration units

| Unit | Содержимое | Зависимости и gate |
|---|---|---|
| S0 schema registry | migration registry, checksums, readiness/read-only checker | G46 contract approval; exact bootstrap baseline policy; no runtime DDL until separate permission |
| C1 consent evidence | consent tables/projections and policy references | D-02, D-03, G34; historical consent backfill only with evidence |
| P1 product base | snapshots, plans, links, tasks, schedule events, expense breakdowns | G34, D-07, final composite owner keys; no timestamp guessing |
| P2 reminder data | user_reminders/task_reminders schema and occurrence records | P1, D-06, D-03, D-10; no sends during migration |
| PAY1 payment core | intents, locks, payments, subscriptions, chains, reviews/events/confirmations | D-04, D-09, D-10; exact payment identifiers and chain reconciliation |
| AI1 AI ledger | ai_usage, ai_requests, reconciliation confirmations split into per-generation quota, global spend and external operation identity | D-02, D-05, D-09, D-10; G42/G44; do not copy current mixed table as final design |
| OPS1 lifecycle | generations, locks, lifecycle journal, external operation journal, deletion ledger integration | G34 + D-01/D-02/D-03/D-07; exact schema/adapter contract |

Order is a design proposal, not a command to execute migrations. Payment and AI must not be pulled into product generation ownership merely because their legacy rows contain user_id.

## 5. Safe extraction protocol for each migration unit

1. Freeze exact source commit and capture source schema manifest/checksum.
2. Require owner decision IDs applicable to that bounded context.
3. Require explicit permission for exact disposable source copy/test DB and operations.
4. Run read-only catalog/data profile only after permission; report aggregate counts, null/duplicate groups and ambiguous references without exposing financial payloads.
5. Write immutable migration ID, backend-specific checksum, preconditions and postconditions.
6. Separate expand from backfill; backfill uses deterministic evidence-backed mappings only.
7. Quarantine ambiguous rows and preserve source evidence; never infer missing owner, plan, charge, consent or generation.
8. Use bounded batches with durable checkpoints and idempotent rerun semantics.
9. Verify parent/child FKs, uniqueness, exact row disposition and SQLite/PostgreSQL parity.
10. Rehearse crash/rollback/restore on disposable synthetic or authorized copied data.
11. Require owner Go/No-Go before any production cutover.

## 6. Required code architecture after approval

- Startup path should invoke a schema readiness check and versioned migration runner, not inline DDL/backfill.
- Migration runner must not execute merely because a module is imported.
- Each migration has immutable ID, sequence, checksum, backend-specific artifact, dependency list, transactional/nonatomic classification, checkpoint and recovery handler.
- Product, consent, payment, AI and operational schema ownership are explicit and independently reviewable.
- Backfill code is separate from schema expansion and cannot trigger Telegram/AI/payment side effects.
- Restore flow must apply deletion tombstones and lifecycle recovery before workers are enabled.

## 7. Release blockers discovered/confirmed

1. Startup initializer currently combines DDL and data mutation across four ownership domains.
2. Legacy plan_id backfill groups by created_at without proof that grouping is unambiguous.
3. Reminder queue backfill creates due records during startup and precedes generation-aware delivery authorization.
4. Subscription last-charge backfill must be reconciled against exact payment chain evidence, not just latest timestamp.
5. Conditional ALTER operations lack an independently versioned migration registry in this function.
6. ai_usage schema changes remain blocked by the G42 global accounting / generation quota split.

## 8. Execution status and restrictions

- This document is based only on static source inspection.
- No code was changed; no DDL/DML or data profiling was run.
- No tests, compile checks, GitHub Actions or DB connections were run.
- No Neon, Infrlo, production, Telegram, AI provider, payment API, secrets or deployments were touched.
- G34 and D-01–D-10 remain OPEN.
- The old Infrlo SQLite database remains out of scope for migration.
- This design does not approve any migration, schema change, worker activation or production cutover.
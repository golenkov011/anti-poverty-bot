# G76 — crosswalk startup initializer ↔ ownership manifest ↔ migration gates

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статическое сопоставление G25/G49/G51/G75; не является owner approval и не разрешает миграции.

## 1. Источники

- G25 table ownership manifest: docs/generation-g25-table-ownership-manifest.json, SHA d2ca5a3b53655f27f58bd1c3bd99ab20b9d7e355.
- G49 backend schema manifest draft: docs/generation-g49-backend-schema-manifest-draft.md, SHA 6dbd42153a9db52dc9ed9d373212c1b847a1f71a.
- G51 migration dependency graph: docs/generation-g51-schema-migration-dependency-graph.md, SHA ef5cb31b650d30172f182c00222ff4788fe97f1e.
- G75 startup migration extraction map: docs/generation-g75-commercial-startup-migration-extraction-map.md, SHA 135318b23d2872912e2d46a9b391f5f50423e1db.

G25 содержит 37 логических таблиц: 9 PRODUCT confirmed, 2 PRODUCT review, 3 CONSENT_EVIDENCE confirmed, 1 CONSENT_EVIDENCE new, 8 PAYMENT confirmed, 1 PAYMENT review, 3 MIXED_QUARANTINE blocked и 10 OPERATIONAL new. Термин confirmed в G25 — классификация манифеста, а не утверждение владельца (см. G52).

## 2. Сопоставление 23 таблиц init_commercial_db

| Bounded context | Таблицы из initializer | Статус G25 | Migration gate |
|---|---|---|---|
| PRODUCT | financial_snapshots, action_tasks, task_schedule_events, action_plan_revisions, plan_diagnostic_links, user_reminders, task_reminders, expense_breakdowns | 7 confirmed + plan_diagnostic_links review | G34, D-07, D-08; exact parent/child key; reminder tables additionally D-06/D-10 |
| CONSENT_EVIDENCE | ai_consents, privacy_acceptances, terms_acceptances | 3 confirmed projections | D-02, D-03; replace with immutable evidence semantics; no inferred historical grants |
| PAYMENT | payment_intents, payment_user_locks, payments, telegram_subscription_chains, subscription_cancel_confirmations, confirmed_payment_reviews, telegram_payment_events, payment_recovery_confirmations, subscriptions | 8 confirmed + subscriptions review | D-01, D-02, D-04, D-09, D-10; exact charge/payload and entitlement source |
| MIXED_QUARANTINE / AI | ai_usage, ai_requests, ai_request_reconciliation_confirmations | 3 blocked | D-02, D-05, D-08, D-09, D-10; split quota, global provider accounting and external operation identity before migration |

Ни одна из 23 таблиц не получает автоматического права на миграцию только потому, что initializer уже содержит CREATE TABLE. Для PRODUCT/CONSENT/PAYMENT/AI остаются отдельные ownership и owner-decision gates.

## 3. Несоответствия, требующие отдельного внимания

### 3.1 plan_diagnostic_links
- G25 помечает таблицу как review, несмотря на то что initializer создаёт её и G54 относит к PRODUCT.
- Нужны подтверждение фактического PK/FK/unique shape, доказательство parent plan ownership и связь с generation-scoped diagnostic snapshot.
- До закрытия review нельзя включать её в автоматический parent-first backfill.

### 3.2 subscriptions
- G25 помечает subscriptions как PAYMENT/review, а не confirmed.
- Нельзя использовать subscriptions как обычную PRODUCT feature flag без точного entitlement projection и payment source of truth.
- Любой backfill last_payment_charge_id должен проверять exact chain/charge/payload evidence; timestamp-only selection недостаточен.

### 3.3 AI tables
- ai_usage, ai_requests и ai_request_reconciliation_confirmations заблокированы G25 как MIXED_QUARANTINE.
- Startup initializer создаёт их и меняет ai_usage schema, но это не означает, что текущая структура подходит для generation-safe AI lifecycle.
- Не выполнять backfill/перенос до G42/G44 accounting identity split и D-02/D-05/D-09.

### 3.4 Consent projections
- G25 подтверждает лишь proposed ownership class CONSENT_EVIDENCE, не правомерность/достаточность старых записей согласия.
- Новая immutable ledger table обозначена в G25 как new и требует отдельного решения; нельзя автоматически переносить старые projection rows в grant events.

## 4. Сопоставление миграционных действий с безопасным порядком

| Действие в текущем initializer | Новый migration unit | Нужные проверки до исполнения |
|---|---|---|
| CREATE TABLE для PRODUCT | P1 product base / P2 reminders | G34, D-07, D-08, exact key/FK/unique manifest |
| INSERT task_reminders from open action_tasks | P2 reminder data backfill | D-06, D-03, D-10; generation/opt-in/due_at proof; no sends |
| UPDATE action_tasks.plan_id using created_at | P1 plan linkage repair | D-07; deterministic evidence; ambiguous rows quarantined; no timestamp guess |
| CREATE/ALTER payment schema | PAY1 payment core | D-04, D-09, D-10; exact provider evidence, no entitlement inference |
| UPDATE subscriptions.last_payment_charge_id | PAY1 entitlement reconciliation | exact Telegram chain and paid charge correlation; tie cases to review |
| CREATE/ALTER consent projections | C1 consent evidence | D-02/D-03; immutable policy-versioned events, no implied grant |
| CREATE/ALTER ai_usage and ai_requests | AI1 AI ledger | D-02/D-05/D-08/D-09/D-10; G42/G44; no mixed-table backfill |

## 5. Migration ordering correction

Для initializer decomposition зависимость следует читать так:
1. S0 schema registry/readiness contract — сначала согласовать и реализовать как отдельный инфраструктурный слой.
2. C1 consent evidence semantics и D-02 key identity должны быть определены до переноса consent/AI permissions.
3. P1 product parent entities and exact generation keys — после G34/D-07.
4. P2 reminder tables/occurrences — после P1 и D-06.
5. PAY1 payment schema/entitlement remains separate from generation product keys; requires D-04 and payment evidence.
6. AI1 is last among data-bearing integrations until quota/global spend/external operation identities are separated and D-05 is closed.
7. OPS1 lifecycle/deletion journals must be available before destructive revoke/delete cutover; D-01/D-02 and G34 are hard gates.

Это semantic dependency order. Конкретный physical FK order должен быть подтверждён только после окончательного DDL и read-only source profile.

## 6. Важное различие между «есть в коде» и «одобрено»

- G25 proposed_owner_class — архитектурная классификация, не владелец данных в юридическом смысле.
- approval_status=confirmed в G25 — не OWNER_APPROVED и не RELEASE_VERIFIED.
- CREATE TABLE IF NOT EXISTS — не migration registry, не schema readiness proof и не гарантия фактической схемы.
- Existing ALTER/backfill — не доказательство корректности исторических строк.
- Presence of user_id в legacy row — не доказательство generation ownership.

## 7. Статус и ограничения

- Все D-01–D-10 и G34 остаются OPEN.
- G25 ownership manifest остаётся provisional; G49 остаётся source-derived draft, live DB catalog не проверялся.
- Никаких DDL/DML, миграций, DB reads, тестов, Actions, provider/Telegram, production или deploy действий не выполнялось.
- Старые Infrlo SQLite данные не читались и не мигрировались.
- Следующий шаг может быть только статическим: подготовить per-context migration contract backlog с точными входными/выходными доказательствами, не исполняя его.
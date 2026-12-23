# G74 — свежесть caller manifest и междоменные блокирующие находки

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический readback и сопоставление хешей; код и runtime не менялись.

## 1. Проверка свежести G54

Прочитан полный JSON G54: docs/generation-g54-caller-context-propagation-matrix.json, blob SHA a3d3d098596e01ec71d072239bd4268b3213db2f.

Сверены source blob SHAs из G54 с текущими файлами ветки. Все пять совпали:

| Файл | SHA из G54 и текущий SHA | Размер текущего текста |
|---|---|---:|
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | 46,574 chars |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 | 166,659 chars |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c | 2,775 chars |
| storage.py | c09a051b452123071991cea517d53b124185d91b | 20,501 chars |
| commercial_storage.py | b0a823cebfc5ed294a3828258175a1f857768c2e | 175,922 chars |

Вывод: G54 остаётся привязан к тем же версиям основных caller/storage файлов; повторная генерация 140 строк из-за изменения этих пяти файлов не требуется. Это подтверждает свежесть исходной привязки, но не заменяет проверку корректности каждого callsite.

## 2. Точные caller counts из G54

| Класс | Строк caller/API | Прямых вызовов |
|---|---:|---:|
| PRODUCT | 43 | 49 |
| PAYMENT | 65 | 74 |
| CONSENT_EVIDENCE | 18 | 19 |
| MIXED | 8 | 8 |
| OPERATIONAL | 6 | 6 |
| **Итого** | **140** | **156** |

Дополнительная детализация статического JSON:
- PRODUCT: 34 уникальных API, 22 caller-функции, 10 таблиц.
- PAYMENT: 38 уникальных API, 29 caller-функций, 13 таблиц.
- CONSENT_EVIDENCE: 7 уникальных API, 16 caller-функций, 3 таблицы.
- MIXED: 8 уникальных API, 6 caller-функций, 4 таблицы.
- OPERATIONAL: 3 уникальных API, 5 caller-функций; прямых таблиц в manifest row нет.

Во всех 140 строках entry_context_capture и immutable_context_propagation остаются UNVERIFIED, final_delivery_or_side_effect_fence — REVIEW_REQUIRED, status — NOT_CLOSED. Следовательно, 156 вызовов нельзя считать generation-safe или release-ready.

## 3. Новая находка A — bootstrap initializer пересекает bounded contexts

Статически прочитан commercial_storage.py и функция init_commercial_db. В её DDL-списке обнаружено создание 23 таблиц в одной функции:

- PAYMENT: payment_intents, payment_user_locks, payments, telegram_subscription_chains, subscription_cancel_confirmations, confirmed_payment_reviews, telegram_payment_events, payment_recovery_confirmations, subscriptions;
- PRODUCT: financial_snapshots, action_tasks, task_schedule_events, action_plan_revisions, plan_diagnostic_links, user_reminders, task_reminders, expense_breakdowns;
- CONSENT_EVIDENCE: ai_consents, privacy_acceptances, terms_acceptances;
- MIXED/AI: ai_usage, ai_requests, ai_request_reconciliation_confirmations.

G54 относит вызов init_commercial_db из main.py к PAYMENT, поскольку это один callsite/API, хотя его DDL охватывает несколько bounded contexts.

**Риск:** единый startup initializer смешивает владение схемой и жизненные циклы платежей, продуктовых данных, согласий и AI. Простое присвоение ему PAYMENT context не является корректной моделью владения.

**Требуемое решение:** в рамках schema versioning разделить DDL на явные migration units по bounded context и зафиксировать dependency order. Bootstrap должен быть только orchestrator versioned migrations, без скрытого создания/изменения схемы при импорте/старте. Это согласуется с G46/G51/G70; никакого DDL сейчас не выполнялось.

## 4. Новая находка B — revoke/delete остаются user_id-only multi-domain mutations

В commercial_storage.py прочитаны тела revoke_privacy_consent и delete_account_data.

### revoke_privacy_consent(user_id)
- Удаляет privacy_acceptances, product profile/progress/snapshot/plan/task/reminder/expense данные по user_id.
- Также удаляет ai_consents, ai_usage, ai_requests и payment_intents/payment_recovery_confirmations по user_id.
- Удаляет reconciliation confirmations через подзапрос к ai_requests.
- Не использует immutable UserDataContext/generation_id, generation lifecycle mutex, durable lifecycle operation journal или подтверждённый deletion-ledger receipt.

### delete_account_data(user_id)
- Удаляет product, consent и AI-данные по user_id.
- Удаляет payment_intents и payment_recovery_confirmations.
- Изменяет subscriptions (status/auto_renew) по user_id.
- Сохраняет часть платёжного ledger, согласно docstring, но mutation пересекает PAYMENT и PRODUCT/CONSENT/AI в одной функции.
- Не использует generation lifecycle coordinator и доказательство ledger receipt до cleanup.

**Риск:** операции отзыва и удаления не изолированы по поколению и объединяют несколько доменов с разными правилами хранения. Их текущая атомарность в одной локальной транзакции не эквивалентна межпроцессному lifecycle fence, durable recovery saga, exact payment action и deletion-ledger guarantee.

**Требуемое решение:** не переносить эти функции как есть в новый adapter. После G34/D-01–D-07/D-04 и соответствующих разрешений разложить их на lifecycle coordinator + generation-scoped product cleanup + consent evidence transition + отдельный payment boundary + AI external/accounting reconciliation. Для account_delete внешний Telegram cancellation остаётся отдельным условным шагом с exact charge identity; неизвестный результат не повторять вслепую.

## 5. Приоритеты исправления caller coverage

| Приоритет | Область | Почему критично | Следующее безопасное действие |
|---|---|---|---|
| P0 | revoke/delete lifecycle | может удалять данные и менять entitlement/payment state без generation fence/ledger receipt | согласовать G34 и D-01–D-04; оформить точные coordinator command/port contracts |
| P0 | schema bootstrap | смешивает создание таблиц разных bounded contexts и может скрывать DDL в startup | закончить schema migration registry contract; разложить таблицы по ownership manifest |
| P1 | AI calls/reconciliation | mixed ownership, in-flight revoke/delete и provider UNKNOWN | завершить G44/G45 implementation backlog после D-02/D-05/D-09 |
| P1 | reminder worker | все 13 PRODUCT calls reminder_worker остаются без подтверждённого immutable context/final send fence | привязать occurrence/lease/authorization к UserDataContext после D-06 |
| P1 | PRODUCT callers | 43 строки/49 вызовов не закрыты по context propagation | выполнять caller migration только после adapter/API readiness и разрешений |
| P1 | PAYMENT callers | 65 строк/74 вызова требуют PaymentContext, точного charge/payload identity и отдельного generation boundary | сохранить payment domain вне generation cleanup; завершить D-04/D-09/D-10 review |

## 6. Что не доказано этим аудитом

- Не выполнен runtime callgraph tracing; используется ранее сформированный статический G54 manifest.
- Не выполнялись тесты, compile, Actions, DB connection, SQL DDL/DML, миграции или data profiling.
- Не доказана корректность каждого существующего SQL predicate/rowcount/lock в runtime.
- Не доказана изоляция тестовой Neon ветки и не использовались её credentials.
- Не выполнялись Telegram, AI provider или payment API вызовы.

## 7. Статус и ограничения

- G54 source hashes совпадают с текущими пятью основными файлами.
- 140/140 caller rows остаются NOT_CLOSED; 156 direct calls не имеют доказанного immutable context propagation.
- G34 и D-01–D-10 остаются OPEN.
- Реализация adapter, schema migration, worker, lifecycle coordinator и caller refactor не начиналась этим этапом.
- Никаких изменений production, Infrlo, Neon, DB, secrets, Actions, PR workflow или deployment не было.
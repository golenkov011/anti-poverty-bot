# G9 — реестр готовности Generation Foundation к реализации

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический readiness audit и план реализации. Runtime-код, DDL, миграции, БД и окружения не изменялись. Тесты и GitHub Actions не запускались.

## 1. Назначение

G9 сводит G0–G8, продуктовую интеграционную карту, тестовую матрицу, миграционные gates и документы deletion/consent/recovery в единый реестр. Цель — определить, какие работы технически готовы к реализации, какие требуют сначала безопасного backend foundation, а какие заблокированы решениями владельца.

G9 не означает, что Generation Foundation готов к production или что текущая коммерческая версия бота уже использует generation isolation.

## 2. Сводный статус пакетов

| Пакет | Подготовлено | Реальная реализация | Следующий критерий |
|---|---|---|---|
| G0 Domain models | generation_models.py + тестовые исходники | исходники созданы; tests не запускались | разрешённый runtime test baseline |
| G1 Repository contracts | generation_repository.py + тестовые исходники | интерфейсы созданы; нет DB adapter | contract tests на обеих реализациях |
| G2 SQLite | adapter design | adapter/DDL отсутствуют | explicit test DB source, policy gates, SQLite contract suite |
| G3 PostgreSQL | adapter design | adapter/DDL отсутствуют | разрешённая тестовая PostgreSQL, реальные lock/transaction tests |
| G4 Coordinator | design | coordinator и wiring отсутствуют | согласованные consent/deletion/ledger contracts |
| G5 Journal/recovery | design | journal schema, worker, outbox отсутствуют | storage adapter + external side-effect policy |
| G6 Product integration | integration map | generation fence не включён | adapter APIs и source-level callsite closure |
| G7 Test coverage | coverage matrix | 184 declarations в пяти файлах; не запускались | полный inventory tests и новые adapter/race suites |
| G8 Migration safety | M0–M6 specification | live profile/backfill/cutover не выполнялись | тестовый источник и отдельные разрешения на этапы |
| G9 Readiness | этот реестр | статический audit | owner decisions + controlled implementation gates |

Число 184 — число объявленных test functions в пяти проверенных файлах, а не полный размер тестового каталога и не количество прошедших тестов.

## 3. Что можно реализовывать независимо от открытых решений

Эти работы не требуют подключения к БД, изменения production или выбора внешнего провайдера:
1. Уточнять pure domain models, state transition validation и serialization contracts.
2. Уточнять backend-neutral repository protocols и типизированные ошибки.
3. Подготовить общие contract test fixtures и deterministic race harness как исходники, не запуская их до разрешённого окна.
4. Завершить function-to-table inventory и source callsite mapping.
5. Подготовить schema manifest generator и read-only profiler tests на synthetic fixtures.
6. Подготовить migration dry-run planner, который читает только переданные fixture/профиль и не подключается сам к DB.
7. Подготовить runbooks, sanitized evidence formats и operator review states.
8. Проверить документационную согласованность G0–G8 и критериев acceptance.

Эти независимые задачи не должны создавать скрытые DB/network side effects и не должны менять текущий пользовательский flow.

## 4. Что заблокировано конкретными решениями

| ID | Решение/зависимость | Почему блокирует | Безопасное действие до решения |
|---|---|---|---|
| D-01 | deletion ledger provider, region, failure domain | нельзя доказать независимость журнала удаления от backup | интерфейс provider и fake adapter contracts |
| D-02 | HMAC/integrity key custody, rotation, recovery | нельзя утверждать подлинность tombstone/ledger | описать key interface/version contract, не создавать ключи |
| D-03 | consent evidence lifecycle/retention/access | нельзя определить доказательство, сроки и права доступа | pure lifecycle model и threat scenarios |
| D-04 | payment retention и pending checkout | удаление generation не должно нарушить charge/refund/recovery | оставить payment bounded context отдельно; не менять таблицы |
| D-05 | AI in-flight data/cost policy | неизвестно, как обрабатывать provider success при close/timeout | pure state machine и fake provider scenarios |
| D-06 | Telegram reminder unknown-send policy | нельзя безопасно повторять неидемпотентную отправку | envelope/fencing contracts и unknown state |
| D-07 | legacy mapping vs quarantine policy | нельзя автоматически приписать старые данные поколению | synthetic mapping fixtures и report format |
| D-08 | test DB identity and permission | запрещено подключение и live profiling без конкретного разрешения | adapter implementation against in-memory/temp DB fixtures where permitted; no real source |
| D-09 | backup/restore ownership and replay | нельзя гарантировать отсутствие resurrection | recovery protocol, test doubles and restore test design |
| D-10 | legal/consumer/tax review | нельзя финализировать коммерческие consent/retention/payment flows | сохранять explicit-consent safeguards; не принимать реальные платежи без закрытия gates |

Решения D-01–D-10 не заменяются предположениями или техническими defaults.

## 5. Рекомендуемый порядок реализации

### Track A — чистое ядро и тестовая инфраструктура
A1. Закрепить модели, переходы и canonical fingerprints.  
A2. Завершить repository/UoW contracts и error taxonomy.  
A3. Создать общие contract fixtures, deterministic barriers и fake external providers.  
A4. Добавить тесты serialization, idempotency, invalid transitions и ownership mismatch.

Выход: детерминированное ядро без DB/HTTP побочных эффектов.

### Track B — backend adapters
B1. Реализовать SQLite adapter с explicit connection factory и no-create mode.  
B2. Реализовать PostgreSQL adapter с explicit psycopg factory и persistent user mutex.  
B3. Реализовать draft schema только как тестовую миграцию в disposable test databases после разрешения.  
B4. Запустить один contract suite на обоих backend и доказать parity.

Выход: доказанные атомарность, locking, rollback, CAS и idempotency. До реальных integration tests adapter не считается production-safe.

### Track C — journal и coordinator
C1. Durable operation/step journal и audit records.  
C2. Lease/fencing и stale worker rejection.  
C3. Coordinator с exact immutable context и close saga.  
C4. Recovery/reconciliation worker и notification outbox.  
C5. Startup gate: unresolved/unknown operations разбираются до запуска product workers.

Выход: crash-safe lifecycle foundation с доказанным replay.

### Track D — продуктовая интеграция без потери функций
D1. Diagnostic/profile и snapshot/task ownership.  
D2. Plans, revisions, tasks, history, calendar and carry-forward.  
D3. Reminder envelopes, claim, pre-send/post-send fences.  
D4. Expense/debt/savings flows и FSM context binding.  
D5. AI pre-provider/post-provider/settlement/delivery fences.  
D6. Consent revoke/account delete/payment boundary.  
D7. Startup, backup, restore и deletion replay.

Ни один согласованный продуктовый модуль не исключается. Включение выполняется по пакетам с параллельной проверкой старых acceptance criteria.

### Track E — migration and release evidence
E1. Read-only profile разрешённой test DB.  
E2. Expand-only schema и migration rehearsal.  
E3. Deterministic backfill/quarantine dry-run и затем test backfill.  
E4. Dual-read parity и aggregate reconciliation.  
E5. Key/constraint cutover только после approval.  
E6. Backup/restore + deletion replay и rollback/forward-recovery rehearsal.  
E7. Full regression, race suite, operator runbook, Go/No-Go.

## 6. Критерии готовности каждого кода к интеграции

Модуль не принимается только на основании того, что он компилируется. Для каждого пакета требуются:
- owner/context boundary явно передаётся параметром, а не извлекается заново посреди операции;
- все reads/writes/joins/deletes scoped к точному user + generation;
- внешние side effects отделены от DB transactions;
- unknown outcomes не повторяются вслепую;
- CAS/rowcount и rollback проверены;
- concurrency tests используют barriers/events, не случайные sleep;
- тесты проверяют итоговое состояние всех затронутых таблиц;
- SQLite/PostgreSQL contract outcomes совпадают;
- миграция идемпотентна и имеет pre/postconditions;
- логи не содержат секретов и избыточных персональных данных;
- действующие функции и их acceptance tests сохранены.

## 7. Общие release blockers

Любой из пунктов ниже означает NO-GO для destructive lifecycle или production activation:
1. Нет подтверждённого тестового DB source и реального schema profile.
2. Не завершены реальные SQLite/PostgreSQL adapter contract tests.
3. Не доказана generation isolation во всех callsites, FSM и workers.
4. Нет проверенного journal recovery и startup replay.
5. Нет утверждённого deletion ledger/key custody и restore replay.
6. Не утверждены consent evidence, payment retention и pending checkout policies.
7. Есть неизвестные/неразобранные rows, orphans или aggregate mismatch.
8. Не пройдены backup/restore, deterministic races и полный regression suite.
9. Не закрыты необходимые legal/payment/consumer/tax review.
10. Нет отдельного owner approval для конкретной destructive migration и production action.

## 8. Безопасный план до разрешённого runtime окна

Пока действует запрет на runtime tests/Actions и live DB:
- продолжать только статические source audits и документацию;
- можно создавать pure Python models, protocols, synthetic fixtures и dry-run planners без DB/network side effects;
- не импортировать production config ради получения DSN;
- не читать secrets;
- не выполнять реальные SQLite/PostgreSQL подключения;
- не применять DDL и не менять startup/worker behavior;
- не считать статическую проверку доказательством runtime correctness.

После открытия разрешённого окна сначала зафиксировать baseline и прогнать текущие тесты на изолированном контуре. Отдельная авторизация на конкретную тестовую БД, миграцию, Actions, deployment или production action остаётся необходимой там, где она была установлена.

## 9. Решения владельца — точечный список на будущее

Для продолжения без риска потребуется отдельно утвердить:
- deletion ledger: provider/region/failure domain;
- ключи целостности: хранение, rotation, recovery owners;
- consent evidence: retention, доступ и audit;
- payment data: retention, pending checkout, subscriptions/refunds;
- AI provider outcomes: unknown result, post-close billing/data;
- reminder send outcomes: Telegram timeout and duplicate policy;
- legacy rows: legacy generation vs quarantine;
- конкретные test DB source/branch и разрешённые действия;
- legal/tax/consumer policy и финальные тексты согласий.

Ни одно из этих решений не требуется принимать прямо сейчас, чтобы продолжать безопасную подготовительную работу.

## 10. Фактически выполнено и ограничения

Создан readiness register на основе повторно прочитанных документов G6–G8 и связанных deletion/consent/recovery/backfill specs. Это статический аудит.

Runtime Python, DDL, DB, Infrlo, Neon, production и secrets не менялись/не читались. Tests и GitHub Actions не запускались. Не создавались внешние сервисы, не менялись тарифы/платежи, PR state/base/merge workflow и deployment не менялись.

## 11. Следующий пакет

Следующий безопасный пакет — G10: закрыть статическую полноту function-to-table/context-fence inventory, чтобы каждый storage function, handler, FSM transition и worker был привязан к конкретному generation context, таблице, lock/fence и тесту. Это подготовит точную карту кода для реализации и снизит риск пропустить скрытый user_id-only access path.

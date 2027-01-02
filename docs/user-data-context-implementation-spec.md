# UserDataContext — спецификация реализации и распространения контекста

Дата: 23.12.2026  
Целевая ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: implementation design; runtime-код и DDL не изменялись; тесты и GitHub Actions не запускались.

## 1. Назначение

Документ переводит Generation Foundation в пошаговый контракт реализации. Его центральное правило: пользовательский сценарий получает один неизменяемый `UserDataContext` и использует именно его до завершения сценария. Storage, FSM, workers и AI не имеют права незаметно переключить сценарий на новое поколение пользователя.

Документ не разрешает включать generation fence или destructive workflows в production. Внешний независимый deletion ledger, HMAC key management, live schema profiles и политика хранения платежных данных пока не утверждены.

## 2. Неизменяемый контекст

Целевая структура:

```python
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class UserDataContext:
    user_id: int
    generation_id: str
    generation_no: int
    consent_version: str
```

Контракт полей:
- `user_id` — внутренний Telegram subject ID; только из проверенного Telegram update/внутреннего job envelope, не из пользовательского текста.
- `generation_id` — канонический UUID, выданный сервером при создании поколения; не принимается из текста, произвольного callback data или внешнего API.
- `generation_no` — монотонный номер для аудита/диагностики; не является токеном доступа.
- `consent_version` — точная версия явно принятого privacy notice, связанная с этим поколением. AI consent хранится отдельно и не выводится из этого поля.

Создание контекста — только через coordinator API. Прямое конструирование в handlers/workers запрещено, кроме тестовых фикстур и внутреннего сериализатора job envelope.

## 3. API coordinator

Предлагаемая поверхность модуля `generation.py` (имена предварительные; при реализации сверить структуру проекта):

| API | Назначение | Условия |
|---|---|---|
| `resolve_active_context(user_id)` | Получить контекст для нового входящего сценария | Только generation state=active и действующее явное согласие; иначе отказ/состояние consent required |
| `require_context_active(ctx, operation)` | Проверить неизменность контекста | Сверяет user, UUID, номер и active state; fail closed |
| `create_generation_after_consent(user_id, consent_version, consent_evidence)` | Открыть новое поколение | Только явное согласие; durable ledger receipt; не вызывается из обычного /start |
| `prepare_generation_close(ctx, reason, idempotency_key)` | Запретить новые операции и создать close intent | Атомарный переход active→closing; повтор с тем же ключом идемпотентен |
| `complete_generation_close(intent_id, ledger_receipt)` | Завершить закрытие после ledger | Проверка точного intent/event/receipt; scoped cleanup; closed |
| `get_generation_status(user_id)` | Получить безопасное состояние для UI | Не возвращает старые пользовательские данные |

### Запреты
- Storage-функции не вызывают `resolve_active_context` самостоятельно.
- Нельзя заменять переданный `ctx` на «текущий активный» между шагами.
- Нельзя считать отсутствие generation row разрешением создать поколение.
- `/start` не создаёт поколение, не восстанавливает старое и не переносит согласие.
- Неоднозначное состояние, недоступная БД/ledger или неизвестная версия схемы означают отказ, а не fallback на legacy режим.

## 4. Разделение обязанностей модулей

### 4.1. `generation.py` — единственная точка жизненного цикла
Отвечает за создание/закрытие поколений, получение контекста, state transition, lock protocol, intents и проверку durable ledger receipt. Не содержит продуктовых SQL запросов и не принимает решений о тарифах.

### 4.2. `storage.py` — профиль и диагностика
Все операции профиля и прогресса должны получать `ctx`:
- чтение/сохранение/завершение диагностического профиля;
- чтение/сохранение/удаление diagnostic progress;
- атомарная фиксация результата диагностики и создание диагностического snapshot — через один контекст.

Текущие PK `user_answers(user_id)` и `diagnostic_progress(user_id)` не позволяют хранить два поколения. На expand/backfill этапе generation_id nullable; до contract-фазы нельзя включать новый путь записи. Итоговый ключ должен быть generation-scoped, например `(user_id, generation_id)`, после отдельного parity теста.

### 4.3. `commercial_storage.py` — продуктовые коммерческие данные
Контекст обязателен для:
- snapshots, plan links/revisions, tasks и schedule events;
- reminder settings и task reminders;
- AI consents, AI requests, per-user AI usage и reconciliation confirmations;
- expense breakdowns;
- пользовательских продуктовых выборок, cleanup и TTL операций.

Каждый SELECT/INSERT/UPDATE/DELETE/UPSERT должен иметь точную generation принадлежность. Для дочерних записей принадлежность подтверждается через родителя, а не только через переданный UUID:
- task → plan → generation;
- task reminder → task → generation;
- schedule event → task → generation;
- AI reconciliation → AI request → generation;
- plan diagnostic link → plan и snapshot одного поколения.

Не использовать UUID сущности как единственную проверку полномочий.

### 4.4. Платёжный bounded context
`payments`, Telegram payment inbox, confirmed reviews, subscription chains, cancellation confirmations и payment locks не получают generation_id автоматически. Подписка не является согласием на обработку продуктовых данных, а повторная оплата не открывает старое поколение.

Незавершённый checkout требует отдельной политики привязки к исходному поколению. До утверждения этой политики generation close не должен самовольно удалять или переписывать платёжные доказательства и не должен повторять Telegram cancel/refund вызовы.

## 5. Где создаётся и передаётся контекст

### 5.1. Входящий Telegram update
1. Получить Telegram user_id из доверенного update.
2. Определить тип сценария.
3. Для продуктового сценария вызвать coordinator один раз и получить `ctx`.
4. Передать `ctx` в handler/service и далее во все storage API.
5. Если active generation отсутствует — показать соответствующее состояние согласия/закрытия; не создавать его автоматически.

Публичные команды, которые не читают и не изменяют продуктовые данные (например, справка/публичное описание тарифов), не обязаны создавать контекст. Команды статуса согласия и платежного аудита должны использовать свои отдельные безопасные модели доступа.

### 5.2. Диагностика
Контекст создаётся при начале диагностического сценария и сохраняется в FSM вместе с:
- `generation_id`;
- `generation_no`;
- `consent_version`;
- идентификатором сценария/версией формы, если это нужно текущей реализации.

На каждом следующем шаге:
1. прочитать сохранённый FSM context;
2. восстановить `UserDataContext` только через валидатор envelope;
3. вызвать `require_context_active`;
4. проверить принадлежность Telegram user_id;
5. выполнить storage операцию с тем же ctx.

При закрытии поколения FSM старого поколения очищается/инвалидируется. Старая кнопка, повторный update или восстановленный FSM не должны перейти на новое поколение.

### 5.3. Платные мастера расходов, долгов и накоплений
Каждый wizard фиксирует generation binding при старте. Каждый шаг сверяет:
- тот же Telegram user_id;
- то же generation_id;
- generation state=active;
- актуальное privacy consent;
- активную подписку там, где она требуется;
- отдельное AI consent только если шаг реально вызывает AI.

Черновики в MemoryStorage не являются durable данными, но всё равно должны быть generation-bound: старый черновик нельзя принять после закрытия/повторного согласия. Очистка FSM не заменяет очистку durable product rows.

### 5.4. Callback queries и кнопки
Callback payload может содержать идентификатор действия/сущности, но не считается доказательством доступа. Handler получает ctx из проверенного FSM или заново разрешает активный контекст для нового независимого сценария, после чего storage проверяет user + generation + ownership. Старый callback после смены поколения отклоняется без мутации.

## 6. Workers и очередь напоминаний

Текущий риск: due reminder может быть выбран по user_id, а generation теряется до отправки. Поэтому job envelope должен содержать как минимум:
- `user_id`;
- `generation_id`;
- `generation_no`;
- тип напоминания;
- стабильный reminder/task ID;
- idempotency key отправки;
- due timestamp.

Правила:
1. Выборка due jobs возвращает generation_id из строки reminder и родительской сущности.
2. Перед постановкой в очередь проверяется соответствие reminder → task → generation.
3. Перед Telegram send выполняется повторная проверка active state и exact context.
4. После close старый job отменяется/помечается stale; он не должен искать новое поколение по user_id.
5. Если generation закрывается между последней проверкой и внешним send, применяется явная race policy. Для строгого запрета отправки после close требуется сериализация send-intent с close через общий coordinator/lease, а не одна проверка SELECT. HTTP запрос выполняется без долгой DB транзакции; durable send-intent и post-send reconciliation должны позволять обработать неопределённый исход.
6. Daily reminders и task reminders одинаково generation-bound. Переход на новое поколение не наследует старые расписания и настройки.

## 7. AI request lifecycle

Каждый AI request получает immutable binding:
- request_id;
- generation_id;
- consent_version;
- AI consent evidence/version;
- тариф/лимит snapshot;
- reserved budget amount;
- provider/model policy version.

Последовательность:
1. Проверить ctx active, privacy consent, отдельный AI consent, paid entitlement и configured provider/budget.
2. Атомарно зарезервировать per-generation quota и создать request с generation_id.
3. Зафиксировать внешний вызов как начатый; не держать DB lock во время HTTP.
4. Перед отправкой provider проверить, что ctx всё ещё active.
5. Получить ответ.
6. Перед settlement повторно сверить exact request_id + generation_id + active state.
7. Если поколение закрыто — не доставлять ответ, не записывать usage в новое поколение; пометить старый request как cancelled/needs_reconciliation по утверждённой state machine. Уже понесённую стоимость провайдера нельзя объявлять несуществующей.
8. Перед Telegram delivery ещё раз проверить тот же контекст и idempotency key.
9. Ошибка проверки/БД означает fail closed; не отправлять prompt провайдеру и не выдавать ответ.

`ai_usage` имеет текущий составной ключ `(user_id, period)`. Персональная квота должна стать generation-scoped (`generation_id, period`), но глобальный месячный spend сервиса остаётся отдельным накопительным счётчиком и не сбрасывается при смене поколения.

## 8. Жизненный цикл generation и consent

### Открытие
1. Пользователь явно принимает текущую privacy notice отдельным действием.
2. Система записывает evidence согласия с версией/временем и привязывает его к новому generation UUID.
3. Сначала фиксируется durable событие открытия во внешнем ledger; при неизвестном результате выполняется read-by-event-id.
4. Локальная generation запись проходит `opening → active` только после проверенного receipt и согласованной транзакции.
5. AI consent запрашивается отдельно; terms acceptance — отдельная юридическая цель.

Нельзя переиспользовать прежний UUID, старый FSM, финансовый профиль, план, расходы, AI quota/consent или напоминания.

### Отзыв privacy consent
1. Получить точный active ctx.
2. Создать durable close intent и перевести generation в `closing`; новые продуктовые операции запрещены.
3. Записать/подтвердить внешний ledger event по тому же event_id.
4. Выполнить scoped product cleanup/minimization по generation_id согласно утверждённой retention policy.
5. Зафиксировать `closed` и завершение intent.
6. Отдельно раскрыть пользователю, какие платежные/операционные записи сохраняются и почему; не смешивать отзыв согласия с отменой подписки.

### Удаление аккаунта
Использует тот же generation close, но добавляет отдельный account deletion workflow. Внешняя отмена автопродления/Telegram API — отдельная saga с точным charge ID и неизвестным исходом; не выполнять повторно вслепую. Durable intent удаления должен быть записан до внешнего вызова. Платёжные и операционные записи обрабатываются по отдельно утверждённой политике.

### Новое согласие после закрытия
Только отдельное явное согласие создаёт новый UUID и generation_no+1. Никаких автоматических переносов данных, согласий, FSM, лимитов, напоминаний и исторических планов. `/start` только объясняет состояние и предлагает допустимое действие.

## 9. Транзакции и блокировки SQLite/PostgreSQL

### Общий lock order
1. generation row/lock;
2. продуктовая сущность/квота;
3. operation intent или reconciliation row.

Payment user lock остаётся отдельным lock domain. Не вводить перекрёстный порядок generation lock → payment lock без анализа всех путей и deadlock tests.

### PostgreSQL
- Операция начинает транзакцию и блокирует точную generation row (`SELECT ... FOR UPDATE` либо эквивалентный согласованный протокол).
- Проверяет `state='active'`, user_id и generation_id.
- Выполняет продуктовую запись с тем же predicate.
- Close использует тот же lock, меняет active→closing и фиксирует intent атомарно.
- Ограничивать lock timeout; deadlock/timeout — rollback и fail closed.
- Не держать транзакцию во время Telegram/AI/ledger HTTP.

### SQLite
- Использовать единый write serialization protocol (предпочтительно `BEGIN IMMEDIATE` для операций, которым нужно сериализовать write vs close).
- Все helper-функции должны использовать одну connection/transaction boundary; нельзя незаметно открывать второе соединение между fence и write.
- Не предполагать, что `SELECT` без write lock защищает от конкурентного close.
- Проверить busy timeout, rollback и повторяемость на реальной SQLite версии приложения.
- DDL rebuild для изменения PK выполнять отдельно, сохраняя custom indexes/triggers и проверяя row counts.

### Внешние вызовы
Никакая БД-транзакция не открыта во время HTTP. Используются durable intents/leases, idempotency keys и последующая сверка неизвестного результата. Отсутствие ответа не означает ни успех, ни неуспех.

## 10. Изменение storage API: шаблон

До (концептуально):
```python
save_user_record(user_id, profile)
get_user_record(user_id)
mark_task_done(user_id, task_id)
```

После:
```python
save_user_record(ctx, profile)
get_user_record(ctx)
mark_task_done(ctx, task_id, expected_revision)
```

Требования к каждому API:
- ctx обязателен для product data; никакого optional ctx/fallback;
- owner check и generation check в SQL;
- транзакционная проверка active state;
- update/delete возвращает фактический rowcount; 0 rows — stale/not-owned/not-active, не «успех»;
- все upserts conflict target включает generation scope;
- дочерняя связь проверяется через parent generation;
- логи содержат operation code и request correlation ID, но не financial payload, prompt, consent text, токены или connection string.

Для функций пакетной обработки требуется явно передавать список контекстов либо безопасный internal job envelope; не принимать только user_id и позднее выбирать current generation.

## 11. Миграция и включение без потери данных

Реализовать только после полного source/live inventory и разрешённого тестового окна:
1. Migration runner с migration_id + checksum + backend lock.
2. Expand-only: новые generation tables и nullable columns, без изменения старых PK.
3. Read-only profile реальных SQLite/PostgreSQL схем; сравнить с source DDL map.
4. Backfill legacy mapping по каждой строке/родительской связи; ambiguous/orphan — quarantine.
5. Row counts, nulls, orphans, cross-user links, duplicate keys и агрегаты до/после.
6. Двойное чтение только в изолированном тесте; без двойной записи.
7. Перевести handlers и storage APIs на обязательный ctx.
8. Перевести FSM, callback, reminders и AI на immutable envelope.
9. Проверить race/fault injection, SQLite/Postgres parity и restore replay.
10. Contract migration: NOT NULL/new PK/unique constraints; SQLite rebuild и PostgreSQL DDL отдельными проверенными этапами.
11. Только после ручного Go/No-Go включать fence в разрешённой среде.

До завершения migration и backfill нельзя смешивать старые API и новые данные: никакого «частично включённого» fence, который молча читает старый профиль по user_id.

## 12. Обязательные тесты

### Context lifecycle
- Нет generation / stale consent / неизвестное состояние → context не выдаётся.
- Обычный /start не создаёт generation.
- Явное согласие создаёт один новый UUID; повтор update идемпотентен.
- Закрытый UUID нельзя реактивировать.
- Повторное согласие создаёт новый generation_no и чистый набор продуктовых данных.

### Isolation и CRUD
- Два поколения одного user_id: SELECT/UPSERT/DELETE одного не затрагивает другое.
- Два пользователя не читают чужие строки.
- Все 25 таблиц классифицированы; все product tables имеют generation predicate.
- Task/plan/snapshot/reminder/event cross-generation связи отклоняются.
- Rowcount 0 не интерпретируется как успешная мутация.

### Concurrency / crash
- Close vs diagnostic save.
- Close vs wizard step.
- Close vs task complete/reschedule/archive.
- Close vs reminder enqueue/send.
- Close vs AI request start/provider response/settlement/delivery.
- Crash на каждом шаге ledger saga; retry с тем же event_id.
- Неопределённый Telegram/ledger результат не приводит к blind retry.
- SQLite busy/rollback и PostgreSQL lock timeout/deadlock безопасны.

### Backfill / parity / restore
- Миграции повторяемы; checksum mismatch hard-fail.
- Crash/restart в середине каждого backfill batch.
- PK/unique/upsert эквивалентны логически в SQLite/PostgreSQL.
- SQLite custom index/trigger сохраняется при rebuild.
- Restore старого backup + ledger replay не возвращает закрытые данные.
- До replay не запускаются polling и workers.

### AI / privacy
- Старый FSM не может записать в новое поколение.
- AI consent не наследуется; paid entitlement не заменяет согласие.
- Ответ AI после close не доставляется и не засчитывается в новую quota.
- Старый reminder не отправляется после close.
- Account deletion удаляет продуктовые данные по поколению, но payment retention действует по отдельной утверждённой политике.

## 13. Порядок реализации по PR-sized work packages

1. **Foundation contracts:** `generation.py`, state machine, context validation, migration runner interfaces; без подключения handlers.
2. **Schema expand + profiler gate:** таблицы поколений/intents, nullable columns, live profile report, no production DDL.
3. **Storage core:** `storage.py` context API + SQLite/PostgreSQL contract tests.
4. **Commercial product storage:** plans/tasks/reminders/expenses/AI context API и scoped queries.
5. **Handlers/FSM:** diagnostics, paid wizards, callbacks, explicit consent lifecycle.
6. **Workers/AI:** generation-bound jobs, send fence, provider lifecycle and reconciliation.
7. **Close saga:** external ledger adapter, deletion intents, restore replay, payment separation.
8. **Backfill and constraints:** only after data owner/legal decisions and tested copy.
9. **Enforcement and release:** complete callsite audit, parity/fault tests, manual Go/No-Go.

Не объединять PR, не менять PR base/status и не запускать workflow без отдельного разрешения.

## 14. Открытые решения — блокирующие, не угадывать

- Внешний deletion ledger/provider, регион, SLA, цена и независимый failure domain.
- HMAC key custody, rotation, recovery and access policy.
- Юридические сроки и состав payment/terms/operational retention.
- Что делать с pending checkout при закрытии generation: cancel, expire, or reconciliation; нельзя решить только технически.
- Политика in-flight Telegram send при гонке с close и гарантии фактической доставки.
- Правила backfill старого согласия и eligibility legacy generation.
- Live SQLite/PostgreSQL schema drift and full SQL callsite coverage.
- Точная поддержка SQLite версии/transaction mode в текущем runtime.

## 15. Безопасность текущего этапа

- Не менять production, Infrlo production или Neon production.
- Не активировать PostgreSQL в production и не переносить старую Infrlo SQLite базу.
- Не читать/показывать секреты и не запускать production BOT_TOKEN.
- Не создавать внешние сервисы, ключи, платные планы или ledger provider.
- Не запускать GitHub Actions/runtime tests до 01.01.2027 без отдельного разрешения.
- Не применять миграции и не выполнять destructive workflow.
- PR #8 остаётся Draft/open/unmerged; не менять merge workflow без отдельного согласования.

## 16. Связанные документы

- `docs/generation-foundation-spec.md`
- `docs/generation-repository-contract.md`
- `docs/generation-consent-lifecycle.md`
- `docs/generation-close-saga.md`
- `docs/generation-operation-coordinator-contract.md`
- `docs/generation-callsite-fence-audit.md`
- `docs/generation-ddl-source-map.md`
- `docs/generation-table-classification-manifest.md`
- `docs/generation-migration-matrix.md`
- `docs/deletion-ledger-implementation-design.md`
- `docs/backup-restore-runbook.md`

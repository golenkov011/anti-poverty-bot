# Generation Foundation — техническая спецификация

Дата: 23.12.2026  
Целевая ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: проектирование; runtime-код не изменён; тесты не запускались.

## 1. Назначение и границы

Generation Foundation вводит изоляцию продуктовых данных между периодами действующего согласия одного Telegram-пользователя. Каждое поколение — отдельная область данных. Закрытое поколение нельзя читать, изменять, использовать для отправки напоминаний или выдачи AI-ответа.

Foundation не отменяет Telegram Stars подписки, не удаляет платёжные доказательства и не меняет коммерческие права сам по себе. Подписка/платёжный bounded context и продуктовые данные — разные модели доступа.

Внешний независимый deletion ledger и управление HMAC-ключами ещё не выбраны. Поэтому эта спецификация не разрешает включать destructive workflow в production.

## 2. Состояния поколения

Разрешённые состояния:
- `opening` — создаётся после явного согласия; продуктовые операции запрещены до фиксации открытия.
- `active` — единственное поколение, в котором разрешены продуктовые операции.
- `closing` — закрытие начато; новые операции запрещены, незавершённые операции должны завершиться или быть поставлены на сверку.
- `closed` — продуктовые данные поколения недоступны; повторное открытие запрещено.
- `replay_required` — состояние выставляется при восстановлении/неопределённости; пользовательские операции и workers заблокированы до сверки.

Переходы:
- `opening -> active`: только после подтверждения явного согласия и durable ledger receipt.
- `active -> closing`: durable intent зафиксирован; fence закрывает новые операции.
- `closing -> closed`: локальная очистка/минимизация завершена и ledger event подтверждён.
- Любое состояние при неоднозначном replay/потере ключа/повреждении ledger -> `replay_required`.
- `closed` не переходит обратно в `active`; новое согласие создаёт новый UUID и новый номер поколения.
- `/start` не создаёт поколение и не восстанавливает старые данные.

## 3. Локальная схема — целевая модель

Схема ниже концептуальная. Точные SQL-типы, partial indexes, ограничения и транзакционные детали должны быть проверены на SQLite и PostgreSQL до применения.

### 3.1. `user_data_generations`

| Поле | Назначение |
|---|---|
| `generation_id` UUID/TEXT PRIMARY KEY | Случайный UUID поколения |
| `user_id` BIGINT NOT NULL | Внутренний Telegram subject; доступ только через storage layer |
| `generation_no` BIGINT NOT NULL | Монотонный номер поколения для пользователя |
| `state` TEXT NOT NULL | opening/active/closing/closed/replay_required |
| `consent_version` TEXT NOT NULL | Версия принятого privacy notice |
| `created_at` TEXT NOT NULL | UTC |
| `activated_at` TEXT NULL | UTC после ledger receipt |
| `closed_at` TEXT NULL | UTC после завершения закрытия |
| `close_reason` TEXT NULL | privacy_revoke/account_delete |
| `ledger_event_id` TEXT NULL | Внешнее событие открытия/закрытия, если применимо |
| `updated_at` TEXT NOT NULL | UTC |

Ограничения:
- UNIQUE(`user_id`, `generation_no`).
- Один active/opening/closing generation на пользователя. Реализация должна учитывать SQLite и PostgreSQL отдельно; не полагаться на один общий SQL partial-index без parity test.
- Нельзя удалять строку закрытого поколения, пока существует зависимость/требуется аудит.
- Не использовать номер поколения вместо UUID в качестве security token.

### 3.2. `generation_operation_intents`

| Поле | Назначение |
|---|---|
| `intent_id` UUID/TEXT PRIMARY KEY | Идемпотентный идентификатор операции |
| `generation_id` UUID/TEXT NOT NULL | Закрываемое поколение |
| `user_id` BIGINT NOT NULL | Внутренняя привязка для блокировки |
| `operation` TEXT NOT NULL | privacy_revoke/account_delete |
| `status` TEXT NOT NULL | prepared/closing/ledger_pending/applied/completed/needs_review |
| `ledger_event_id` TEXT NOT NULL UNIQUE | ID внешнего события |
| `created_at` TEXT NOT NULL | UTC |
| `updated_at` TEXT NOT NULL | UTC |
| `completed_at` TEXT NULL | UTC |
| `failure_code` TEXT NULL | Без чувствительного текста ошибки |

Не хранить в intent финансовые ответы, prompt, содержимое переписки, charge ID или токены доступа. Платёжная отмена — отдельный связанный workflow с точным платёжным идентификатором в защищённом payment bounded context.

### 3.3. Generation ID в продуктовых таблицах

Добавить generation binding в:
- `user_answers`, `diagnostic_progress`;
- `financial_snapshots`, `plan_diagnostic_links`, `action_plan_revisions`, `action_tasks`, `task_schedule_events`;
- `user_reminders`, `task_reminders`;
- `privacy_acceptances`, `ai_consents`, `terms_acceptances`;
- `ai_usage`, `ai_requests`, `ai_request_reconciliation_confirmations`;
- `expense_breakdowns`.

Таблицы payment bounded context не получают generation ID механически. Для payment intent может потребоваться отдельная ссылка на исходный generation, если это нужно для безопасного завершения checkout; это решение зависит от точной entitlement policy и не должно менять исторический журнал.

Все уникальные ключи и UPSERT пересматриваются:
- профиль: ключ должен включать generation, не только user_id;
- прогресс: ключ должен включать generation;
- reminder settings: уникальность на generation;
- AI usage: ключ (generation_id, period), а не (user_id, period);
- expenses: уникальность на generation;
- tasks и snapshots: ID остаются глобальными UUID, но все обращения требуют generation predicate;
- task reminders: связь с generation задачи должна проверяться транзакционно.

## 4. Request-scoped context

Рекомендуемая неизменяемая структура:

```python
@dataclass(frozen=True)
class UserDataContext:
    user_id: int
    generation_id: str
    generation_no: int
    consent_version: str
```

Правила:
1. Создаётся один раз на входе пользовательского сценария после проверки актуального согласия и статуса active.
2. Передаётся явно во все product storage функции.
3. Storage функция требует контекст и выполняет запрос с `user_id = ? AND generation_id = ?` плюс проверку состояния active в той же транзакции/согласованном lock protocol.
4. Запрещено незаметно вызывать `get_active_generation(user_id)` внутри каждой операции: это может переключить контекст между шагами одного сценария.
5. Нельзя принимать generation_id из Telegram message text или callback payload без проверки принадлежности и статуса.
6. В FSM сохраняется generation_id и consent_version. Каждый шаг заново проверяет, что это поколение всё ещё active.
7. Workers хранят generation_id в записи задачи и повторно проверяют состояние непосредственно перед отправкой сообщения.
8. Внешний AI вызов проверяет generation до отправки и повторно после ответа, до settlement и доставки результата.

## 5. Fencing и конкурентность

Обязательный контракт:
- Любая операция записи сначала блокирует/проверяет generation row и подтверждает state=active.
- Операция закрытия получает ту же блокировку, меняет active -> closing и фиксирует intent.
- Операции, начавшиеся после фиксации closing, отклоняются.
- Операция, уже удерживающая lock до закрытия, должна завершиться до закрытия либо быть безопасно отменена/сверена. Нельзя допустить запись после завершения purge.
- Для PostgreSQL использовать row-level lock в транзакции; для SQLite определить единый write-lock/BEGIN IMMEDIATE protocol. Различия изолировать в storage helper.
- Не держать транзакцию открытой во время внешнего Telegram/AI/ledger HTTP запроса.
- После внешнего вызова повторно проверить ожидаемое поколение; если оно уже закрывается, не доставлять ответ и не создавать новую продуктовую запись.
- Ошибка БД/ledger/lock не трактуется как разрешение: fail closed.

Lock order должен быть единым во всех путях: generation row/lock -> продуктовые строки/счётчики -> intent/операционная запись. Платёжные user locks не объединять с generation lock без отдельного анализа deadlock и retry.

## 6. Backfill и миграция без потери данных

Нельзя сразу добавлять NOT NULL generation_id и менять PK в одной миграции.

Рекомендуемые фазы:
1. Schema expand: добавить nullable generation_id, таблицу поколений и индексы без удаления/переименования исходных колонок.
2. Legacy mapping: для каждого существующего user_id создать одно legacy generation. Не считать, что старые данные уже имеют действующее согласие: согласие проверяется отдельно по действующей версии notice. Если действующего согласия нет, legacy generation не становится доступным для чтения; нужна повторная явная процедура согласия.
3. Backfill batches: заполнить generation_id в каждой продуктовой таблице по однозначной связи с user_id; для task_reminders брать generation задачи; для schedule events — generation родительской задачи; для link/revision — generation плана/snapshot.
4. Integrity audit: сверить количество строк до/после, orphan rows, duplicate natural keys, null generation_id, foreign references and ownership mismatch.
5. Dual-read observation в тестовом контуре: старый и новый запросы сравниваются без пользовательского изменения; расхождения блокируют продвижение.
6. Fence activation: только после успешных тестов и полного backfill включить обязательный request context.
7. Constraint tighten: только после отдельного доказательства отсутствия NULL/duplicates добавить NOT NULL и новые уникальные ограничения.
8. Старые схемы и fallback удалять только в отдельном проверенном изменении после backup/restore.

Каждая фаза должна быть повторно запускаемой. Миграция не должна сбрасывать существующие данные или выполнять неявную конвертацию платёжной истории.

## 7. Закрытие поколения: двухфазная saga

1. Проверить явную команду и текущий active generation.
2. Создать локальный intent с UUID и event_id; переключить generation в closing атомарно.
3. После commit записать событие во внешний ledger с тем же event_id. При таймауте считать исход неизвестным и читать ledger по event_id; не генерировать новый ID.
4. После подтверждённой durable receipt применить продуктовую очистку/минимизацию строго по generation_id.
5. Пометить generation closed и intent completed в одной локальной транзакции.
6. При сбое оставить generation закрытым для доступа, intent — в needs_review/ledger_pending; повторять идемпотентно.
7. При restore replay обязателен до старта polling и reminder workers.

Если выбранная политика требует сначала ledger durable intent, протокол адаптируется так, чтобы приложение не утверждало завершение без обеих сторон. Нельзя заявлять атомарность между двумя системами.

## 8. Новый цикл согласия

- Повторное согласие открывает новый UUID generation и следующий generation_no.
- Новый generation стартует с пустыми финансовыми данными, без старого FSM, плана, расходов, AI usage, AI consent, напоминаний и исторических snapshot.
- Privacy consent и AI consent — отдельные согласия.
- Terms acceptance имеет собственную юридическую цель и политику хранения; не приравнивать к privacy consent.
- Платёжные записи/подписка не копируются и не удаляются автоматически. Paid feature access требует отдельной проверки текущей подписки и законного основания обработки данных.
- `/start` только показывает состояние и доступные действия; не открывает новое поколение.

## 9. Restore gate

До запуска polling, webhook, workers и любых user-facing reads:
1. Подключить восстановленную БД в изолированном режиме без приложения.
2. Получить независимый ledger и ключи из отдельного failure domain.
3. Проверить подписи/версии ключей, последовательность, checkpoints, отсутствие gaps/conflicts.
4. Идемпотентно применить все подтверждённые закрытия после snapshot timestamp.
5. Повторно проверить, что ни одна закрытая generation не имеет доступных продуктовых строк.
6. Сверить операции удаления, payment records и subscription state раздельно.
7. Сохранить отчёт проверки без персональных/финансовых данных.
8. Только после ручного Go/No-Go открыть runtime.

Любая неоднозначность, отсутствующий ключ или недоступный ledger блокирует startup.

## 10. Acceptance criteria Generation Foundation

### Схема и миграции
- SQLite и PostgreSQL создают одинаковую логическую схему.
- Повторный запуск каждой миграции безопасен.
- Прерывание миграции на каждом шаге и повторный запуск не теряет/не дублирует данные.
- Legacy mapping не приписывает строку другому пользователю или поколению.
- PK/unique/upsert не перезаписывают соседнее поколение.

### Доступ и изоляция
- Context одного пользователя не читает данные другого.
- Старый context не читает/не меняет закрытое поколение.
- Старый FSM step после закрытия отклоняется.
- Старый task/reminder/AI request не меняет новое поколение.
- Одновременная запись и close дают один из двух безопасных исходов: запись завершилась до закрытия и затем удалена/закрыта; либо запись отклонена. Запись после закрытия запрещена.

### Внешние вызовы
- AI ответ, пришедший после close, не доставляется и не списывается в новое поколение.
- Reminder не отправляется, если generation не active непосредственно перед Telegram send.
- Таймаут внешнего ledger не превращается в успешное удаление.
- Повтор одного intent/event не дублирует действие.

### Платежи и восстановление
- Закрытие поколения не отменяет и не возобновляет подписку без отдельного подтверждённого payment workflow.
- Старое invoice событие не открывает продуктовые данные нового поколения.
- Restore replay выполняется до запуска workers.
- Повреждённый ledger, пропуск sequence, неизвестный key version или потеря ключа — fail closed.

## 11. Не входит в Foundation

- Выбор или создание внешнего ledger provider.
- Генерация/сохранение production HMAC или encryption secrets.
- Включение destructive deletion/revoke workflow.
- Изменение production SQLite, Infrlo, Neon production или GitHub secrets.
- Перенос старых данных из Infrlo.
- Автоматическое изменение тарифов, цен, платежной логики или retention сроков.

## 12. Следующий порядок работы

1. Утвердить DDL и portable constraints по каждому backend.
2. Разработать storage contract и fake adapter только для тестов.
3. Разработать SQLite/PostgreSQL migration tests и fault-injection tests.
4. Реализовать schema expand в изолированном тестовом контуре после разрешённого окна.
5. Сверить legacy backfill и все продуктовые функции по карте в `deletion-ledger-implementation-design.md`.
6. Выбрать независимый ledger provider и key recovery до destructive production activation.

Никакая функциональность продукта не удаляется и не откладывается: это дополнительный слой защиты и корректной обработки данных.

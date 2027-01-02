# Аудит транзакций, блокировок и конкурентных сценариев generation fence

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический аудит исходного кода на зафиксированных SHA; runtime, тесты, БД и production не запускались/не изменялись.

## 1. Исходные версии

| Файл | Blob SHA |
|---|---|
| storage.py | c09a051b452123071991cea517d53b124185d91b |
| commercial_storage.py | b0a823cebfc5ed294a3828258175a1f857768c2e |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 |

Проверены get_db, finalize_diagnostic, task completion/rescheduling/rebalance, reminder settings and worker, AI reservation/settlement/reconciliation, privacy revoke/delete, а также существующие payment locks.

## 2. Что уже защищено существующим кодом

### 2.1. Платёжная сериализация

В commercial_storage.py существует отдельная таблица payment_user_locks с ключом user_id. Ряд критических платёжных функций:
- создают lock row через INSERT ... ON CONFLICT DO NOTHING;
- в PostgreSQL читают её через SELECT ... FOR UPDATE;
- затем повторно читают и проверяют точные payment/intent/chain records;
- проверяют rowcount и делают rollback при частичном обновлении.

Это важная существующая гарантия для payment bounded context. Её нельзя переиспользовать как generation lock без отдельного дизайна: платёжная сериализация и lifecycle пользовательских данных имеют разные инварианты и retention.

### 2.2. AI reservations

begin_ai_request и reserve_ai_request сериализуют месячные резервы:
- PostgreSQL использует transaction-scoped advisory lock по периоду;
- SQLite явно начинает BEGIN IMMEDIATE;
- проверяются глобальные лимиты/затраты и персональный месячный лимит;
- reservation и ai_requests создаются в одной транзакции.

_finish_ai_request использует FOR UPDATE для request в PostgreSQL и BEGIN IMMEDIATE в SQLite, проверяет точный reservation, затем обновляет usage и request с rowcount. Reconciliation повторно проверяет confirmation/request/usage и атомарно завершает связанные записи.

Эти блокировки защищают конкурирующие резервы и settlement в пределах существующей модели. Они не связывают request с generation_id, не доказывают действительность consent после ответа провайдера и не блокируют generation close.

### 2.3. Атомарные продуктовые операции

finalize_diagnostic записывает профиль, удаляет progress, создаёт snapshot, архивирует прежние задачи, отключает старые task reminders, создаёт новый план, reminders, revision и diagnostic link в одной connection transaction с commit в конце.

complete_task, reschedule_task, rebalance_overdue_tasks и некоторые payment lifecycle operations также выполняют связанные записи в одном соединении и фиксируют изменения через commit. Это снижает риск частичного локального обновления, но само по себе не является межоперационной блокировкой поколения.

## 3. Ключевые пробелы

### 3.1. Общего generation lock пока нет

В текущей схеме нет user_data_generations, generation_id, close intent или общего coordinator lock. Поэтому операции диагностики, задач, напоминаний, AI и отзыва согласия не имеют общего ключа сериализации.

revoke_privacy_consent и delete_account_data выполняют набор DELETE в транзакции, но не захватывают общий lock, который обязаны захватывать все параллельные product writes. После успешного удаления другой уже начатый или запоздавший handler может записать новые строки по одному user_id. На PostgreSQL это возможно при параллельных транзакциях без общего lock/fence; на SQLite конкурентные write transactions в основном сериализуются механизмом БД, но stale operation всё равно может успешно записать данные после завершения удаления. Следовательно, одной атомарности DELETE недостаточно.

### 3.2. get_db и транзакционные различия

get_db открывает отдельное соединение на вызов. PostgreSQL использует psycopg connection с обычным transaction behavior; SQLite использует sqlite3.connect и стандартный режим транзакций. Контекстный менеджер закрывает соединение, но сам не задаёт общий per-user transaction protocol.

В отдельных функциях SQLite BEGIN IMMEDIATE вызывается явно (например, AI reservation/settlement и часть миграций), в других транзакция полагается на поведение драйвера и выполняемые SQL. Для будущего coordinator нужно стандартизировать начало/границы транзакций и rollback paths отдельно для обоих backend, а не считать одинаковое наличие with get_db эквивалентом одинаковой блокировки.

### 3.3. Сценарий A — отзыв согласия во время диагностики

Текущий сценарий:
1. Handler принимает ответ и сохраняет progress/profile по user_id.
2. Пользователь подтверждает /revoke_privacy.
3. revoke_privacy_consent удаляет профиль, progress и продуктовые данные.
4. Уже обрабатываемый следующий handler может после удаления снова выполнить save_progress/save_user или finalize_diagnostic.

Сейчас нет generation token, который сделал бы шаг 4 устаревшим и отказал ему. Финализация диагностики атомарна относительно собственных записей, но не сериализована с отзывом согласия через общий lock.

Требуемый протокол:
- каждый шаг получает неизменяемый ctx (generation_id + generation_no + consent_version);
- запись начинается с lock/check exact generation в той же транзакции;
- close меняет generation state на closing под тем же lock;
- любой старый ctx после closing/closed отвергается;
- транзакция диагностики не может переключиться на новое поколение после ожидания lock;
- новый generation создаётся только после нового явного согласия и подтверждённого ledger event.

### 3.4. Сценарий B — reminder worker уже выбрал due item

Текущий worker:
- получает список due reminders;
- повторно проверяет privacy consent, subscription и due status;
- вызывает Telegram send_message;
- затем продвигает reminder.

Это лучше, чем доверять устаревшему due list, но остаётся race:
1. Worker проходит последнюю проверку.
2. Параллельно пользователь отзывает согласие и DELETE завершается.
3. Worker уже вызывает или завершает внешний Telegram API send.
4. Отправка может произойти после отзыва; reminder advance может не найти строку либо примениться к повторно созданной записи, если ключи не будут поколенчески разделены.

Требуемый протокол:
- due envelope несёт generation_id и неизменяемый reminder/task identity;
- worker создаёт durable send-intent/claim под generation lock;
- close переводит generation в closing и запрещает новые claims;
- для уже claimed send требуется явно утверждённая семантика: дождаться завершения/unknown outcome либо отменить до внешнего вызова, насколько это возможно;
- после Telegram API сохраняется sent/failed/unknown outcome по тому же envelope;
- никакой stale envelope не делает lookup текущего поколения по одному user_id.

Нельзя обещать строгую гарантию «после подтверждения отзыва ни одно ранее начатое внешнее сообщение не придёт», пока не определена saga semantics для уже отправляемого HTTP-запроса. Удалённый API нельзя атомарно включить в локальную DB-транзакцию.

### 3.5. Сценарий C — AI ответил после закрытия поколения

Текущий AI flow резервирует квоту и создаёт ai_requests, затем внешний вызов провайдера происходит вне DB-транзакции; завершение резервирования вызывается по request_id. Отдельная проверка AI consent выполняется на входе обработчика, но request не несёт immutable generation binding.

Гонка:
1. AI handler проверяет privacy/AI consent и subscription.
2. Резервирует request.
3. Внешний провайдер обрабатывает запрос.
4. Пользователь отзывает consent; локальные AI/product rows удаляются.
5. Провайдер возвращает ответ.
6. Старый handler потенциально продолжает settlement/формирование ответа и отправку в Telegram.

Требуемый протокол:
- сохранить immutable ctx + request_id + generation_id в request/job envelope;
- перед provider call проверить active generation и consent;
- внешний вызов не держать внутри DB transaction;
- после provider response выполнить generation/consent fence до settlement;
- settlement привязать к исходному request generation и отдельному cumulative service budget;
- перед отправкой пользователю снова проверить exact generation; stale result не отправлять и не записывать в новое поколение;
- provider side effect и стоимость при закрытии не исчезают: сохранить минимальную безопасную reconciliation evidence по утверждённой retention policy.

Даже post-provider check не отменяет уже переданные провайдеру данные. Согласие должно проверяться до отправки; close protocol должен явно учитывать in-flight provider requests и неизвестный результат.

## 4. Общая схема close coordinator

Предлагаемая последовательность (не реализована):

1. Получить exact active UserDataContext.
2. Под общей generation lock проверить generation_id, generation_no и state=active.
3. Создать идемпотентный close intent и перевести поколение в closing.
4. Запретить новые product writes, reminder claims и AI provider dispatch для этого generation.
5. Дождаться или reconciliate уже начатые операции согласно типу side effect; не держать DB transaction открытой во время Telegram/provider HTTP.
6. Записать close event в независимый deletion ledger и проверить receipt.
7. Выполнить generation-scoped cleanup/закрытие; payment/operational records обрабатывать по отдельно утверждённой policy.
8. Зафиксировать closed + ledger receipt; сделать повторные вызовы идемпотентными.
9. При повторном явном согласии создать новый generation UUID/номер; старые contexts остаются навсегда stale.

Точная граница между шагами 5–8 должна быть реализована как восстанавливаемая saga с durable state machine. Нельзя утверждать атомарность между PostgreSQL/SQLite и внешним ledger или Telegram API.

## 5. Единый порядок блокировок

Предлагаемый порядок, подлежащий отдельной проверке на deadlock:
1. generation row/lock для exact (user_id, generation_id);
2. продуктовая сущность (plan/task/reminder/AI request) в стабильном порядке ключей;
3. operation intent / delivery record;
4. commit локальной транзакции;
5. внешние HTTP/API действия вне DB transaction;
6. отдельная транзакция для результата/unknown outcome, снова с exact generation reference.

Payment locks остаются отдельным bounded context. Если один workflow затрагивает generation и payment, порядок междоменных блокировок должен быть описан отдельно; нельзя захватывать payment lock и generation lock в разном порядке из разных code paths.

## 6. Backend-specific implementation constraints

### SQLite
- Короткие write transactions; BEGIN IMMEDIATE там, где операция должна сериализоваться до чтения/проверки.
- Busy timeout/retry policy должна быть явной и ограниченной.
- Не делать network call внутри write transaction.
- Проверять rowcount и rollback всего сценария при любом несоответствии.
- Важно: SQLite single-writer не заменяет stale-generation fence.

### PostgreSQL
- Lock exact generation row через SELECT ... FOR UPDATE или эквивалентный атомарный conditional UPDATE.
- Учитывать READ COMMITTED и повторно читать generation state после получения lock.
- Использовать rowcount/unique constraints для compare-and-set.
- Не полагаться на advisory lock, если ключ не совпадает с immutable generation identity и не захватывается всеми участвующими операциями.
- Не держать транзакцию во время Telegram/provider HTTP.

### Общее
- Один сценарий — один immutable ctx.
- Все методы storage, включая helper и bulk operations, принимают ctx или явно маркируются как global/system/payment.
- Внешняя работа получает durable job envelope; нельзя поздно разрешать active generation по user_id.
- Любой unknown state — fail closed и reconciliation, не автоматический повтор внешнего вызова.

## 7. Минимальный конкурентный test matrix

| Тест | Interleaving | Ожидаемый результат |
|---|---|---|
| G-RACE-01 | diagnostic write ждёт lock; close выигрывает | старый write отклонён, строки закрытого поколения не появляются |
| G-RACE-02 | diagnostic write держит lock; close ждёт | write завершается в старом generation; затем close закрывает его |
| G-RACE-03 | два close одного generation | один close event, оба вызова идемпотентно сходятся к closed |
| G-RACE-04 | старый FSM message приходит после re-consent | reject stale ctx; новый generation не изменяется |
| G-RACE-05 | reminder выбран, затем close до claim | claim отклонён, Telegram не вызывается |
| G-RACE-06 | reminder claimed, close начинается до HTTP | close следует утверждённой in-flight policy; никакого переноса в новый generation |
| G-RACE-07 | reminder HTTP outcome неизвестен | envelope остаётся unknown/reconciliation; слепой повтор запрещён |
| G-RACE-08 | AI provider ещё не вызван, close выигрывает | provider не вызывается |
| G-RACE-09 | AI provider выполняется, close начинается | старый результат не сохраняется/не отправляется в новое поколение; side effect reconciled |
| G-RACE-10 | AI response получен, close выигрывает до settlement | settlement только по исходному generation; пользовательский ответ не отправляется |
| G-RACE-11 | AI settlement выигрывает, close ждёт | settlement завершается в старом generation; затем close |
| G-RACE-12 | старая AI reconciliation после re-consent | персональная квота нового поколения не меняется |
| G-RACE-13 | payment activation одновременно с generation close | результат определяется отдельно утверждённой payment policy; нет silent entitlement transfer |
| G-RACE-14 | SQLite и PostgreSQL одинаковые interleavings | одинаковые бизнес-результаты и отсутствие cross-generation writes |

Тесты должны использовать управляемые barriers/events, а не sleep, чтобы воспроизводить порядок действий. SQLite и PostgreSQL проверяются отдельно; fake connection не заменяет реальную интеграцию.

## 8. Приоритеты реализации после аудита

1. Утвердить close saga и правила in-flight external side effects.
2. Создать generation lock/state foundation и contract tests на двух backend.
3. Перевести core diagnostic writes на ctx и exact generation fence.
4. Перевести paid product/task/reminder storage и worker envelopes.
5. Перевести AI request/settlement/delivery на immutable ctx.
6. Отдельно решить payment boundary и retention.
7. Выполнить migration rehearsal, concurrency tests, restore/replay tests.

Не следует сначала внедрять только проверку consent в handlers: без DB-level generation fence это оставит race между check и write.

## 9. Статус и ограничения

- Аудит статический, по указанным SHA исходников.
- Платёжные user locks и AI reservation/settlement locks обнаружены и описаны; они не являются общим generation lock.
- Reminder worker выполняет повторные проверки, но не использует durable generation-bound send intent.
- Privacy revoke/delete транзакционны на уровне своего набора SQL, но не сериализованы с каждым product writer через общий generation lock.
- AI внешний вызов отделён от локальных транзакций; immutable generation context и post-provider delivery fence не обнаружены в проверенных участках.
- Не запускались pytest, runtime, Actions, БД профили или конкурентные тесты.
- Не изменялись runtime-код, DDL, миграции, production, Infrlo, Neon и секреты.
- Документ не является юридическим заключением и не выбирает deletion ledger provider, retention policy или поведение незавершённых платежей.

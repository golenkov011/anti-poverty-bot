# G86 — Аудит межконтекстных транзакций и границ внешних эффектов

**Статус:** STATIC SOURCE AUDIT  
**Дата:** 2026-12-23  
**Ветка:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**База сравнения:** G85 и действующие исходники этой ветки.  
**Ограничения:** только чтение исходников и документации. Тесты, компиляция, БД, миграции, GitHub Actions, Telegram API, AI-провайдеры, Neon, Infrlo, production и PR workflow не запускались и не менялись.

## 1. Цель и метод

G86 устанавливает реальные границы транзакций в текущем коде, а не только логические зависимости таблиц из G85. Для каждого пользовательского сценария проверялись:
- функции, которые открывают соединение через `get_db()`;
- явные `commit()` и `rollback()`;
- возвраты до commit и поведение контекстного менеджера;
- места, где код выходит из БД и вызывает Telegram/AI;
- разрывы между несколькими локальными транзакциями;
- архитектурный тип, который должен заменить текущую реализацию: один UoW, coordinator + durable outbox, либо Saga/reconciliation.

Источники на момент аудита:
- `commercial_storage.py` — blob SHA `b0a823cebfc5ed294a3828258175a1f857768c2e`;
- `commercial.py` — blob SHA `09f496b1bf98b6ab05451ef1773a2513f8d98253`;
- `bot.py` — blob SHA `e1e035661546697cdfb589c70104fbf21d64ebe9`;
- `storage.py` — blob SHA `c09a051b452123071991cea517d53b124185d91b`;
- G85 — `d374c4b7cd3a9836557b9917ae547ca89099b0fe`;
- G44 — `ca1651c9375d9ab119e8383760933fb3b043abc2`.

Это статический анализ выбранных критических путей, а не полное доказательство поведения всех конкурентных interleaving, драйверов или Telegram API.

## 2. Семантика текущего DB context manager

`storage.get_db()` открывает новое соединение, выдаёт его вызывающей функции и в `finally` закрывает соединение. Сам context manager не выполняет явный `commit()` или `rollback()`.

Следствия:
1. Успешная фиксация зависит от явного `conn.commit()` внутри функции.
2. Возврат или исключение до commit оставляет транзакцию незавершённой; закрытие соединения драйвером откатывает незакоммиченные изменения. Это стандартное поведение используемых SQLite/psycopg соединений, но отдельные runtime-тесты этого проекта не выполнялись.
3. Несколько последовательных вызовов storage API означают несколько отдельных соединений/транзакций, если только вызывающий код не передаёт одно соединение (в рассматриваемых путях такого общего UoW нет).
4. Нет общей транзакции, охватывающей БД и Telegram/AI сетевой вызов.

## 3. Карта транзакционных границ

| Сценарий / функции | Наблюдаемая граница | Архитектурная оценка |
|---|---|---|
| Финализация диагностики — `finalize_diagnostic` | Одна транзакция: проверка progress, запись профиля, удаление progress, snapshot, архивирование прежних задач, отключение старых task reminders, создание новых задач/reminders, revision и diagnostic link; один commit | Один Product UoW. Хорошая текущая атомарность, но требуется generation-scoped owner/context и receipt для устойчивой идемпотентности |
| Создание плана — `add_plan_tasks` | Один DB context, несколько связанных записей плана/задач и один commit | Один Product UoW; проверить exact receipt/идемпотентность при будущей миграции |
| Выполнение задачи — `complete_task` | Обновление задачи и связанных reminder данных внутри одного соединения, commit в конце | Один Product UoW; включить задачу и task reminder в единый scoped transaction |
| Перенос/перераспределение — `reschedule_task`, `rebalance_overdue_tasks` | Событие расписания и изменение due date/состояния выполняются внутри одной транзакции; явный commit | Один Product UoW; audit event не должен отделяться от фактического изменения |
| Настройки напоминаний — `set_reminder_interval_hours`, `set_reminder_timezone`, `set_reminder_daily_time`, `set_reminders` | Запись настроек и локальные пересчёты выполняются в одной DB транзакции каждой функции | Один Product UoW; внешний delivery сюда не включать |
| Выбор и отправка напоминания — `get_due_reminders` / `is_reminder_due` / `bot.send_message` / `advance_reminder`; аналогично task reminders | Выбор, повторная проверка, Telegram send и перенос следующего срока — разные шаги; send находится вне DB transaction | Coordinator + durable outbox/lease + delivery receipt и final generation/consent fence |
| Отзыв privacy consent — `revoke_privacy_consent` | Одна транзакция удаляет consent projection и данные продукта/AI/часть pending payment metadata; payment ledger и subscriptions сохраняются | Lifecycle coordinator + durable operation journal + deletion ledger/tombstone. Один DB commit недостаточен для конкурентной сериализации и backup replay |
| Удаление аккаунта — `confirm_delete_me`, `mark_subscription_cancelled`, `delete_account_data` | Внешняя отмена Telegram; отдельная локальная транзакция синхронизации subscription/chain; ещё одна транзакция удаления product данных и изменения subscription projection | Saga с durable step journal, идемпотентными шагами, recovery и deletion ledger; не одна транзакция |
| Оплата / активация — `successful_payment`, `record_telegram_payment_event`, `activate_subscription`, `mark_telegram_payment_event_processed` | Сначала inbox commit, затем отдельный атомарный commit payment + entitlement + chain, затем отдельный inbox status commit | Payment coordinator + durable inbox/reconciliation. Локальная часть activation — один Payment UoW |
| Продление / ручное восстановление — `recover_confirmed_renewal_payment` и родственные функции | Обновление subscription, chain, review, inbox и confirmation выполняется одной транзакцией после проверки и lock | Один Payment UoW; внешнее подтверждение Telegram должно оставаться отдельным доказательством/шагом Saga |
| Отмена автопродления — `cancel_subscription`, `admin_confirm_chain_cancellation`, `mark_subscription_cancelled` | Telegram API вызывается вне БД; затем отдельный локальный commit. Для admin chain cancellation есть предварительный durable claim, но обычный пользовательский путь не имеет полного durable intent | Saga/coordinator + durable intent, lease, unknown outcome и reconcile. Не держать DB transaction открытой на время Telegram API |
| Возврат Stars — `admin_refund`, `mark_payment_refund_pending`, `mark_payment_refunded` | При необходимости сначала Telegram cancellation и локальная sync; затем commit refund_pending; затем запрос/проверка Telegram; затем отдельный commit refunded + связанные review/inbox/subscription/chain | Saga с durable refund intent, provider outcome UNKNOWN и reconcile. Текущий код уже содержит полезный pending/reconcile контур |
| AI запрос — `ask_ai`, `begin_ai_request`, provider call, `settle_ai_request_by_id` | Сначала reservation/quota commit; AI network call без открытой DB транзакции; затем отдельный settlement commit; затем Telegram answer | AIRequestCoordinator + глобальный accounting ledger + external-operation journal + final delivery fence |
| AI reconciliation — `reconcile_ai_request` | Подтверждение администратора, reservation aggregate, request status и confirmation status обновляются одним commit | Один AI accounting UoW внутри более широкого AI lifecycle coordinator |
| Админский read model — `get_operational_queue_summary` | Чтение нескольких доменов; без внешнего эффекта | Отдельный read model/query service, не объединять write UoW |

## 4. Подробные выводы по критическим сценариям

### 4.1 Диагностика и план

`finalize_diagnostic` уже выполняет большую группу взаимозависимых записей под одним соединением и одним commit. При ошибке до commit изменения не должны стать частично видимыми. Это наиболее ясный кандидат на сохранение единой транзакции в Product UoW.

Но существующая атомарность не закрывает:
- generation_id и неизменяемый UserDataContext;
- согласованность с параллельным отзывом согласия/удалением;
- долговечный operation receipt, не зависящий от эвристики «progress row отсутствует + похожий snapshot есть»;
- delivery fence для сообщения с результатом после коммита.

`complete_task`, `reschedule_task` и `rebalance_overdue_tasks` также должны оставаться атомарными внутри одного Product UoW. Изменение задачи и связанное событие расписания/reminder нельзя разносить на независимые commits.

### 4.2 Напоминания

Текущий worker:
1. выбирает due reminders;
2. отдельно проверяет privacy consent, subscription и due status;
3. вызывает Telegram `send_message`;
4. отдельным вызовом передвигает расписание.

Это корректно не держать сетевой вызов внутри DB transaction, но оставляет crash window:
- Telegram принял сообщение, процесс упал до advance → повторная отправка возможна;
- consent/entitlement изменились после последней проверки и до Telegram send → возможна отправка уже после изменения права;
- исключение после попытки отправки трактуется не одинаково для двух видов reminders: общий reminder сдвигается после ошибки, task reminder сдвигается только если delivery_attempted уже установлен.

Целевая модель: durable occurrence + lease/fencing token + immutable context; короткая транзакция claim; send вне транзакции; финальная проверка поколения/согласия/entitlement непосредственно перед delivery; durable receipt/UNKNOWN для результата send; advance только по exact occurrence/lease. Повторная отправка должна решаться политикой идемпотентности/дедупликации, а не только временем следующего запуска.

### 4.3 Отзыв согласия и удаление аккаунта

`revoke_privacy_consent` удаляет несколько доменов в одном DB commit, но функция не принимает generation context и не синхронизируется с текущими writers через общий lifecycle mutex. Поэтому транзакционная атомарность сама по себе не предотвращает сценарий: параллельная операция уже прошла проверку согласия, отзыв удалил данные, а старая операция позже записала/отправила новые данные.

`delete_account_data` аналогично удаляет product/consent/AI data и меняет subscription projection в одной транзакции, но не удаляет внешний Telegram chat history/provider logs. Payment ledger намеренно сохраняется.

Путь подтверждения удаления аккаунта дополнительно включает:
- чтение активной подписки;
- вызов Telegram cancellation;
- отдельную локальную синхронизацию cancellation;
- отдельную транзакцию удаления.

Если Telegram отменил автопродление, но локальная синхронизация не завершилась, либо синхронизация завершилась, но удаление упало, система остаётся в промежуточном состоянии. Это не обязательно означает потерю данных или двойную отмену, но требует устойчивого журнала шагов и восстановления. В целевой схеме OPS1-F должен сериализовать начало lifecycle операции, а OPS1-C — выполнять close saga, deletion ledger receipt, replay и postconditions.

### 4.4 Платежи и возвраты

Платёжный путь специально разделён на durable inbox и entitlement:
- событие Telegram сохраняется до попытки бизнес-активации;
- `activate_subscription` атомарно связывает paid payment, payment intent, subscription projection и subscription chain;
- inbox переводится в processed отдельной транзакцией;
- при неудаче/несоответствии событие остаётся для review/reconciliation.

Это правильное разделение внешнего подтверждения и локального коммита. Между activation commit и inbox processed возможен crash; inbox reconciliation должен безопасно обнаруживать уже существующий exact entitlement.

Есть дополнительное окно: Premium plan expansion выполняется после активации отдельным вызовом `add_plan_tasks`. Если он не удался, оплаченная подписка остаётся активной, а расширение плана не завершено. Это должно стать отдельным durable post-activation job/operation с повторяемым исполнением и видимым статусом, не откатывающим платёж.

Возврат уже содержит важные Saga-паттерны:
- локальный `refund_pending` фиксируется до запроса refund;
- при неопределённом ответе проверяется история Telegram;
- повторный refund не отправляется вслепую;
- `mark_payment_refunded` меняет payment и связанные review/inbox/subscription/chain данные одним commit;
- возврат старого платежа не должен прекращать более новую подписку.

При этом cancellation автопродления может предшествовать фиксации refund_pending. Если cancellation прошла, но последующая запись refund_pending не удалась, автопродление уже выключено, а возврат ещё не запущен. Нужен журнал операции, связывающий эти шаги, и отдельный операторский статус.

### 4.5 AI

`begin_ai_request` резервирует пользовательскую квоту и увеличивает агрегат расходов в одной транзакции; глобальная сериализация текущего агрегата выполняется advisory lock в PostgreSQL или `BEGIN IMMEDIATE` в SQLite. `_finish_ai_request` атомарно снимает reservation/обновляет стоимость и закрывает request. Возврат до commit должен откатывать транзакцию.

Но сам AI путь — три разные фазы:
1. локальная reservation;
2. сетевой вызов провайдера вне DB транзакции;
3. локальная settlement.

При timeout провайдера текущий обработчик оставляет reservation для ручной сверки, что безопаснее слепого release. Однако status `reserved` не является полноценным external-operation journal с lease, fencing, PROVIDER_STARTED, UNKNOWN и immutable correlation ID. Идентификатор request_id не передаётся provider adapter как idempotency/correlation key. После settlement Telegram answer отправляется без последней проверки generation + primary consent + AI consent + entitlement. Поэтому возможен результат провайдера/ответ пользователю после отзыва согласия или закрытия generation.

Целевая схема должна следовать G41/G42/G44: отдельные ledger для user quota и global provider spend; durable external operation; provider call вне транзакции; unknown outcome без blind retry; final delivery authorization непосредственно перед Telegram send.

## 5. Архитектурное решение по типам операций

### A. Один UoW (короткая локальная транзакция)
Оставить атомарными:
- diagnostic finalization;
- task create/complete/reschedule/rebalance и schedule events;
- reminder settings;
- payment activation/recovery/reconciliation local writes;
- AI request reservation/settlement/reconciliation local writes.

UoW получает immutable owner context, выполняет только локальные DB операции и никогда не вызывает сеть.

### B. Coordinator + durable outbox/lease
Использовать для:
- reminder occurrence claim → Telegram send → receipt/advance;
- AI delivery authorization → Telegram send → delivery reconciliation;
- повторяемых пост-оплатных действий (например, Premium plan expansion);
- любых сообщений/внешних side effects, результат которых нужно восстановить после crash.

Outbox не должен содержать финансовый профиль, prompt/answer, токены, секреты или лишние персональные данные; хранить только необходимую ссылку/идентификатор и статус.

### C. Saga + reconciliation / operator review
Использовать для:
- privacy revoke и account deletion;
- Telegram subscription cancellation;
- refund;
- любой операции с двумя или более внешними/локальными commits, где нет общей ACID транзакции.

Каждый шаг имеет durable intent, operation_id, exact subject/charge/request ID, status, attempt/lease/fencing, timestamp и ограниченные evidence references. UNKNOWN нельзя автоматически считать успехом или ошибкой. Не выполнять слепой повтор неидемпотентного внешнего вызова.

## 6. Приоритетные дефекты/разрывы, выявленные статически

| ID | Разрыв | Приоритет | Требуемое закрытие |
|---|---|---|---|
| G86-01 | Нет общего generation/lifecycle mutex между AI/product writes и privacy revoke/delete | BLOCKER | OPS1-F, immutable context, shared lifecycle fence |
| G86-02 | Reminder send и schedule advance — отдельные шаги без durable delivery receipt/lease | HIGH | P2 queue/outbox, lease/fencing, delivery receipt |
| G86-03 | Нет final consent/generation/entitlement fence перед AI ответом и reminder delivery | BLOCKER | DeliveryAuthorization + exact context revalidation |
| G86-04 | Удаление аккаунта состоит из Telegram cancellation + local sync + data deletion без общего durable saga journal | BLOCKER | OPS1-C, deletion ledger/tombstone replay |
| G86-05 | Пользовательская cancellation не имеет полного durable intent/reconciliation контура | HIGH | payment cancellation operation journal |
| G86-06 | Premium plan expansion после успешной оплаты — отдельная операция без durable retry record | HIGH | payment post-activation outbox/job |
| G86-07 | AI reservation не связана с отдельным external-operation lease/correlation ledger и global accounting ledger | BLOCKER | G42/G44 implementation + provider correlation |
| G86-08 | Refund имеет pending/reconcile основу, но не единый журнал cancellation + refund шагов | HIGH | payment Saga operation and recovery states |
| G86-09 | Privacy revoke/delete DB commit не является backup-restore deletion tombstone | BLOCKER | durable deletion ledger external to product rows |

Приоритеты — инженерная оценка по последствиям; это не подтверждение фактического инцидента.

## 7. Последовательность реализации после owner approval

1. **S0** — schema baseline, readiness-only startup и migration receipts.
2. **OPS1-F + C1** — lifecycle mutex, generation context, consent evidence, lifecycle operation journal, deletion ledger contract.
3. **PAY1** — сохранить атомарность payment local UoW; добавить cancellation/refund Saga journal и post-activation durable job.
4. **P1** — внедрить Product UoW/context для диагностики, задач, планов и событий.
5. **P2** — durable reminder occurrence queue, claim lease, delivery authorization/receipt.
6. **AI1** — G42 accounting ledger + G44 coordinator + external-operation journal + final delivery fence.
7. **OPS1-C** — close saga, bounded cleanup, recovery/replay, operator review, final postconditions.
8. Полная parity SQLite/PostgreSQL, fault-injection и concurrency tests в разрешённой изолированной среде; затем отдельные release evidence и owner approval.

Это сохраняет порядок зависимостей G79/G85; G86 не переопределяет D-01–D-10 и не считается их одобрением.

## 8. Не выполнено / ограничения доказательств

- Не выполнялись тесты, компиляция, static type checker или AST-based whole-repository verification.
- Не проверялись фактические runtime guarantees драйверов, уровень изоляции и конкурентные гонки экспериментально.
- Не проверялись Telegram API side effects в реальной среде.
- Не подключались БД и не проверялись реальные данные/схемы.
- Не внедрялись изменения в application code, schema, migrations или workflows.
- Не закрыты G34 и D-01–D-10; concrete adapters, lifecycle mutex, deletion ledger, global AI accounting и delivery fences отсутствуют.
- Релизный статус остаётся **NO-GO** до owner decisions, implementation, authorized tests, recovery evidence и release verification.

## 9. Результат G86

G86 уточняет G85 на уровне реальных commit boundaries. Основной вывод: внутри отдельных доменов уже есть полезные атомарные UoW, но самые рискованные сценарии — отзыв/удаление, напоминания, отмена подписки, возврат и AI — пересекают несколько транзакций и внешние эффекты. Их нельзя «исправить» увеличением одной SQL-транзакции; им нужны durable coordinator/Saga, fencing, reconciliation и восстановление после crash.

**Изменение репозитория в рамках G86:** только этот документ. Никаких изменений runtime-кода или поведения продукта.

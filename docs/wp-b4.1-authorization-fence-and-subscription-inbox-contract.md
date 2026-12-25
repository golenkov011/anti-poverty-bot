# WP-B4.1 — матрица AuthorizationFence и контракт inbox для BotSubscriptionUpdated

Статус: **архитектурные решения F1, F2, I1, I2 и O2 утверждены владельцем проекта 25.12.2026. Сроки хранения R1 отложены до совместного решения в WP-B6.**  
Утверждение относится к архитектурному контракту. Оно **не разрешает реализацию, тесты, SQL/DDL, миграции, изменение БД/Neon/Infrlo, secrets, production, deployment/restart или merge**. Для каждого такого действия требуется отдельное разрешение.  
Репозиторий: `golenkov011/anti-poverty-bot`.  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`.

## Реестр утверждённых решений

| ID | Решение | Итог |
|---|---|---|
| F1 | Матрица поведения AuthorizationFence из раздела 2 | **Утверждено** |
| F2 | При blocked fence разрешена только узкая локальная обработка достоверного `canceled`: установить `auto_renew=false`; сохранить оплаченный expiry и историю; не вызывать Telegram и не менять entitlement/payment ledger | **Утверждено** |
| I1 | Раздельные `SubscriptionUpdateInboxCapability` (T1) и `SubscriptionUpdateApplicationCapability` (T2) | **Утверждено** |
| I2 | Ключ receipt `(bot_identity, update_id)`; versioned HMAC digest для invoice_payload reference | **Утверждено** |
| O2 | Консервативная per-chain sequence epoch; недоказанный порядок, stale/conflicting updates и неоднозначное сопоставление направляются в review | **Утверждено** |
| R1 | Сроки хранения receipts и review evidence согласовать вместе с WP-B6 с учётом удаления аккаунта и приватности | **Отложено до WP-B6** |

### Ограничение для F2

Исключение F2 применимо только к достоверно полученному и точно сопоставленному `canceled` update. Оно не разрешает новый внешний dispatch, повторный вызов Telegram, изменение `expires_at`, выдачу/отзыв entitlement, изменение ledger или автоматическое снятие AuthorizationFence. При конфликте, неполной идентичности или недоказанном порядке — review.

### Ограничение для O2

Per-chain epoch и дедупликация по `update_id` не означают, что `update_id` является глобальным вечным timestamp/version. Переключение epoch не должно перескакивать через pending receipts предыдущей epoch. Точный срок хранения и очистка receipt/review данных остаются в R1 и будут согласованы в WP-B6.

---

Статус: **проектное предложение для согласования; не является утверждённым расширением A1–A8 и не разрешает реализацию**.  
Дата: 25.12.2026.  
Репозиторий: `golenkov011/anti-poverty-bot`.  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`.

Документ развивает два открытых вопроса WP-B4.1: purpose-specific поведение `dispatch_blocked` и durable receipt для входящего Telegram `BotSubscriptionUpdated`. Он согласуется с WP-A2/WP-B2/WP-B3, но не меняет их контракты.

**Не разрешено этим документом:** изменение исходного кода или тестов; создание/изменение SQL, DDL или миграций; выполнение запросов; изменение SQLite/Neon/Infrlo, secrets, production или Telegram live state; deploy/restart/merge.

## 1. Исходные ограничения

1. Существующий `AuthorizationFence` должен быть прочитан и заблокирован до Payment scope lock. Отсутствующая строка — fail closed; автоматически создавать fence или снимать блокировку запрещено.
2. `dispatch_blocked` — это запрет на новый внешний dispatch. Он не должен автоматически трактоваться как доказательство, что уже начатая операция не состоялась.
3. Текущие причины блокировки: `PRIVACY_REVOKE`, `AI_REVOKE`, `ACCOUNT_CLOSE`; разблокирование выполняется отдельным `AUTHORIZED_RESTORE`. WP-B4 не меняет эту модель.
4. WP-B3 уже отделяет независимый T1 durable receipt от fenced T2 settlement. Его `PaymentEventCapability` предназначена для successful-payment receipt и не должна переиспользоваться для другого типа события без отдельного контракта.
5. Telegram `BotSubscriptionUpdated` содержит `user`, `invoice_payload`, `state` (`canceled`, `active`, `failed`), но не имеет собственного event ID, timestamp или версии состояния. Родительский Telegram `Update` содержит `update_id`; в проверенной версии aiogram 3.30.0 он доступен handler через `event_update`.
6. Telegram `update_id` обычно последователен и пригоден для дедупликации/упорядочивания updates, но после недели без новых updates может быть выбран случайно. Нельзя считать все значения одной непрерывной возрастающей шкалой.
7. У Telegram нет документированного метода чтения текущего auto-renew state для этой подписки. Отсутствие нового update не доказывает ни отмену, ни включение автопродления.

## 2. Предлагаемая матрица AuthorizationFence

Матрица ниже — **рекомендация к утверждению**, а не новое разрешение на код. Для всех fenced строк действует порядок: открыть purpose-bound UoW → lock существующего AuthorizationFence → проверить версию/состояние → Payment scope lock → узкие capabilities → атомарный commit.

| Операция | Fence отсутствует | Fence разблокирован | Fence заблокирован |
|---|---|---|---|
| T1: durable receipt входящего update | Разрешить только запись/сравнение receipt; не читать и не менять entitlement | То же | То же; T1 не зависит от fence |
| Пользовательская/административная новая отмена через Telegram | Fail closed, внешний вызов запрещён | Разрешить после проверки полномочий, цепочки и durable ExternalOperation PREPARED → CLAIMED → RUNNING | Не начинать новый внешний вызов; не переводить операцию в RUNNING |
| Финализация уже начатой отмены | Fail closed; оставить операцию для сверки | Разрешить по lease/fencing и фактическому результату | Разрешить только локальную финализацию уже начатого вызова при наличии достаточного результата/evidence; новый Telegram-вызов запрещён |
| Разбор UNKNOWN / NEEDS_REVIEW | Fail closed | Только через существующий typed evidence и audit | Разрешить узкое локальное reconciliation/review без нового внешнего вызова; без evidence не менять итог |
| Incoming `canceled` update | Не применять; оставить receipt для review | Разрешить точное сопоставление цепочки и выключение auto-renew, не меняя оплаченный expiry | Предлагаемый ограниченный вариант: разрешить только локальное выключение auto-renew для точно сопоставленной цепочки; никаких внешних вызовов, выдачи/продления доступа или изменения payment ledger. Если причина fence/состояние записи создаёт конфликт — review |
| Incoming `active` update | Не применять | Разрешить только синхронизацию auto-renew для точно сопоставленной цепочки с уже подтверждённым payment/chain основанием; entitlement не выдавать и не продлевать | Не включать auto-renew; receipt перевести в review |
| Incoming `failed` update | Не применять к subscription state | Не менять auto-renew/entitlement; завершить receipt как обработанный без изменения подписки либо оставить diagnostic review при конфликте | Не менять subscription state; оставить receipt для безопасной сверки |
| Recovery первого платежа / renewal | Fail closed | Разрешить только при подтверждённом Telegram charge и полном совпадении immutable полей; атомарно обновить ledger/intent/subscription/chain/inbox | Не выдавать и не продлевать entitlement; review only |
| Account deletion | Не входит в WP-B4; WP-B6 | Не входит в WP-B4 | Не входит в WP-B4; fence не заменяет полную координацию WP-B6 |

### 2.1 Важные уточнения к матрице

- **Блокировка не равна отмене платежа.** `dispatch_blocked=true` запрещает новый внешний dispatch, но сама по себе не доказывает, что Telegram отключил автопродление.
- **T1 не выдаёт доступ.** Он только надёжно фиксирует полученное событие и неизменяемые поля, не трогая subscription, chain, payment ledger или entitlement.
- **Ограниченная обработка `canceled` при blocked fence — отдельное предлагаемое исключение.** Оно допустимо только как локальная, сужающая права запись: `auto_renew=false`, без изменения `expires_at`, без удаления истории, без внешнего вызова. Это требует отдельного подтверждения владельца и узкой capability; текущая общая логика WP-B3 автоматически такого исключения не предоставляет.
- **`active` при blocked fence не применяется.** Это предотвращает повторное включение будущих списаний в состоянии, где внешний dispatch заблокирован.
- **Финализация ранее начатого вызова не является новым dispatch.** Она должна быть отдельной purpose-specific операцией с сохранением lease/fencing и typed evidence. Истёкший lease не доказывает отсутствие эффекта.
- Ни одна ветка не должна создавать отсутствующий AuthorizationFence или автоматически переводить его в `AUTHORIZED_RESTORE`.

## 3. Отдельный узкий контракт SubscriptionUpdateInbox

### 3.1 T1 — durable receipt

Предлагается отдельная capability, например `SubscriptionUpdateInboxCapability`, доступная только через write-capable `INBOX_RECEIVE` UoW. Она не наследует и не расширяет универсальный event repository.

Минимальные операции интерфейса:

- `record_update(...)`: insert-if-absent по provider identity; при повторе сравнить все immutable поля; исходную запись никогда не перезаписывать.
- `get_update_receipt(...)`: получить receipt/status по provider identity.
- Capability не предоставляет методов изменения subscription, chain, payment ledger, entitlement, AuthorizationFence или ExternalOperation.
- В T1 нет сетевых вызовов, Telegram API, выдачи доступа или зависимости от наличия AuthorizationFence.

### 3.2 Идентичность и fingerprint

Рекомендуемый естественный ключ receipt: `(bot_identity, update_id)`.

- `bot_identity` — стабильный несекретный идентификатор бота (не bot token).
- `update_id` — идентификатор родительского Telegram Update.
- Immutable fingerprint включает `user_id`, `invoice_payload` reference digest и `state`.
- Для `invoice_payload` предлагается использовать versioned HMAC keyring WP-B2 с отдельным purpose/reference kind, не записывать ключ или raw payload в логи. Конкретный формат digest и срок хранения старых ключей должны быть согласованы до реализации.
- Само событие не содержит отдельного ID; `user_id + invoice_payload + state` не является ключом события: два разных updates могут иметь одинаковые значения.
- Повтор того же `(bot_identity, update_id)` с тем же fingerprint — duplicate/idempotent.
- Тот же ключ с отличающимся fingerprint — conflict: исходную receipt не менять, автоматическое применение запретить, направить в review.
- Не создавать для входящего update `ExternalOperation`: это входящее provider notification, а не инициируемый приложением внешний side effect. Естественная граница идемпотентности — provider update identity.

### 3.3 Данные receipt и приватность

Логический минимум:

- bot identity;
- update_id;
- user_id;
- payload reference digest + algorithm/key version;
- state;
- локальный `received_at`;
- receipt/application status;
- immutable fingerprint или его проверяемое представление.

`received_at` — время получения нашим приложением, не timestamp Telegram-события. Нельзя выдавать его за время фактического изменения состояния у провайдера.

Raw `invoice_payload` следует передавать из handler в сервис только на время обработки и не писать в логи. Для восстановления после перезапуска T2 должен уметь сопоставить сохранённый digest с локальной цепочкой через те же versioned aliases; если действующая схема не позволяет сделать это без raw payload, это отдельное проектное решение, а не повод незаметно хранить payload открытым текстом.

### 3.4 T2 — fenced application

T2 — отдельная транзакция общего Transaction Manager с узкой `SubscriptionUpdateApplicationCapability`. Она должна:

1. Прочитать durable receipt из T1 и проверить её неизменяемость.
2. Получить существующий AuthorizationFence, затем Payment scope lock.
3. Найти ровно одну subscription chain по user + payload reference digest/alias.
4. Проверить локальное payment/chain основание и отсутствие конфликтов.
5. Изменить только разрешённые lifecycle-поля.
6. В той же транзакции обновить application status receipt: `processed` или `needs_review`.
7. При review атомарно сохранить причину/связанный review record, если это поддерживается согласованной capability.
8. Не отправлять Telegram сообщения и не выполнять внешние вызовы до commit; post-commit side effects остаются вне транзакции.

T2 не должен получать raw connection, универсальный repository или возможность произвольного SQL. `PaymentEventCapability` WP-B3 остаётся отдельной capability для successful-payment receipt.

## 4. Правила применения состояний

| Telegram state | Допустимое локальное действие | Что запрещено |
|---|---|---|
| `canceled` | Для точно сопоставленной цепочки выключить auto-renew; сохранить оплаченный expiry, charge history и независимые цепочки | Сокращать expiry, удалять историю, менять payment ledger без основания, выдавать/продле­вать entitlement |
| `active` | Синхронизировать auto-renew только при точном совпадении с существующей подтверждённой цепочкой | Создавать subscription/chain, подтверждать оплату, выдавать или продлевать entitlement |
| `failed` | Зафиксировать факт события; не менять auto-renew и entitlement | Трактовать failed как доказательство отмены или отключения автопродления |
| Unknown/conflicting/unmatched | Оставить durable receipt и направить в review | Изменять subscription/chain или выдавать доступ |

Каждый переход должен быть идемпотентным. Повтор одного update не должен повторно продлевать срок, менять сумму или создавать вторую цепочку.

## 5. Ordering: обязательный блокирующий вопрос

`update_id` надёжен как ключ дедупликации, но нельзя безусловно использовать его как вечный монотонный номер версии:

- Telegram обычно выдаёт последовательные значения;
- после недели без новых updates следующий ID может быть выбран случайно;
- `BotSubscriptionUpdated` не имеет собственного timestamp/version;
- локальный `received_at` отражает доставку, а не момент события у Telegram;
- таблица только subscription updates не может достоверно определить, что за период между двумя такими событиями бот не получал другие типы updates.

Следствие: по одному `update_id` нельзя доказать глобальный порядок двух событий через возможную discontinuity. До реализации нужно выбрать и утвердить один вариант:

**Вариант O1 — общий update cursor.** Надёжно фиксировать update_id всех Telegram Updates на уровне общего входящего update pipeline и определить границы sequence epoch. Это расширяет объём за пределы одного subscription handler и требует отдельного анализа.

**Вариант O2 — консервативный конфликтный режим.** Не применять автоматически событие, которое может изменить уже синхронизированное состояние в противоположную сторону, если порядок не доказан; сохранять receipt и направлять в review. Это безопаснее, но может потребовать ручной сверки и задержать автоматическую синхронизацию.

Нельзя использовать только время получения как замену времени события. Нельзя считать отсутствие более нового receipt доказательством отсутствия более нового события у Telegram.

### 5.1 Практический вариант без глобального cursor

Дополнительная проверка текущего `main.py` показала, что polling запускается с `handle_as_tasks=False`: один процесс обрабатывает полученные updates последовательно. Это снижает риск параллельного применения handler-ов в текущей конфигурации, но не заменяет durable ordering: состояние должно переживать restart, а порядок должен быть защищён на уровне БД.

Предварительная рекомендация — **O2 в уточнённой форме: per-chain sequence epoch + conflict-to-review**, а не глобальный cursor всех Telegram Updates.

Предлагаемое правило для одной точно сопоставленной subscription chain:

1. Хранить на уровне логической цепочки последний применённый `update_id`, исходный `received_at` и локальный номер sequence epoch. Физические поля/таблица не определяются.
2. Если от предыдущего subscription update этой цепочки прошло **меньше семи суток**, считать их одной последовательностью: больший `update_id` может применяться; меньший ID не должен откатывать состояние и уходит в stale/review.
3. Если между subscription updates этой цепочки прошло **семь суток или больше**, следующий update можно рассматривать как начало новой локальной epoch и не сравнивать его числовой ID с предыдущей epoch. Это консервативная граница: она может создать лишний review/epoch даже если бот продолжал получать другие типы updates, но не требует глобального учёта всех Updates.
4. Перед переключением epoch проверить, что нет неразобранных durable receipts этой цепочки из предыдущей epoch. Их нужно обработать по прежним правилам либо явно оставить в review; нельзя молча перескочить через pending receipt.
5. Для двух разных chains порядок не следует использовать как взаимную блокировку: сравнение update_id нужно только там, где события могут менять одно и то же состояние одной цепочки.
6. При повторной обработке использовать сохранённый исходный `received_at`, а не текущее время retry.
7. Если update не удаётся точно сопоставить с одной цепочкой, sequence cursor не продвигать; receipt остаётся в review.

Почему это не требует O1: для предотвращения rollback достаточно упорядочивать updates, влияющие на одну цепочку. Пауза между событиями одной цепочки в семь дней или больше — достаточная консервативная причина начать новую локальную epoch: даже если другие типы updates продолжали поступать, между этими двумя subscription updates нет промежуточного изменения этой же цепочки. При наличии старых pending receipts epoch не переключается до их разрешения.

Ограничения:
- Это не provider timestamp и не доказательство точного времени изменения auto-renew у Telegram.
- Текущий `handle_as_tasks=False` — факт исходного кода, но он не доказывает конфигурацию всех production экземпляров и не защищает от ручного replay/повторного запуска.
- Telegram хранит входящие updates не более 24 часов; это уменьшает вероятность очень поздней доставки, но не отменяет необходимость durable receipt и stale-event guard.
- Если будущая архитектура запустит несколько независимых consumers или добавит очередь, сериализация должна обеспечиваться транзакционным cursor/lock, а не только настройкой aiogram.

**Рекомендация для решения O1/O2:** выбрать O2 в указанной per-chain форме. O1 оставлять резервным вариантом только если аудит обнаружит общий update pipeline/cursor, который уже надёжно хранит все updates, либо если несколько независимых consumers потребуют общей bot-wide последовательности.

## 6. Требования к capability и транзакционной композиции

Предлагаемые границы:

- `SubscriptionUpdateInboxCapability` — только T1 insert-if-absent, immutable compare и receipt lookup.
- `SubscriptionUpdateApplicationCapability` — только T2 lookup/match, узкое обновление subscription/chain и receipt application status.
- `AuthorizationFenceCapability` — существующий WP-A2 интерфейс; отсутствие строки fail closed.
- `PaymentTransactionCapability` — существующий владелец Payment scope lock; lock только после fence.
- Никакой capability не отдаёт connection/cursor/raw SQL.
- T1 и T2 — разные транзакции. T1 должен пережить отказ T2.
- T2 должен атомарно фиксировать subscription/chain state и статус receipt.
- Для `dispatch_blocked` исключение на локальный `canceled` sync должно быть отдельным именованным методом/контрактом, а не общим флагом `allow_blocked=True` для произвольных записей.
- Новые статусы ExternalOperation не вводятся. Статусы receipt — отдельная модель inbox и не смешиваются с ExternalOperation state machine.

Физическая таблица, индексы, миграция и DDL здесь намеренно не определяются.

## 7. Предлагаемый набор проверок для будущей реализации

Это сценарии-критерии, а не созданные или запущенные тесты:

1. T1 сохраняет receipt при отсутствующем AuthorizationFence.
2. Одинаковый bot_identity + update_id + fingerprint идемпотентен.
3. Тот же update_id с другим user/payload/state не перезаписывает исходную receipt и уходит в review.
4. T1 не меняет subscription, chain, payment ledger и entitlement.
5. Отсутствующий fence блокирует T2.
6. Payment lock до AuthorizationFence невозможен.
7. `canceled` выключает auto-renew, сохраняя expiry и историю.
8. `active` не создаёт/не продлевает entitlement и требует подтверждённой цепочки.
9. `failed` не отключает auto-renew и не отзывает доступ.
10. Несопоставленный/конфликтный payload не меняет subscription.
11. Blocked fence запрещает новый Telegram dispatch.
12. Финализация уже начатой отмены при blocked fence требует lease/fencing и подтверждённого результата.
13. Предлагаемое blocked-canceled исключение, если будет утверждено, меняет только auto-renew и не делает внешних вызовов.
14. Противоположные или потенциально переставленные updates не откатывают состояние; при недоказанном порядке — review.
15. T2 rollback оставляет T1 receipt доступным для повторной обработки.
16. Commit T2 атомарно фиксирует subscription/chain и receipt status.
17. Дубликат не создаёт повторную цепочку, payment или продление срока.

## 8. Решения, требующие отдельного утверждения владельца

1. **F1:** принять ли матрицу blocked/unblocked из раздела 2 как нормативную политику WP-B4?
2. **F2:** разрешить ли узкое исключение: локально применить подтверждённый `canceled` при blocked fence, меняя только auto-renew и сохраняя expiry?
3. **I1:** утвердить ли отдельные `SubscriptionUpdateInboxCapability` (T1) и `SubscriptionUpdateApplicationCapability` (T2)?
4. **I2:** утвердить ли ключ `(bot_identity, update_id)` и HMAC digest для invoice_payload reference?
5. **O1/O2:** выбрать общий update cursor или консервативный conflict-to-review режим для недоказанного порядка?
6. **R1:** определить ли минимальный срок хранения receipts и review evidence с учётом приватности и удаления аккаунта WP-B6?

До ответов на эти вопросы документ остаётся предложением. Даже после архитектурного утверждения потребуется отдельное разрешение на реализацию; никакое разрешение на код, тесты, SQL/DDL, БД/Neon, secrets, production, deployment/restart или merge из этого документа не следует.

# WP-B3 — контракт подтверждения платежа, активации подписки и Telegram payment inbox

Статус: **архитектурные решения A1–A8 утверждены владельцем 25.12.2026; реализация ещё не авторизована**.  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`.  
Основание аудита: HEAD `b4a29bc03699e278540015fddfcf960769bbd7c9`; подтверждающий аудит интерфейсов выполнен после утверждения.  
Граница этого документа: утверждённая архитектура и уточнения реализации. Само утверждение A1–A8 не разрешает изменение исходного кода, запуск тестов, SQL, изменение БД/Neon, production, deployment или merge; для реализации требуется отдельное явное разрешение.

## 1. Цель и текущая проблема

Сейчас обработчик `successful_payment` в `commercial.py` выполняет несколько независимых транзакций:

1. `record_telegram_payment_event` — durable inbox, статус `received`.
2. Проверка payment intent.
3. `activate_subscription` — запись `payments`, перевод intent в `paid`, изменение `subscriptions` и `telegram_subscription_chains`.
4. `mark_telegram_payment_event_processed` — отдельная транзакция, которая повторно проверяет всю цепочку и переводит inbox в `processed`.
5. При ошибках отдельно записываются review ledger и `needs_review`.

Из-за этого между шагами 3 и 4 возможен зафиксированный платёж и активная подписка при ещё не обработанном inbox. Это восстанавливаемое состояние, но оно требует дополнительной сверки. Ошибки при записи review ledger и статуса inbox тоже могут оставить частично согласованные записи.

WP-B3 должен оставить durable receipt до бизнес-обработки, но объединить settlement платежа и финализацию inbox в одну транзакцию.

## 2. Предлагаемая транзакционная модель

### T1 — приём подтверждённого события (отдельная короткая транзакция)

До проверки права на выдачу доступа:

- проверить обязательные поля события и их типы/границы;
- вставить запись в `telegram_payment_events` со статусом `received`;
- уникальный `charge_id` остаётся ключом идемпотентности;
- повтор с тем же `charge_id` и теми же неизменяемыми полями считать дубликатом;
- повтор с тем же `charge_id`, но отличающимися полями отклонять и оставлять для ручной сверки; никогда не перезаписывать исходные поля;
- при ошибке T1 не выполнять settlement и не сообщать пользователю, что событие надёжно сохранено.

T1 фиксирует факт сообщения Telegram, а не выдачу доступа. Поэтому T1 не должен требовать успешного прохождения AuthorizationFence: даже при заблокированном/отсутствующем fence подтверждённое списание должно остаться в durable inbox для последующей сверки. T1 не меняет платежи, intent, подписку или цепочку подписки.

### T2 — атомарный settlement (одна fenced payment UoW)

В одной физической транзакции:

1. Прочитать и заблокировать AuthorizationFence пользователя; отсутствующий fence — fail closed.
2. Если fence заблокирован, не выдавать доступ; событие оставить/перевести в состояние ручной сверки.
3. Вызвать `PaymentTransactionCapability.lock_payment_scope(user_id)` только после fence.
4. Повторно прочитать inbox-событие по `charge_id` уже после получения payment scope.
5. Если событие уже `processed`, вернуть результат `ALREADY_PROCESSED` без повторных изменений.
6. Сверить пользователя, payload, currency, amount, recurring flags и expiry с неизменяемыми данными inbox и локальным payment intent.
7. Проверить допустимый сценарий: первый recurring платёж или renewal; сохранить текущие проверки цепочки, исходного charge, последнего charge, статуса подписки и монотонного продления expiry.
8. Записать payment ledger, изменить intent, подписку и chain.
9. В той же транзакции перевести inbox в `processed` и очистить `failure_reason`.
10. Commit выполняется один раз. Ошибка до commit откатывает все изменения T2; повторная доставка может безопасно повторить T2.

Нельзя оставлять успешный commit payment/subscription без одновременного `processed` для того же события.

### T3 — ручная сверка / review

Если Telegram подтвердил платёж, но событие не соответствует intent, метаданным подписки, fence или существующей цепочке:

- не выдавать доступ;
- сохранить подтверждённый charge в существующем review/accounting ledger;
- перевести inbox в `needs_review` с ограниченной безопасной причиной;
- выполнять обе записи атомарно там, где они относятся к одному settlement transaction;
- не затирать исходное подтверждённое событие;
- не пытаться автоматически активировать спорный платёж при следующей доставке без явного проверенного основания.

Если база временно недоступна, событие остаётся `received` (если T1 был успешен) и должно попадать в очередь восстановления. Ошибка settlement не должна приводить к повторному списанию или обещанию активации.

## 2A. Обязательное уточнение перед реализацией: изолированный T1 inbox UoW

Проверка текущих интерфейсов выявила ограничение: `DefaultTransactionManager` сейчас предоставляет только fenced payment UoW для записи и строго read-only readiness UoW. Поэтому T1 из A1 нельзя безопасно реализовать через текущий API: он должен записать подтверждённое событие даже при отсутствующем/заблокированном AuthorizationFence, но не должен получать право менять payment intent, subscription или payment ledger.

Обязательное решение реализации в рамках A1/A4:

- добавить отдельный узкий `payment_inbox_unit_of_work` (или эквивалентный purpose-bound inbox transaction);
- он предоставляет только `PaymentEventCapability`, без AuthorizationFenceCapability, PaymentTransactionCapability, PaymentIntentCapability, PaymentSettlementCapability, ExternalOperationCapability и без доступа к соединению/сырому SQL;
- capability T1 разрешает только insert-if-absent, чтение/сравнение неизменяемых полей и безопасное чтение статуса. Никаких переходов в `processed`, выдачи entitlement или записи payment ledger;
- T1 не должен автоматически создавать/разблокировать AuthorizationFence;
- T2 остаётся отдельным fenced payment UoW с обязательным lock order;
- если текущая физическая БД не может обеспечить эти границы без выдачи лишних capability, реализацию остановить и вынести отдельный контракт, а не расширять интерфейс до универсального write UoW.

Это уточнение не меняет утверждённую семантику A1: durable receipt сохраняется независимо от права выдать доступ. Оно конкретизирует минимальную поверхность полномочий, необходимую для её безопасной реализации.

## 3. Архитектурные компоненты

Предлагается добавить узкие контракты, без generic repository/raw SQL escape:

- `PaymentEventCapability`: вставка/idempotent lookup durable inbox, чтение события, CAS-переход статуса и сохранение review reason.
- `PaymentSettlementCapability`: только нужные операции чтения/записи `payments`, `payment_intents`, `subscriptions`, `telegram_subscription_chains` и существующего review ledger. Без произвольного SQL API.
- Расширить composed payment UoW этими возможностями; не открывать вложенные UoW внутри settlement service.
- Settlement service владеет бизнес-проверками и вызывает capabilities внутри одной caller-owned транзакции.
- Для T2 порядок неизменен: AuthorizationFence → PaymentTransactionCapability → чтение/изменение payment rows.
- `ExternalOperationCoordinator` не получает собственную payment lock authority. Не создавать искусственную ExternalOperation для входящего Telegram update только ради повторного использования абстракции: `charge_id` + durable inbox являются естественным idempotency boundary входящего события. Если аудит покажет обязательное требование отдельной ExternalOperation для settlement, вынести его в отдельное решение до реализации.

## 4. Результат settlement вместо неоднозначного bool

Предлагается возвращать типизированный результат, чтобы вызывающий код не гадал по нескольким чтениям после commit:

- `ACTIVATED` — payment, subscription/chain и inbox атомарно зафиксированы;
- `ALREADY_PROCESSED` — тот же charge уже полностью обработан;
- `REVIEW_REQUIRED` — доступ не выдан, событие зафиксировано для ручной сверки;
- исключение/ошибка инфраструктуры — T2 откатан; durable T1 остаётся доступен для повтора/сверки.

Существующие пользовательские тексты и смысл сообщений сохраняются. Ответы Telegram отправляются только после завершения транзакции.

## 5. Внешние и побочные действия

- Никаких Telegram API/network calls внутри DB-транзакций.
- `message.answer` выполняется после commit.
- Создание дополнительных 90-дневных задач после Premium-активации не является частью settlement и не должно откатывать уже подтверждённый платёж. Сохранить безопасное best-effort поведение; отдельно проверить идемпотентность такого follow-up, чтобы повторный update не дублировал задачи.
- Логирование не должно включать payload, токены, полные персональные или платёжные данные; использовать безопасные идентификаторы/типы ошибок.

## 6. Удаление аккаунта и AuthorizationFence

WP-B3 обязан отказать в выдаче entitlement при отсутствующем или заблокированном fence. Это защищает settlement от гонки с закрытием пользовательского доступа.

Полная миграция `delete_account_data` в общий payment UoW остаётся отдельным WP-B6. WP-B3 не должен менять удаление аккаунта или обходить его текущую реализацию. До WP-B6 нельзя считать гонку settlement/delete полностью закрытой на всём жизненном цикле.

## 7. Минимальный набор тестов WP-B3

1. Новое событие durable inbox сохраняется до попытки settlement.
2. Повтор идентичного `charge_id` не создаёт второе событие.
3. Тот же `charge_id` с конфликтующим payload/user/currency/amount/flags/expiry отклоняется без перезаписи исходной записи.
4. Fence отсутствует — entitlement не выдаётся.
5. Fence заблокирован — entitlement не выдаётся, событие доступно для review.
6. Lock order нарушен — транзакция отклоняется до payment writes.
7. Первый recurring payment: payment + intent paid + subscription + chain + inbox processed фиксируются атомарно.
8. Renewal: обновление payment + subscription expiry + chain last_charge + inbox processed атомарно.
9. Ошибка на каждом write-step T2 приводит к полному rollback T2.
10. Повтор уже processed charge возвращает `ALREADY_PROCESSED`, не дублируя payment/chain.
11. Два параллельных одинаковых события дают один settlement.
12. Разные charge IDs для одного пользователя сериализуются payment scope и не создают конфликтующие цепочки.
13. Неизвестный/несовпадающий intent переводит подтверждённый charge в review без entitlement.
14. Сбой после T1, но до T2 оставляет событие `received` и пригодным для восстановления.
15. Ошибка отправки ответа пользователю после commit не откатывает settlement.
16. Premium follow-up не дублирует задачи при повторной доставке.
17. Ошибка commit не приводит к автоматическому повтору commit; результат проверяется только новой транзакцией.
18. Параллельное закрытие fence не позволяет выдать entitlement после успешного закрытия fence.

## 8. Сохранение существующего поведения

Обязательны регрессионные проверки на сохранение:

- XTR и существующих ограничений суммы/валюты;
- first recurring и renewal semantics;
- delayed Telegram successful_payment после локального TTL;
- сверки intent/payload/user/plan/amount/currency;
- проверок текущей подписки и subscription chain;
- ручного review и paysupport сообщений;
- точных условий признания события processed;
- аудита и финансового ledger;
- текущих пользовательских текстов и отсутствия повторного списания.

## 9. Границы WP-B3

Входит после отдельного разрешения:

- source code только на указанной интеграционной ветке;
- новые узкие capabilities и их SQLite adapter;
- settlement service и перевод successful_payment handler на него;
- тестовая подготовка — только после отдельного разрешения, если оно потребуется.

Не входит без отдельных разрешений:

- запуск тестов/компиляции, SQL execution, миграции;
- изменение Neon/production/Infrlo, env secrets, Telegram live operations;
- deploy/restart, PR merge;
- полная реализация WP-B4/B5/B6;
- изменение схемы БД без отдельного schema/migration решения.

## 10. Утверждённые решения A1–A8

Владелец утвердил единый вариант A 25.12.2026:

- A1: оставить T1 durable receipt отдельной короткой транзакцией, не зависящей от возможности выдачи entitlement.
- A2: объединить payment ledger, intent, subscription, chain и inbox `processed` в одну T2 fenced payment UoW.
- A3: review ledger + `needs_review` выполнять атомарно в пределах settlement, когда это безопасно; при инфраструктурном сбое оставить durable event `received`.
- A4: использовать узкие `PaymentEventCapability` и `PaymentSettlementCapability`, без generic repository/raw SQL escape.
- A5: возвращать типизированный settlement result вместо bool.
- A6: не создавать отдельную ExternalOperation для входящего Telegram successful_payment; charge_id + inbox — idempotency boundary.
- A7: Premium follow-up и сообщения Telegram выполнять после commit, не включая их в settlement transaction.
- A8: WP-B6 отдельно завершает координацию account deletion с payment lock/fence.

Решения A1–A8 утверждены. Для реализации WP-B3 требуется отдельное разрешение на изменение исходного кода с указанием границ. Утверждение архитектуры само по себе не является разрешением на код, тесты, SQL, БД/Neon или production.

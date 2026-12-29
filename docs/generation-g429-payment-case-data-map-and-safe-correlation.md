# G429 — карта данных и безопасные связи для платёжного досье

Дата: 2026-12-29  
Репозиторий: `golenkov011/anti-poverty-bot`  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Базовый commit: `fa97e78bbb95a4a2bd515f55b87a4783aa6d16a3`

## 1. Цель и границы

Этот документ фиксирует фактическую карту таблиц и ключей, необходимых для будущей read-only команды точечного просмотра одного платежа (предлагаемая команда — `/payment_case CHARGE_ID`).

Досье предназначено для диагностики и ручной сверки. Оно не подтверждает новый платёж, не создаёт доступ, не меняет статус события, не запускает возврат или отмену автопродления и не вызывает Telegram API.

Аудит выполнен по исходникам указанного commit. Схема фактической production-базы не проверялась. PostgreSQL-адаптер read-only payment dossier отсутствует; до его отдельной реализации PostgreSQL должен отвечать fail-closed.

## 2. Фактическая карта платёжных таблиц

### 2.1 `telegram_payment_events` — входящее событие Telegram

Ключ: `charge_id` (PRIMARY KEY).

Поля, нужные для досье:
- `charge_id`, `user_id`;
- `payload`, `currency`, `amount`;
- `is_recurring`, `is_first_recurring`, `expires_at`;
- `status`, `failure_reason`, `received_at`, `processed_at`.

Назначение: неизменяемые факты полученного события плюс его текущая обработочная отметка. Событие может существовать без локальной записи `payments`; отсутствие payment row нельзя трактовать как доказательство отсутствия оплаты у Telegram.

### 2.2 `confirmed_payment_reviews` — запись ручной проверки

Ключ: `charge_id` (PRIMARY KEY).

Поля:
- `charge_id`, `user_id`;
- `payload`, `currency`, `amount`;
- `is_recurring`, `is_first_recurring`, `expires_at`;
- `reason`, `status`, `created_at`, `resolved_at`.

Связь с inbox — по точному `charge_id`. Совпадение immutable-полей события и review обязательно проверять; несовпадение — CONFLICT, не выбирать одну запись как «более правильную».

### 2.3 `payments` — локальная платёжная запись

Ключ: `charge_id` (PRIMARY KEY).

Поля для досье:
- `charge_id`, `user_id`, `payload`;
- `plan`, `currency`, `amount`;
- `status`, `created_at`.

Связь с inbox и review — по `charge_id`. Immutable-проверка должна сравнивать как минимум владельца, payload, currency и amount; план берётся из локальной записи и сопоставляется с intent и chain. Статусы вроде `paid`, `refund_pending`, `refunded` нельзя сводить к одному признаку «оплачен».

### 2.4 `payment_intents` — намерение/счёт

Ключ: `payload` (PRIMARY KEY).

Поля:
- `payload`, `user_id`, `plan`, `currency`, `amount`;
- `status`, `created_at`;
- `checkout_claimed_at`, `checkout_query_id`.

Связь с платежом — через точный `payload`, а не через charge ID. Требуется сравнить владельца, план, валюту и сумму; отсутствие intent не позволяет считать оплату подтверждённой.

### 2.5 `subscriptions` — текущий доступ пользователя

Ключ: `user_id` (PRIMARY KEY).

Поля:
- `user_id`, `plan`, `status`;
- `starts_at`, `expires_at`;
- `telegram_charge_id` — первоначальный charge ID;
- `last_payment_charge_id` — последний charge ID, продливший доступ;
- `auto_renew`, `updated_at`.

Это текущая запись доступа пользователя, а не отдельная история каждого платежа. Нельзя приписывать текущую подписку любому платежу этого пользователя без проверки chain и charge ID.

### 2.6 `telegram_subscription_chains` — цепочка Telegram-подписки

Ключ: `initial_charge_id` (PRIMARY KEY).

Поля:
- `initial_charge_id`, `user_id`, `invoice_payload`;
- `plan`, `currency`, `amount`;
- `last_charge_id`, `starts_at`, `expires_at`;
- `auto_renew`, `state`, `review_reason`;
- `created_at`, `updated_at`.

Кандидаты цепочки для конкретного платежа выбираются по владельцу и invoice payload, затем проверяются по immutable-полям и записи первоначального платежа. Разрешение цепочки допускает FOUND только при единственном кандидате с совпадающими user, payload, plan, currency, amount и подтверждённой записи исходного платежа. Несколько кандидатов — AMBIGUOUS; несовпадение — CONFLICT; отсутствие — NOT_FOUND. Для `plan='unmatched'` используется отдельный путь без подписочной цепочки.

## 3. Связи между сущностями

| Откуда | Куда | Ключ связи | Ограничение |
|---|---|---|---|
| Inbox event | Review | `charge_id` | Сравнить все immutable-поля |
| Inbox event | Payment | `charge_id` | Сравнить user, payload, currency, amount |
| Payment | Intent | `payload` | Сравнить user, plan, currency, amount |
| Payment | Chain candidates | `user_id + payload/invoice_payload` | Только resolver; один точный кандидат |
| Subscription | Chain | `telegram_charge_id = initial_charge_id` | Дополнительно сверить `last_payment_charge_id = last_charge_id` |
| Chain | Initial payment | `initial_charge_id` | Сверить исходный платёж и immutable-поля |
| Payment refund operation | Chain workflow | HMAC workflow UUID | Не join по raw charge ID |
| Subscription cancellation operation | Chain workflow | Тот же HMAC workflow UUID | Не join по raw charge ID |

## 4. ExternalOperation: как безопасно связать возврат и отмену автопродления

### 4.1 Физическая модель

В схеме ExternalOperation используются:
- `external_operations`: операция, её домен/тип/provider/user, fingerprint hash и версия, workflow UUID, status, счётчик попыток, fencing version, lease metadata и timestamps;
- `external_operation_identity_aliases`: HMAC-хешированные идентификаторы внешней операции и ссылка на `operation_id`;
- `external_operation_audit_events`: неизменяемые события переходов статуса и action code.

Досье не должно раскрывать `external_reference_hash`, `fingerprint_hash`, `workflow_id`, `lease_token`, actor/evidence hashes, key versions или lease owner. Это внутренние корреляционные/защитные данные, а не операторские сведения.

### 4.2 Типы операций и корреляция

Для операций подписочной цепочки исходники задают:
- возврат: `provider='telegram'`, `operation_type='telegram_star_payment_refund'`;
- отключение автопродления: `provider='telegram'`, `operation_type='telegram_subscription_auto_renew_cancel'`.

Обе операции цепочки используют один workflow purpose `subscription-chain`, owner `user_id` и ссылку на `initial_charge_id`. Поэтому корректная связь между refund и cancellation — по одинаковому вычисленному workflow UUID плюс проверка user, provider и operation_type.

Для возврата платежа, который resolver классифицировал как `UNMATCHED`, workflow purpose иной: `unmatched-refund`, а reference — точный charge ID. У такого возврата нет подписочной cancellation operation.

### 4.3 Вычисление workflow ID

Workflow UUID создаётся HMAC-функцией из purpose, user ID и reference. Версия ключа берётся из обязательной настройки `PAYMENT_WORKFLOW_KEY_VERSION`; автоматического fallback на активный ключ нет. Ключ должен присутствовать среди сохранённых версий keyring.

Следствия для dossier:
1. Не искать операцию по raw charge ID или по payload.
2. Для найденной цепочки вычислять workflow ID от её `initial_charge_id` с явно закреплённой версией ключа.
3. Для `UNMATCHED` возврата вычислять отдельный workflow ID от charge ID и purpose `unmatched-refund`.
4. Проверять уникальность: запрос должен выявлять 0, 1 или более 1 операции; больше одной операции с одинаковыми user/workflow/type — CONFLICT.
5. Если настройка версии отсутствует, ключ не сохранён, цепочка неоднозначна или legacy operation не имеет workflow ID, показывать NOT_CHECKED/NEEDS_REVIEW, а не «операций нет».
6. Для исторических alias-версий не подменять workflow UUID хешем из `external_operation_identity_aliases`. Alias correlation и workflow correlation — разные механизмы.

### 4.4 Что показывать оператору

Разрешённый минимум:
- тип операции (refund / auto-renew cancellation);
- provider;
- статус;
- attempt_count;
- created_at, updated_at, completed_at;
- короткая история audit action_code + prior/resulting status + timestamp, если она нужна для ручной сверки.

Не показывать raw UUID операции, workflow UUID, fingerprint/hash, HMAC alias, lease token, actor/evidence digest. Отсутствие найденной операции допустимо показывать только если корреляция полностью выполнена и проверка завершилась без ошибок.

## 5. Рекомендуемый алгоритм одного read-only snapshot

1. Проверить admin authorization в Telegram handler до вызова dossier service. Не принимать `admin_user_id` как доказательство авторизации.
2. Проверить и ограничить charge ID.
3. Открыть один purpose-bound read-only UoW на одном соединении.
4. В рамках того же read-only snapshot получить первоначальные owner candidates из event, review и payment по точному charge ID.
5. Если все три источника отсутствуют — NOT_FOUND. Если источники называют разных пользователей — CONFLICT; не выбирать владельца по приоритету таблицы.
6. Для единственного owner прочитать Authorization Fence в том же transaction. Отсутствующая fence или ошибка чтения — fail closed. Название метода `lock_authorization_fence` не означает реальную row lock в SQLite: это чтение и проверка порядка доступа.
7. Прочитать и перепроверить все источники для charge ID, включая review/event immutable equality.
8. Прочитать intent по payload, chain candidates через узкий read-only запрос и subscription только в контексте найденной chain.
9. Вызвать существующий `verify_existing_paid_entitlement` с execute-функцией этого же соединения. Не дублировать его правила и не вызывать legacy getters, которые открывают собственные соединения.
10. Разрешить refund/cancellation operations только после однозначного owner/chain resolution и только по HMAC workflow ID. Запросить не более двух совпадений, чтобы обнаружить нарушение уникальности.
11. Вернуть immutable DTO с `as_of` timestamp и отдельными статусами разделов: PRESENT / MISSING / CONFLICT / NOT_CHECKED.
12. Завершить транзакцию без write capability. SQLite `PRAGMA query_only=ON` уже применяется до BEGIN для read-only session; запрет записи должен быть доказан тестом на уровне нового purpose.

### Важное ограничение snapshot

Read-only snapshot обеспечивает согласованность данных внутри одного соединения и транзакции, но не блокирует конкурентное удаление или изменение записей. Поэтому dossier показывает состояние «на момент snapshot», а не гарантирует, что состояние не изменится сразу после ответа. Если потребуется сериализация с account deletion, это отдельное архитектурное решение; нельзя называть обычное чтение fence row блокировкой.

## 6. Обязательные статусы и поведение при неполных данных

| Ситуация | Статус раздела/досье | Что нельзя делать |
|---|---|---|
| Нет event, review и payment | NOT_FOUND | Не утверждать, что Telegram не принимал оплату |
| Event есть, payment отсутствует | MISSING / NOT_VERIFIED | Не выдавать доступ |
| Review и event расходятся | CONFLICT | Не выбирать одну запись и не переписывать другую |
| Intent отсутствует | MISSING / NOT_VERIFIED | Не считать платёж подтверждённым |
| Chain не найдена | NOT_FOUND / NOT_CHECKED | Не утверждать, что подписки никогда не было |
| Chain candidates больше одной | CONFLICT | Не выбирать первую |
| Workflow key version/key недоступен | NOT_CHECKED | Не писать «возврат/отмена отсутствуют» |
| Legacy operation без workflow ID | NEEDS_REVIEW | Не привязывать её искусственно |
| Несколько операций одного workflow/type | CONFLICT | Не показывать произвольную запись |
| Fence отсутствует/ошибка | UNAVAILABLE / FENCE_BLOCKED | Не продолжать чтение пользовательских данных |
| PostgreSQL adapter не реализован | UNAVAILABLE | Не переходить на legacy getters |

Отсутствие доказательства не равно доказательству отсутствия. В сомнительном случае оператор видит «ожидает ручной проверки», а не автоматический отказ или автоматическую активацию.

## 7. Минимальный набор тестов перед реализацией

1. Один connection и один read-only transaction на весь dossier.
2. SQLite query_only активен до BEGIN; INSERT/UPDATE/DELETE/DDL отклоняются.
3. Admin handler блокирует не-админа до вызова service; service не принимает actor ID как самостоятельный auth proof.
4. Owner resolution: event-only, review-only, payment-only, no rows, conflicting owner IDs.
5. Immutable mismatch между event/review/payment/intent -> CONFLICT.
6. Intent связь только по payload; chain candidate только по user+payload с проверкой исходного payment.
7. Цепочка с renewal: текущая subscription связывается через initial и last charge, а не просто по user ID.
8. UNMATCHED refund использует отдельный workflow purpose и не получает subscription cancellation.
9. Chain refund и cancellation используют один workflow ID; операции разных users/types не смешиваются.
10. Отсутствующая/неудержанная workflow key version -> NOT_CHECKED, не NOT_FOUND.
11. Legacy operation без workflow ID и дубли workflow/type -> NEEDS_REVIEW/CONFLICT.
12. Audit history сортируется детерминированно; внутренние hashes, UUIDs и lease token не попадают в formatter.
13. Canonical entitlement verifier вызывается на том же connection; его статусы не переинтерпретируются как доказательство внешней оплаты.
14. Конкурентное изменение после snapshot не меняет уже собранный DTO; `as_of` присутствует.
15. PostgreSQL path fail-closed до отдельного адаптера и его integration tests.

## 8. Решение Ponytail

Не добавлять отдельный payment journal, таблицу dossier, generic SQL/reporting API или универсальный механизм ручного approve/reject. Использовать текущие таблицы и одну purpose-bound read-only capability с узкими методами:
- resolve owner and read case facts;
- resolve one exact subscription chain;
- list only the exact workflow operations;
- read bounded audit events.

Внешние эффекты и write capabilities в этот UoW не входят.

## 9. Статус и границы выполнения

- G429 — source/schema mapping и дизайн безопасных связей.
- Исходники и миграционный SQL прочитаны по commit `fa97e78bbb95a4a2bd515f55b87a4783aa6d16a3`.
- Код приложения не изменялся.
- Тесты не запускались.
- База данных, Neon, Telegram, production, CI, PR, merge и deploy не затрагивались.
- Этот документ не разрешает реализацию, DDL, миграцию, включение PostgreSQL или production activation.

# G431 — точная карта SQL-чтения платёжного досье

Дата: 2026-12-29  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Базовый commit: `98437b3e05946a70ee75c14d83dd4baa8413f8e2`

## 1. Назначение и доказательная база

Документ переводит DTO G430 в конкретный план чтения текущей SQLite-схемы. Запросы ниже — проектные SELECT-шаблоны, а не исполняемая реализация и не миграция.

Проверены исходники активной ветки:
- `commercial_storage.py` — DDL legacy payment tables;
- `payment_entitlement_evidence.py` — каноническая проверка существующего entitlement;
- `refund_chain_resolver.py` — чистый resolver цепочки;
- `sqlite_payment_capabilities.py` — существующие SQLite fence/payment/chain/ExternalOperation adapters;
- `external_operation.py`, `external_operation_repository.py`, `external_operation_coordinator.py`;
- `payment_refund_service.py`, `subscription_cancellation_service.py`, `payment_hmac_keyring.py`;
- `migrations/sqlite_external_operation_schema_v1.sql`.

Ограничение: наличие DDL в репозитории не доказывает, что конкретная production DB уже имеет именно эту схему. Production/Neon не проверялись.

## 2. Существующие таблицы и точные проекции

### Q1 — минимальное определение владельца

Сначала допускается прочитать только минимальные поля для определения владельца, без передачи остальных пользовательских данных в formatter:

```sql
SELECT user_id FROM telegram_payment_events WHERE charge_id = ?;
SELECT user_id FROM confirmed_payment_reviews WHERE charge_id = ?;
SELECT user_id FROM payments WHERE charge_id = ?;
```

- Если все три результата пусты: `NOT_FOUND`.
- Если найдено несколько user_id и они не совпадают: `CONFLICT`, не выбирать «главный» источник.
- Если один user_id найден: продолжить только с ним.
- Payload и суммы на этом шаге не выводятся.

Все запросы параметризованы. Не строить SQL из charge ID.

### Q2 — Authorization Fence

После получения единственного owner ID:

```sql
SELECT user_id, authorization_version, dispatch_blocked, reason, updated_at
FROM user_authorization_fences
WHERE user_id = ?;
```

Проверить корректность записи и наличие fence. Отсутствие/ошибка — fail-closed.

**Важная семантическая оговорка:** существующий `dispatch_blocked` описывает запрет внешней отправки/изменения, а не универсальный запрет чтения. Текущий код fence capability возвращает запись и отдельно использует blocked-флаг для запрета dispatch. Поэтому нельзя автоматически приравнять `dispatch_blocked=1` к запрету read-only администраторского просмотра. Но и разрешать просмотр после privacy revoke/account close без утверждённого правила доступа нельзя. До отдельного решения владельца продукта и юридической политики dossier должен возвращать `FENCE_BLOCKED` для заблокированной fence. Это консервативное временное правило, не утверждение, что так работает существующий код.

### Q3 — Telegram event

```sql
SELECT charge_id, user_id, payload, currency, amount,
       is_recurring, is_first_recurring, expires_at,
       status, failure_reason, received_at, processed_at
FROM telegram_payment_events
WHERE charge_id = ?;
```

Внутренне сохранить payload для точных сравнений. В DTO вернуть только `payload_match` и другие безопасные признаки, не само значение. `failure_reason` — недоверенная строка; в первой версии показывать только наличие причины/фиксированную категорию, не сырой текст.

### Q4 — ручная review запись

```sql
SELECT charge_id, user_id, payload, currency, amount,
       is_recurring, is_first_recurring, expires_at,
       reason, status, created_at, resolved_at
FROM confirmed_payment_reviews
WHERE charge_id = ?;
```

Сравнить immutable-поля с event. Сырой `reason` не отдавать оператору без отдельного allow-list/sanitization. Поле reason не является доверенным enum.

### Q5 — локальная payment запись

```sql
SELECT charge_id, user_id, payload, plan, currency, amount,
       status, created_at
FROM payments
WHERE charge_id = ? AND user_id = ?;
```

Сравнить charge ID, owner, payload, currency, amount с event/review; plan/currency/amount — с intent и chain. Отсутствующая payment row при наличии Telegram event означает локальный пробел, а не доказательство отсутствия оплаты у Telegram.

### Q6 — payment intent

Выполнять только если существует локально согласованный payload:

```sql
SELECT payload, user_id, plan, currency, amount, status,
       created_at, checkout_claimed_at, checkout_query_id
FROM payment_intents
WHERE payload = ?;
```

Сравнить owner, plan, currency, amount. Payload не включать в ответ и логи. Не выводить `checkout_query_id` в админское сообщение: для досье он не нужен.

### Q7 — кандидаты subscription chain

Использовать точную модель существующего refund adapter:

```sql
SELECT c.initial_charge_id, c.user_id, c.invoice_payload,
       c.plan, c.currency, c.amount, c.last_charge_id,
       c.starts_at, c.expires_at, c.auto_renew, c.state,
       c.review_reason, c.created_at, c.updated_at,
       CASE
         WHEN p.charge_id IS NOT NULL
          AND p.payload = c.invoice_payload
          AND p.plan = c.plan
          AND p.currency = c.currency
          AND p.amount = c.amount
         THEN 1 ELSE 0
       END AS original_payment_matches
FROM telegram_subscription_chains AS c
LEFT JOIN payments AS p
  ON p.charge_id = c.initial_charge_id
 AND p.user_id = c.user_id
WHERE c.user_id = ?
  AND c.invoice_payload = ?
ORDER BY c.initial_charge_id
LIMIT 2;
```

Resolver получает 0, 1 или 2 строки:
- 0 → NOT_FOUND;
- 1 и exact immutable match → FOUND;
- 1 с несовпадением исходного платежа/полей → CONFLICT;
- 2 → AMBIGUOUS/CONFLICT.

LIMIT 2 намеренно достаточен: dossier должен отличить единственный результат от множественных кандидатов, но не выгружать все цепочки пользователя. Не выбирать первую строку при двух.

Для `plan='unmatched'` подписочная цепочка неприменима; refund workflow использует purpose `unmatched-refund`.

### Q8 — текущая subscription

Выполнять только после единственного найденного chain:

```sql
SELECT user_id, plan, status, starts_at, expires_at,
       telegram_charge_id, auto_renew, last_payment_charge_id, updated_at
FROM subscriptions
WHERE user_id = ?
  AND telegram_charge_id = ?;
```

Проверить:
- `telegram_charge_id = chain.initial_charge_id`;
- `last_payment_charge_id = chain.last_charge_id`;
- совпадение plan/status/expiry;
- subscription и chain действительно относятся к одному owner.

Не читать все подписки пользователя и не считать простое совпадение user_id доказательством связи.

## 3. Каноническая проверка entitlement

Вызвать `verify_existing_paid_entitlement(execute, charge_id, event)` с execute-функцией того же соединения. Не переносить его SQL в новый verifier и не открывать отдельный connection.

Он уже проверяет:
- event status/currency/recurring/expiry;
- payment owner/payload/currency/amount/status;
- intent owner/plan/currency/amount/status;
- review immutable equality, если review существует;
- active subscription;
- ровно одну chain по user_id + invoice_payload;
- соответствие initial/last charge IDs, plan/currency/amount/expiry;
- идентичность первого платежа или renewal;
- если проверяемый платёж не последний, наличие корректного более позднего последнего платежа.

Важная оговорка: verifier допускает только event со статусом `received` или `needs_review`. Если event уже `processed`, не показывать его результат как NOT_VERIFIED: в этом случае ставить `NOT_APPLICABLE` или `NOT_CHECKED` с пояснением «текущий verifier предназначен для незавершённого inbox event». Если event отсутствует — NOT_APPLICABLE. Это не означает, что право доступа отсутствует.

## 4. ExternalOperation: точная read-only корреляция

### Q9 — найти operation по workflow

Существующий метод `get_operation_by_workflow` в SQLite payment capability требует предварительный payment lock. Read-only dossier не должен получать write payment UoW или имитировать payment lock.

Внутри новой узкой read-only capability использовать эквивалентный параметризованный SELECT:

```sql
SELECT operation_id
FROM external_operations
WHERE domain = 'payment'
  AND user_id = ?
  AND provider = 'telegram'
  AND workflow_id = ?
  AND operation_type = ?
ORDER BY created_at, operation_id
LIMIT 2;
```

0 строк — операция не найдена только если HMAC key version и workflow calculation были успешно проверены. 1 строка — загрузить запись. 2 строки — CONFLICT, не выбирать первую.

Поля для внутреннего отображения:

```sql
SELECT operation_id, domain, operation_type, provider, user_id,
       fingerprint_schema_version, workflow_id, status, attempt_count,
       created_at, updated_at, completed_at
FROM external_operations
WHERE operation_id = ?;
```

В DTO разрешены operation type/provider/status/attempt_count/timestamps. Не возвращать operation_id, workflow_id, fingerprint schema/hash или raw HMAC metadata.

### Q10 — audit trail операции

```sql
SELECT action_code, prior_status, resulting_status, created_at
FROM external_operation_audit_events
WHERE operation_id = ?
ORDER BY created_at DESC, event_id DESC
LIMIT 6;
```

Сырые event_id, actor_ref_hash и evidence_ref_hash не нужны. Для каждой операции возвращать последние шесть событий, сортировка стабильна при одинаковых timestamp. Если нужна отметка «есть более ранние события», отдельный bounded count допустим, но это не обязательно для первой версии.

### Workflow calculation

Проверенный исходный код задаёт:
- refund type: `telegram_star_payment_refund`;
- cancellation type: `telegram_subscription_auto_renew_cancel`;
- provider: `telegram`;
- domain: `payment`;
- chain workflow purpose: `subscription-chain`, reference = exact `initial_charge_id`;
- unmatched refund purpose: `unmatched-refund`, reference = exact `charge_id`;
- HMAC key version берётся из обязательного `PAYMENT_WORKFLOW_KEY_VERSION`, без fallback на active version;
- workflow UUID строится с owner ID и закреплённой версией ключа.

Если цепочка не разрешена однозначно, ключ или версия отсутствуют, или workflow ID не удалось безопасно вычислить, операция имеет статус NOT_CHECKED, а не «не найдена».

### Index feasibility

В текущем SQLite DDL:
- есть partial index по `external_operations(workflow_id)`;
- есть index по `external_operations(user_id, domain, created_at)`;
- есть audit index по `external_operation_audit_events(operation_id, created_at, event_id)`.

Нет отдельного composite index по `(domain,user_id,provider,workflow_id,operation_type)`. Первый dossier query может использовать workflow_id index и отфильтровать остальные поля. Это приемлемо для ограниченного lookup одного workflow, но до реализации нужно проверить EXPLAIN QUERY PLAN на изолированной тестовой SQLite schema. Не добавлять индекс автоматически: сначала измерить план и объём.

## 5. Authorization Fence и порядок чтения

Новая capability должна быть purpose-bound `PAYMENT_REVIEW_READ` и содержать только методы:
- минимальное разрешение owner по charge ID;
- чтение/проверка fence;
- чтение event/review/payment/intent;
- получение ограниченных chain candidates и subscription;
- получение exact workflow operations и bounded audit events;
- получение observation timestamp.

Она не должна:
- возвращать raw connection или generic execute;
- предоставлять payment lock, refund/cancellation capability, settlement, mutation methods;
- использовать legacy getters, которые открывают собственные соединения;
- писать audit/receipt, менять статус или создавать review.

Последовательность:
1. Handler проверяет exact ADMIN_TELEGRAM_ID до service.
2. Service валидирует bounded charge ID.
3. Открывает один read-only UoW; SQLite session включает `PRAGMA query_only=ON` до `BEGIN`.
4. Минимально определяет owner (Q1).
5. Проверяет fence (Q2); до этого не загружает пользовательские финансовые/платёжные детали.
6. Загружает все точные секции и запускает canonical verifier на том же connection.
7. Выполняет workflow correlation и audit lookups в той же транзакции.
8. Возвращает immutable DTO; UoW закрывает соединение без write.

**Timestamp correction to G430:** SQLite read transaction establishes its snapshot on the first read, not at the moment `BEGIN` is executed. Поэтому `as_of` не следует называть точным временем snapshot, если оно получено до Q1. В первой реализации поле следует назвать `observed_at` и фиксировать сразу после первого успешного SELECT (либо после определения owner); оно обозначает время наблюдения, а не commit timestamp БД.

## 6. Query count and bounds

Нормальный путь без внешних операций:
- 3 минимальных owner lookup;
- 1 fence lookup;
- event/review/payment/intent;
- chain candidates с LIMIT 2;
- одна subscription;
- запросы canonical verifier на том же connection.

С каждой найденной operation:
- 1 workflow lookup с LIMIT 2;
- 1 operation projection;
- 1 audit query с LIMIT 6.

Всего число операций ограничено двумя типами на один workflow (refund и cancellation); для unmatched refund cancellation не запрашивается. Не делать scan всех операций пользователя и не читать все identity aliases.

## 7. Что нельзя подтвердить этим аудитом

- Не проверена реальная схема production/Neon.
- Не проверено, что миграция ExternalOperation уже применена в каждом окружении.
- Не проверены реальные значения/сохранность `PAYMENT_WORKFLOW_KEY_VERSION` и удерживаемых HMAC secrets.
- Не подтверждена юридическая политика администраторского просмотра после privacy revoke/account close.
- Не доказана производительность query plan на объёме production данных.
- Не реализован read-only PG adapter.

## 8. Тестовые критерии до реализации

1. Все Q1–Q10 выполняются на одном connection/transaction.
2. Owner conflict across event/review/payment -> CONFLICT; no financial details loaded after conflict.
3. Fence missing/invalid/blocked follows the conservative policy; no bypass.
4. `dispatch_blocked` is not silently treated as universal read permission in future changes; explicit policy test.
5. Every SELECT is parameterized and bounded; chain and operation queries use LIMIT 2; audit uses LIMIT 6.
6. Chain resolver handles 0/1/2 candidates correctly.
7. Entitlement verifier reuses same execute callback; processed event is NOT_APPLICABLE/NOT_CHECKED, not NOT_VERIFIED.
8. Workflow key version missing/unretained -> NOT_CHECKED; no fallback to active version.
9. Operation lookup checks domain, owner, provider, workflow and type; duplicate results -> CONFLICT.
10. Audit events sorted by created_at DESC,event_id DESC; sensitive hashes never reach DTO.
11. `PRAGMA query_only=1` and attempted INSERT/UPDATE/DELETE/DDL all fail.
12. Handler rejects non-admin before DB service call.
13. PostgreSQL path returns UNAVAILABLE until dedicated adapter and tests exist.
14. EXPLAIN QUERY PLAN captured on isolated SQLite fixture; index changes require evidence.

## 9. Ponytail decision and next gate

Keep one narrow read-only capability; do not extend payment write capability, do not add a generic query surface, do not create a dossier table or duplicate payment journal.

G431 is design/query mapping only. Next gate G432: owner decision on admin read visibility when Authorization Fence is blocked (privacy revoke/account close), plus decision on whether a query-plan-driven index addition is justified. Until those two questions are closed and test execution is available, no implementation.

## 10. Execution boundary

- No application source or tests changed.
- No tests executed.
- No SQL/DDL or migrations created or applied.
- No Neon/production/Telegram/CI/PR/merge/deploy operations performed.

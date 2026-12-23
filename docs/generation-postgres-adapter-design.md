# G3 — PostgreSQL adapter design and implementation gate

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: design-only; адаптер не подключён к Neon или production.

Связанные документы:
- `generation_repository.py`
- `generation_models.py`
- `docs/generation-sqlite-adapter-design.md`
- `docs/generation-transaction-concurrency-audit.md`
- `docs/generation-migration-matrix.md`
- `docs/generation-close-saga.md`

## 1. Цель и границы

G3 определяет PostgreSQL реализацию того же backend-neutral UoW контракта, что и SQLite G2. Ветка уже объявляет `psycopg[binary]>=3.2,<4`; отдельная зависимость не требуется.

На этом этапе:
- не подключаться к Neon;
- не читать DATABASE_URL или другие secrets;
- не выполнять DDL/migrations;
- не переключать STORAGE_BACKEND;
- не менять production/Infrlo/Neon;
- не запускать runtime tests или GitHub Actions.

Адаптер должен принимать явно переданную connection factory, не выбирать окружение сам и не иметь default connection string.

## 2. Главная проблема: блокировка пользователя до появления generation row

`SELECT ... FOR UPDATE` по `user_data_generations` не защищает конкурентное создание первого поколения: блокировать ещё нечего. Unique constraints защитят от дубликата, но не дают полного протокола сериализации lifecycle.

Решение G3: отдельная таблица постоянных per-user mutex rows:

```sql
CREATE TABLE generation_user_locks (
    user_id BIGINT PRIMARY KEY CHECK (user_id > 0),
    created_at TIMESTAMPTZ NOT NULL
);
```

Эта таблица:
- не содержит финансовых или иных пользовательских данных;
- создаётся/получает строку только внутри write UoW;
- lock rows не удаляются при revoke/delete — удаление mutex создаёт race между старым и новым lock row;
- используется только Generation Foundation, не заменяет `payment_user_locks`.

Протокол `_lock_user(user_id)` внутри write UoW:
1. `INSERT INTO generation_user_locks(user_id, created_at) VALUES (%s, %s) ON CONFLICT (user_id) DO NOTHING`;
2. `SELECT user_id FROM generation_user_locks WHERE user_id = %s FOR UPDATE`;
3. только после получения row lock разрешены чтение/создание/смена generation.

Конкурентные INSERT одного user_id сериализуются unique index/конфликтом; проигравшая транзакция продолжает после commit победителя и затем блокирует ту же постоянную строку. Не использовать `DO UPDATE` без необходимости: он создаёт лишние row versions и триггеры.

## 3. Единый lock order

Для всех write сценариев обязателен порядок:
1. per-user mutex row (`generation_user_locks`);
2. generation row (`user_data_generations`) через `SELECT ... FOR UPDATE`;
3. operation intent row (`generation_operations`) через точный SELECT/UPDATE;
4. generation-scoped product rows (на будущих этапах).

Ни один сценарий не должен брать operation/generation row lock, а потом пытаться взять user mutex. Это предотвращает класс циклических блокировок между create/close/replay.

`lock_generation(user_id, generation_id)` сначала вызывает внутренний `_lock_user(user_id)`, затем читает точную пару `(user_id, generation_id) FOR UPDATE`. SQLite эквивалент — write UoW с `BEGIN IMMEDIATE`, затем exact pair SELECT.

Для read UoW блокировки не берутся. Read result не является разрешением на последующую запись.

## 4. Connection и transaction contract

Предлагаемый конструктор:

```python
PostgresGenerationRepository(
    connection_factory: Callable[[], psycopg.Connection],
)
```

- Factory передаётся явно; никакого env lookup/DSN fallback.
- Одно соединение на один UoW; все repository методы используют его.
- Psycopg 3 transaction context задаёт commit при успехе и rollback при исключении.
- Для write UoW использовать READ COMMITTED как ожидаемую базовую изоляцию; корректность строится на per-user mutex + exact row locks + CAS/unique constraints, а не на неявном SERIALIZABLE.
- Вход в UoW проверяет, что connection не находится внутри чужой активной транзакции; запрещено незаметно вложиться в транзакцию вызывающего кода.
- Включить ограниченный `lock_timeout` и `statement_timeout` через параметризованный `SET LOCAL` или `set_config`; значения конфигурируются только локально для транзакции и проходят строгую числовую валидацию.
- Read UoW выставляет transaction-local read-only режим до первого запроса.
- Commit/rollback/close выполняются ровно один раз; ошибка close не должна скрывать первичную ошибку транзакции.
- Никаких HTTP/Telegram/AI/deletion-ledger вызовов внутри транзакции.

Не использовать session-level advisory locks: они живут за пределами transaction scope при ошибках возврата соединения в pool. Transaction-scoped advisory locks допустимы только как осознанная альтернатива, но G3 выбирает постоянную mutex row как более прозрачный и проверяемый протокол.

## 5. Draft PostgreSQL schema (не применять; минимальный исторический эскиз)

### `user_data_generations`

- `generation_id UUID PRIMARY KEY`
- `user_id BIGINT NOT NULL CHECK (user_id > 0)`
- `generation_no BIGINT NOT NULL CHECK (generation_no >= 1)`
- `state TEXT NOT NULL CHECK (state IN ('opening','active','closing','closed','replay_required'))`
- `consent_version TEXT NOT NULL CHECK (length(btrim(consent_version)) > 0)`
- `row_version BIGINT NOT NULL CHECK (row_version >= 1)`
- `created_at TIMESTAMPTZ NOT NULL`
- `updated_at TIMESTAMPTZ NOT NULL`
- `activated_at TIMESTAMPTZ NULL`
- `closed_at TIMESTAMPTZ NULL`
- `UNIQUE(user_id, generation_id)`
- `UNIQUE(user_id, generation_no)`

Partial unique index:

```sql
CREATE UNIQUE INDEX uq_generation_one_unresolved_per_user
ON user_data_generations(user_id)
WHERE state IN ('opening','active','closing','replay_required');
```

This index prevents two unresolved generations for one user. Closed historical generations remain.

### `generation_operations`

Этот минимальный эскиз описывает только ранний G1 contract. Он **не является актуальной полной схемой** и не должен применяться буквально: G31/G32 добавляют immutable procedure identity, row_version, retry/checkpoint metadata, steps, audit и lifecycle notification outbox. Перед созданием адаптера использовать G31/G32 как текущую схему требований; G1 `GenerationOperationRecord` всё ещё не содержит этих полей.

- `operation_id UUID PRIMARY KEY`
- `user_id BIGINT NOT NULL`
- `generation_id UUID NOT NULL`
- `operation TEXT NOT NULL`
- `status TEXT NOT NULL CHECK (...)`
- `fingerprint CHAR(64) NOT NULL`
- `created_at TIMESTAMPTZ NOT NULL`
- `updated_at TIMESTAMPTZ NOT NULL`
- `completed_at TIMESTAMPTZ NULL`
- composite FK `(user_id, generation_id)` → `user_data_generations(user_id, generation_id)` ON DELETE RESTRICT
- recovery index `(status, created_at, operation_id)`

No user financial values, prompts, Telegram charge IDs, payloads, bot tokens, API keys or connection strings.

### Operation status constraints

Allowed values are the exact `GenerationOperationStatus` enum. Transition rules are checked in domain code and repeated as SQL CAS predicates. A CHECK validates vocabulary only; it does not by itself validate legal transitions.

## 6. Repository method semantics

### `schema_ready()`
Read-only catalog query against `pg_catalog`/information_schema. Verify required relations, columns, PK/unique/FK/index definitions and schema version. Must not run CREATE/ALTER, write migration records or acquire advisory/user locks. Missing or drifted schema returns false/typed SchemaNotReady.

### `unit_of_work(write=False)`
- obtains one connection from injected factory;
- verifies no pre-existing transaction owned by caller;
- starts one transaction;
- for read UoW, sets transaction read-only before any SELECT;
- for write UoW, allows writes and applies bounded local timeouts;
- yields one UoW object;
- commit on clean exit, rollback on any exception, close connection in finally.

### `lock_generation(user_id, generation_id)`
- requires write UoW;
- acquire per-user mutex first;
- `SELECT ... WHERE user_id=%s AND generation_id=%s FOR UPDATE`;
- exact missing pair → GenerationNotFound;
- return immutable GenerationRecord.

### `get_generation`
Exact pair only; no lock unless caller explicitly invokes lock_generation.

### `get_active_generation`
- exact user predicate and state='active';
- fetch at most two rows;
- zero → None;
- one → record;
- more than one → GenerationIntegrityError.
- unresolved non-active rows do not become active; create flow must detect them under user mutex.

### `insert_opening_generation(record, operation)`
In one write UoW:
1. validate record OPENING, operation linkage and fingerprint;
2. acquire per-user mutex;
3. check for any unresolved generation for user;
4. insert generation row;
5. insert operation row (composite FK requires parent first);
6. rowcount/RETURNING checks;
7. return exact record.
Any failure rolls back both inserts. Unique conflict is classified only after a bounded exact-user read under mutex; no blanket conversion of all IntegrityError to AlreadyExists.

### `compare_and_set_state(...)`
- validate state transition in domain layer;
- acquire user mutex, then exact generation row lock;
- read exact operation intent and verify operation_id/user_id/generation_id/operation/status;
- UPDATE with exact user, generation, expected state, expected row_version and legal operation binding;
- increment row_version in SQL;
- update activated_at/closed_at only for the corresponding transition;
- use RETURNING and require exactly one row;
- stale version/state → GenerationConflict;
- no silent retry using a newly read version.

### Operation methods
- `get_operation`: exact UUID.
- `insert_operation`: INSERT once; duplicate ID is idempotent only if user/generation/operation/fingerprint all match; otherwise GenerationOperationConflict.
- `update_operation_status`: UPDATE with exact operation_id + expected status; validate legal status transition; rowcount exactly one; completed_at only for COMPLETED.
- `list_unresolved_operations`: bounded 1..500, deterministic order by created_at, operation_id; no payload fields.

## 7. SQLSTATE/error mapping

| SQLSTATE / condition | Domain result |
|---|---|
| `55P03` lock_not_available / lock timeout | GenerationStorageUnavailable (retryable classification only after policy approval) |
| `40P01` deadlock_detected | GenerationStorageUnavailable; rollback whole UoW; bounded full-operation retry only if idempotent |
| `40001` serialization_failure | same; retry full transaction only with explicit retry policy |
| `23505` unique_violation | classify exact expected idempotency/unresolved conflict; otherwise integrity error |
| `23503` foreign_key_violation | GenerationIntegrityError |
| `23514` check_violation | GenerationIntegrityError |
| `42P01` undefined_table / `42703` undefined_column | GenerationSchemaNotReady |
| `08000` class connection exception | GenerationStorageUnavailable |
| unknown SQLSTATE | rollback; safe typed storage error, preserve cause only in restricted server logs |

Do not include SQL text, parameters, DSN, usernames or server detail in Telegram-facing errors. Server logs must redact connection metadata and user identifiers per logging policy.

## 8. Required PostgreSQL contract tests (not run)

1. Read UoW is transaction-read-only; attempted write rejected.
2. Write UoW commits on clean exit.
3. Any exception rolls back every statement.
4. Connection closes on success and all error paths.
5. Pre-existing caller transaction is rejected, not nested.
6. Two concurrent first-generation creates serialize on mutex row; exactly one unresolved generation exists.
7. Mutex row is stable and is not deleted by generation close.
8. Concurrent activate/close operations serialize and enforce state transitions.
9. Exact `SELECT FOR UPDATE` protects generation row after user mutex.
10. Lock order user → generation → operation is respected in every mutation.
11. Duplicate operation ID + same fingerprint is idempotent.
12. Duplicate operation ID + different fingerprint conflicts.
13. Composite ownership FK rejects user_id/generation_id mismatch.
14. Partial unique index rejects second unresolved generation.
15. CAS stale row_version cannot update.
16. CAS requires exact operation intent and rejects wrong operation/user/generation.
17. Rowcount/RETURNING mismatch rolls back full UoW.
18. Lock timeout and deadlock leave no partial writes.
19. Recovery scan bounded and deterministic.
20. `schema_ready()` is read-only and detects partial/wrong schema.
21. UUID and TIMESTAMPTZ round-trip; returned datetimes are aware UTC.
22. SQLSTATE mapping does not leak parameters/secrets.
23. Concurrent close vs product write follows the agreed lock protocol.
24. Cross-backend contract suite runs unchanged against SQLite and PostgreSQL where semantics are shared.

Concurrency tests use two or more independent real PostgreSQL connections and barriers. Fake connections alone cannot prove row-lock, unique-index, isolation or deadlock behavior.

## 9. Cross-backend parity decisions

- PostgreSQL uses UUID and TIMESTAMPTZ; SQLite uses canonical UUID text and UTC ISO-8601 text. Python domain records always use UUID and aware datetime.
- PostgreSQL user mutex row + SELECT FOR UPDATE; SQLite BEGIN IMMEDIATE. Both serialize writes before reading lifecycle state.
- Both enforce unique unresolved generation per user and composite owner FK.
- Both use exact row_version CAS, operation fingerprint and idempotent operation IDs.
- Backend-specific SQL/driver errors are translated to the same domain error categories.
- Partial unique index semantics and NULL/timestamp behavior must be verified by real parity tests.
- No backend adapter may perform implicit migrations.

## 10. Integration and deployment gates

Before wiring G3 into app:
- owner approves external deletion ledger provider, region, key custody and retention;
- payment retention / pending checkout policy resolved;
- legacy backfill and generation assignment protocol approved;
- all SQL callsites, joins, workers, FSM and AI paths have generation context;
- both adapters pass same contract/concurrency suite against isolated test databases;
- restore replay is implemented and verified before app/workers start;
- migration is staged, backed up and rollback plan proven;
- explicit separate approval before any production environment/schema change.

## 11. Current verified state

- `psycopg[binary]>=3.2,<4` already exists in requirements.
- No `generation_postgres.py` adapter exists yet.
- No Neon/production connection made for G3.
- No DDL/migrations applied; no tests/Actions run.
- G3 document is a design contract, not evidence of live PostgreSQL compatibility.

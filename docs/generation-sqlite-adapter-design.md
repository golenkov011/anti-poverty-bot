# G2 — SQLite adapter design and implementation gate

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: проектирование G2; не production implementation.

Связанные документы:
- `generation-foundation-implementation-blueprint.md`
- `generation-repository-contract.md`
- `generation-transaction-concurrency-audit.md`
- `generation-ddl-source-map.md`
- `generation-callsite-implementation-map.md`
- `generation-sql-query-fence-audit.md`

## 1. Цель и границы

G2 должен дать SQLite-реализацию backend-neutral контрактов из `generation_repository.py`. Адаптер изолирован от текущего `storage.py` и `commercial_storage.py`: он не меняет их connection lifecycle, не переключает `STORAGE_BACKEND`, не читает production env и не запускает миграции автоматически.

На текущем этапе фиксируется точный дизайн. DDL ниже — проект для review, не команда к применению. Реальный adapter/DDL и runtime tests остаются закрыты до owner/legal/provider decisions и разрешённого окна тестирования.

## 2. Совместимость с существующим storage

Текущий `storage.py:get_db()`:
- выбирает backend через `STORAGE_BACKEND`;
- для SQLite берёт `SQLITE_DB_PATH` или `users_data.db`;
- открывает отдельное соединение на каждый вызов;
- отдаёт `sqlite3.Row`;
- не предоставляет общего Unit of Work для нескольких storage-модулей.

Следствие: нельзя использовать `get_db()` как вложенный transaction manager и нельзя вызывать его методы внутри Generation UoW, ожидая атомарность. Generation adapter должен принимать явную connection factory/path и владеть ровно одним соединением на весь UoW. Он не должен по умолчанию открывать `users_data.db`.

До интеграции все функции остаются изолированными и не вызываются из handlers/workers.

## 3. Предлагаемая структура

Новый модуль `generation_sqlite.py`:
- `SQLiteGenerationRepository` — фабрика UoW и read-only schema readiness;
- `SQLiteGenerationUnitOfWork` — одна connection + одна transaction;
- row codecs — UUID/enum/aware datetime ↔ canonical text;
- SQL statements — только параметризованные, фиксированные запросы;
- ошибки SQLite преобразуются в generation typed errors без включения SQL parameters в текст ошибки.

Constructor contract (проект):
```python
SQLiteGenerationRepository(
    connection_factory: Callable[[], sqlite3.Connection],
    *,
    busy_timeout_ms: int = 5000,
)
```

Connection factory передаётся явно владельцем тестового/изолированного окружения. Её контракт обязан гарантировать открытие только существующей базы (например, SQLite URI `mode=rw` с корректным URI handling); обычный `sqlite3.connect(path)` по умолчанию неприемлем, поскольку создаёт отсутствующий файл. Не использовать env fallback, относительный production path, автоматическое создание файла или скрытое создание таблиц. Сам `schema_ready()` не выполняет DDL и не меняет schema.

Для runtime-интеграции позже можно добавить отдельный factory, но только после утверждения явной конфигурации test/prod и startup gates.

## 4. Transaction protocol

### Read UoW
1. Открыть соединение через явную factory.
2. Установить `row_factory = sqlite3.Row`, `PRAGMA query_only=ON`.
3. Начать `BEGIN`.
4. Выполнять только чтения.
5. На выходе завершить транзакцию и закрыть соединение.

### Write UoW
1. Открыть соединение через явную factory.
2. Установить `row_factory = sqlite3.Row`.
3. Установить ограниченный `PRAGMA busy_timeout`.
4. Начать `BEGIN IMMEDIATE` до чтения generation state.
5. Только после lock/read barrier выполнять exact-key reads/writes.
6. Commit при чистом выходе; rollback при любом исключении; закрыть connection в любом случае.

`BEGIN IMMEDIATE` сериализует SQLite writers на уровне базы, поэтому отдельный advisory lock не нужен. Он не заменяет точные predicates, CAS, rowcount checks и generation state validation.

Запрещено:
- сетевой I/O внутри UoW;
- nested UoW на том же сценарии;
- скрытый commit в методах репозитория;
- переключение на autocommit посреди транзакции;
- retry только последнего SQL statement после busy/locked;
- проглатывание ошибок и продолжение операции.

Busy retry допускается только на уровне целого идемпотентного UoW после rollback/close и с ограниченным backoff. В рамках текущего этапа retry policy не реализуется.

## 5. Draft schema (не применять)

### `user_data_generations`

| Column | SQLite type | Правило |
|---|---|---|
| generation_id | TEXT PRIMARY KEY | canonical lowercase UUID |
| user_id | INTEGER NOT NULL | положительный Telegram user id |
| generation_no | INTEGER NOT NULL | >= 1 |
| state | TEXT NOT NULL | enum из GenerationState |
| consent_version | TEXT NOT NULL | непустая версия |
| row_version | INTEGER NOT NULL | >= 1, CAS |
| created_at | TEXT NOT NULL | UTC ISO-8601 |
| updated_at | TEXT NOT NULL | UTC ISO-8601 |
| activated_at | TEXT | UTC ISO-8601 или NULL |
| closed_at | TEXT | UTC ISO-8601 или NULL |

Constraints:
- PRIMARY KEY (`generation_id`);
- UNIQUE(`user_id`, `generation_id`) to support composite ownership FK;
- UNIQUE(`user_id`, `generation_no`);
- CHECK generation_no >= 1 and row_version >= 1;
- CHECK state belongs to the five supported values;
- CHECK state/activated_at/closed_at consistency to be finalized with state machine;
- index `(user_id, state, generation_no)`;
- partial unique index on `user_id` for unresolved states `opening, active, closing, replay_required`.

The partial unique index prevents more than one unresolved generation per user on SQLite. PostgreSQL parity must be separately tested; do not assume syntax/semantics without actual adapter tests.

### `generation_operations`

| Column | SQLite type | Rule |
|---|---|---|
| operation_id | TEXT PRIMARY KEY | canonical UUID idempotency key |
| user_id | INTEGER NOT NULL | exact owner |
| generation_id | TEXT NOT NULL | exact generation |
| operation | TEXT NOT NULL | allowlisted operation code |
| status | TEXT NOT NULL | GenerationOperationStatus |
| fingerprint | TEXT NOT NULL | lowercase SHA-256 hex |
| created_at | TEXT NOT NULL | UTC ISO-8601 |
| updated_at | TEXT NOT NULL | UTC ISO-8601 |
| completed_at | TEXT | UTC ISO-8601 or NULL |

- Composite FK (`user_id`, `generation_id`) → `user_data_generations(user_id, generation_id)` with RESTRICT semantics. The matching composite UNIQUE key is required on the parent. This prevents a valid generation UUID from being paired with another user's ID even if application validation regresses.
- index `(status, created_at)` for bounded recovery scans.
- no raw financial answers, chat text, AI prompts, charge IDs, invoice payloads, access tokens, secrets, or connection strings.
- event/ledger identifiers are not added until independent ledger provider contract and key custody are approved.

## 6. Repository method semantics

### `schema_ready()`
Read-only query of `sqlite_master` and `PRAGMA table_info/index_list`. Must not create file, tables, indexes, or migrations. Missing/partial schema returns false or typed SchemaNotReady; never repairs it.

### `lock_generation(user_id, generation_id)`
Allowed only in write UoW after `BEGIN IMMEDIATE`. Select exact pair. No row → GenerationNotFound. Returns immutable GenerationRecord. It does not silently select current generation by user alone.

### `get_generation(user_id, generation_id)`
Exact pair only. Read method; no mutation.

### `get_active_generation(user_id)`
Returns a row only when exactly one `state='active'` record exists. If duplicates exist, raise GenerationIntegrityError instead of choosing one. An unresolved `closing/replay_required/opening` row blocks creation/activation but is not returned as active.

### `insert_opening_generation(record, operation)`
In a write UoW:
- verify record state OPENING and operation identity/fingerprint;
- verify exact user/generation linkage;
- insert generation row first, then its operation row in the same transaction (the operation table has an FK to generation);
- commit neither row independently; any failure rolls back both;
- translate unique conflict to GenerationAlreadyExists only when the conflicting unresolved row belongs to same user; other integrity errors remain explicit;
- check rowcounts.

### `compare_and_set_state(...)`
- call `validate_generation_transition` before SQL;
- require the supplied `operation_id` to resolve to an operation with matching user_id, generation_id and allowed operation/status; reject missing or mismatched intent;
- UPDATE with exact user, generation, expected state and row_version;
- increment row_version in SQL;
- set timestamps only for the matching transition;
- require rowcount == 1;
- reread exact record in the same transaction;
- if rowcount is 0, distinguish not-found from stale/conflict with a bounded exact-key read.

### Operation idempotency
- `insert_operation`: unique operation_id.
- if operation_id already exists and fingerprint/user/generation/operation match, return existing record;
- same operation_id with any mismatch → GenerationOperationConflict;
- no upsert that overwrites fingerprint/status.
- status updates use expected status + rowcount CAS.
- unresolved scan validates limit 1..500 and orders deterministically by created_at, operation_id.

## 7. Error mapping

| SQLite condition | Domain result |
|---|---|
| `SQLITE_BUSY` / `SQLITE_LOCKED` | GenerationStorageUnavailable (or dedicated retryable subtype after policy approval) |
| unique violation | classify exact idempotency vs unresolved generation conflict |
| FK violation | GenerationIntegrityError |
| CHECK violation | GenerationIntegrityError |
| missing table/column | GenerationSchemaNotReady |
| disk I/O / readonly / corruption | GenerationStorageUnavailable or IntegrityError; fail closed |
| unknown exception | rollback, re-raise safe typed storage error at adapter boundary |

Never return SQL text, bound values, database path or raw exception details to Telegram users.

## 8. Required SQLite contract tests (not run)

1. Read UoW is query-only and cannot write.
2. Write UoW begins IMMEDIATE before first read.
3. Commit on normal exit; rollback on exception.
4. Connection closes on success and all failure paths.
5. Nested UoW/second connection misuse is rejected by service contract.
6. Exact user+generation lookup; cross-user and cross-generation mismatch denied.
7. Only ACTIVE generation returned by active lookup.
8. Multiple unresolved generations rejected by unique index.
9. Duplicate operation ID + same fingerprint is idempotent.
10. Duplicate operation ID + different fingerprint conflicts.
11. CAS succeeds once; stale row_version cannot update.
12. Illegal state transition rejected before SQL.
13. Rowcount mismatch rolls back entire UoW.
14. busy writer does not partially commit; any retry restarts full UoW.
15. schema readiness does not create missing database/file/table.
16. corrupt/partial schema fails closed.
17. UTC datetime and UUID round-trip canonicalization.
18. query/exception output does not leak parameters or secrets.
19. recovery scan is bounded and deterministic.
20. injected exception after generation insert but before operation insert leaves neither row.

Concurrency tests use two independent connections and synchronization barriers, not sleeps. They must assert final DB state, not just exception class.

## 9. Integration gate with existing storage

Before any handler integration:
- no Generation UoW may call `storage.get_db()` internally;
- no old storage method may commit in the middle of a Generation UoW;
- context must be threaded explicitly through the whole use case;
- all reads/writes for product tables must include generation scope;
- reminder and AI work envelopes must carry immutable generation ID;
- account deletion/revoke must be orchestrated only through approved close saga;
- payment tables remain outside generation scope until separate retention policy is approved.

A future shared connection/UoW refactor is a separate cross-cutting change and must not be hidden inside G2.

## 10. Current state and next gate

At document creation:
- G0 and G1 source files exist and have been read back from GitHub.
- G2 concrete adapter has **not** been written or connected.
- no DDL applied; no SQLite/Neon DB connection made; no runtime tests or Actions run.
- production, Infrlo, Neon production branch and secrets untouched.
- PR #8 remains Draft/open/unmerged (verify again before any PR status claim).

Next safe activity before implementation: static review of G0/G1 contracts and complete callsite/SQL audit. G2 source implementation must remain isolated and must not be wired into bot startup until owner/legal/provider blockers, backend parity, and test gates are resolved.


## 11. Static contract review — 23.12.2026

A source-only review of `generation_models.py`, `generation_repository.py`, their tests and `requirements.txt` confirmed:
- project dependency range includes Python 3.11-compatible aiogram/psycopg; the deployment runtime was previously identified as Python 3.11;
- `StrEnum` is therefore compatible with the declared/runtime Python baseline;
- G0/G1 are backend-neutral and do not import SQLite/PostgreSQL drivers;
- current tests describe model/protocol behavior but do not validate a concrete database adapter.

Three contract clarifications were required before implementation:
1. SQLite connection factory must be no-create (`mode=rw` or equivalent); `sqlite3.connect(path)` alone violates the no-new-file guarantee.
2. Opening generation must be inserted before operation intent because operation intent has a foreign key to generation; both inserts remain in one transaction.
3. CAS state transition must validate the exact operation intent (operation_id + user_id + generation_id + operation/status), not merely accept an operation_id argument unused by persistence semantics.

Additional invariant: read-only `get_active_generation` must not imply writer serialization. Every operation that can create/activate/close a generation must use a write UoW and acquire SQLite `BEGIN IMMEDIATE` before reading the relevant state.

No runtime tests, Actions, database connections, DDL, migrations or environment changes were performed.


### Additional referential-integrity clarification

The operation-intent table must not rely on a foreign key to generation_id alone. Its composite foreign key includes both user_id and generation_id, backed by a matching UNIQUE key on the parent generation table. This makes ownership consistency a database invariant as well as an application check. SQLite and PostgreSQL DDL must both implement and contract-test the same rule.


## 12. G29 schema boundary reconciliation

The former draft name `generation_operation_intents` is superseded by the canonical lifecycle journal name `generation_operations`. Do not create both tables. The minimal G2 columns remain a base only; before adapter implementation the schema/model must be reconciled with G5 durable lifecycle journal fields, including procedure version, current step, retry/checkpoint metadata and immutable operation identity. G5 `generation_operation_steps`, audit and notification outbox remain separate lifecycle tables.

The G16/G17 provider-side-effect journal is a separate logical bounded context because it supports PAYMENT operations without product generation_id and has a distinct payment lock. Its proposed tables are `external_operations`, `external_operation_audit` and `external_operation_notifications`; they are not aliases for `generation_operations` and do not replace payment or AI accounting source tables.

No DDL or adapter was created by this reconciliation. `schema_ready()` remains read-only. SQLite implementation must wait until G2/G5 lifecycle model fields and G16 external-operation schema are fully reconciled and their tests are specified.

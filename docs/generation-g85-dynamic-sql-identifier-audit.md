# G85 — static dynamic-SQL identifier and query-construction audit

Дата: 23.12.2026  
Базовый source commit: `45600b52104ac3c98c5b31f0d63d092139820217`  
Файлы: `storage.py`, `commercial_storage.py`  
Статус: статический source review; SQL не исполнялся.

## 1. Цель

Проверить места, где SQL строится через f-string/конкатенацию, а также динамические table/column identifiers. Параметризация значений не защищает динамические идентификаторы; для них нужны статические allowlists или безопасное quoting.

## 2. Найденные динамические конструкции

| Место | Формируемая часть SQL | Источник значения | Оценка | Требуемое условие |
|---|---|---|---|---|
| `storage._execute` | placeholder rewrite `?` → `%s` | backend enum из `_backend()` | ограниченный SQL rewrite; не пользовательский текст | сохранить только два допустимых backend; query text остаётся внутренним |
| `_sqlite_create_user_table(conn, table_name)` | table identifier в CREATE TABLE | default `user_answers`; внутренний вызов staging `user_answers_v2` | allowlisted by callsite, но параметр функции формально принимает произвольную строку | при выделении migration API заменить параметр на enum/две отдельные миграционные функции; не передавать caller input |
| `_migrate_sqlite_money_schema` | SQL fields из `MONEY_FIELDS`, `KOPECK_FIELDS` | module-level constant tuples | статический allowlist | сохранить tuple constants; не расширять из request/config |
| `_migrate_postgres_money_schema` | column names в SELECT/ALTER/UPDATE | итерация по `MONEY_FIELDS`; производный суффикс `_kopecks` | статический allowlist | migration compiler должен принимать только проверенный schema manifest |
| `init_commercial_db` | DDL statements and ALTER identifiers | локальные literal statements; фиксированные table/column tuples | внутренний migration SQL | извлечь в versioned migration units; запретить runtime/user-supplied SQL |
| `get_operational_queue_summary` | table name, condition, timestamp column в SELECT | локальный tuple `queue_specs` | allowlisted constants; values не приходят от пользователя | оставить registry неизменяемым; не принимать имена таблиц/условия через параметры API |
| `revoke_privacy_consent`, `delete_account_data` | `DELETE FROM {table}` | локальные literal tuples внутри функций | allowlisted constants, но cross-domain destructive scope | заменить отдельными repository methods; registry owner-scoped и versioned |
| `init_commercial_db` AI usage columns | `ALTER TABLE ai_usage ADD COLUMN {column} {sql_type}` | локальный tuple из трёх фиксированных пар | allowlisted constants | сохранить статический registry; не брать column/type из DB row или env |
| `get_operational_queue_summary` | `WHERE {condition}` | локальный tuple SQL fragments | фиксированные trusted fragments, не bound values | вынести в typed query registry; не расширять внешними фильтрами |

## 3. Обычные SQL values

В просмотренных функциях user IDs, amounts, charge IDs, payloads, timestamps, statuses и limits в основном передаются через DB parameter tuple. Это снижает риск SQL injection для значений, но не решает:
- ownership/generation scoping;
- ошибочную выборку по user_id-only;
- небезопасные identifiers, если allowlist будет расширен;
- несовместимость SQLite/PostgreSQL SQL semantics;
- некорректный lock/transaction ordering.

## 4. Специальные замечания по двум storage-модулям

### storage.py

- `_execute` меняет placeholder style по строго ограниченному backend selector; не является SQL parser.
- `_sqlite_create_user_table` принимает имя таблицы аргументом. В проверенном коде используется только для основной таблицы и staging table, но migration API должен сделать это ограничение структурным, а не зависеть от дисциплины вызывающего кода.
- Динамические имена полей money migration формируются из module-level tuples; эти tuples должны быть частью версионируемого migration manifest.

### commercial_storage.py

- Schema initializer использует статические SQL statements и фиксированные migration column tuples. Его нельзя оставлять доступным как runtime auto-migration.
- Cleanup loops используют фиксированные списки таблиц, но объединяют несколько owner classes. Allowlist не исправляет bounded-context violation: домены должны удаляться отдельными coordinator/repository шагами.
- Queue summary использует статический registry таблиц/условий/временных колонок. Это безопаснее произвольной конкатенации, но cross-domain read projection должен оставаться read-only и не владеть исходными таблицами.
- SQL fragments для PostgreSQL row locking (`FOR UPDATE`) выбираются только по backend enum; это ожидаемая внутренняя ветка dialect adaptation.

## 5. Обязательные правила для будущего migration/query layer

1. SQL values — только bound parameters; никакой интерполяции значений в SQL text.
2. Table/column/index identifiers — только из immutable schema manifest или typed enum.
3. SQL condition fragments — только из статически заданного query registry; пользователь не передаёт WHERE/ORDER BY/column names.
4. Migration statements — versioned, checksummed, owner-scoped; никакого DDL во время runtime readiness.
5. Dynamic cleanup loops должны быть заменены доменными repository calls; static tuple не даёт разрешения удалять чужой bounded context.
6. Schema introspection names должны проходить backend-specific identifier quoting; introspection result не становится автоматически доверенным SQL identifier.
7. Query registry должен иметь тесты на полный allowlist, неизвестные identifiers и параметризацию значений — после разрешённого окна тестирования.
8. SQLite и PostgreSQL должны проходить один и тот же logical contract, с отдельно описанными dialect-specific statements.

## 6. Findings

- В рассмотренных динамических SQL местах источники identifiers/fragments — локальные constants, backend enum или внутренние migration arguments; пользовательский текст в качестве SQL identifier не выявлен.
- Самое заметное API-level hardening — убрать произвольный `table_name` аргумент из `_sqlite_create_user_table` и заменить его явными migration operations.
- Главный риск сейчас не доказанная injection path, а широкие cross-domain mutations в revoke/delete, смешанный initializer и отсутствие generation-bound repositories.
- Этот вывод ограничен проверенными исходниками и статическим просмотром; он не является AST/dataflow proof и не доказывает отсутствие скрытых runtime callers.

## 7. Статус / ограничения

- Никакой код не менялся.
- Не выполнялись тесты, compile, Actions, runtime или SQL.
- DB connections, schema/data reads, DDL, DML и migrations не выполнялись.
- Neon, Infrlo, Telegram, providers, production, deploy, secrets и PR workflow не затрагивались.
- G34 и D-01–D-10 остаются OPEN; G25 owner manifest остаётся provisional.
- Release remains **NO-GO**.

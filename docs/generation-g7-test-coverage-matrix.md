# G7 — матрица тестового покрытия Generation Foundation

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: статический анализ тестовых исходников; тесты не запускались, БД и окружения не использовались.

## 1. Назначение

G7 превращает G6 product integration map и G0–G5 contracts в трассируемый план тестирования. Цель — не заменить существующие тесты, а сохранить их бизнес-инварианты и добавить generation-specific tests на всех слоях: модели, repository adapters, product storage, handlers/FSM, workers, внешние side effects, миграции и restore.

## 2. Сверенные тестовые файлы

| Файл | Blob SHA | Функций test_* | Фактический предмет |
|---|---|---:|---|
| `tests/test_generation_models.py` | `19e1ba3eadbc29ef0ef7e2257ce983a519aadaa5` | 8 | immutable context, state transitions, fingerprint |
| `tests/test_generation_repository.py` | `b0bfa559b5129ced2abb295c82676669832b435b` | 6 | record validation, Protocol contracts, context identity, bounded scans |
| `tests/test_generation_profiler.py` | `d8548af4e8df7783324054bc31f74cd3df5369e8` | 21 | read-only SQLite/PostgreSQL schema/aggregate profiling and comparison |
| `tests/test_storage.py` | `e906571bcaa0863135889d7446ce16b87f1d3284` | 27 | SQLite profile/progress, money, migration safety, atomic diagnostic |
| `tests/test_commercial_storage.py` | `f9cfeb133b3a77c2600144a380d71e53f92339d3` | 122 | commercial schema, consent, payments, AI, plans/tasks, reminders, diagnostic, privacy |
| **Всего** | | **184** | число объявленных test functions; параметризация может давать больше отдельных cases |

Это статический подсчёт объявлений в текущей ветке, не результат pytest. Наличие теста не доказывает его успешное выполнение.

## 3. Существующее покрытие, которое нужно сохранить

### 3.1 Models / repository contracts

Уже присутствуют проверки:
- неизменяемость `UserDataContext`, identity validation и aware timestamp;
- разрешённые/запрещённые state transitions и fail-closed unknown state;
- детерминированный operation fingerprint и отказ от неподдерживаемых значений;
- immutable generation records/operation records;
- exact user + generation matching;
- bounded unresolved-operation scan;
- structural Protocol contracts, не привязанные к конкретному adapter.

Ограничение: эти тесты проверяют модели/контракты, но не реальную SQL-транзакцию и не adapter behavior.

### 3.2 SQLite core storage

Сохранить существующие проверки:
- профиль и точное хранение денежных значений в копейках;
- versioned diagnostic progress, восстановление legacy payload;
- изоляция между пользователями;
- завершённая диагностика не перезаписывается progress;
- атомарная финализация и rollback при ошибке;
- corrupt/mismatched progress не удаляется молча;
- migration refusal при неизвестной схеме, custom indexes/triggers и data-loss risk.

G7 расширение: те же инварианты для одного user_id с двумя generation_id; старый ctx не читает, не обновляет и не удаляет новую generation.

### 3.3 Commercial storage

Сохранить действующие группы:
- согласие privacy versioned/revocable и rollback при ошибке;
- expenses validation, replacement, expiry и deletion;
- Telegram Stars checkout claim, payment event idempotency, exact charge ID, subscription chain, refunds, recovery, cancellation;
- AI reserve/settlement/reconciliation и global spend ceiling;
- планы, revisions, задачи, archive/carry-forward, календарь и adherence;
- reminder intervals, timezone/IANA, DST и task reminder scheduling;
- atomic diagnostic finalization, duplicate prevention и stale/corrupt progress;
- account deletion atomicity и retention payment ledger.

Критическое правило: generation changes не должны ослабить платёжные проверки, финансовые расчёты, действующие плановые правила или privacy safeguards.

## 4. G7 acceptance matrix по пакетам

| Пакет | Существующая база | Обязательные новые тесты |
|---|---|---|
| G6A Profile/diagnostic | test_storage + finalize_diagnostic tests | два поколения одного user; stale FSM; close-vs-finalize race; snapshot/task links exact generation; rollback при generation mismatch |
| G6B Plans/tasks | plan history, archive, task ownership, reschedule tests | cross-generation task_id/plan_id rejection; parent-child generation mismatch; carry-forward не мутирует source; joins/history не показывают closed generation |
| G6C Reminders | interval/timezone/DST/task reminder tests | due envelope сохраняет исходный generation; close до claim; close после claim; unknown Telegram send result; no delivery/advance в новом generation |
| G6D Expense/debt/savings | expense tests и wizard handler tests, если они находятся в отдельном test module | stale FSM для каждого мастера; exact context при finish/view/delete; close/re-consent во время мастера; TTL cleanup не удаляет чужую/неистёкшую запись |
| G6E AI | AI reserve/settlement/reconciliation tests | close до provider; close во время provider; provider success + close до settlement; settlement старого request не влияет на новую quota; no response delivery; global spend remains cumulative |
| G6F Consent/delete/payment boundary | privacy revoke/delete, payment retention and exact-chain tests | explicit consent creates new UUID; no consent inheritance; append-only evidence; pending checkout policy; close vs payment activation interleaving; payment records follow approved retention |
| G6G Startup/recovery | profiler tests, operation model tests | unresolved journal blocks startup; replay before workers; crash after every external side effect; restore does not resurrect closed data; ledger unknown → fail closed |

## 5. Обязательные repository adapter contract tests

Нужны общие contract suites, исполняемые против SQLite и PostgreSQL adapter с одним набором сценариев:

1. create/open/activate generation; unique active generation; monotonic generation_no.
2. exact context lookup; mismatch user/generation/version/state rejected.
3. atomic UoW commit/rollback; rowcount and CAS conflict.
4. lock ordering and write-vs-close interleavings.
5. idempotent operation/step replay; same ID + same fingerprint returns stable result; changed fingerprint conflicts.
6. unresolved operation pagination bounded; expired lease handling and fencing version.
7. FK/ownership constraints for parent-child product rows.
8. schema version mismatch and unknown state fail closed.
9. SQLite BEGIN IMMEDIATE semantics; PostgreSQL row lock semantics.
10. parity of returned business outcomes across backends.

Fake PostgreSQL connection tests in profiler are not substitutes for real PostgreSQL adapter integration tests.

## 6. Обязательные concurrency/race tests

Все тесты ниже должны использовать barriers/events и контролируемые interleavings, а не случайные sleep:

- G-RACE-01/02: product write выигрывает/проигрывает close lock.
- G-RACE-03: два одновременных close одного generation.
- G-RACE-04: старый FSM message после re-consent.
- G-RACE-05/06/07: reminder выбран, claimed, HTTP unknown при close.
- G-RACE-08/09/10/11/12: AI pre-provider, provider in-flight, post-provider, settlement и reconciliation при close/re-consent.
- G-RACE-13: payment activation vs generation close согласно отдельной policy.
- G-RACE-14: SQLite/PostgreSQL одинаковые interleavings.
- Additional: TTL cleanup vs close; plan carry-forward vs close; account deletion vs pending AI/reconciliation; startup recovery vs worker start.

## 7. Миграция и данные

Перед contract migration:
- schema profile для обеих реальных тестовых БД;
- baseline row counts, distinct users, PK/unique/index/FK metadata;
- backfill повторяем без дублирования;
- parent-first mapping и orphan quarantine;
- zero NULL generation_id для product rows после validation;
- zero cross-user/cross-generation parent-child mismatch;
- duplicate natural keys внутри generation = 0;
- money/counter aggregate checksums совпадают до/после;
- rollback rehearsal и восстановление backup;
- deletion ledger replay проверен до старта workers.

Нельзя использовать предположение, что live DB пустая или совпадает с исходным DDL. Никакого live DB profiling сейчас не выполнялось.

## 8. Рекомендуемая последовательность выполнения после разрешённого окна

1. Локально/на разрешённом тестовом контуре выполнить текущие безопасные unit tests и зафиксировать baseline.
2. Реализовать adapters и запустить общие contract tests отдельно на SQLite и PostgreSQL.
3. Реализовать G6A, затем G6B/G6C/G6D с generation tests и сохранением старого покрытия.
4. Внедрить AI provider fences и проверить все crash/race windows.
5. Только после утверждения ledger/payment/legal policies реализовать G6F destructive lifecycle.
6. Проверить startup gates, backup/restore и deletion replay.
7. Полный regression suite, повторяемые race tests, migration rehearsal и итоговая матрица Go/No-Go.

Запуск тестов, Actions, runtime, БД или окружений этим документом не разрешён. Текущие ограничения проекта продолжают действовать.

## 9. Известные пробелы на момент статического аудита

- Нет реализованных SQLite/PostgreSQL generation adapters, следовательно нет их реальных contract tests.
- Нет generation-aware product CRUD/handler integration tests.
- Нет полного test suite для close-vs-reminder и close-vs-AI races.
- Нет end-to-end backup/restore + external deletion-ledger replay tests.
- Нет live schema parity evidence.
- Не все тестовые модули handlers обнаружены в этом проходе; список из пяти файлов — проверенная выборка, а не утверждение о полном каталоге tests.
- Все 184 test functions не запускались в рамках этого аудита.

## 10. Границы выполненной работы

Статически прочитаны пять тестовых файлов и зафиксированы их blob SHA и объявленные test functions. Python-код, тесты, DDL, миграции, БД, Infrlo, Neon и production не менялись. GitHub Actions не запускались. PR workflow не изменялся.

# G108 — row-level caller closure packet для /financial_history

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC TRACE / IMPLEMENTATION BLOCKED BY OWNER DECISION / NO TEST EVIDENCE  
**Основа:** G54 machine-readable caller matrix; G98/G99; G101–G107; повторно проверенные bot.py, commercial_storage.py, product_repository.py и generation_models.py.

## 1. Цель и граница

G108 разбирает только первый кандидат G107 — пользовательский сценарий `/financial_history`. Цель — сделать проверяемой связь от handler entry до SQL, контекстов, DTO, ответа и будущих acceptance tests.

В scope входят ровно два direct caller rows:
- `G12-003`: `get_financial_snapshots` из `cmd_financial_history`, PRODUCT;
- `G12-004`: `has_privacy_consent` из `cmd_financial_history`, CONSENT_EVIDENCE.

Другие callers `get_financial_snapshots` — `G12-014` (`p_stability`) и `G12-120` (`show_progress`) — не включены в этот срез и остаются отдельными открытыми строками. Никакой caller row не закрывается этим документом.

Это статический документ. Код, adapters, schema, DB, tests, compile, Actions, runtime и production не менялись/не запускались.

## 2. Source baseline и точные evidence

| Файл | Blob SHA | Использованные строки |
|---|---|---|
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | imports 28–40; handler 631–690 |
| `commercial_storage.py` | `b0a823cebfc5ed294a3828258175a1f857768c2e` | `get_financial_snapshots` 1880–1889; consent 3222–3243 |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | Product DTO 80–108; `list_snapshots` 455–460; Product UoW 422–540 |
| `generation_models.py` | `d81ae490e2e7f8b9386bd45042cf7b33520f96e4` | `UserDataContext` 84–111 |
| G54 caller matrix | `a3d3d098596e01ec71d072239bd4268b3213db2f` | JSON rows G12-003 and G12-004 |

### 2.1 Реальный handler

`bot.py::cmd_financial_history`:
1. Получает Telegram `message.from_user.id`.
2. Вызывает `has_privacy_consent(user_id)`.
3. При отсутствии согласия отвечает, что просмотр недоступен, и завершает handler.
4. При наличии согласия вызывает `get_financial_snapshots(user_id, limit=12)`.
5. На исключении пишет только тип исключения в лог и возвращает безопасное сообщение.
6. Формирует ответ до 12 записей с датой, месячным балансом, debt ratio, reserve months и risk level.
7. Явно предупреждает, что это ответы пользователя, а не банковская выписка.

Текущая проверка consent и чтение snapshots выполняются двумя независимыми вызовами storage, каждый со своим `get_db()` scope. Между ними нет общей транзакционной границы.

### 2.2 Текущий SQL

`commercial_storage.get_financial_snapshots(user_id, limit)` выполняет:

- SELECT полей `recorded_at, income_kopecks, balance_kopecks, debt_ratio, reserve_months, risk_level`;
- таблица `financial_snapshots`;
- предикат `WHERE user_id=?`;
- сортировка `ORDER BY recorded_at DESC`;
- ограничение `LIMIT ?`;
- вызов передаёт `limit=12`.

Для нового context-bound adapter ownership predicate должен быть как минимум `user_id = context.user_id AND generation_id = context.generation_id`, если физическая schema действительно хранит generation_id. Это условное требование: G108 не подтверждает, что текущая таблица `financial_snapshots` уже содержит generation_id. До адаптера нужно сверить физическую schema и миграционный mapping. Если старые строки не имеют generation identity, нельзя присваивать им поколение по догадке или возвращать их в текущую generation scope.

### 2.3 Текущая consent проверка

`commercial_storage.has_privacy_consent(user_id, version)`:
- читает `privacy_acceptances`;
- предикаты `user_id=? AND version=?`;
- возвращает bool по наличию строки.

Она не возвращает consent event identity, timestamp, evidence fingerprint или effective-state receipt. G99 классифицирует API как MISSING target pure consent contract; нельзя считать существующую bool-функцию полной реализацией C1.

## 3. Row-level closure status

| G54 row | API / caller | Context requirement | Текущее состояние | Что закрывает row |
|---|---|---|---|---|
| G12-003 | `get_financial_snapshots` / `cmd_financial_history` | immutable `UserDataContext` | `NOT_CLOSED`; handler передаёт только user_id | exact capture, context propagation, schema ownership predicate, DTO mapping, parity, tests |
| G12-004 | `has_privacy_consent` / `cmd_financial_history` | `ConsentEvidenceContext`; generation binding зависит от D-03 | `NOT_CLOSED`; handler передаёт только user_id; bool read | approved consent evidence contract, policy version, effective-state proof, race semantics, tests |

G54 прямо фиксирует для обоих rows `entry_context_capture=UNVERIFIED`, `immutable_context_propagation=UNVERIFIED`, `final_delivery_or_side_effect_fence=REVIEW_REQUIRED`. Наличие direct call в G12 не является доказательством выполнения этих требований.

## 4. Целевая последовательность сценария

Это ожидаемая application flow после owner approval, не текущая реализация:

1. Handler принимает приватное сообщение Telegram и валидирует наличие sender ID.
2. Application boundary один раз захватывает immutable `UserDataContext` через approved generation context capture flow.
3. Consent evidence проверяется по отдельно утверждённому C1 contract с точной policy version. Отсутствие доказательства трактуется как отсутствие согласия.
4. Read-only transaction manager открывает один scope с утверждённым purpose.
5. Consent и Product read capabilities получают transaction-bound views, если D-03 и архитектурное решение требуют атомарной проверки consent + чтения данных.
6. Product adapter выбирает только snapshots exact owner scope, с bounded limit 1..12 и сортировкой newest-first с детерминированным tie-breaker.
7. Manager завершает read-only scope без commit side effects.
8. Application layer преобразует DTO в безопасный presentation model.
9. Перед отправкой Telegram response выполняется утверждённая delivery/context fence; нельзя отправлять данные после обнаруженного revoke/close/stale context, если policy требует такую защиту.
10. Handler отправляет текст; ни DB connection, ни raw storage row не покидают application boundary.

### Важная policy развилка

D-03 не закрыт. Поэтому пока нельзя утверждать:
- привязано ли primary privacy consent к generation или к user/account scope;
- должна ли consent evidence проверяться в той же физической read transaction, что и snapshots;
- требуется ли повторная проверка consent непосредственно перед Telegram send;
- каков точный порядок при одновременных revoke и чтении.

G108 не выбирает один из вариантов. Пока D-03 не одобрен, нельзя считать /financial_history migrated или закрывать G12-003/G12-004.

## 5. DTO и mapping contract

Существующий `FinancialSnapshot` в `product_repository.py` содержит:
- `snapshot_id`;
- `recorded_at`;
- `income_kopecks`;
- `balance_kopecks`;
- `debt_ratio`;
- `reserve_months`;
- `risk_level`.

Существующий `ProductUnitOfWork.list_snapshots(limit=12)` возвращает tuple[FinancialSnapshot, ...] newest-first. Это подходящий целевой read API, но не concrete adapter proof.

Mapping requirements:
- `snapshot_id` должен быть стабильным persisted ID; не генерировать новый ID при чтении.
- `recorded_at` должен быть timezone-aware; UTC normalization/strictness согласовать с G104/G106 clock/time rules.
- суммы остаются integer kopecks, без float conversion.
- ratio/months — finite Decimal или None.
- risk level проходит domain validation/allowlist; unknown values не должны ломать безопасное отображение.
- DTO не содержит Telegram message, connection, cursor или SQL row.
- presentation сохраняет текущую формулировку «это ответы пользователя, а не банковская выписка».
- текущее отображение финансовой истории не показывает доход, хотя DTO содержит `income_kopecks`; G108 не меняет UX и не добавляет новые поля в ответ.

**Schema caveat:** текущий SQL getter не выбирает `snapshot_id`, а DTO требует его. Новый adapter должен читать stable ID из schema; нельзя конструировать его из timestamp или других полей.

## 6. Требуемые adapter methods и boundaries

### Product read capability
- Вход: exact immutable `UserDataContext`, bounded `limit`.
- Выход: tuple[FinancialSnapshot, ...].
- Ownership: exact user + generation.
- Режим: read-only.
- Никакой current-generation lookup внутри каждого SQL query.
- Не использовать legacy `get_financial_snapshots(user_id)` из нового handler.

### Consent capability
- Вход: approved `ConsentEvidenceContext`/subject + policy version.
- Выход: typed evidence/projection, не только bool, если так будет утверждено C1.
- Отсутствие/невалидность/неизвестная версия → fail closed.
- Не добавлять generation_id в consent subject до решения D-03.

### Transaction manager
- Один connection/transaction identity для всех capabilities одного composed scope.
- Только manager commit/rollback; read-only scope не имеет write capability.
- Не допускать nested transaction.
- Telegram API не вызывается внутри DB scope.

## 7. Acceptance tests — будущий обязательный набор

Тесты не запускались. Следующие проверки должны быть реализованы отдельно для SQLite и PostgreSQL и сравнивать одинаковые результаты/состояния:

1. Exact user/generation: snapshots другого user и другого generation не возвращаются.
2. Stale context: закрытая/устаревшая generation отклоняется согласно approved lifecycle policy.
3. Consent absent: handler не читает и не раскрывает snapshots.
4. Consent version mismatch: fail closed.
5. Consent revoke race: результат соответствует утверждённому D-03 ordering/fence.
6. Snapshot ordering: newest-first; одинаковые timestamps дают deterministic tie-breaker по stable ID.
7. Limit: 1 и 12 допустимы; 0, отрицательное, bool, 13 и не-int отклоняются.
8. Decimal fidelity: значения ratio/reserve round-trip без float loss; None сохраняется.
9. Timestamp parity: UTC-aware mapping одинаков на SQLite/PostgreSQL; naive/malformed persisted timestamp обрабатывается согласно approved migration policy.
10. Read-only enforcement: write attempt внутри read scope отклоняется.
11. Shared transaction identity: consent/product views в одном composed scope имеют один и тот же transaction identity.
12. Rollback/read consistency: ошибка во время чтения не меняет persisted state.
13. Telegram delivery: gateway вызывается только после выхода из DB scope; stale/revoked context не отправляется, если так требует approved policy.
14. Failure closed: DB unavailable или readiness UNKNOWN/NOT_READY не приводит к fallback на legacy unscoped query.
15. Regression UX: пустая история, одна запись, 12 записей, malformed DTO, unknown risk label и DB exception дают безопасный ответ без финансовой утечки.

Для каждого теста нужны точные test IDs и доказательство, что он проверяет adapter и caller, а не только DTO.

## 8. Что блокирует source implementation

Обязательные prerequisites:
1. Owner approval D-03 с точным consent scope и revoke/read ordering.
2. Решение о context capture: где и как один раз получить ACTIVE generation и сформировать `UserDataContext`; не использовать догадки о generation.
3. Проверка физической schema `financial_snapshots`: owner columns, stable snapshot ID, timestamps, legacy rows и migration mapping.
4. Утверждение transaction purpose и participants для read-only consent + product flow.
5. Явное разрешение на новые/изменяемые source modules и caller integration.
6. Разрешённое окно для tests/compile/Actions и отдельная test DB readiness; production не использовать.

Не требуются для этого read-only среза: запуск платежных gateway, AI provider, Stars transactions, reminder worker, account deletion или любые production side effects. Они не должны попадать в его acceptance harness.

## 9. Следующий шаг

G109 — сформировать decision-ready D-03 packet строго для /financial_history:
- варианты user-scoped vs generation-scoped consent;
- revoke/read race semantics;
- необходимость одной read transaction и pre-send fence;
- последствия для исторических snapshots и legacy rows;
- рекомендуемый вариант с рисками и точными acceptance criteria.

До owner decision G109 не должен менять исходный код. После решения и отдельного разрешения можно переходить к source-level adapter constructor/caller implementation.

**Итог:** G108 trace complete; G12-003 и G12-004 остаются NOT_CLOSED; source implementation NOT AUTHORIZED; tests/DB/runtime NOT RUN.

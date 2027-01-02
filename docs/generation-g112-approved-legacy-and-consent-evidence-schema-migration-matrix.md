# G112 — approved A2/B3 schema and migration matrix

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** DOCUMENTATION ONLY / OWNER DECISIONS A2+B3 RECORDED / NO SOURCE OR SCHEMA IMPLEMENTATION  
**Основание:** G111; явное подтверждение владельца A2+B3 получено 2026-12-23. D-03 model C утверждена отдельно ранее.

## 1. Зафиксированное решение владельца

Владелец подтвердил обе рекомендации G111:

- **A2 — legacy snapshots quarantine/archive.** Старые строки `financial_snapshots`, у которых нет доказуемого `generation_id`, изолируются от нового generation-scoped read path и не показываются в `/financial_history`. Нельзя назначать generation по `user_id`, timestamp или эвристике. Последующее удаление/обезличивание допускается только по отдельно утверждённой retention policy.
- **B3 — минимальные consent evidence events + отдельный минимальный deletion receipt.** Фиксируются минимальные события принятия/отзыва согласия и отдельно минимальное подтверждение завершения deletion workflow. Финансовые ответы, диагнозы, сообщения и иное содержимое пользовательских данных в evidence не включаются. Хранение не бессрочное; точный срок пока не выбран.

Это закрывает только выбор A2/B3 как продуктово-архитектурных принципов. Решение **не** утверждает конкретные сроки хранения, правовое основание, тексты уведомлений, DDL, миграции, исходный код, production/test DB действия, тесты, GitHub Actions, deployment или PR workflow.

## 2. Подтверждённая исходная точка

По статическому чтению текущей ветки и G111:

- legacy `financial_snapshots` содержит `snapshot_id`, `user_id`, `recorded_at` и финансовые показатели; `generation_id` отсутствует;
- `privacy_acceptances` — текущая user-level запись с `accepted_at` и `version`, без отдельной append-only истории;
- `accept_privacy_consent` обновляет текущую запись;
- `has_privacy_consent` проверяет user + policy version;
- текущий `revoke_privacy_consent` удаляет consent row и связанные пользовательские данные в локальной транзакции;
- G34 — normative design proposal, а не утверждённая реализация; его deletion ledger и lifecycle procedure нельзя считать уже действующими.

Не проводились чтение production SQLite, инвентаризация реальных строк, Neon изменения или миграции.

## 3. Целевая логическая модель (не DDL)

### 3.1 Generation-scoped financial snapshots

Новая модель snapshots должна содержать как минимум:

| Поле | Требование | Ограничение / смысл |
|---|---|---|
| `snapshot_id` | обязательное | стабильный PK; уникален в пределах таблицы |
| `user_id` | обязательное | владелец; не заменяет generation ownership |
| `generation_id` | обязательное, NOT NULL | точная ACTIVE/историческая generation-владелица по утверждённой модели |
| `recorded_at` | обязательное | aware UTC timestamp; единая точность и формат между SQLite/PostgreSQL |
| финансовые суммы | обязательные по доменной модели | целые копейки; без float |
| ratios / reserve | по доменной модели | точный Decimal representation, единая шкала/округление |
| `risk_level` | обязательное | ограниченный enum/allowlist |
| provenance | рекомендуется | ссылка на завершённый diagnostic operation/snapshot source, без копирования ответов |

**Constraints и индексы:**

1. FK/ownership constraint должен исключать связь snapshot с чужой generation.
2. Уникальность идентификатора snapshot обязательна.
3. Индекс чтения начинается с точного owner scope: `(user_id, generation_id, recorded_at, snapshot_id)` или эквивалентный индекс, подтверждённый query plan.
4. Чтение ограничено одновременно `user_id` и `generation_id`; одного `user_id` недостаточно.
5. Сортировка детерминирована: `recorded_at DESC, snapshot_id DESC`.
6. Лимит истории остаётся ограниченным (текущий продуктовый предел — 12, пока отдельное решение не изменит его).
7. Запрещён fallback к legacy таблице при пустой новой истории, отсутствии generation или ошибке authorization.

### 3.2 Legacy snapshot quarantine (A2)

Логическая archive-запись сохраняет исходную строку без придуманного generation binding:

| Поле | Требование |
|---|---|
| исходный `snapshot_id` | сохранить для traceability внутри ограниченной legacy области |
| исходный `user_id` | только если это необходимо и разрешено retention policy; доступ строго ограничен |
| исходный `recorded_at` | сохранить исходное значение без нормализации, меняющей смысл |
| исходные показатели | не преобразовывать и не включать в новый ProductRepository |
| `archived_at` | timestamp фактического помещения в quarantine |
| `archive_reason` | фиксированный код `missing_generation_evidence` |
| `retention_policy_key` | ссылка на отдельно утверждённую policy/version; не выдумывать срок |
| `purge_due_at` | nullable до утверждения срока; после утверждения вычисляется детерминированно |
| `integrity_digest` | опционально, только если его назначение и защита определены; digest не делает данные анонимными |

Archive должен находиться за пределами обычного bot runtime read API. Запросы `/financial_history`, ProductRepository и пользовательские exports не читают archive. Доступ для контролируемого удаления/аудита — отдельный privileged путь с журналированием. Нельзя создавать архив в production до отдельного разрешения.

**Запрет:** нельзя backfill-ить `generation_id` из `user_id`, близости timestamp, порядка snapshot rows, текущей generation или предположений о последней диагностике. A1 mapping возможен только как отдельное будущее решение для конкретных строк с immutable completion evidence; настоящее A2 решение не включает такой mapping.

### 3.3 Consent evidence events (B3)

Предлагаемый минимальный event contract:

| Поле | Требование |
|---|---|
| `event_id` | случайный/стабильный уникальный идентификатор события, не содержащий пользовательские данные |
| `subject_ref` | минимизированная ссылка на consent subject; хранить отдельно от открытого Telegram ID, если это возможно в утверждённой модели |
| `event_kind` | allowlist: `accepted` или `revoked` |
| `policy_key` / `policy_version` | точная версия документа для `accepted`; для `revoked` — версия/контекст согласия, к которому относится отзыв, если доступно |
| `occurred_at` | aware UTC timestamp |
| `subject_sequence` | строго возрастающий порядок для одного subject, выдаваемый атомарно под общим lifecycle fence |
| `source_kind` | небольшой allowlist источника/канала, без свободного текста |
| `action_context` | необязательный ограниченный код действия; без Telegram message text, payload с персональными данными или свободного текста |
| `schema_version` | версия контракта события |

**Инварианты:**

1. События append-only в пределах утверждённого срока: обычный application flow не обновляет и не перезаписывает старое событие.
2. Append-only не означает бессрочное хранение: по истечении утверждённого срока событие удаляется или необратимо обезличивается.
3. Для одного subject события сериализуются; `subject_sequence` уникален в пределах subject.
4. Текущий effective consent вычисляется из последнего валидного события по sequence, а не по потенциально неоднозначному timestamp.
5. `accepted` разрешает обработку только при точном совпадении текущей policy version и выполнении generation authorization по D-03 model C.
6. `revoked` блокирует новые operation/delivery authorizations после commit общего lifecycle fence.
7. Нельзя сохранять в event financial answers, diagnosis, snapshots, debt/expense/savings details, chat content, Telegram message text или документы.
8. Стабильный subject reference всё ещё может быть персональными данными; псевдонимизация не равна анонимизации.

### 3.4 Current consent projection

Проекция `consent_state` допустима как производная оптимизация, но не как единственный источник доказательства:

- ключ — consent subject;
- поля — effective status, последняя event ID/sequence, policy version, updated timestamp;
- проекция обновляется атомарно с добавлением события;
- проекция может быть восстановлена из допустимых retained events;
- расхождение projection и event stream закрывает readiness gate и требует review;
- projection удаляется/обезличивается при завершении retention/deletion policy так же, как соответствующие subject-linked events.

Не создавать независимый путь, который способен вернуть consent=true без проверки generation и exact policy version.

### 3.5 Minimal deletion receipt

Deletion receipt — отдельный объект результата удаления, а не consent event и не замена deletion ledger из G34.

Минимальный логический состав:

| Поле | Требование |
|---|---|
| `receipt_id` | случайный уникальный ID |
| `completed_at` | aware UTC timestamp завершения |
| `procedure_key` / `procedure_version` | точная версия deletion procedure |
| `outcome_code` | ограниченный код завершения/частичного результата |
| `scope_code` | ограниченный перечень категорий, для которых подтверждён результат |
| `evidence_digest` | только при доказанной необходимости и без включения исходных данных |
| `subject_ref` | по умолчанию отсутствует в долгосрочной receipt; если необходим для завершения workflow, временный доступ ограничен и subject link удаляется/обезличивается по утверждённой policy |

Receipt не должен содержать Telegram ID, имя, email, финансовые суммы, ответы, текст переписки или копию удалённых данных. Даже receipt без прямого идентификатора может оставаться идентифицируемым в сочетании с другими данными; это оценивается до выбора срока хранения. Не обещать, что receipt всегда анонимный.

## 4. Schema / migration matrix

| Область | Текущее состояние | Целевое состояние | Переход | Gate |
|---|---|---|---|---|
| New snapshots | legacy table без generation_id | generation_id NOT NULL + exact owner scope | новая таблица/версия схемы и новые write/read adapters | source approval + schema approval |
| Legacy snapshots | смешаны с обычной таблицей | изолированный quarantine, не читается ProductRepository | копирование/изоляция с count + digest reconciliation; исходные строки удалять только по отдельному решению | production DB approval + retention/legal approval |
| Consent current row | одна mutable row per user | projection из event stream | сначала dual-write/read reconciliation только после утверждения rollout; затем event stream authoritative | source/schema approval |
| Consent events | отсутствуют как полноценная история | minimal accepted/revoked events | создание таблицы/хранилища и сериализованный append | legal retention decision + G34/lifecycle contract |
| Deletion receipt | отдельная минимальная модель отсутствует | receipt с минимальными полями и unlink/purge lifecycle | создаётся только при подтверждённом завершении deletion workflow | G34 procedure approval + retention decision |
| Old consent projection | current `privacy_acceptances` row | projection rebuilt/updated from valid events | не удалять и не переинтерпретировать до согласованного cutover | inventory + migration approval |
| Subject reference | текущий user_id | минимизированный subject_ref | отдельная стратегия pseudonymization/key management | security/privacy approval |

**Никакой dual-write, schema creation, migration, archive copy или cutover в рамках G112 не выполняется.**

## 5. Migration sequence (design only)

### M0 — decision and inventory freeze
- Получить отдельное legal/owner решение по цели обработки, retention duration, deletion exceptions и receipt unlink policy.
- Утвердить DDL/API contract и согласовать его с G34/G110.
- В будущем инвентаризировать только разрешённую среду; production inventory требует отдельного разрешения.
- Зафиксировать schema version, row counts, backup/restore ownership и migration idempotency.

### M1 — additive schema
- Добавить generation-scoped snapshots contract, consent event store, projection и receipt contract только после source/schema approval.
- Legacy storage пока не изменять.
- Создать необходимые FK, unique constraints, sequence constraints и индексы.
- Подготовить SQLite/PostgreSQL parity fixtures.

### M2 — isolated legacy archive
- Только после production DB approval: перенести legacy rows без generation_id в quarantine.
- Для каждой исходной строки обеспечить точное соответствие source/archive; count и integrity digest должны совпасть.
- Не допускать попадания archive rows в generation-scoped repository.
- Не удалять исходные rows до проверки архива и отдельно утверждённого destructive step.

### M3 — consent event cutover
- Сначала создать event для явно подтверждённого текущего состояния только при наличии доказуемого источника и точного policy version.
- Не синтезировать исторические accept/revoke события из одной mutable row.
- Не считать отсутствие event доказательством отказа или принятия: fail closed.
- После проверки включить атомарный append + projection update под lifecycle fence.
- Старую projection выводить из роли authoritative только после подтверждения parity и rollback window.

### M4 — caller migration
- Перевести `/financial_history` на composed read transaction: consent evidence + exact ACTIVE generation + snapshots.
- Закрыть G12-003 и G12-004 только по проверяемому коду и тестам, а не по факту наличия новых таблиц.
- Запретить legacy fallback.
- Revoke/read и revoke/delivery race должны использовать общий lifecycle fence.

### M5 — deletion and retention enforcement
- Интегрировать evidence expiry, archive purge/anonymization и receipt unlink с утверждённой deletion procedure.
- Удаление выполняется bounded/idempotent batches с checkpoint, точной областью данных и проверкой postconditions.
- Не удалять evidence раньше обязательного срока; не хранить после срока без отдельного основания.
- Сохранять только минимальный receipt, если его хранение прямо разрешено и subject link устранён согласно policy.

## 6. Retention / deletion interaction matrix

| Событие | Consent events | Consent projection | Legacy archive | Deletion receipt |
|---|---|---|---|---|
| Accept | append accepted event с точной policy version | атомарно обновить effective state | без изменений | без изменений |
| Re-accept | append нового accepted event; старое не перезаписывать | обновить ссылку на последнюю sequence | без изменений | без изменений |
| Revoke | append revoked event под общим lifecycle fence | effective state → revoked в той же транзакции | без изменений | не создавать только из-за revoke, если deletion workflow не завершён |
| Privacy revoke workflow | event evidence сохраняется только в пределах утверждённой policy | revoked; новые authorizations запрещены после commit | остаётся изолированным до retention action | receipt только если workflow действительно предусматривает deletion receipt и подтверждён |
| Account deletion | удалить/обезличить subject-linked events в момент/срок, разрешённый policy; не сохранять ненужную связь | удалить/обезличить | отдельная purge/anonymize policy; A2 не означает вечный архив | сохранить только минимальную разрешённую receipt; subject link удалить/обезличить по policy |
| Retention expiry | удалить или необратимо обезличить | удалить/пересчитать | удалить или необратимо обезличить | удалить или обезличить, если срок истёк |
| Unknown/partial deletion outcome | не записывать ложный completed event/receipt | не показывать завершённое состояние | не purging до точного scope proof | receipt outcome должен явно отражать unresolved/partial, если такой receipt разрешён; не выдавать success |

### Неустановленные значения — отдельные решения

В G112 намеренно не устанавливаются:
- retention period для accepted/revoked events;
- retention period для legacy archive;
- retention period для deletion receipt;
- дата начала отсчёта срока (event time, close completion, account deletion или иной юридически обоснованный trigger);
- исключения для обязательного хранения;
- криптографический способ pseudonymization и управление ключами;
- юридически допустимые основания и тексты уведомлений.

До этих решений нельзя реализовать purge scheduler или заявлять пользователю конкретный срок удаления.

## 7. G34 dependencies and boundaries

G34 определяет proposal lifecycle states и procedure graphs для `privacy_revoke.v1` и `account_delete.v1`. G34 остаётся owner-review proposal; G112 не подразумевает его утверждение.

| G34 element | Взаимодействие с A2/B3 | Требование |
|---|---|---|
| `prepare_close_and_create_intent` | фиксирует close fence до дальнейших шагов | consent/revoke authorization не может обойти generation CLOSING |
| `append_deletion_event` | отдельный deletion-ledger event | не смешивать с consent accepted/revoked event stream |
| `verify_ledger_receipt` | подтверждает точный deletion ledger receipt | не подменять его B3 minimal deletion receipt |
| `cleanup_product_batch` | удаляет generation-scoped данные | legacy archive удаляется только отдельной policy/scope, не случайно вместе с новой generation |
| `verify_product_postconditions` | проверяет product inventory | отдельно проверить archive isolation и отсутствие legacy fallback |
| `finalize_generation` | CLOSED + COMPLETED после всех обязательных postconditions | не завершать, если consent evidence/deletion receipt policy шаги не согласованы |
| procedure versioning | старые операции восстанавливаются по точной версии | schema/evidence migration не должна менять смысл уже начатой операции |
| `needs_review` | неоднозначные/частичные результаты | не выполнять автоматический purge при неизвестном внешнем/локальном результате |

**Критически важно:** B3 deletion receipt — минимальная запись результата для retention/deletion evidence. G34 deletion ledger event/receipt — отдельный обязательный lifecycle механизм proposal. Один не заменяет другой.

До реализации требуется отдельное решение владельца по G34 review items, D-01–D-10 dependencies, procedure versions и exact deletion semantics. D-03 model C остаётся утверждённой, но не закрывает остальные решения.

## 8. Rollout, rollback and failure handling

### Rollout principles
1. Additive-first; не удалять и не переименовывать действующие таблицы в первом шаге.
2. Новая generation history включается только после exact authorization и adapter parity.
3. Archive не доступен обычному runtime; не использовать его как fallback.
4. Consent events и projection изменяются атомарно.
5. Никаких внешних Telegram/API вызовов внутри DB transaction.
6. Любой неоднозначный результат переводится в review/fail-closed, а не в автоматическое повторение потенциально неидемпотентного действия.

### Rollback boundaries
- До M2: откат additive schema возможен только если нет записей, либо после проверенного экспорта/согласованного обратного плана.
- После M2: archive copy не удалять при rollback; сверить source/archive counts и digest, восстановить read routing без публикации archive в user API.
- После M3: нельзя просто удалить event stream и вернуться к mutable row, если уже появились события; нужен проверенный replay в projection и согласованный rollback contract.
- После M4: вернуть старый caller нельзя, если он читает snapshots без generation fence или проверяет consent отдельно от generation. При невозможности безопасного rollback отключить историю fail closed.
- После M5: удалённые/анонимизированные данные не восстанавливать из backup без отдельной законной цели и разрешения; backup restore обязан повторно применять deletion tombstones/receipts, если такая модель утверждена.

### Mandatory failure cases
- Duplicate event ID → idempotent no-op только при полном совпадении payload; иначе needs_review.
- Sequence collision/gap → block effective-state update и review.
- Event/projection mismatch → readiness failure; не считать consent active по projection alone.
- Missing generation → deny financial history.
- Legacy row accidentally returned by new repository → critical defect; block release.
- Archive count/digest mismatch → stop migration; source data не удалять.
- Retention policy missing/expired calculation ambiguous → do not purge automatically; require review.
- Deletion receipt still linkable after required unlink → privacy postcondition failure.
- Unknown Telegram outcome in G34 → reconcile exact operation; never blind retry.

## 9. Acceptance criteria for future implementation

### A2
- [ ] Every legacy row without proven generation mapping is isolated.
- [ ] No legacy row appears in `/financial_history` or any new generation-scoped API.
- [ ] No heuristic generation assignment exists.
- [ ] Archive access is denied to ordinary bot runtime.
- [ ] Archive inventory/count/integrity reconciliation passes before source deletion.
- [ ] Retention deadline and deletion/anonymization basis are approved before purge.

### B3
- [ ] Accepted/revoked events have stable event identity and exact policy version where applicable.
- [ ] Per-subject order is serialized and deterministic across SQLite/PostgreSQL.
- [ ] Events contain no financial or conversation content.
- [ ] Projection is transactionally consistent and rebuildable from retained events.
- [ ] Revoke blocks new operation/delivery authorizations after commit.
- [ ] Deletion receipt is separate from consent events and G34 deletion ledger receipt.
- [ ] Receipt contains no direct identifiers or deleted content unless separately justified and time-limited.
- [ ] Event, projection, archive and receipt retention expiry is enforced exactly as approved.
- [ ] Subject-link removal and postconditions are verifiable.

### Cross-cutting
- [ ] D-03 model C composed read and lifecycle fence are preserved.
- [ ] G12-003 and G12-004 are closed only with caller evidence and contract tests.
- [ ] SQLite/PostgreSQL parity tests cover sequence, concurrency, revoke/read race, rollback and deletion.
- [ ] G34 required owner decisions are closed before lifecycle implementation.
- [ ] Security/privacy/legal review and user-facing notice are approved.
- [ ] No production migration/deployment occurs without separate explicit approval.

## 10. Open owner gates and next work

| Gate | Current status | Needed before |
|---|---|---|
| A2 + B3 selection | **APPROVED 2026-12-23** | closed |
| D-03 model C | **APPROVED earlier** | closed only within D-03 scope |
| G34 state/procedure proposal | owner review pending | lifecycle implementation |
| D-01–D-10 decisions | not all approved | corresponding implementation |
| Retention/legal basis and exact durations | pending | event/archive/receipt schema finalization and purge |
| Subject reference/key management | pending | consent event implementation |
| DDL/schema approval | not granted | any schema change |
| Source implementation approval | not granted for this G112 scope | source changes |
| Production DB / Neon / Infrlo approval | not granted | any production/environment change |
| Tests/compile/Actions | remain subject to existing project timing/approval restrictions | verification |
| Deployment/merge/PR workflow | separate approval required | release |

### Recommended next documentation-only step

Prepare G113 as a legal/retention decision worksheet: enumerate data categories, purpose, subject linkage, proposed deletion trigger, unresolved legal questions and owner sign-off fields. It must not choose arbitrary retention periods or provide legal conclusions. In parallel, prepare a source-level static contract checklist for the future consent event and archive adapters, without editing source files.

## 11. Execution record

- A2 and B3 owner choices recorded from explicit confirmation on 2026-12-23.
- G112 is a design/migration specification only.
- No source code, SQL/DDL, database, production data, Neon, Infrlo, Telegram API, tests, compile, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing permission gates remain unchanged.

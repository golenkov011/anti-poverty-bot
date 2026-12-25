# G93 — per-context migration, readiness и recovery contract

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC DESIGN / NOT IMPLEMENTED  
**Основа:** G77–G79, G85, G89–G92; текущие source inventories и bounded-context split.  
**Ограничения:** только проектирование и документация. Не выполнялись DDL/DML, подключение к БД, профилирование данных, тесты, compile, GitHub Actions или runtime. Не менялись production, Neon, Infrlo, Telegram, провайдеры, deployment и PR workflow.

## 1. Назначение и решения

G92 определил владение соединением и транзакцией. G93 превращает общий migration/readiness подход в отдельные проверяемые контракты для S0, C1, P1, P2, PAY1, AI1, OPS1-F и OPS1-C.

Главные правила:

1. Readiness и migration — разные операции. Readiness только читает и никогда не исправляет.
2. Каждая миграция адресуется точной БД/веткой, backend, migration ID, source revision и checksum.
3. Migration receipt — durable evidence; успешный SQL return не равен успешной миграции.
4. Каждый контекст владеет своим schema artifact, receipt namespace и postconditions.
5. Пересечение bounded contexts оформляется зависимостями и отдельными шагами, а не скрытой общей startup-миграцией.
6. Нельзя автоматически угадывать владельца, поколение, consent, платёжную цепочку или связь записей по близким timestamp.
7. До cutover сохраняется возможность остановиться без потери исходных данных; после подтверждённого cutover предпочтителен forward repair, а не разрушительный rollback.
8. Неопределённый результат commit/внешнего действия переводится в UNKNOWN/NEEDS_REVIEW; повторять его вслепую запрещено.

Этот документ задаёт контракты и не является разрешением на реализацию или применение миграций.

## 2. Migration registry и receipt envelope

### 2.1 Неизменяемая запись registry

Для каждого migration artifact registry фиксирует:

- migration_id и semantic_version;
- bounded_context и dependency IDs;
- поддерживаемые backend и минимальную/максимальную schema version;
- source_revision и artifact_checksum;
- expected_manifest_version/checksum;
- preflight contract version;
- postcondition contract version;
- transaction mode: ATOMIC или BOUNDED_BATCH;
- data disposition: PRESERVE, BACKFILL_VERIFIED, QUARANTINE, NO_DATA_CHANGE;
- recovery mode: ROLLBACK_BEFORE_CUTOVER или FORWARD_ONLY_AFTER_CUTOVER;
- совместимость приложения: minimum_runtime_version и maximum_compatible_runtime_version;
- authorization policy и required owner decisions.

Registry entry после публикации immutable. Изменение SQL или семантики создаёт новый migration_id/version/checksum; запрещено незаметно переписывать уже применённый артефакт.

### 2.2 Общий migration receipt

Каждая попытка имеет стабильный migration_run_id и receipt со следующими полями:

| Поле | Требование |
|---|---|
| migration_id/version | точная запись registry |
| migration_run_id | стабильный ID одной попытки |
| target_fingerprint | non-secret identity backend/environment/database/branch/schema |
| source_revision | точный commit, на котором основан артефакт |
| artifact_checksum | checksum исполняемого артефакта |
| manifest_checksum | checksum ожидаемой схемы |
| dependency_receipts | точные ID/checksum завершённых prerequisite receipts |
| status/phase | PREPARED, RUNNING, VERIFYING, COMPLETED, ROLLBACK_REQUIRED, ROLLED_BACK, NEEDS_REVIEW |
| started_at/updated_at/completed_at | UTC timestamps |
| checkpoint | ограниченный cursor/batch marker без пользовательских данных |
| counts | агрегированные scanned/changed/quarantined/skipped counts |
| precondition_digest | digest результата preflight |
| postcondition_digest | digest результата postflight |
| authorization_ref | ссылка на утверждение без секретов |
| recovery_action/reason | причина и безопасное следующее действие |

Запрещено помещать в receipt DSN, connection string, пароли, BOT_TOKEN, API keys, финансовые значения/профили, prompt/answer, полные Telegram payload или избыточные персональные данные.

### 2.3 Receipt state machine

- PREPARED: точный target, checksum, dependencies и authorization проверены; изменения ещё не начались.
- RUNNING: миграция выполняется; каждый batch имеет устойчивый checkpoint и доказуемую повторяемость.
- VERIFYING: изменение закончено, проверяются postconditions; приложение ещё не должно считать контекст готовым.
- COMPLETED: все обязательные postconditions подтверждены и receipt зафиксирован.
- ROLLBACK_REQUIRED: атомарная транзакция не завершилась либо pre-cutover безопасный откат требуется.
- ROLLED_BACK: исходное состояние подтверждено; readiness остаётся NOT_READY, если миграция всё ещё обязательна.
- NEEDS_REVIEW: checksum/target/dependency conflict, ambiguous commit, недоказуемое сопоставление или неизвестный внешний результат.

Запрещённые переходы: NEEDS_REVIEW → RUNNING без разрешения оператора и reconciliation; COMPLETED → повторное выполнение того же migration_id; RUNNING → автоматический replay после потери lease без проверки checkpoint и side effects.

## 3. Общий readiness contract

### 3.1 Вход и выход

Функция check_schema_readiness(target_identity, expected_registry, required_contexts, restore_epoch) — строго read-only операция.

Отчёт должен включать:

- target identity fingerprint и environment label;
- backend и schema namespace;
- фактическую schema version;
- применённые migration IDs/checksums;
- отсутствующие и несовместимые migration receipts;
- отсутствующие/лишние/несовместимые tables, columns, indexes, constraints;
- readiness каждого bounded context;
- ownership manifest version;
- restore/deletion replay epoch и status;
- runtime compatibility;
- safe diagnostic codes.

Итоговые статусы: READY, MIGRATIONS_PENDING, INCOMPATIBLE, RESTORE_REPLAY_PENDING, UNKNOWN.

### 3.2 Обязательные свойства

Readiness не выполняет CREATE/ALTER/DROP/INSERT/UPDATE/DELETE, не пишет receipt, не запускает backfill, не создаёт БД, не меняет target и не запускает workers. Никаких default production path или выбора environment по случайно доступной переменной.

Повторные readiness-вызовы на неизменном target и schema должны быть наблюдаемо read-only и давать эквивалентный результат.

### 3.3 Runtime startup token

Runtime token выдаётся только если все обязательные contexts READY и restore replay завершён. Он привязан к target fingerprint, schema/registry checksum, migration receipt set, restore epoch, process instance и короткому сроку действия. Worker обязан предъявить тот же startup epoch; отдельный worker не может самостоятельно обойти startup gate.

## 4. Общий preflight и postflight

### Preflight для любой миграции

1. Сверить точную target identity и запретить production, если authorization не покрывает именно этот target.
2. Проверить source revision, registry entry, artifact checksum и manifest checksum.
3. Проверить все dependency receipts и их checksums.
4. Выполнить read-only schema inspection.
5. Проверить доступность backup/restore точки и подтверждение её пригодности; не считать сам факт наличия backup доказательством.
6. Проверить допустимые версии приложения и отсутствие несовместимого worker.
7. Для data migration — выполнить read-only profiler и сформировать агрегаты по NULL, duplicates, orphan references, ambiguous ownership, invalid keys и quarantine volume.
8. Установить лимиты времени, batch size, lock wait и stop conditions.
9. Создать PREPARED receipt только в отдельно разрешённой migration операции.
10. При любом неизвестном результате — остановиться до изменения данных.

### Postflight для любой миграции

1. Сверить фактическую схему с manifest.
2. Проверить exact constraints/indexes/uniqueness/nullability и backend parity.
3. Проверить row counts и агрегированные disposition counts: source, migrated, quarantined, intentionally excluded.
4. Проверить отсутствие неучтённых orphan/duplicate/NULL key случаев.
5. Проверить invariants bounded context и ссылки на dependency receipts.
6. Проверить повторный запуск readiness без side effects.
7. Проверить приложение/runtime compatibility до открытия workers.
8. Записать postcondition digest и только после этого завершить receipt.
9. Если postcondition не доказан — NEEDS_REVIEW, контекст не READY.

## 5. Контракт по bounded contexts

### 5.1 S0 — schema baseline and registry

**Цель:** зафиксировать исходное физическое состояние и правила версионирования до любых доменных миграций.

**Preflight**
- exact SQLite file identity либо PostgreSQL database/branch identity;
- поддерживаемая backend версия и schema namespace;
- read-only inventory tables, columns, PK, indexes, constraints и migration metadata;
- сравнение SQLite/PostgreSQL declaration differences;
- проверка того, что manifest получен из утверждённой source revision.

**Migration**
- отдельный registry/bootstrap artifact; никаких доменных backfill;
- schema baseline receipt создаётся только для подтверждённой target;
- baseline не должен «лечить» отсутствующие объекты автоматически.

**Postconditions**
- manifest имеет однозначный version/checksum;
- каждый существующий объект классифицирован;
- неизвестные объекты/несовпадения не скрыты;
- readiness checker не меняет target.

**Recovery**
- до публикации registry — исправить manifest и создать новую версию;
- после применения — не переписывать baseline задним числом; выпустить corrective registry version и NEEDS_REVIEW для конфликтующих targets.

### 5.2 C1 — consent evidence and projections

**Цель:** разделить immutable consent evidence и производные текущие projections; запретить implied consent.

**Preflight**
- определить источники текущих privacy/terms/AI consent projections;
- посчитать отсутствующие timestamps, policy versions, дубли и несовместимые версии;
- не считать старую mutable projection доказательством полного grant/revoke history;
- отдельно определить политику legacy users и повторного согласия.

**Migration**
- сначала расширяющая схема для evidence ledger и projection versioning;
- переносить только то, для чего есть достаточные evidence fields;
- если факт/время/версия согласия неизвестны — quarantine или состояние NEEDS_RECONSENT, но не придумывать consent event;
- AI consent остаётся отдельным purpose-specific evidence;
- revoke не превращать в grant при backfill.

**Postconditions**
- каждое перенесённое evidence событие связано с точным subject/purpose/policy version и source evidence;
- projection вычисляется из подтверждённых событий;
- отсутствие evidence не трактуется как согласие;
- generation open требует действующее primary consent;
- AI request требует отдельное действующее AI consent.

**Recovery**
- не удалять legacy projection до подтверждения ledger/projection parity;
- ошибочный event исправлять компенсирующим событием с audit trail, не переписывать историю;
- неизвестные записи блокируют соответствующий user/context до re-consent или operator review.

### 5.3 P1 — core product data

**Цель:** перевести diagnostic/profile/plan/task/history/snapshot data с user_id-only ownership на immutable generation-scoped ownership.

**Preflight**
- классифицировать все PRODUCT tables и mixed tables;
- профилировать missing/duplicate user IDs, missing links, ambiguous plan/task/snapshot associations;
- подтвердить key custody и fingerprint key version для diagnostic receipts;
- определить точный mapping legacy rows → generation только при наличии доказуемого источника.

**Migration**
- сначала expand: nullable generation references и новые composite constraints без удаления legacy fields;
- создать generation context только по утверждённой consent/open policy;
- backfill только однозначные записи; неоднозначные — quarantine;
- diagnostic receipt identity и HMAC не строить без утверждённого key custody;
- не выводить принадлежность плана по одному лишь user_id + близкому created_at;
- cutover callers только после OPS1-F/C1 и contract adapters.

**Postconditions**
- все активные product rows имеют owner key (user_id, generation_id) либо явную quarantine disposition;
- composite FK/unique constraints обеспечивают owner isolation;
- plan/task/snapshot/link relationships не пересекают generation;
- diagnostic finalization idempotency проверяется stable receipt identity;
- legacy read path закрывается только после parity evidence и caller closure.

**Recovery**
- до cutover допустим rollback expand-only schema при отсутствии новых записей;
- после записи generation-scoped данных — forward repair; нельзя удалять generation_id или смешивать поколения;
- ошибочное сопоставление помещается в quarantine, исходная строка сохраняется для расследования.

### 5.4 P2 — reminders and delivery state

**Цель:** generation-bound occurrence queue, lease/fencing, authorization и delivery reconciliation.

**Preflight**
- профилировать user_reminders, task_reminders, action_tasks и связи;
- выделить дубли, просроченные occurrence, неизвестную timezone и ambiguous task ownership;
- проверить, что reminder delivery policy и unknown-send semantics утверждены (D-06).

**Migration**
- убрать INSERT…SELECT backfill из startup;
- создавать occurrence только для подтверждённых active generation и действующего consent;
- неизвестный delivery state переносить в UNKNOWN/NEEDS_REVIEW, не в READY;
- queue lease, lease_owner, fencing token и receipt создаются вместе с контрактом durable delivery;
- не выполнять Telegram send во время миграции или DB transaction.

**Postconditions**
- каждый occurrence привязан к одному user/generation и стабильному occurrence ID;
- lease claims имеют exact CAS/fencing;
- revoke/close предотвращает новые authorization;
- Telegram timeout не приводит к слепой повторной отправке;
- DELIVERY_UNKNOWN доступен для reconciliation.

**Recovery**
- невыполненные occurrences могут быть пересчитаны только детерминированно по approved policy;
- неизвестная отправка не повторяется без evidence;
- после частичного batch run продолжать с подтверждённого checkpoint, не пересоздавая отправки.

### 5.5 PAY1 — payment and subscription integrity

**Цель:** независимый payment scope, exact Telegram charge/chain evidence и корректная entitlement projection.

**Preflight**
- инвентаризировать payment intents, ledger, inbox, subscription chains, reviews/recovery, subscription projection;
- проверить уникальность charge/query/payload identities и ambiguous chain matches;
- timestamp-only связи считать недостаточными;
- согласовать payment retention, refunds, cancellation, entitlement and reconciliation policy (D-01/D-04/D-09/D-10).

**Migration**
- не добавлять generation_id к payment records по умолчанию;
- сохранять confirmed payment history отдельно от deletable product data;
- восстанавливать chain/projection только по exact charge ID, payload, currency, amount, user and verified Telegram evidence;
- last_payment_charge_id нельзя выбирать только по latest timestamp;
- pending/uncertain operations не конвертировать в successful entitlement;
- payment migration выполняется независимо от product generation cutover.

**Postconditions**
- каждый successful entitlement имеет exact confirmed payment evidence или отдельно утверждённое основание;
- chain references однозначны;
- refunded/cancelled/expired cases reconciled;
- local subscription projection согласована с payment ledger;
- повторная обработка событий идемпотентна.

**Recovery**
- ambiguous Telegram result → UNKNOWN и reconciliation; не повторять charge/cancel/refund вслепую;
- confirmed payment history не удаляется rollback-ом product migration;
- projection исправлять вперёд по подтверждённому ledger, сохраняя audit.

### 5.6 AI1 — AI request and provider accounting

**Цель:** разделить generation-scoped user quota, global provider accounting, external operation journal и AI delivery authorization.

**Preflight**
- инвентаризировать ai_requests, ai_usage, reconciliation confirmations и provider routes;
- отделить deletable per-generation quota от global provider spend;
- проверить pricing version, currency, stable operation IDs и reconciliation identity;
- согласовать provider, prompt/data policy, AI consent, budgets and retention (D-02/D-05/D-08/D-09/D-10).

**Migration**
- не переносить global spend в deletable user quota;
- неизвестные provider outcomes — UNKNOWN exposure, не нулевая стоимость;
- сохранять stable operation_id correlation across AI request, external operation and accounting event;
- provider network calls запрещены внутри migration transaction;
- legacy APIs не удалять до нулевого caller count, тестового переноса и owner approval;
- AI request не становится доставляемым без финальной same-generation/consent/entitlement fence.

**Postconditions**
- reservation/settlement/unknown/refund/adjustment accounting сходится по stable IDs;
- global budget survives product account deletion;
- per-generation quota obeys current consent and subscription;
- provider correlation IDs есть в audit без prompt/answer;
- final delivery authorization выполняется непосредственно перед Telegram send.

**Recovery**
- неизвестный provider charge сохраняется как exposure до reconciliation;
- повторный provider request запрещён, если исход не доказан как no-charge;
- ошибки accounting исправляются compensating events, не удалением истории.

### 5.7 OPS1-F — lifecycle foundation

**Цель:** общий durable per-user lifecycle mutex/fence, immutable context capture, operation journal и deletion ledger/tombstone contract.

**Preflight**
- подтвердить G34 semantics и D-02/D-03; проверить registry/schema prerequisites;
- определить generation identity uniqueness и operation journal key constraints;
- установить backup restore epoch и deletion ledger replay source.

**Migration**
- создать shared lifecycle lock domain, который используют все product writers, consent revoke/delete, AI reserve/delivery и reminder authorization;
- не создавать параллельные mutex tables в отдельных adapters;
- операции имеют stable IDs, version/CAS, bounded lease/fencing;
- deletion ledger intent должен быть durable до внешнего удаления/закрытия;
- payment lock остаётся отдельным и не требует generation FK по умолчанию.

**Postconditions**
- immutable UserDataContext создаётся один раз и передаётся неизменным;
- stale context fails closed;
- product mutations и revoke/delete сериализованы одним lock;
- restore replay применяет tombstones до запуска workers;
- no runtime path может создать generation без утверждённого consent.

**Recovery**
- незавершённые lifecycle operations продолжаются по exact operation/step receipts;
- expired non-idempotent lease становится UNKNOWN/NEEDS_REVIEW;
- restore без deletion replay не выдаёт READY.

### 5.8 OPS1-C — lifecycle close saga and recovery

**Цель:** выполнить revoke/delete как durable saga после готовности всех domain adapters.

**Preflight**
- все prerequisite contexts и adapters READY;
- G34 и decision register approved;
- operation registry versions закреплены;
- есть bounded cleanup procedure, operator review path и deletion ledger receipt path.

**Migration/operation**
- lifecycle close начинает durable CLOSING intent;
- блокирует новые writes/AI/reminder delivery на общем mutex;
- выполняет только allowlisted versioned steps;
- каждый шаг имеет stable operation/step ID, status, lease/fencing and audit;
- product/AI cleanup и payment retention выполняются по отдельным владельцам;
- external actions не выполняются внутри SQL transaction;
- completion не равен «все DELETE statements вернули успех».

**Postconditions**
- no active product writes under closed generation;
- consent projections/evidence consistent with revoke/delete semantics;
- deletion ledger receipt and restore replay guarantee recorded;
- product/AI data disposition proven;
- payment history retained/deleted according to approved policy;
- unresolved external operations either reconciled or explicitly NEEDS_REVIEW;
- final lifecycle state only after all required postconditions.

**Recovery**
- resume by exact unfinished step, not by replaying whole saga;
- UNKNOWN external operation requires evidence/operator review;
- if postconditions conflict, remain NEEDS_REVIEW and do not reopen generation automatically;
- re-consent creates a new generation only after close policy permits it.

## 6. Cross-context dependency and execution order

Logical order for design and readiness:

1. S0 baseline/registry/readiness.
2. G34 + owner decisions for semantics and keys.
3. OPS1-F and C1 foundations; their implementation must share one lifecycle lock contract.
4. PAY1 can progress independently after S0, but its owner decisions and exact evidence gates remain mandatory.
5. P1 after S0 + C1 + OPS1-F and D-07/D-08.
6. P2 after P1 + OPS1-F and D-03/D-06/D-10.
7. AI1 after C1 + OPS1-F + G42/G44 and D-02/D-05/D-08/D-09/D-10.
8. OPS1-C only after all required domain adapters and payment boundary are proven.
9. Authorized isolated backend parity/fault tests, full regression, legal/payment/security review, owner Go, separately authorized production release.

This is a dependency graph, not permission to execute in this order. Physical migration sequence depends on approved source data profile, manifest and rollback/recovery rehearsal.

## 7. Rollback versus forward recovery policy

| Situation | Required action |
|---|---|
| Preflight failed; no write occurred | abort; no schema/data change |
| Atomic transaction failed and rollback is confirmed | mark ROLLED_BACK; readiness NOT_READY |
| Expand-only schema applied, no new runtime writes | rollback may be considered only if exact reverse operation is safe and verified |
| Batch backfill partially completed | resume only from verified stable checkpoint and idempotent batch key |
| Commit acknowledgement lost | reopen and inspect exact receipt/operation IDs; never blind replay |
| Mapping ambiguous or source evidence missing | quarantine and NEEDS_REVIEW |
| New generation-scoped writes already occurred | forward repair; preserve new ownership keys |
| External Telegram/provider outcome unknown | UNKNOWN and reconciliation; not DB rollback |
| Postflight failed after cutover | close affected runtime gate; forward corrective migration or restore rehearsal |
| Backup restored without tombstone replay | RESTORE_REPLAY_PENDING; workers remain stopped |

No destructive down migration may discard original columns, source rows, payment history, consent evidence or quarantine evidence until a separately approved retention/disposition gate proves it safe.

## 8. Backend parity requirements

SQLite and PostgreSQL must provide equivalent observable guarantees, even where physical mechanisms differ:

- one UoW = one connection = one transaction;
- SQLite write transaction begins before lifecycle/budget reads (BEGIN IMMEDIATE or proven equivalent);
- PostgreSQL uses approved isolation and canonical durable mutex row lock order;
- exact CAS and rowcount=1 for transitions;
- stable unique IDs for migration receipts, operations, accounting and deletion events;
- no DDL at ordinary runtime startup;
- read-only readiness;
- same ownership and nullability constraints;
- same ambiguity/recovery semantics;
- no network inside DB transaction;
- parity suite covers constraints, concurrency, crash/restore and commit acknowledgement loss.

Passing SQLite-only tests cannot prove PostgreSQL readiness and vice versa.

## 9. Owner approval and authorization gates

Still OPEN; no approval inferred from «Продолжай»:

- G34 lifecycle state machine and versioned procedure registry.
- D-01–D-10 owner decision register.
- S0 schema baseline/registry policy.
- C1 legacy consent evidence and re-consent policy.
- D-02 key custody and fingerprint key version.
- D-03 consent semantics.
- D-04/D-09 payment entitlement/evidence and recovery policy.
- D-05 AI provider/data/budget policy.
- D-06 reminder unknown-send semantics.
- D-07/D-08 ownership and key constraints.
- D-10 retention/access.
- exact migration target and execution authorization for any schema/data changes.

Separate explicit permission is required before DB connections, DDL/DML, migrations, tests/compile/Actions under current restrictions, production/backend/environment changes, deploy/restart, merge or PR workflow changes. No paid services or billing changes without approval.

## 10. Release evidence checklist

A context is not READY until all are true:

- [ ] approved registry entry and owner decisions;
- [ ] exact target identity verified;
- [ ] immutable migration artifact and checksum;
- [ ] preflight report and source data disposition;
- [ ] dependency receipts valid;
- [ ] migration receipt COMPLETED;
- [ ] postconditions independently verified;
- [ ] SQLite/PostgreSQL parity evidence where applicable;
- [ ] authorized tests and fault-injection evidence;
- [ ] readiness checker is read-only;
- [ ] runtime startup gate and worker epoch enforced;
- [ ] backup/restore and deletion replay proven;
- [ ] security/privacy/payment/legal review complete where relevant;
- [ ] explicit owner release Go.

**Current result: NO-GO.** G93 is a design artifact only. Concrete adapters, migration runner, read-only readiness checker, approved G34/D-01–D-10 decisions, authorized isolated evidence, tests and release approval remain unconfirmed.

## 11. Next safe package

G94 can produce a machine-readable migration registry draft and per-context acceptance matrix from G93, still without DDL, database connections, tests or runtime changes. Any implementation or database action will be paused for explicit owner permission before execution.

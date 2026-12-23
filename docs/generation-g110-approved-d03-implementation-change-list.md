# G110 — implementation change list после утверждения D-03 (модель C)

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** OWNER DECISION RECORDED / IMPLEMENTATION PLAN ONLY / SOURCE CHANGES NOT AUTHORIZED  
**Решение владельца:** модель C утверждена сообщением «Разрешаю» — user/account-scoped consent evidence + generation-scoped operation authorization для финансовых данных и /financial_history.

## 1. Что именно утверждено

Зафиксировано решение D-03 для рассматриваемого сценария:

1. Субъект primary privacy consent — пользователь/account, а не отдельная generation.
2. Consent evidence относится к точной версии privacy policy и не заменяется самим фактом наличия ACTIVE generation.
3. Каждая финансовая операция отдельно авторизуется в контексте точной ACTIVE generation.
4. Финансовые product rows принадлежат конкретной generation; user_id alone не является достаточным owner key.
5. Consent check, generation state и чтение snapshots должны иметь согласованный единый read authorization point; для /financial_history планируется один read-only composed transaction.
6. Revoke использует общий lifecycle fence: после commit отзыва новые operation/delivery authorizations не выдаются.
7. Уже авторизованная до revoke отправка Telegram может завершиться как in-flight внешнее действие. Абсолютная атомарность Telegram send с локальной DB не обещается.
8. Нет fallback на старый user_id-only getter при неизвестном consent, неактивной generation, stale context, неизвестной readiness или ошибке БД.

**Граница решения:** владелец утвердил архитектурную модель D-03. Это не разрешение на изменение исходников, schema, production, тесты, Actions, миграцию данных или deployment. G34, retention/legal decisions и другие D-01–D-10 остаются отдельными.

## 2. Проверенная текущая база

Последнее повторное чтение ветки подтвердило:
- `commercial_storage.py` — `financial_snapshots` имеет `snapshot_id`, `user_id`, `recorded_at`, финансовые показатели, но не `generation_id`;
- `privacy_acceptances` имеет `user_id` PK, `accepted_at`, `version`; отдельного event identity/history нет;
- `accept_privacy_consent` делает UPSERT user row;
- `has_privacy_consent` возвращает bool;
- `revoke_privacy_consent` удаляет consent row и product/financial rows в локальной транзакции;
- `product_repository.py` уже содержит generation-bound `ProductOwnerKey`, `FinancialSnapshot` DTO и `ProductUnitOfWork.list_snapshots(limit=12)`, но это Protocol/DTO, не доказанный runtime adapter;
- `generation_models.py` содержит immutable `UserDataContext(user_id, generation_id, generation_no, consent_version, captured_at)`;
- `consent_repository.py` и `transaction_uow.py` в выбранной ветке отсутствуют;
- `application_ports.py` и `readiness_contracts.py` существуют как ранее разрешённые pure contracts.

Точные source blob SHA, проверенные при подготовке G110:
- `commercial_storage.py`: `b0a823cebfc5ed294a3828258175a1f857768c2e`;
- `generation_models.py`: `d81ae490e2e7f8b9386bd45042cf7b33520f96e4`;
- `product_repository.py`: `e920f15e05565db017fa421f4a31a6594662b4b2`;
- `application_ports.py`: `71f7b9778026059951da403cd41958d29ade0150`;
- `readiness_contracts.py`: `bd89c4912c9fbad657c28d7c75c32f3a10ee1b5d`.

## 3. Минимальный target architecture delta

### 3.1 Consent evidence

Предполагаемый новый C1 contract должен разделять:
- **subject:** user/account;
- **policy identity:** точная policy key/version;
- **evidence:** идентификатор принятия, timestamp, источник действия/версия интерфейса в пределах утверждённой privacy policy;
- **effective state:** accepted / revoked / unknown, с доказуемой последовательностью;
- **read projection:** проверка current accepted state для заданного user и policy version.

Нельзя оставлять `bool` единственным публичным результатом нового C1 интерфейса: coordinator должен различать отсутствие согласия, неизвестное состояние, storage unavailable и policy mismatch. Точные DTO поля и retention ограничиваются отдельным legal/owner decision; не собирать лишние персональные данные.

Существующая `privacy_acceptances` может быть compatibility projection, но не должна молча считаться полноценным append-only evidence journal. История согласий/отзыва, deletion и retention policy требуют отдельного контракта.

### 3.2 Generation authorization

Operation authorization для финансового use case должна быть привязана к:
- `user_id`;
- `generation_id`;
- `generation_no`;
- exact `consent_version`;
- operation purpose (read history);
- captured timestamp / operation identity.

Использовать существующий `UserDataContext` как immutable owner context; не создавать параллельный DTO с теми же полями без необходимости. Context capture выполняется один раз на application boundary через approved generation repository/service и подтверждает ACTIVE generation. Repository methods не должны повторно искать «текущую generation» по одному user_id.

### 3.3 Composed read-only transaction

Один transaction manager владеет connection/transaction/rollback. Внутри scope он выдаёт transaction-bound capabilities:
- generation state/read fence;
- consent evidence projection;
- product snapshot read.

Capabilities не открывают собственные connections, не commit/rollback и не вызывают Telegram. Purpose ограничен read-only history. Nested UoW отклоняется.

Текущие generation/product/external-operation UoW factories нельзя удалять сразу. Compatibility facade допустима только для прежних single-domain callers и должна быть выведена из нового composed path; она не должна создавать независимую транзакцию внутри активного composed scope.

## 4. Конкретный source/module delta — план, не разрешение

| Область | Предполагаемая работа | Ограничение |
|---|---|---|
| C1 contracts | добавить согласованный ConsentEvidence DTO/Protocol и typed errors | новый файл/интерфейс требует отдельного source approval |
| Consent adapter | SQLite/Postgres implementations для user + policy evidence projection | не менять production schema |
| Transaction manager | единый UoW manager, transaction-bound capability views, read-only purpose | не допускать nested connection |
| Generation capture | application boundary capture exact ACTIVE `UserDataContext` | не брать context из user_id-only storage |
| Product adapter | реализовать `list_snapshots` с exact `user_id + generation_id`, stable ID, bounded limit | сначала schema/migration decision |
| Handler | заменить legacy bool + legacy getter на application use case | сохранять UX и safe error responses |
| Revoke coordinator | применить общий lifecycle fence и блокировать новые authorizations | G34/retention/deletion approvals отдельно |
| Readiness | проверить schema compatibility и migration state до доступа | не выполнять миграции из обычного startup path |

### 4.1 Предлагаемые новые/изменяемые файлы

Потенциальная карта (каждый source patch требует отдельного разрешения):
- новый `consent_repository.py`: C1 DTO/Protocol и ошибки;
- новый `transaction_uow.py`: TransactionPurpose, TransactionManager, ComposedUnitOfWork и capability interfaces;
- конкретные SQLite/PostgreSQL adapters: размещение выбрать после сверки существующей структуры backend modules;
- application service для financial history: разместить в существующем application/use-case module после caller inventory;
- изменить `bot.py`: handler orchestration, без SQL/storage calls;
- изменить `commercial_storage.py` только в рамках согласованного legacy facade/compatibility, не в виде незаметной массовой переписи.

Не создавать указанные файлы сейчас. G110 лишь фиксирует change map.

## 5. Schema и legacy data migration

### 5.1 Новые записи

Для generation-scoped history будущая таблица должна содержать:
- stable `snapshot_id`;
- `user_id`;
- non-null `generation_id`;
- `recorded_at`;
- текущие финансовые поля.

Нужны FK/constraints/indexes, согласованные с generation owner table и выбранным SQLite/Postgres parity contract. Query обязан фильтровать и user_id, и generation_id. Timestamp + snapshot_id задают детерминированную newest-first сортировку.

### 5.2 Старые строки без generation_id

D-03 модель C не определяет автоматически принадлежность legacy snapshots. Нельзя назначать старым данным текущую generation по user_id или дате.

До schema migration нужен отдельный owner выбор одной из стратегий:
1. proven mapping по достоверному immutable diagnostic evidence;
2. archive legacy rows без показа в новой generation history;
3. clean start без переноса, с прозрачным пользовательским поведением и согласованной retention/deletion policy.

Ни один вариант не утверждён в рамках D-03. Production SQLite и старые Infrlo данные не читать/не переносить без отдельного разрешения. Отсутствие данных в Neon не доказывает пустоту production SQLite.

### 5.3 Consent evidence migration

Текущая одна строка `privacy_acceptances` на пользователя может быть отображена как legacy current-state evidence только по явно принятой migration policy. Нельзя фабриковать historical acceptance event IDs/timestamps или утверждать append-only историю там, где её нет.

Retention/revocation evidence, privacy notice и deletion ledger должны быть согласованы отдельно. G34 остаётся открытым.

## 6. Caller integration — G12-003 и G12-004

Целевой путь:
1. `cmd_financial_history` валидирует sender и вызывает один application use case.
2. Use case захватывает один `UserDataContext`.
3. Read-only composed UoW открывает один scope.
4. Consent projection проверяет exact user + current policy version.
5. Generation fence проверяет exact ACTIVE generation.
6. Product repository читает snapshots exact user + generation, limit 1..12.
7. Scope завершается; затем application mapping создаёт presentation model.
8. Проверяется действительность delivery authorization по утверждённой fence policy.
9. Telegram message отправляется вне DB transaction.

Оба rows остаются NOT_CLOSED до фактической caller migration, exact source evidence и passing acceptance suite:
- `G12-003` — PRODUCT `get_financial_snapshots`;
- `G12-004` — CONSENT_EVIDENCE `has_privacy_consent`.

Другие callers `get_financial_snapshots` (`G12-014`, `G12-120`) не мигрируются автоматически этим изменением.

## 7. Failure and concurrency semantics

Обязательные результаты:
- consent missing/revoked/unknown/version mismatch → no product data returned;
- generation missing/not ACTIVE/context mismatch → no product data returned;
- readiness UNKNOWN/NOT_READY/migration required → fail closed, no legacy fallback;
- same composed scope → one transaction identity across consent/generation/product;
- revoke commits first → later read authorization rejected;
- read authorization commits first → already-authorized in-flight Telegram send may finish;
- no new delivery authorization after revoke commit;
- transaction error → all local read scope rolled back/closed, no Telegram send;
- Telegram timeout/ambiguous result → no blind resend;
- nested UoW → typed rejection;
- user_id-only query is forbidden on migrated caller.

## 8. Required SQLite/PostgreSQL parity suite

Тесты должны быть отдельными contract suites для SQLite и PostgreSQL test DB; не использовать production. Минимальный набор:
1. exact owner isolation by user_id + generation_id;
2. consent current-version accepted/revoked/unknown semantics;
3. context capture once and immutable propagation;
4. read-only capability denies writes;
5. one shared transaction identity across capabilities;
6. revoke/read concurrency in both serial orders;
7. stable snapshot ID and deterministic sort;
8. bounded limit 1..12 and invalid bounds;
9. Decimal and timestamp round-trip;
10. stale generation rejection;
11. readiness fail-closed;
12. no Telegram gateway inside DB transaction;
13. no send authorization after revoke commit;
14. legacy rows follow selected migration policy;
15. transaction cleanup after exception;
16. no silent fallback to legacy getters;
17. regression of empty/one/twelve snapshots and safe error UX.

До разрешённого окна тестирования не запускать эти проверки и не создавать/менять test DB.

## 9. Разрешения и оставшиеся owner decisions

### Уже утверждено
- D-03 consent scope / operation authorization: **модель C**.

### Не утверждено / остаётся открытым
- G34 lifecycle state machine/procedure registry;
- retention и доказательство consent/revoke при удалении;
- стратегия legacy snapshots (proven mapping / archive / clean start);
- точная schema migration plan;
- D-01/D-04 payment; D-02/D-05/D-08/D-09 AI; D-06 reminder; D-10 readiness/operations;
- source-code implementation approval для G110 plan;
- tests/compile/Actions approval в разрешённое окно;
- production migration/deploy approval.

Утверждение модели C не считается разрешением:
- создавать или редактировать source modules;
- менять schema, data или Neon/Infrlo settings;
- менять production SQLite/Postgres backend;
- запускать тесты/Actions до 2027-01-01;
- выполнять миграции, deployment, restart, merge или PR workflow changes.

## 10. Порядок исполнения после отдельных разрешений

1. Получить owner decision по legacy snapshot strategy и consent evidence retention.
2. Утвердить точные C1 DTO/Protocol и lifecycle fence integration с G34.
3. Получить отдельное разрешение на source files/module changes.
4. Реализовать composed transaction manager и C1/Product read adapters в отдельном test scope.
5. Подготовить миграции для новых данных; migration runner отделить от bot startup.
6. Перевести только /financial_history caller, не затрагивая другие snapshot callers.
7. Выполнить SQLite/PostgreSQL parity suite в разрешённое окно.
8. Закрыть G12-003/G12-004 только по passing evidence.
9. После owner approval планировать отдельный rollout; production untouched until explicit approval.

## 11. Следующий этап G111

G111 — decision packet по двум оставшимся решениям, без которых нельзя безопасно мигрировать физическую схему:
- legacy financial snapshots: proven mapping vs archive vs clean start;
- consent evidence retention/revocation proof and deletion interaction.

G111 должен предложить предпочтительный вариант, показать последствия для пользователя/retention/deletion, и закончиться запросом конкретного решения. Код не менять.

**Итог:** D-03 model C approved; G110 implementation plan documented; source changes NOT AUTHORIZED; G12-003/G12-004 NOT_CLOSED; schema/legacy strategy and retention pending; tests/DB/Actions/runtime/production NOT RUN.

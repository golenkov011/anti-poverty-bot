# G113 — retention, legal review and owner sign-off worksheet

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** DOCUMENTATION ONLY / LEGAL REVIEW REQUIRED / NO RETENTION PERIOD APPROVED  
**Основание:** утверждённые владельцем A2+B3 (G111/G112), D-03 model C; G34 остаётся отдельным owner-review proposal.

## 1. Назначение и границы

G113 превращает утверждённые архитектурные принципы A2/B3 в перечень вопросов, которые необходимо закрыть до проектирования окончательной retention policy и до реализации хранения/удаления.

Документ:
- перечисляет категории данных, цели и связи с субъектом;
- отделяет operational retention от legal retention и backup lifecycle;
- задаёт вопросы для квалифицированной правовой проверки по применимым юрисдикциям;
- определяет решения, которые должен подтвердить владелец продукта;
- фиксирует технические проверки, необходимые до реализации.

Документ **не** является юридическим заключением, не устанавливает правовое основание обработки, не определяет обязательные сроки, не заменяет privacy notice/consent text и не утверждает DDL, миграцию или исходный код. Никакие сроки хранения в нём не назначаются.

## 2. Принятые решения и исходные ограничения

| Решение / ограничение | Статус |
|---|---|
| A2: legacy snapshots изолировать от нового generation-scoped history | APPROVED 2026-12-23 |
| B3: минимальные append-only consent events + отдельный минимальный deletion receipt | APPROVED 2026-12-23 |
| D-03 model C: user-scoped consent evidence + generation-scoped operation authorization | APPROVED earlier |
| Нельзя выводить generation из user_id/timestamp эвристически | обязательный инвариант |
| Нельзя включать финансовые ответы и содержание переписки в consent evidence | обязательный инвариант |
| Append-only не означает бессрочное хранение | обязательный инвариант |
| Точные retention periods и legal basis | NOT APPROVED / LEGAL REVIEW REQUIRED |
| G34 lifecycle states/procedure graphs | OWNER REVIEW PENDING |
| Source/DDL/production/test DB changes | NOT AUTHORIZED by this document |

Существующие ограничения проекта сохраняются: production, Neon/Infrlo, миграции, исходники, runtime, тесты и GitHub Actions не затрагиваются без соответствующих отдельных разрешений.

## 3. Реестр категорий данных

### 3.1 Категория R1 — legacy financial snapshots

| Атрибут | Рабочая позиция / вопрос для проверки |
|---|---|
| Состав | финансовые показатели диагностики и метаданные snapshot |
| Цель первоначального сбора | требуется подтвердить по фактическому UX и privacy notice на момент сбора |
| Идентификация | текущая legacy схема содержит user_id; точный состав фактических строк не инвентаризировался |
| Generation связь | отсутствует; нельзя восстанавливать эвристически |
| Новое использование | запрещено в generation-scoped /financial_history |
| A2 режим | изолированный quarantine/archive; недоступен обычному bot runtime |
| Вопрос юристу | допускается ли дальнейшее ограниченное хранение для конкретной цели/обязанности после прекращения первоначальной пользовательской функции? |
| Вопрос владельцу | нужна ли вообще возможность контролируемого legacy export, или доступ разрешён только процедуре удаления/аудита? |
| Условие purge | только после утверждения основания, срока/события отсчёта и процедуры проверки |

### 3.2 Категория R2 — consent accepted/revoked evidence events

| Атрибут | Рабочая позиция / вопрос для проверки |
|---|---|
| Состав | event_id, минимальный subject_ref, event_kind, точная policy version для acceptance, timestamp, sequence, ограниченный source/action code |
| Цель | доказуемость факта и порядка согласия/отзыва и соблюдения запрета новых операций после revoke |
| Запрещённое содержимое | финансовые ответы, диагнозы, расходы, долги, накопления, текст Telegram, документы |
| Идентификация | subject_ref может оставаться персональными данными даже при псевдонимизации |
| B3 режим | append-only в пределах утверждённого срока; затем удаление/необратимая анонимизация |
| Вопрос юристу | допустимы ли и в каком минимальном составе такие evidence, каково основание и применимые ограничения? |
| Вопрос владельцу | какая операционная/доказательная цель действительно требует сохранения каждого поля? |
| Условие purge | утверждённый trigger + срок + способ unlink/delete/anonymize |

### 3.3 Категория R3 — current consent projection

| Атрибут | Рабочая позиция / вопрос для проверки |
|---|---|
| Состав | effective status, last event sequence/reference, policy version, update timestamp |
| Цель | быстрый текущий authorization lookup |
| Источник истины | retained consent event stream; projection — производная |
| Идентификация | subject-linked |
| Удаление | синхронно с истечением/удалением соответствующих evidence, если нет отдельного обоснования |
| Вопрос юристу | является ли projection отдельной записью обработки и какие ограничения применяются? |
| Вопрос владельцу | можно ли восстановить projection из events без сохранения дополнительных атрибутов? |

### 3.4 Категория R4 — minimal deletion receipt

| Атрибут | Рабочая позиция / вопрос для проверки |
|---|---|
| Состав | случайный receipt_id, completed_at, procedure key/version, outcome/scope codes; subject_ref по умолчанию отсутствует |
| Цель | минимально подтвердить результат удаления, если такая запись действительно необходима |
| Идентификация | даже без прямого ID может быть косвенно идентифицируемой |
| Связь с G34 | отдельна от G34 deletion ledger event/receipt; одно не заменяет другое |
| Вопрос юристу | можно ли хранить такой receipt, как долго и какие комбинации полей могут идентифицировать человека? |
| Вопрос владельцу | нужен ли долгосрочный receipt вообще, или достаточно краткосрочного workflow receipt? |
| Условие purge | утверждённая необходимость + срок + минимизация/анонимизация |

### 3.5 Категория R5 — deletion workflow operational records

| Атрибут | Рабочая позиция / вопрос для проверки |
|---|---|
| Состав | operation/step IDs, procedure version, statuses, checkpoints, error/review codes |
| Цель | идемпотентное выполнение и доказуемая проверка завершения/частичного результата |
| Идентификация | может быть связана с generation/user через ключи или ссылки |
| Связь с G34 | governed by approved procedure and exact version; G34 пока не утверждён |
| Вопрос юристу | какие минимальные технические журналы допустимо оставить для безопасности/исполнения? |
| Вопрос владельцу | какие поля необходимы для восстановления операции, а какие можно удалить раньше? |

### 3.6 Категория R6 — backups and provider copies

| Атрибут | Рабочая позиция / вопрос для проверки |
|---|---|
| Состав | резервные копии DB/object storage, snapshots инфраструктуры, provider-managed copies |
| Цель | disaster recovery and service continuity |
| Идентификация | могут содержать все категории исходных данных |
| Риск | удаление из primary store не обязательно означает мгновенное исчезновение из backup/provider copy |
| Вопрос юристу | как должны быть описаны сроки backup rotation, legal holds и удаление/истечение копий? |
| Вопрос владельцу | какие backup retention controls реально поддерживаются выбранными провайдерами и тарифами? |
| Условие закрытия | документированные provider settings + tested restore procedure + reapplication of deletion markers where required |

## 4. Purpose and necessity review

Для каждого поля будущей схемы требуется запись по следующему шаблону:

| Поле | Обязательный ответ |
|---|---|
| Data category | R1–R6 |
| Exact field name | конкретное поле, не общее описание |
| Purpose | конкретная, ограниченная цель |
| Necessity | почему цель нельзя достичь без этого поля |
| Subject linkage | direct / pseudonymous / indirect / none |
| Source | конкретный пользовательский action/system event |
| Access roles | минимальный перечень ролей/сервисов |
| Read path | точный repository/use case |
| Write path | точный application operation |
| Retention trigger | событие, с которого начинает отсчёт |
| Retention duration | только после legal review and owner approval |
| Deletion method | delete / irreversible anonymization / unlink / expiry |
| Backup treatment | provider rotation, tombstone/replay, restore handling |
| Audit evidence | минимальное доказательство выполнения |
| Owner | ответственный за утверждение |

Правило минимизации: поле не включается в окончательную схему, если у него нет сформулированной цели, необходимости, доступа и удаления. «На всякий случай» не является достаточным обоснованием.

## 5. Retention trigger decision worksheet

Срок нельзя выбрать, пока не выбран и не обоснован момент начала отсчёта. Возможные триггеры для обсуждения, не являющиеся рекомендацией или юридическим выводом:

| Возможный trigger | Возможное применение | Что необходимо проверить |
|---|---|---|
| Event occurred_at | consent event | можно ли исчислять срок от конкретного события |
| Consent revoked_at | revoked evidence | требуется ли доказательство в течение ограниченного периода после отзыва |
| Generation closed_at | generation-scoped operational records | совпадает ли закрытие generation с прекращением цели |
| Account deletion completed_at | deletion receipt / residual records | какие минимальные записи допустимо оставить после удаления |
| Archive created_at | legacy archive | допустим ли срок от фактической изоляции или требуется иной trigger |
| Backup creation/rotation date | backups | фактическая политика провайдера и цикл ротации |

Для каждой категории нужно выбрать ровно один основной trigger либо формально описать несколько разных triggers для разных полей. Нельзя смешивать event retention и backup retention в одно неразличимое значение.

## 6. Legal review — вопросы, требующие ответа специалиста

Проверка должна исходить из фактической географии оператора, пользователей, инфраструктуры, места обработки, договоров с провайдерами и применимых норм на дату запуска. В проекте ориентир — Россия и русскоязычный рынок, однако точный статус оператора, место его регистрации, роли сторон и география субъектов должны быть подтверждены, а не предполагаться.

### 6.1 Роли и юрисдикция
- Кто является оператором персональных данных и на каком основании?
- Где фактически находится оператор и где находятся пользователи?
- Какие юрисдикции применимы к сбору, хранению, передаче и удалению?
- Кто является обработчиком/подрядчиком и какие договорные обязательства нужны?
- Какие требования применяются к локализации, трансграничной передаче и уведомлениям регулятора, если они применимы?

### 6.2 Основания и цели
- Какое отдельное основание применяется к диагностике, финансовой истории, напоминаниям, AI-функциям, платежам и доказательству согласия?
- Какие цели прекращаются при отзыве согласия, а какие могут иметь самостоятельное основание?
- Требуется ли отдельное согласие на обработку данных внешним AI provider?
- Как соотносятся согласие на обработку данных, пользовательское соглашение, платная подписка и договорные/платёжные записи?
- Какие данные нельзя обрабатывать в текущем продукте без изменения модели и уведомлений?

### 6.3 Retention and deletion
- Какие сроки обязательны для каждой категории, если такие сроки установлены?
- Какие категории должны удаляться по отзыву/запросу пользователя, а какие могут храниться по отдельному законному основанию?
- Как оформляется исключение для обязательного хранения?
- Каков допустимый срок хранения минимального consent evidence?
- Можно ли и при каких условиях сохранять deletion receipt после удаления аккаунта?
- Как обеспечить удаление из backups и восстановленных копий?
- Нужно ли уведомлять пользователя о невозможности немедленного физического удаления из backup rotation?

### 6.4 User-facing information
- Какие сведения должны быть в privacy notice: цели, категории, основания, сроки, получатели, трансграничные передачи, права субъекта, контакт оператора?
- Как пользователь узнаёт о начале новой финансовой истории после A2?
- Как объяснить, что legacy history не показывается в новом интерфейсе?
- Как корректно описать поведение in-flight Telegram send, уже авторизованного до revoke?
- Какие подтверждения и каналы запроса удаления должны быть доступны?

### 6.5 Evidence and security
- Достаточны ли выбранные поля для доказательства события без избыточной идентификации?
- Допустима ли псевдонимизация и как управлять ключами?
- Нужны ли отдельные access logs, и каковы их собственные сроки?
- Как ограничить доступ к legacy archive и кто может выполнять экспорт?
- Какие меры защиты и инцидентные процедуры обязательны для фактической архитектуры?

**Результат legal review должен быть письменным:** применимые требования, вывод по каждой категории, точные сроки/триггеры либо указание, что срок должен определяться отдельным договорным/операционным основанием, допустимый состав receipt и ограничения для backup/provider copies.

## 7. Owner decision register

Заполняется владельцем после legal review. Пустое поле означает, что реализация соответствующей части заблокирована.

| ID | Решение владельца | Статус |
|---|---|---|
| O-113-01 | Утвердить точные цели для R1–R6 | PENDING |
| O-113-02 | Утвердить необходимость каждого поля и subject linkage | PENDING |
| O-113-03 | Утвердить retention trigger для каждой категории | PENDING |
| O-113-04 | Утвердить retention duration на основании legal review | PENDING |
| O-113-05 | Утвердить deletion/anonymization/unlink method | PENDING |
| O-113-06 | Утвердить backup/provider copy treatment | PENDING |
| O-113-07 | Утвердить минимальный состав deletion receipt или решить не хранить его долгосрочно | PENDING |
| O-113-08 | Утвердить legacy archive access roles и запрет обычного runtime доступа | PENDING |
| O-113-09 | Утвердить UX disclosure о новой истории и legacy archive | PENDING |
| O-113-10 | Утвердить privacy notice и consent wording после юридической проверки | PENDING |

A2/B3 остаются утверждёнными. O-113 решения уточняют их параметры, не отменяя выбранные принципы.

## 8. Source-level static contract checklist (без изменения исходников)

Этот чек-лист предназначен для будущего статического review исходников и не означает, что исходники уже соответствуют требованиям.

### 8.1 Consent event repository
- [ ] append-only interface; нет общего update/delete метода для event row;
- [ ] event_id uniqueness;
- [ ] subject_sequence выдаётся атомарно под lifecycle fence;
- [ ] exact policy version обязательна для acceptance;
- [ ] accepted/revoked allowlist;
- [ ] aware UTC timestamp validation;
- [ ] idempotency: одинаковый event ID + одинаковый payload → no-op; конфликтующий payload → review;
- [ ] отсутствие свободного текста и финансовых полей;
- [ ] subject reference минимизирован и имеет key-rotation/unlink strategy;
- [ ] projection update атомарен с event append.

### 8.2 Consent authorization
- [ ] user/account-scoped consent evidence;
- [ ] exact ACTIVE generation authorization context;
- [ ] exact current policy version;
- [ ] consent + generation + product data read в одном composed read transaction;
- [ ] revoke/read сериализуются на одном fence;
- [ ] после revoke commit нет новых operation/delivery authorizations;
- [ ] legacy user_id-only getters не используются как fallback;
- [ ] in-flight Telegram send semantics явно ограничены и не обещают атомарную отмену внешней доставки.

### 8.3 Legacy archive
- [ ] archive storage отделён от обычного ProductRepository;
- [ ] archive не читается /financial_history;
- [ ] нет эвристического generation mapping;
- [ ] archive copy имеет source/archive reconciliation;
- [ ] privileged access ограничен и аудируется;
- [ ] purge не запускается без утверждённой policy/version/trigger;
- [ ] retention expiry проверяется до purge;
- [ ] rollback не уничтожает единственную проверенную копию.

### 8.4 Deletion receipt and lifecycle
- [ ] deletion receipt не смешан с consent event и G34 deletion ledger receipt;
- [ ] receipt содержит только разрешённые минимальные поля;
- [ ] subject link отсутствует либо удаляется по утверждённой policy;
- [ ] receipt появляется только после доказанного workflow outcome;
- [ ] partial/unknown outcome не маркируется completed;
- [ ] G34 procedure version immutable for an operation;
- [ ] cleanup batches bounded, idempotent and checkpointed;
- [ ] restore path учитывает deletion markers/tombstones, если они утверждены.

### 8.5 Cross-database parity and release gates
- [ ] SQLite/PostgreSQL одинаково сериализуют subject sequence;
- [ ] uniqueness/FK/transaction semantics подтверждены contract tests;
- [ ] concurrency tests для accept/revoke/read;
- [ ] rollback tests для partial deletion;
- [ ] archive isolation tests;
- [ ] retention expiry tests с фиксированным test clock;
- [ ] no test or Actions execution before separately permitted window;
- [ ] production migration and deployment require explicit separate approval.

## 9. Implementation blocking matrix

| Не закрыто | Что блокирует |
|---|---|
| Legal basis / operator roles / jurisdictions | финальные цели и поля обработки |
| Retention triggers and periods | окончательный DDL, expiry scheduler, purge |
| Subject reference and key lifecycle | consent event schema and deletion unlink |
| G34 approval and procedure versions | deletion lifecycle implementation |
| D-01–D-10 owner decisions | соответствующие generation/lifecycle implementation parts |
| Source-change approval | любые изменения Python source |
| Schema/DB approval | DDL, миграции, archive creation |
| Test/Actions timing and approval | запуск verification |
| Production approval | production data access/change and deployment |
| Privacy notice approval | публикация пользовательских legal texts |

Нельзя обходить эти gates созданием временного срока, временного consent event или ручным удалением данных.

## 10. Next sequence

1. Получить qualified legal review по разделу 6 на основании фактической модели оператора и инфраструктуры.
2. Заполнить O-113-01…O-113-10 только после письменного заключения и проверки фактических настроек провайдеров.
3. Подготовить G114: окончательный retention policy decision record с полями, trigger, duration, exceptions, backup treatment и deletion evidence.
4. После отдельного owner approval — подготовить source/DDL implementation packet, сопоставив его с G110/G112/G34 и оставшимися D decisions.
5. Только затем запрашивать отдельные разрешения на source, schema, tests и production rollout.

До завершения шагов 1–2 retention durations остаются неопределёнными, поэтому нельзя строить purge scheduler или обещать конкретные сроки удаления.

## 11. Execution record

- G113 создан как документационный worksheet.
- A2/B3 не изменены и остаются утверждёнными.
- Ни один retention period или legal basis не придуман и не утверждён.
- Никаких внешних правовых источников в этом документе не цитируется; требуется отдельная актуальная правовая проверка.
- Исходники, DDL, базы данных, production, Neon, Infrlo, Telegram API, тесты, compile, GitHub Actions, deployment, merge и PR workflow не изменялись и не запускались.

# G292 — WP01 owner-decision packet: lifecycle, AI quota, reminders, payment/provider and retention

Дата: 2026-12-24  
Репозиторий: `golenkov011/anti-poverty-bot`  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `cf8c27945d8807cd49c02ff47493125eb55ae4d4` (G291)  
Тип работы: documentation-only; owner-decision packet; no implementation or test authorization.

## 0. Назначение и границы

G292 выделяет только те решения владельца, которые остаются необходимыми для закрытия S1/S2 по G291 и последующего WP01-D transaction contract. Документ не переоткрывает утверждённые архитектурные решения и не подменяет юридическое или provider подтверждение предположениями.

Нормативная база:
- G290: `docs/generation-g290-wp01-d-integrated-wait-for-graph-and-concurrency-acceptance-matrix.md`, SHA `da3a48f974b57d45e3d5576487e61f37fc99ab9f`.
- G291: `docs/generation-g291-wp01-d-remediation-dependency-sequence-and-approval-gates.md`, commit `cf8c27945d8807cd49c02ff47493125eb55ae4d4`.
- Approved architecture: G148 Option A; O150-01..08; O203-01..05; O246-01..05; O282-01..05; A2; B3; D-03 model C.

Эти решения остаются неизменными. В частности:
- UserAuthorizationFence — отдельный долговечный монотонный per-user fence.
- ExternalOperation — единый механизм владения внешним provider effect и его recovery.
- PaymentTransactionCapability — единственный владелец payment-scope lock P.
- Один TransactionManager владеет физической сессией/транзакцией; purpose-specific capabilities не открывают вложенные UoW.
- Fence/authorization/ExternalOperation marker фиксируются в одной транзакции до внешнего вызова; сеть не вызывается внутри DB-транзакции.
- Close/revoke до marker запрещает запуск; marker до close означает потенциально in-flight эффект, требующий reconciliation, а не blind retry.

G292 не разрешает исходный код, тесты, compile/lint, SQL/DDL/schema/migrations, DB/Neon, Telegram/provider API, Actions, production, deployment, merge или PR workflow.

## 1. Как принимать решения

Каждый пункт ниже разделяет:
1. решение владельца о продуктовой/операционной политике;
2. evidence gate, который нельзя заменить голосованием;
3. точный эффект принятия;
4. то, что останется отдельно неразрешённым.

Если вариант требует юридической квалификации или подтверждения поведения Telegram/provider, рекомендуемая формулировка намеренно fail-closed: до получения evidence запрещать необратимый переход и оставлять запись в UNKNOWN/NEEDS_REVIEW.

## 2. G34 — lifecycle contract: O1..O5

G34 решения нужны до того, как account close, task/generation lifecycle и reminder dispatch будут считать состояние процедуры окончательным. Они напрямую закрывают G290 I-08, а также I-01/I-04/I-09 через взаимодействие close/revoke и внешних эффектов.

### O292-01 / G34-O1 — канонические lifecycle states и переходы

**Рекомендуемое решение:** утвердить конечный набор состояний как явную state machine; разделить:
- бизнес-жизненный цикл процедуры/задачи;
- authorization fence пользователя;
- состояние отдельного ExternalOperation.

Не выводить «закрыто» из отсутствия строки, пустого списка шагов, истечения времени или Telegram-ошибки. Переходы выполнять только по разрешённым source-state + revision/version; неизвестный/несовместимый legacy state не переводить автоматически.

**Почему:** без канонической state machine невозможно доказать G290 I-08 и согласовать close с reminder dispatch. Состояние процедуры не должно подменять authorization fence (O246-01).

**Эффект одобрения:** фиксируется модель состояний и допустимые переходы для дальнейшего WP01-D/G34 design.

**Не разрешает:** миграцию legacy rows, выбор схемы/enum, DDL, код переходов или runtime wiring.

### O292-02 / G34-O2 — safe retry evidence

**Рекомендуемое решение:** повторять lifecycle step только если есть durable evidence, что предыдущая попытка не создала внешний эффект, либо если эффект доказуемо идемпотентен по той же identity и provider contract. Timeout, потеря соединения, worker crash или отсутствие локального success marker сами по себе не доказывают отсутствие эффекта. При неопределённости — UNKNOWN/NEEDS_REVIEW, без автоматического повтора.

**Почему:** это необходимо для G290 I-04/I-09 и согласуется с O150: expired RUNNING становится UNKNOWN; UNKNOWN не auto-claimed.

**Эффект одобрения:** задаётся общий retry predicate для G34 steps и ссылка на canonical ExternalOperation reconciliation.

**Не разрешает:** определять provider evidence без документации/ответа provider; включать автоматические retry или менять код.

### O292-03 / G34-O3 — immutable versioned procedure graphs

**Рекомендуемое решение:** после публикации graph version неизменяема. Любое изменение структуры создаёт новую версию; активный экземпляр сохраняет ссылку на точную версию и revision. Миграция активного экземпляра на новую версию — только явный versioned transition с проверкой совместимости; не переписывать graph «на месте».

**Почему:** иначе task/generation revision и stale reminder проверки не имеют устойчивого основания (I-07/I-08).

**Эффект одобрения:** фиксируется immutable graph/version contract и compatibility boundary.

**Не разрешает:** конкретную таблицу, формат JSON, миграцию старых графов или реализацию.

### O292-04 / G34-O4 — отдельный notification worker

**Рекомендуемое решение:** уведомления исполняет отдельный worker/dispatch loop, отделённый от lifecycle transition worker. Он читает durable occurrence, но перед внешним эффектом обязан выполнить единый fence-first authorization + ExternalOperation marker transaction. Не запускать старый и новый dispatcher одновременно; cutover — отдельный rollout gate.

**Почему:** G290 показал stale-list TOCTOU и отсутствие claim/marker в активном reminder worker. Отдельный worker ограничивает ответственность, но сам по себе не решает authorization race (I-01/I-03/I-04/I-07).

**Эффект одобрения:** фиксируется разделение lifecycle и notification responsibilities.

**Не разрешает:** создавать worker, включать параллельный polling, менять deployment или конфигурацию.

### O292-05 / G34-O5 — ambiguous legacy APPLIED quarantine

**Рекомендуемое решение:** legacy APPLIED без достаточного подтверждения provider effect не считать доказанным успехом и не повторять автоматически. Помещать в отдельный quarantine/NEEDS_REVIEW класс, сохранять только минимально необходимую доказательную ссылку в пределах утверждённого retention. Возобновление — только после reconciliation по полной authoritative history или ручного решения с audit trail.

**Почему:** предотвращает дубли внешних эффектов и ложные завершения; связано с I-04/I-09/I-10.

**Эффект одобрения:** определяется безопасная политика для неоднозначных legacy записей.

**Не разрешает:** массовую переклассификацию/удаление данных, provider calls, ручную обработку реальных записей или retention срок.

## 3. O203-06 — AI quota, reservation, settlement and global budget

### O292-06 — политика учёта AI-запросов и расходов

**Рекомендуемое решение (предлагается утвердить как policy contract):**
1. Единица пользовательской квоты — один принятый к исполнению AI request, имеющий durable request identity; простое открытие меню/диагностики без вызова модели не расходует AI-квоту.
2. Перед вызовом provider атомарно резервируются одна единица квоты и оценочный cost budget в рамках одного UoW вместе с fence, consent, entitlement и ExternalOperation invocation marker.
3. Резерв блокирует параллельное превышение лимита. Нельзя сначала вызвать модель, а потом пытаться списать квоту.
4. После достоверного результата settlement фиксирует фактическое потребление по provider usage evidence. Если usage evidence отсутствует, применить заранее утверждённую консервативную оценку/максимальный лимит запроса; не считать стоимость нулевой.
5. Если доказано, что provider invocation не начинался, резерв освобождается. Если invocation мог начаться, timeout/crash/ambiguous response оставляет резерв удержанным до reconciliation; автоматическое освобождение по одному лишь истечению времени запрещено.
6. Пользовательский monthly quota и общий project spend cap — разные лимиты. Оба проверяются до invocation; при достижении любого нового запрос не запускается. Никакого скрытого перерасхода.
7. Изменение лимитов/цен действует для новых reservation; уже созданный request сохраняет зафиксированные policy/pricing version.
8. Admin reconciliation, settlement, revoke и account deletion используют один детерминированный порядок ресурсов Rq/Ac/U и общую transaction composition; aggregate-only legacy writers не могут обходить request lifecycle.

**Требуется выбор владельца по двум бизнес-параметрам, которые нельзя вывести из архитектуры:**
- monthly user quota: утвердить конкретные значения для каждого тарифа/бесплатного уровня отдельно;
- global project budget cap: утвердить денежный лимит и период (например, календарный месяц), после которого новые AI invocation блокируются до ручного повышения/нового периода.

**Почему:** закрывает G290 I-05 и задаёт предсказуемую стоимость. Конкретные значения не были подтверждены в G290/G291 и не должны быть придуманы техническим архитектором.

**Эффект одобрения:** фиксируется алгоритм reservation/settlement/release и порядок лимитов; числовые лимиты можно принять отдельным решением, но до этого AI invocation policy не считается production-ready.

**Не разрешает:** provider integration, тарификацию в коде, изменение цен/тарифов, реальные AI calls или расход бюджета.

## 4. Reminder lifecycle — D-06 / R241 и O246 interaction

### O292-07 — disable, revoke, timeout, timezone и UNKNOWN

**Рекомендуемое решение:**
- Disable reminders — идемпотентное disable-if-present действие; оно не создаёт строку настроек, если её нет.
- Privacy revoke/account deletion — отдельная операция удаления/закрытия; stale worker не имеет права восстанавливать удалённые настройки через UPSERT.
- Каждый occurrence привязан к schedule revision и stable identity; reschedule/disable/task completion инвалидирует прежнюю revision.
- Перед dispatch в одной транзакции проверяются fence version/block, consent, entitlement, task/generation state+revision, schedule/occurrence revision и записывается ExternalOperation marker.
- Если close/revoke commit произошёл раньше marker commit — provider call не начинается. Если marker commit произошёл раньше — операция сохраняется как in-flight/UNKNOWN и reconciles; последующие occurrences блокируются до разрешения.
- Timeout или отсутствие ответа Telegram не означает «не отправлено»; автоматический resend запрещён до authoritative reconciliation/approved safe evidence.
- Timezone хранится/используется как явный IANA timezone; расписание и DST gap/fold policy должны быть однозначны. Не интерпретировать локальное время устройства как серверное без сохранённого timezone.
- Пользовательский интерфейс должен различать выключено, ожидает отправки, отправка неопределённа/проверяется и завершено; не показывать «отправлено» до доказанного результата.

**Нужен отдельный продуктовый выбор:** поведение при DST ambiguous/nonexistent local time. Рекомендация: nonexistent time переносить на первый валидный instant после gap; ambiguous time выбирать первое occurrence (earlier offset) и документировать. Если бизнес предпочитает другое, это должно быть явным.

**Почему:** закрывает I-01/I-03/I-04/I-07/I-09; исправляет найденную G290 row-resurrection race и send TOCTOU.

**Эффект одобрения:** фиксируются семантика reminder occurrence и close-vs-marker precedence.

**Не разрешает:** создавать worker/occurrence tables, изменять расписания реальных пользователей, запускать Telegram API или менять production.

## 5. Payment, refund and recurring provider semantics

### O292-08 — payment close precedence

**Рекомендуемое решение:** account close/revoke и payment activation/recovery/cancellation/refund сериализуются по общей утверждённой fence-first/payment-lock contract. Если close fence wins до payment invocation/finalization boundary, новая entitlement не выдаётся; уже доказанный provider payment должен быть учтён в ledger и направлен в approved compensation/refund/review path. Если payment commit wins первым, close затем закрывает доступ согласно lifecycle policy. Ни один путь не меняет subscription/intent/confirmation в обход PaymentTransactionCapability/P и общей транзакции.

**Почему:** G290 I-06 — подтверждённый serialization coverage gap: account deletion сейчас не берёт P. Это не доказанный deadlock, а неоднозначность конечного состояния.

**Эффект одобрения:** задаётся business precedence для двух гоняющихся событий и правило delayed successful payment.

**Не разрешает:** изменять account deletion, payment code, DB или выполнять реальные платежи/возвраты.

### O292-09 — refund semantics и evidence

**Рекомендуемое решение:** refund — отдельный ExternalOperation effect, отличающийся от subscription cancellation; оба могут быть связаны общим workflow_id, но не объединяются в одну identity. Refund amount, currency, charge reference и recipient должны быть неизменяемо зафиксированы в operation fingerprint/approved evidence allowlist. После timeout/неясного ответа не отправлять повторный refund. Finalize только по authoritative provider evidence, точно совпадающему с исходным charge, сумме и валюте; иначе UNKNOWN/NEEDS_REVIEW.

**Evidence gate (не owner preference):** до реализации получить актуальную официальную спецификацию Telegram Stars refunds/ответа API и проверить доступную историю операций/идемпотентность. В G290/G291 нет достаточного доказательства точной формы refund result, знака/представления суммы или полноты истории. Нельзя выдумывать эти детали.

**Эффект одобрения:** утверждается безопасный локальный contract и список provider facts, которые должны быть подтверждены до adapter design.

**Не разрешает:** live refund API, возвраты, финальную схему хранения или код.

### O292-10 — recurring chain, cancellation and paid-through entitlement

**Рекомендуемое решение:** считать recurring chain identity отдельной от конкретного recurring charge identity. Каждое продление имеет собственный immutable charge/payment identity; цепочка — отдельная связь с первоначальным charge/chain reference. Cancellation прекращает будущие продления, но само по себе не отменяет уже оплаченный период; entitlement сохраняется до подтверждённого paid-through boundary, если provider contract и утверждённые условия тарифа это подтверждают. Не выводить cancellation success из локального запроса без provider evidence.

**Evidence gate:** проверить официальную Telegram Stars recurring subscription документацию/ответы API по chain identifier, cancellation semantics, expiration/paid-through и событиям renewal. G290/G291 не подтверждают точные имена полей и provider-side guarantees.

**Эффект одобрения:** фиксируется domain model для charge vs chain и бизнес-семантика отмены.

**Не разрешает:** предполагать provider payload, менять recurring код, вызывать provider API или предоставлять entitlement в production.

## 6. Legal, retention and deletion — ограниченный перечень owner/evidence gates

Ниже перечислены только решения, необходимые для WP01-E/F/G/H. Это не юридическое заключение. До запуска реальных пользователей/платежей сроки и основания должны быть подтверждены квалифицированным специалистом для фактической юрисдикции и модели оператора.

### O292-11 — D-04 / payment evidence retention

**Рекомендуемое решение:** не удалять payment/accounting evidence автоматически вместе с профилем, если применимый закон требует сохранить учётные документы; при этом отделять обязательные бухгалтерские/платёжные поля от профиля, финансовых ответов, чатов и маркетинговых данных. Для каждой категории определить цель, основание, минимальный набор, срок/trigger удаления, доступ и audit. До подтверждения сроков не проектировать indefinite retention.

**Owner input:** подтвердить фактический статус оператора/продавца, юрисдикцию и применимые налогово-бухгалтерские обязанности; сроки не угадывать.

**Эффект:** категорийная retention matrix как вход к schema design.

**Не разрешает:** сохранять все данные бессрочно, юридически объявлять конкретный срок или менять БД.

### O292-12 — D-05 / AI in-flight cost and evidence retention

**Рекомендуемое решение:** хранить только минимальные сведения, необходимые для квоты, расчёта стоимости, разрешения спорного provider outcome и подтверждения согласия. Не сохранять финансовые ответы пользователя, полный prompt/output или chat content в billing/audit records без отдельной необходимости и правового основания. Для UNKNOWN operation хранить минимальный correlation/evidence set до reconciliation и утверждённого retention expiry; после этого — удалить/анонимизировать по policy.

**Owner input:** подтвердить, какие AI provider metadata реально нужны для billing/dispute, а какие не сохраняются; установить retention после правовой проверки.

**Эффект:** минимальный data inventory для AI accounting.

**Не разрешает:** логирование prompt/output, provider calls, schema/retention implementation.

### O292-13 — D-01/D-02/D-08/D-09 — identity, HMAC key lifecycle, isolated test DB, backup/region

**Рекомендуемое решение:** сохранить утверждённую O150 identity/fingerprint модель; HMAC keys versioned, secrets вне БД и логов; ротация с периодом перекрытия и возможностью проверки исторических hashes. Тестовая БД изолирована от production credentials/data. Backup/restore, region и retention выбираются по подтверждённым требованиям доступности, локализации и праву; не делать вывод о достаточности Frankfurt/другого региона без legal review.

**Owner input/evidence:** определить владельца ключей и процедуру ротации/отзыва; выбрать backup RPO/RTO и регион после анализа требований и восстановления; подтвердить отдельный disposable PostgreSQL для concurrency tests.

**Эффект:** требования для design review и test environment.

**Не разрешает:** создавать/менять Neon branches, secrets, backups, region, ключи или test DB.

### O292-14 — D-10 / remaining O-113 — account deletion, legal hold and consent/audit

**Рекомендуемое решение:** формировать deletion matrix по категориям: немедленно удалить/обезличить; временно сохранить по обязательному основанию; сохранить только минимальную запись о согласии/отзыве и юридически обязательное payment evidence; заблокировать будущие provider effects через fence до удаления. Legal hold допускается только при конкретном подтверждённом основании, ограниченном объёме, сроке пересмотра и access control; не использовать как универсальное исключение.

**Owner input/evidence:** qualified legal review должен определить законное основание и срок для каждой сохраняемой категории, права субъекта и процедуру hold. В G290/G291 нет данных, позволяющих установить сроки или основания.

**Эффект:** утверждённая deletion/retention matrix до schema design.

**Не разрешает:** реальное удаление пользователей, ввод legal hold, обещания полного удаления до подтверждения provider-side history.

## 7. Минимальный порядок закрытия решений

Предлагаемый порядок, чтобы не смешивать независимые вопросы:

1. **G34 O1..O5 (O292-01..05):** единая lifecycle state machine и quarantine/retry policy.
2. **O203-06 (O292-06):** утвердить алгоритм учёта; отдельно установить числовые user quotas и project budget cap.
3. **Reminder D-06/R241 (O292-07):** close/marker semantics, disable/delete distinction, DST choice.
4. **Payment/provider (O292-08..10):** business precedence можно утвердить сейчас; provider-specific facts остаются evidence-gated.
5. **Legal/retention (O292-11..14):** получить qualified review и только затем утвердить сроки/основания.

После этого можно подготовить G293 — consolidated owner decisions and unresolved evidence register, затем отдельно зафиксировать WP01-D transaction contract. Ни один из этих шагов сам по себе не даёт разрешения на реализацию.

## 8. Owner response format

Владелец может утвердить рекомендуемые формулировки целиком либо перечислить номера и правки. Допустимо принять архитектурно/продуктовую часть, оставив числовые лимиты или legal/provider evidence открытыми. Если пункт разделён на policy и evidence gate, принятие policy не считается подтверждением provider/legal facts.

**Текущий статус:** O292-01..14 — предложения, не утверждены. G34 O1..O5, O203-06, D-06/R241, payment precedence, provider refund/recurring semantics и применимые retention/legal decisions остаются открытыми до явного решения владельца и/или требуемого evidence.

## 9. Permission register — unchanged

G292 is documentation-only. It grants no new permission:
- no source-code changes;
- no test authoring or execution, no compile/lint;
- no SQL/DDL/schema/migration;
- no DB/Neon operations;
- no Telegram/provider calls or live billing;
- no GitHub Actions;
- no production config/restart/deployment;
- no merge, PR retarget/close, or workflow changes.

Each later activity requires a separate exact approval. Approval of this decision packet means approval of decision wording only, not implementation.

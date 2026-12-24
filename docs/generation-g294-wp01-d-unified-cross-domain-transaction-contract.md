# G294 — WP01-D: единый междоменный контракт транзакций и внешних эффектов

Дата: 2026-12-24  
Репозиторий: `golenkov011/anti-poverty-bot`  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `4262c751d9fa1d0310f21e5d84297559891cd96b` (G293)  
Тип работы: documentation-only; консолидация утверждённых решений и ранее выполненного статического анализа.

## 0. Назначение, статус и границы

G294 объединяет в один целевой контракт решения G148/O150, O203, O246, O282 и O292 для пяти связанных областей: платежи, AI-запросы и расчёты, напоминания, задачи/поколения (Generation), закрытие аккаунта/отзыв согласия.

Документ различает четыре статуса утверждений:

1. **Нормативное правило** — архитектурное/политическое решение, прямо утверждённое владельцем.
2. **Наблюдение текущего кода** — факт, зафиксированный статическим анализом G285–G290.
3. **Кандидатный порядок** — возможная последовательность блокировок для дальнейшего доказательства; не считается безопасной или окончательно утверждённой.
4. **Открытое доказательство/зависимость** — условие, которое должно быть подтверждено источниками, схемой, адаптерами, провайдером, юридическим заключением или тестами.

G294 не утверждает, что текущий runtime уже соответствует целевому контракту. Никакой deadlock не считается воспроизведённым. Ни одна гарантия exactly-once для Telegram не заявляется.

### 0.1 База анализа и неизменность исходников

G290 зафиксировал следующие исходные fingerprints на G289 HEAD:

| Файл | Blob SHA, зафиксированный G290 |
|---|---|
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |
| `app/polling.py` | `7d5a01fedcbc110ea265987812608f8cdf103ac7` |

Git compare между G290 commit `82206ccdc03502429e82747b5f6f60cfab291a2b` и текущим G293 HEAD `4262c751d9fa1d0310f21e5d84297559891cd96b` показал три добавленных документа: G291, G292, G293. Изменений исходных файлов в этом диапазоне нет. Следовательно, fingerprints G290 остаются последней подтверждённой статической базой; G294 не выдаёт их за повторное чтение Python-файлов на G293.

Опорные документы:
- G290: `docs/generation-g290-wp01-d-integrated-wait-for-graph-and-concurrency-acceptance-matrix.md`.
- G291: `docs/generation-g291-wp01-d-remediation-dependency-sequence-and-approval-gates.md`.
- G292: `docs/generation-g292-wp01-owner-decision-packet-lifecycle-ai-reminders-payments-retention.md`.
- G293: `docs/generation-g293-approved-o292-decisions-and-evidence-register.md`.
- G282–G289: capability ownership, source/caller traces, lock and writer inventories.

## 1. Нормативная архитектура: общая транзакция и единоличное владение

### 1.1 TransactionManager — владелец физической транзакции

**Утверждённое правило O282-01 / O150:** один общий TransactionManager владеет жизненным циклом сессии и транзакции. После успешной передачи сессии фабрикой менеджер отвечает за begin/commit/rollback/close. Составные capabilities используют ту же физическую сессию и транзакцию.

Обязательные свойства:
- одна операция композиции — одна физическая сессия и одна транзакция;
- capability не открывает независимую сессию и не выполняет скрытый commit;
- методы, вызываемые внутри composition-owned UoW, являются caller-owned и не запускают вложенный UoW;
- сетевые вызовы не выполняются внутри открытой DB-транзакции;
- фабрика освобождает частично выделенные ресурсы, если не смогла вернуть готовую сессию;
- после успешного возврата сессии ответственность за её закрытие принадлежит TransactionManager;
- ошибки cleanup не должны подменять первичную ошибку операции; cleanup выполняется по одному определённому контракту.

Purpose-specific composition не означает отдельный TransactionManager на домен: это разные узкие наборы возможностей поверх одной транзакции.

### 1.2 AuthorizationFenceCapability — единая граница разрешения

**Утверждённое правило O246-01/O282-03:** существует одна долговечная запись UserAuthorizationFence на пользователя с монотонной версией и состоянием блокировки. Она отделена от lifecycle G34 и от статуса ExternalOperation.

Для любой операции, которая может инициировать внешний эффект:
- fence проверяется/блокируется в той же транзакции, где фиксируется разрешение на вызов;
- версия fence сохраняется в маркере/контексте операции, чтобы последующее завершение могло проверить актуальность;
- согласие, entitlement, opt-in, состояние и revision задачи/поколения/расписания проверяются в том же атомарном boundary, где создаётся invocation marker;
- отдельные несвязанные копии fence или независимые lock managers запрещены;
- проверка fence в одной транзакции и создание маркера в другой не удовлетворяют контракту.

Fence-first — нормативное правило для dispatch-capable composition. Оно само по себе не доказывает, что текущие legacy callers уже берут эту блокировку.

### 1.3 PaymentTransactionCapability — единственный владелец P

**Утверждённое правило O282-02/O292-08:** PaymentTransactionCapability — единственный владелец payment-scope lock P.

- Только PaymentTransactionCapability приобретает P.
- Payment ExternalOperation methods сохраняют и переводят записи в рамках уже открытой caller-owned транзакции и не приобретают P повторно.
- ExternalOperationCoordinator и его caller-owned методы не должны самостоятельно оркестрировать повторное приобретение P.
- Все платежные writer paths, включая account close/revoke и recovery/finalization, должны соблюдать одну precedence policy.
- Неплатёжные домены не приобретают P.

Это правило исключает двойное владение логической блокировкой, но не закрывает инвентаризацию всех legacy writers.

### 1.4 ExternalOperation — единственный владелец provider-effect lease

**Утверждённое правило G148/O150/O246/O282/O292:** универсальная ExternalOperation представляет идентичность, состояние, lease/fencing, invocation marker, typed evidence и reconciliation внешнего эффекта.

- Не создавать отдельный payment journal, reminder lease authority или конкурирующий provider-effect ledger.
- Domain-specific workflow может владеть бизнес-состоянием и ссылаться на ExternalOperation, но не дублировать её lease/fencing.
- Caller-owned ExternalOperation methods не приобретают доменные блокировки и не открывают самостоятельный UoW.
- ReminderOccurrence остаётся идентификатором occurrence/revision расписания, но не вторым правом на отправку.
- Refund и cancellation — разные внешние эффекты с разными ExternalOperation identity; допускается общий workflow correlation ID.
- Один внешний эффект имеет одну стабильную identity и immutable fingerprint согласно O150.

UNKNOWN, expired RUNNING и неоднозначный результат не дают права на автоматический повтор. CLAIMED можно освободить только при долговечном доказательстве, что provider call не начинался. RUNNING по истечении lease переводится в UNKNOWN, а не в повторно исполняемый CLAIMED. Повтор допустим только при доказанном отсутствии эффекта либо подтверждённой провайдером идемпотентности с той же identity.

## 2. Канонические доменные ресурсы и владельцы

| Обозначение | Логический ресурс | Целевой единственный владелец | Не должен становиться владельцем |
|---|---|---|---|
| TM | session/transaction lifecycle | TransactionManager | Репозитории и capabilities |
| F | UserAuthorizationFence | AuthorizationFenceCapability | Lifecycle G34, отдельный reminder/payment fence |
| P | payment-scope serialization | PaymentTransactionCapability | ExternalOperationCoordinator и прочие домены |
| E | provider-effect identity/status/lease/fencing/evidence | ExternalOperation capability/repository | ReminderOccurrence, payment-specific journal, AI-specific provider ledger |
| R | reminder occurrence identity/revision | ReminderOccurrence capability | Provider-effect lease |
| G | generation lifecycle/versioned graph | Generation/lifecycle capability | Dispatcher или reminder worker |
| T | task state/revision | Task/lifecycle capability | ExternalOperation coordinator |
| Rq | AI request identity/state | AI request/accounting capability | Provider adapter |
| Ac | AI reconciliation confirmation | AI reconciliation capability | Отдельный некоординированный cleanup path |
| U | AI usage/quota reservation and settlement | AI accounting capability | Независимые несогласованные writers |
| B | global project AI spend budget | AI accounting/budget capability | Отдельный несвязанный лимитер |
| S/Ch | subscription and recurring chain | Payment domain | ExternalOperation |
| Pc/Evt | payment confirmation/event evidence | Payment domain under P | Account deletion bypassing P |

Таблица описывает целевое владение, а не утверждает наличие всех целевых capabilities/таблиц в текущей реализации.

## 3. Transaction composition по workflow

### 3.1 Платежи, recovery и account close

**Нормативные правила:**
- PaymentTransactionCapability единолично приобретает P.
- F проверяется первым в dispatch-capable/payment-entitlement boundary.
- P сериализует платежное изменение и закрытие аккаунта в общей precedence policy.
- ExternalOperation marker и связанные payment identity/evidence фиксируются в одной транзакции до provider call.
- Provider call выполняется только после commit.
- Finalization/reconciliation выполняется новой транзакцией с повторной проверкой применимой fence/payment precedence и точной provider evidence.

**Close/payment precedence (O292-08):**
1. Если close/revoke транзакционно выигрывает до payment boundary, новый entitlement не создаётся.
2. Если провайдер уже подтвердил оплату, подтверждённая оплата не стирается и не маскируется: она фиксируется и направляется в утверждённую компенсацию/refund/review процедуру.
3. Если payment boundary выигрывает первым, последующее закрытие применяет политику закрытия к уже созданному entitlement.
4. Никакой payment caller не обходит P через прямое изменение subscription/confirmation/intent.

Refund — отдельная ExternalOperation от отмены подписки. Amount, currency, charge reference и recipient fingerprint immutable. Нельзя повторять refund после timeout без authoritative evidence. Recurring chain identity не подменяет identity отдельного charge; отмена будущих renewals сама по себе не аннулирует уже оплаченный период. Точное поведение paid-through и подтверждение отмены остаются зависимыми от официальной семантики Telegram Stars.

**Кандидатная последовательность, не доказанный глобальный порядок:** F → P → payment rows/confirmation/subscription → E marker. После commit — provider I/O; затем новая транзакция с применимой последовательностью F → P → E/evidence/finalization. Это кандидат для проверки по всем SQL writers, а не доказательство отсутствия обратного ребра.

### 3.2 AI request, quota, spend и settlement

**Нормативные правила O203-06/O292-06:**
- durable request identity фиксируется до provider invocation;
- user quota и global project spend cap — независимые pre-invocation ограничения;
- quota и estimated cost резервируются до вызова AI provider в общем UoW вместе с применимыми fence/consent/entitlement checks и invocation marker;
- policy/pricing version фиксируется на запросе;
- settlement основывается на фактическом provider usage evidence;
- reservation нельзя освобождать, если provider invocation мог начаться; ambiguity остаётся UNKNOWN/NEEDS_REVIEW с сохранённым резервом;
- после доказательства, что invocation не начинался, резерв может быть освобождён по контролируемой процедуре.

Важное уточнение: утверждён принцип детерминированного порядка ресурсов Rq/Ac/U, но **конкретный окончательный порядок блокировок не фиксируется G294**. G290 описал условные циклы между reconciliation (Rq → Ac → U) и revoke/delete (Ac → U → Rq), а также settlement (Rq → U) и deletion (U → Rq). Следовательно, механическое закрепление одной последовательности без полного inventory всех writers и двухсессионного доказательства было бы ложной гарантией.

До implementation-ready AI composition требуется:
- выбрать единую согласованную последовательность Rq/Ac/U/B;
- включить privacy revoke, account deletion, admin reconciliation, settlement, fail/cleanup и все прочие writers;
- определить, входят ли quota и budget в одну транзакцию и как сериализуются конкурирующие резервы;
- доказать отсутствие циклов и корректность UNKNOWN reservation lifecycle;
- получить численные monthly quotas и project spend cap от владельца.

**Кандидатная граница:** F → consent/entitlement → AI request/quota/budget reservation + ExternalOperation invocation marker в одной транзакции; commit; AI provider call; затем отдельная settlement/reconciliation transaction. Порядок внутренних Rq/Ac/U/B пока открыт.

### 3.3 Reminder dispatch

**Нормативные правила O246/O292-07:**
- occurrence identity/revision устойчивы и отделены от provider-effect identity;
- fence, consent, entitlement, opt-in, task/generation/schedule revisions и ExternalOperation invocation marker проверяются/фиксируются атомарно в одном UoW;
- ExternalOperation lease/fencing — единственный provider-effect authority;
- occurrence не может самостоятельно разрешить Telegram send;
- provider call выполняется после commit;
- timeout/connection loss не доказывает, что сообщение не отправлено;
- неоднозначный исход становится UNKNOWN/NEEDS_REVIEW; слепой повтор запрещён;
- disable-if-present не создаёт заново удалённую settings row; disable и deletion — разные операции;
- occurrence revision делает устаревшие/заменённые расписания невалидными;
- timezone хранится как IANA zone; DST gap переносится на первый действительный instant после gap; DST fold выбирает первое вхождение/ранний offset.

**Close/revoke precedence:**
- если close/revoke commit предшествует invocation marker commit — новая отправка запрещена;
- если marker commit произошёл первым — операция считается потенциально in-flight; закрытие не переписывает её как «не отправленную», а дальнейшее поведение — reconcile/UNKNOWN;
- последующие occurrences блокируются по новой fence/version/state.

**Кандидатная последовательность:** F → generation/product/task authorization and revision → R occurrence identity/revision → E lease/marker. Точный порядок G/T/R/E остаётся открытым до inventory всех writers и подтверждения реальных SQL lock edges.

### 3.4 Task and Generation lifecycle (G34)

**Утверждённые O292-01..05:**
- конечный canonical lifecycle state machine с явными допустимыми переходами;
- lifecycle state отделён от authorization fence и ExternalOperation state;
- retry шага разрешён только при durable proof отсутствия эффекта либо подтверждённой idempotency;
- published procedure graphs immutable and versioned; instance связан с точной graph version/revision; migration — явная и compatibility-checked;
- notification dispatch выполняется отдельным worker, отдельно от lifecycle transition;
- ambiguous legacy APPLIED records помещаются в quarantine/NEEDS_REVIEW; автоматическое replay или предположение об успехе запрещены.

Lifecycle transition использует expected revision/CAS. Notification worker не может самостоятельно менять lifecycle semantics и обязан получить dispatch-capable composition с F и E. Старый и новый dispatcher не должны одновременно исполнять один и тот же scope во время cutover.

**Кандидатная последовательность:** Generation/task owner context и revision CAS в одном TransactionManager UoW; при dispatch дополнительно F и E marker. Точный порядок блокировки G/T/R/E не утверждается до полного source-to-edge анализа.

### 3.5 Account close, privacy revoke и удаление

Закрытие/отзыв — не один DELETE. Целевой процесс:
1. В общей транзакции установить/увеличить UserAuthorizationFence, запретив новые dispatch-capable операции.
2. Применить общую payment precedence через P; не удалять подтверждённую оплату как способ «закрыть» пользователя.
3. Для уже созданных invocation markers сохранить статус потенциально in-flight и направить в reconciliation/compensation.
4. Выполнить category-based deletion по утверждённой матрице: профиль, ответы, чат, AI метаданные, платежная/бухгалтерская evidence, consent/audit и legal hold — разные категории с разными основаниями и сроками.
5. Legal hold допускается только на конкретном подтверждённом основании, с ограниченным объёмом, сроком и доступом.
6. Не удалять или освобождать UNKNOWN evidence до согласования provider-history availability, юридического основания и срока хранения.

Нельзя считать, что одна fence автоматически сериализует физическое удаление всех доменных таблиц: все writers и lock paths должны быть включены в доказательство.

## 4. Transaction purpose matrix

| Purpose | Минимальная целевая composition | Commit до сети? | Ожидаемый uncertain outcome |
|---|---|---|---|
| Payment prepare/claim/finalize/reconcile | TM + F + PaymentTransaction(P) + payment domain + E | Да, перед provider call | UNKNOWN/NEEDS_REVIEW; no blind retry |
| Account close/revoke | TM + F + payment precedence P + category deletion/hold capabilities | Нет provider call в транзакции; уже отмеченные операции reconcile отдельно | In-flight remains UNKNOWN/reconcilable |
| Reminder dispatch | TM + F + consent/entitlement + G/T/R revisions + E | Да, перед Telegram | UNKNOWN; occurrence not blindly replayed |
| AI invocation | TM + F + consent/entitlement + AI quota/budget/request + E | Да, перед AI provider | Reservation retained; UNKNOWN |
| AI settlement/reconciliation | TM + AI request/accounting + evidence + applicable F/version policy | Нет provider call | Idempotent evidence-based settlement |
| Task/generation mutation | TM + task/generation capabilities + revision CAS | Не применимо | Conflict/reload on stale revision |
| Readiness | TM + ReadinessQueryCapability only | No external effect | Read-only |

Каждая composition должна использовать один физический session/UoW. Несколько Python Protocol instances не являются доказательством общей транзакции.

## 5. Lock order: что установлено и что не установлено

### 5.1 Нормативно установлено

- Dispatch-capable boundary: F-first.
- Payment scope P имеет одного владельца — PaymentTransactionCapability.
- ExternalOperation не дублирует P и не создаёт независимую lease authority.
- Один TransactionManager владеет физической транзакцией.
- Вложенные независимые UoW запрещены внутри composition.
- Внешняя сеть вызывается только после commit invocation marker.
- Все конкурирующие writers обязаны иметь совместимый порядок или доказанную невозможность пересечения.

### 5.2 Не доказано

- Полный глобальный порядок F/P/E/G/T/R/Rq/Ac/U/B.
- Что каждый текущий writer приобретает fence.
- Что все account deletion/revoke/payment writers используют P.
- Что caller-owned ExternalOperation methods уже lock-neutral.
- Что reminder occurrence claim не является второй lease authority в runtime.
- Что все AI reserve/settle/reconcile/delete paths используют единый порядок.
- Что все адаптеры и capabilities работают на одной физической сессии.
- Что SQLite и PostgreSQL имеют эквивалентные concurrency outcomes.
- Что нет циклов ожидания при двух одновременных транзакциях.

Поэтому последовательности в §3 — per-purpose design candidates. Ни одна из них не является глобально доказанным lock order. Статический кандидат deadlock из G290 не равен воспроизведённому deadlock.

## 6. Legacy bypasses и обязательные условия закрытия

| Зафиксированный G285–G290 gap | Требуемое целевое состояние | Что должно быть доказано |
|---|---|---|
| Payment lock объявлен/приобретается более чем одной capability | P приобретает только PaymentTransactionCapability | Все вызовы, включая coordinator caller-owned methods, не приобретают P повторно |
| ExternalOperationCoordinator `_lock_scope()` внутри `*_in` methods | Caller-owned methods lock-neutral | Ни одного скрытого lock acquisition или nested UoW |
| Standalone coordinator methods открывают repository UoW | Standalone и composition-owned пути строго разделены | Ни один composition path не вызывает standalone wrapper |
| Manager composition ограничен payment/readiness | Нужные purpose compositions используют общий TM | Все capabilities связаны с одним физическим session/UoW |
| Reminder worker читает due list, затем отправляет, затем advance | Fence/revision/E marker атомарны до send | Устаревший список не может воскресить удалённые настройки или отправить после revoke |
| `set_reminders(False)` — UPSERT | Disable-if-present не воссоздаёт удалённую строку | Delete/disable race test |
| AI Rq/Ac/U paths имеют условные inversions | Все writers используют доказанный детерминированный порядок | Двухсессионный wait-for/concurrency proof |
| Account deletion не всегда берёт P | Закрытие и payment используют общую precedence | Нет payment/delete race и подтверждённая оплата сохраняется |
| G34/Generation и Task имеют неполное runtime mapping | Explicit graph/state/revision contract и adapter mapping | CAS, stale revision, same-session proof |
| UNKNOWN/legacy APPLIED требуют reconciliation | Evidence-based quarantine/recovery | No blind replay/refund/rebill/send |

## 7. Traceability: утверждённые правила → G290 invariants → acceptance proof

| G290 invariant | Нормативная основа | Минимальный будущий acceptance proof |
|---|---|---|
| I-01 One authorization fence | O246-01, O246-04, O282-03, O292-07/08 | Два конкурентных сценария fence vs dispatch/close; маркер и fence version в одном UoW |
| I-02 One lock owner | O282-02 | Spy/SQL trace подтверждает ровно одно приобретение P; coordinator caller-owned path lock-neutral |
| I-03 One physical transaction | O282-01/O282-05, O150 | Все capability writes видны до одного commit; nested UoW запрещён; factory/cleanup failure semantics |
| I-04 Canonical provider lease | G148/O150/O246-02..05/O282-04 | Уникальность identity, fencing/CAS, expired CLAIMED/RUNNING/UNKNOWN, no blind retry |
| I-05 AI quota/order | O203-06/O292-06 | Конкурентный reserve/settle/revoke/delete, per-user quota и global budget, UNKNOWN reservation |
| I-06 Payment close precedence | O203-02/O292-08 | Payment vs close на двух сессиях; обе последовательности winner-first; подтверждённая оплата не теряется |
| I-07 No reminder resurrection | O246-04/O292-07 | Stale due-list vs delete/disable/revision/revoke; отсутствие UPSERT resurrection |
| I-08 Task/generation lifecycle | O292-01/03/04/05 | State transition matrix, immutable graph version, stale CAS, single notification dispatcher |
| I-09 Uncertain external result | O150/O292-02/09/10 | Timeout после provider acceptance; UNKNOWN retained; authoritative evidence-only reconcile |
| I-10 Privacy/retention | O292-11..14 | Category deletion matrix, consent/audit retention, bounded legal hold, UNKNOWN evidence expiry |

Связанные спецификации G290: G290-AI-01..04, G290-PAY-01..04, G290-REM-01..04, G290-TASK-01. G294 не создаёт тесты и не утверждает, что эти сценарии выполнены.

## 8. Evidence and owner-input register

### 8.1 Численные параметры AI — открыто

- Monthly AI request quota для каждого тарифа.
- Global project spend cap и его период.
- При необходимости — warning threshold и политика остановки/восстановления.
- Pricing version и точная формула estimated cost vs provider usage evidence.

Ранее обсуждавшиеся цены/лимиты являются гипотезами и не могут автоматически становиться production defaults.

### 8.2 Telegram Stars — provider evidence

Нужно получить актуальную официальную документацию и/или подтверждённые provider semantics:
- refund API shape, amount/currency semantics;
- полнота и доступность authoritative refund history;
- recurring chain vs individual charge identity;
- cancellation acknowledgement, renewal events, paid-through/expiry;
- provider idempotency and reconciliation guarantees after timeout.

До подтверждения — никакой adapter behavior не предполагается. G294 не выполняет provider API calls.

### 8.3 Legal, retention and jurisdiction

Требуется квалифицированное юридическое подтверждение:
- фактический operator status, jurisdiction and applicable law;
- legal basis and exact periods for payment/accounting evidence;
- consent/withdrawal and audit evidence;
- AI request metadata and provider billing/dispute evidence;
- deletion scope, subject rights, legal hold basis and expiry;
- data localization, backups and cross-border transfer requirements.

O292-11..14 утверждают принципы минимизации и разделения категорий, а не конкретные сроки/юридические выводы.

### 8.4 Security and operations

Открыты:
- HMAC key owner, rotation cadence, overlap and emergency revocation;
- backup RPO/RTO, restore rehearsal and retention;
- region selection based on legal/recovery evidence;
- isolated disposable PostgreSQL test DB with supported major version;
- retention/expiry for UNKNOWN evidence coordinated with provider history and legal basis.

### 8.5 Technical proof

Открыты:
- fresh full callsite/writer/lock acquisition inventory before source implementation;
- concrete SQL row/index/advisory-lock mapping for every logical resource;
- complete wait-for graph including account deletion, privacy revoke, AI admin reconcile, settlement, reminder, payment and task/generation writers;
- proof of same physical session for each composition;
- SQLite/Postgres parity and two-session contention evidence;
- exact ExternalOperation identity/lease/evidence persistence mapping.

## 9. WP01-D exit criteria

WP01-D remains **not closed**. G294 consolidates the target contract but does not close implementation readiness.

Required before declaring WP01-D closed:
- [ ] Current source and caller inventory refreshed against the exact implementation base.
- [ ] Every writer and lock acquisition mapped to concrete resource/SQL.
- [ ] All legacy bypasses either removed by separately approved implementation or proven unreachable.
- [ ] AI Rq/Ac/U/B order chosen and conflict-free proof supplied.
- [ ] Payment P ownership and close/delete participation proven across every writer.
- [ ] Reminder occurrence/provider lease separation proven in adapter/runtime.
- [ ] Task/Generation graph/revision/state mapping completed.
- [ ] One physical session and transaction proven for every composition.
- [ ] Global lock order or per-purpose conflict-freedom proof documented.
- [ ] Provider and legal evidence attached for workflows that depend on them.
- [ ] Required acceptance tests separately authorized, authored and run; no result inferred from static review.

G291 stages remain applicable: S0 source closure; S1 owner contract/inputs; S2 legal/provider evidence; S3 transaction/composition contract; S4 schema/migration design; S5 bounded implementation; S6 verification; S7 rollout. G293 closes approval wording for O292-01..14, but numeric AI parameters and evidence dependencies remain open. G294 advances S3 documentation; it does not authorize or complete S4–S7.

## 10. Permission boundary

G294 is documentation-only. It does not grant permission for:
- Python source changes, tests or test authoring/execution, compile, lint or Actions;
- SQL/DDL/schema/migrations;
- Neon/DB branches, roles, data, backups or connection changes;
- Telegram/provider API calls, live payments, refunds or cancellation;
- Infrlo/production config, restart, deployment or rollout;
- merge, PR retarget/close, branch protection or workflow changes.

Each such activity requires separate, explicit, narrowly scoped owner approval. Approval of architecture and this document is not implementation approval.

## 11. Recommended next documentation-only step

Prepare G295 as a source-to-contract closure matrix: enumerate each concrete caller/writer from the G290 baseline, map it to the target capability and invariant, classify it as compliant / bypass / unknown / evidence-needed, and record exact source fingerprint and proof obligation. Do not edit source until the owner separately approves a bounded implementation package.

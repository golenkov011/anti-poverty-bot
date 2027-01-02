# GenerationOperationCoordinator — контракт оркестрации операций

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: архитектурная спецификация по статическому аудиту. Runtime-код, схемы БД и окружения не изменялись. Тесты и GitHub Actions не запускались.

Связанные документы:
- generation-foundation-spec.md
- generation-repository-contract.md
- generation-close-saga.md
- generation-consent-lifecycle.md
- generation-migration-matrix.md
- generation-callsite-inventory.md
- deletion-ledger-implementation-design.md
- backup-restore-runbook.md
- startup-readiness.md

## 1. Назначение и границы

GenerationOperationCoordinator (Coordinator) — оркестратор длительных операций над поколением пользовательских данных. Он связывает локальный durable operation journal, GenerationRepository, независимый deletion ledger, Telegram API для точной отмены автопродления и локальные cleanup/reconciliation шаги.

Coordinator не заменяет:
- GenerationRepository — источник истины о состоянии generation и проверке контекста;
- независимый deletion ledger — внешний источник подтверждённых событий удаления/отзыва;
- payment storage — источник истины о платежах, исходной подписке и exact Telegram charge ID;
- Telegram — источник подтверждения внешней отмены автопродления;
- юридическую политику — не определяет сам сроки хранения и правовые основания.

Coordinator не определяет retention, не создаёт новое поколение, не переносит consent и не выдаёт paid entitlement.

## 2. Главные инварианты

1. Каждая операция имеет неизменяемые operation_id, operation_type, generation_id и request_fingerprint.
2. До внешних вызовов и физического удаления фиксируются durable intent и close fence в локальной БД.
3. В каждый момент существует не более одного незавершённого close operation для одного generation.
4. Lease даёт право выполнять конкретный шаг, но не доказывает, что внешний шаг не выполнялся до истечения lease.
5. Истечение lease не разрешает повторять Telegram cancellation или ledger append с новым event ID.
6. Все внешние вызовы выполняются вне DB transaction и без удержания DB row locks.
7. Результат внешнего вызова, который мог состояться, но не подтверждён, получает состояние unknown и требует reconciliation.
8. Любой повтор использует прежние operation_id, step_id, idempotency key и exact generation/charge references.
9. Cleanup адресуется только generation_id. Удаление product data только по user_id после внедрения generation fence запрещено.
10. Новое generation не открывается, пока предыдущая операция не завершена и явное новое consent не зафиксировано.
11. Невозможность проверить ledger receipt, key version, generation mapping или Telegram cancellation блокирует завершение операции.
12. Ни один handler или worker не сообщает пользователю «удалено» до подтверждения всех обязательных postconditions.

## 3. Модель durable operation

Предлагаемые локальные сущности:

### generation_operations

- operation_id UUID — первичный ключ;
- user_id — локальный идентификатор, ограниченный доступ;
- generation_id UUID и generation_no;
- operation_type: privacy_revoke / account_delete;
- state;
- request_fingerprint;
- procedure_version;
- created_at, updated_at, completed_at — UTC;
- row_version — optimistic concurrency;
- next_attempt_at и attempt_count;
- current_step;
- external_action_state, ledger_state, cleanup_state;
- last_error_code — только безопасный код;
- review_reason_code;
- reviewed_at / reviewed_by — если применимо.

### generation_operation_steps

- step_id UUID;
- operation_id;
- step_name и step_state;
- idempotency_key;
- attempt_count;
- lease_owner;
- lease_token UUID;
- lease_until UTC;
- fencing_version integer;
- started_at / last_attempt_at / completed_at;
- outcome_class;
- safe_result_code;
- retry_after;
- row_version.

Ограничения:
- UNIQUE(operation_id, step_name);
- UNIQUE(idempotency_key);
- один активный lease на один step;
- один незавершённый close operation на generation;
- неизменяемые поля операции нельзя переписать при retry;
- lease_token — новый UUID на каждое успешное claim;
- fencing_version строго возрастает при каждом новом claim.

### Отдельные защищённые ссылки

Exact Telegram charge ID не попадает в общий operation журнал или внешний deletion ledger. Для account_delete Coordinator получает его через защищённый payment storage по локальной ссылке и сохраняет только в защищённом payment/operation контексте с отдельным доступом и retention. В журнале шага допустимы только opaque reference и безопасный статус. Не логировать charge ID, invoice payload, user_id, суммы, токены и тексты.

Физические имена таблиц и типы колонок утверждаются после выбора UUID representation и миграционного дизайна. Этот документ не разрешает DDL.

## 4. Состояния операции

| Состояние | Значение | Допустимое следующее состояние |
|---|---|---|
| requested | durable intent создан, close fence фиксируется в той же транзакции | closing, needs_review |
| closing | generation закрыт для новых product reads/writes; шаги выполняются | external_pending, ledger_pending, needs_review (cleanup_pending/completed только если отдельная версия процедуры явно разрешит их; privacy_revoke.v1 и account_delete.v1 требуют ledger receipt) |
| external_pending | требуется Telegram cancellation или reconciliation | ledger_pending, needs_review |
| ledger_pending | событие ledger ещё не подтверждено либо receipt сверяется | cleanup_pending, needs_review |
| cleanup_pending | receipt подтверждён; выполняется локальная очистка и postcondition check | completed, needs_review |
| needs_review | автоматическое продолжение небезопасно или неоднозначно | closing, external_pending, ledger_pending, cleanup_pending, failed_terminal |
| completed | все обязательные шаги и проверки завершены | терминальное |
| failed_terminal | подтверждённая постоянная ошибка, требующая нового решения | терминальное для этой operation |

Безопасная повторная попытка не является отдельным aggregate state: операция остаётся в текущей фазе, а точный шаг получает retryable_failure + retry_after только при доказанном отсутствии side effect или подтверждённой идемпотентности. Истечение lease или timeout не доказывает, что внешний вызов не состоялся. В таких случаях шаг получает unknown, а операция — reconciliation/needs_review. completed и failed_terminal неизменяемы. См. G34 для полной transition matrix и procedure registry.

### Состояния отдельного шага

pending, claimed, running, succeeded, retryable_failure, unknown, needs_review, skipped.

Переход unknown -> running запрещён без успешной reconciliation. Для повторяемого idempotent read-only шага reconciliation может быть автоматической.

## 5. Claim/lease и защита от конкуренции

Claim выполняется одной короткой локальной транзакцией:

1. Найти due operation и pending/retryable step либо lease, срок которого истёк.
2. Заблокировать строки operation/step по единому lock order.
3. Проверить state операции, next_attempt_at, generation state и отсутствие другого действующего lease.
4. Создать новый lease_token, увеличить fencing_version и attempt_count.
5. Установить lease_until и lease_owner.
6. Commit.
7. Только после commit выполнять работу.

Завершение шага разрешено только при совпадении operation_id + step_id + lease_token + fencing_version. Старый worker с истёкшим lease не может перезаписать результат нового worker.

Истёкший lease:
- локального шага без внешнего side effect может быть reclaimed после безопасной проверки;
- шага с внешним side effect переводится в reconciliation, если невозможно доказать, что вызов не начинался;
- не считается доказательством отмены или отсутствия действия.

Lease duration выбирается по верхней границе шага, но не является exactly-once механизмом. Для долгих шагов допускается heartbeat: продление только владельцем совпадающего lease_token/fencing_version. Потеря heartbeat не отменяет уже отправленный внешний запрос и не даёт права на его слепой повтор.

Для SQLite claim/update сериализуются единым write protocol с BEGIN IMMEDIATE. Для PostgreSQL применяются row locks и условные UPDATE/rowcount. Семантика одинакова. Внешняя сеть никогда не вызывается внутри этих транзакций.

## 6. План шагов

### privacy_revoke

1. prepare_close_and_create_intent — атомарно создать operation и перевести exact generation active -> closing.
2. invalidate_local_drafts — инвалидировать FSM/callback контекст закрытого generation; идемпотентно.
3. append_deletion_event — отправить событие во внешний ledger с event_id, детерминированным от operation_id.
4. verify_ledger_receipt — проверить receipt, subject token, generation, sequence/checkpoint и integrity.
5. cleanup_product_batch — удалить/изолировать только строки exact generation согласно таблице владения.
6. verify_product_postconditions — проверить нулевые остатки, активные leases и отсутствие доступных product reads.
7. finalize_generation — зафиксировать closed и completed в одной локальной транзакции при наличии всех подтверждений.
8. notify_user — отправить сообщение о подтверждённом результате; сбой доставки не откатывает удаление.

### account_delete

1. prepare_close_and_create_intent.
2. invalidate_local_drafts.
3. inspect_exact_subscription — read-only проверка защищённого payment storage.
4. telegram_cancel_exact_subscription — только если cancellation действительно требуется; exact original charge ID; внешний вызов вне транзакции.
5. reconcile_telegram_cancellation — при unknown outcome; никаких слепых повторов.
6. sync_exact_subscription_and_chain — отдельная транзакция с per-user payment lock, exact charge ID и проверкой rowcount; paid access сохраняется до исходной expiry.
7. append_deletion_event.
8. verify_ledger_receipt.
9. cleanup_product_batch.
10. verify_product_and_payment_postconditions.
11. finalize_generation.
12. notify_user.

Если подписка отсутствует или auto-renew уже выключен, external step получает skipped/not_required только после подтверждённого чтения. Отсутствие строки из-за DB error не равно отсутствию подписки.

Порядок Telegram cancellation → local exact sync → ledger → cleanup сохраняет правило: подтверждённую Telegram отмену нельзя повторять после сбоя следующих шагов. Operation продолжает тот же путь по сохранённому доказательству.

## 7. Внешние вызовы и idempotency

### Deletion ledger

- event_id детерминированно связан с operation_id;
- append — create-only idempotent;
- после timeout сначала exact get_event(event_id), затем verify_receipt/checkpoint;
- повторный append допустим только с тем же event_id и canonical payload, если контракт провайдера гарантирует идемпотентность;
- новый event_id для той же операции запрещён;
- если event найден, но payload/subject/generation/integrity не совпадает — needs_review и startup/replay gate blocked;
- отсутствие события в одном read после timeout не доказывает, что первый append не закоммичен, пока провайдер не гарантирует read-after-write/consistency semantics.

### Telegram cancellation

- только exact original charge ID из защищённого локального хранилища;
- один durable step и одна operation_id;
- перед вызовом durable state переводится в running/unknown-capable;
- положительный однозначный ответ сохраняется как confirmed;
- definite rejection сохраняется с классификацией ошибки;
- timeout, connection reset, process crash после отправки запроса — unknown;
- для unknown выполняется только авторитетная read-only reconciliation, если Telegram предоставляет достаточное доказательство состояния;
- если достоверно определить исход невозможно, operation остаётся needs_review;
- никогда не переключаться на более новую подписку пользователя.

### Уведомления пользователю

Отправка сообщения — отдельный delivery step. Она не меняет бизнес-состояние операции. Telegram send timeout может дать дублирующее уведомление, поэтому текст должен быть безопасен к повтору. Повторное уведомление не запускает cleanup повторно.

## 8. Классификация ошибок и retry policy

| Класс | Пример | Действие |
|---|---|---|
| definite_transient_before_side_effect | DB недоступна до claim; локальная ошибка до внешнего вызова | retry с backoff |
| definite_transient_after_idempotent_read | ledger read timeout, read-only status check | retry read |
| external_outcome_unknown | Telegram timeout после отправки; ledger append timeout | reconciliation, не слепой retry |
| permanent_validation | fingerprint mismatch, wrong generation, invalid state | fail closed / needs_review |
| integrity_failure | receipt mismatch, sequence gap, corrupted event | needs_review; startup blocked при необходимости |
| schema_not_ready | migration/contract gate не пройден | startup blocked |
| authorization_failure | нет доступа к ledger/Telegram | остановить шаг, alert |
| rate_limited | явный 429 с retry_after | retry не ранее retry_after, с jitter |
| operator_decision_required | ambiguous legacy mapping, неразрешимый Telegram outcome | needs_review |

Для безопасных retry:
- exponential backoff с bounded jitter;
- next_attempt_at хранится в UTC;
- лимит попыток не переводит unknown outcome в terminal failure;
- после operational threshold операция переводится в needs_review, close fence остаётся;
- Retry-After уважается;
- нет tight loop и повторов при каждом polling update;
- retry policy версионируется и наблюдаема.

Начальные параметры backoff, максимальные интервалы и SLO требуют согласования после выбора провайдера и нагрузки.

## 9. Recovery worker и startup protocol

Recovery worker:
1. Берёт ограниченную порцию due operations.
2. Claim-ит каждую операцию с fencing lease.
3. Перечитывает актуальное состояние generation и operation.
4. Определяет следующий шаг только из durable state, не из памяти процесса.
5. Выполняет один ограниченный шаг.
6. Записывает результат под тем же fencing token.
7. Освобождает lease/назначает next_attempt_at.
8. Переходит к следующей операции; одна проблемная запись не блокирует всю очередь.

Worker не держит транзакцию между шагами. Каждый шаг ограничен по времени и объёму. Cleanup batch имеет собственный checkpoint и идемпотентен.

Startup до polling и пользовательских writers:
- проверить schema readiness и версию миграций;
- проверить доступность operation journal;
- проверить конфигурацию ledger и доступность нужных key versions;
- проверить checkpoint/sequence и integrity;
- выполнить обязательный restore replay;
- обнаружить просроченные leases и операции unknown;
- не выполнять автоматически неоднозначные внешние действия;
- разрешить polling/workers только после Go gate.

Если операция требует ручной сверки, приложение может быть запущено только в режиме, исключающем опасные операции и соответствующем утверждённой readiness policy. Если ledger integrity или restore replay не подтверждены — полный startup blocked.

## 10. Operator review queue

Команда/панель оператора (конкретный интерфейс выбирается отдельно) должна показывать только безопасные поля:
- operation short reference;
- тип и безопасное состояние;
- возраст операции и последней попытки;
- текущий step;
- error/review code;
- retry eligibility;
- требуемое действие и допустимые доказательства.

Запрещено показывать без отдельного защищённого доступа Telegram user ID, exact charge ID, invoice payload, финансовые ответы, AI prompts, токены, connection strings и секреты.

Разрешённые действия:
- повторить безопасный idempotent read;
- подтвердить результат на основании авторитетного внешнего evidence;
- разрешить продолжение той же operation_id;
- пометить подтверждённую постоянную ошибку;
- эскалировать provider/key/integrity incident.

Запрещено:
- вручную выставить completed без postconditions;
- создать новую operation вместо восстановления старой;
- повторить Telegram cancellation при unknown outcome без доказательства;
- менять generation_id или request_fingerprint;
- удалять payment journal ради завершения операции;
- снимать close fence вручную без утверждённой процедуры.

Каждое операторское действие — audit event с actor, timestamp, reason code, prior state и resulting state. Секреты и чувствительные данные в audit payload не включать.

## 11. Метрики и alerts

Минимальные метрики без user identifiers:
- generation_operations_total{type,state};
- generation_operation_oldest_pending_seconds{type};
- generation_operation_step_attempts_total{step,outcome};
- generation_operation_lease_expired_total{step};
- generation_operation_unknown_total{step};
- generation_operation_needs_review_total{reason_code};
- generation_ledger_append_latency_seconds;
- generation_ledger_receipt_verification_failures_total;
- generation_cleanup_rows_total{table_group};
- generation_cleanup_residual_rows_total{table_group};
- generation_restore_replay_lag;
- generation_startup_gate_status{gate}.

Alerts:
- integrity failure или sequence gap — critical;
- ledger/key unavailable при обязательном startup gate — critical;
- operation в unknown/needs_review дольше утверждённого SLO — alert;
- lease repeatedly expiring — alert;
- cleanup residual rows после завершения — critical;
- рост oldest pending — warning/critical по SLO;
- повторные Telegram unknown outcomes — alert, без автоматического retry.

Не использовать Telegram ID, operation UUID, generation UUID или charge ID в metric labels. Для расследования применять ограниченный доступ к structured logs с correlation ID.

## 12. Acceptance criteria и тестовая матрица

Одинаковый behavioral contract для SQLite и PostgreSQL.

### Concurrency / leases
1. Два worker одновременно claim-ят один step — только один получает действующий lease.
2. Lease истёк, новый worker claim-нул step — старый fencing token не может завершить его.
3. Heartbeat старого lease не продлевает новый lease.
4. Два close запроса одного generation возвращают одну operation либо безопасный conflict.
5. Два разных operation_id не могут закрывать один generation параллельно.
6. DB transaction не открыта во время fake/real network call.

### Crash/recovery
7. Crash до prepare commit — нет внешнего вызова.
8. Crash после prepare — recovery продолжает ту же operation.
9. Crash после отправки Telegram request до сохранения ответа — unknown, не повторять cancellation.
10. Telegram confirmed, crash до local sync — точная sync повторяется, Telegram не вызывается.
11. Local sync complete, crash до ledger append — append использует прежний event ID.
12. Ledger append committed, receipt lost — get/verify, без нового event ID.
13. Receipt confirmed, cleanup crash — повторяется точный batch по generation.
14. Cleanup committed, finalize status lost — postconditions проверяются, затем finalize.
15. User notification failed — operation остаётся completed, notification retry отделён.

### Data isolation / correctness
16. Cleanup не удаляет строки нового generation того же user.
17. Старый worker/AI settlement не записывает в новое generation.
18. Payment rows не удаляются общим product cleanup.
19. Подтверждённая отмена exact chain не меняет более новую chain.
20. paid access сохраняется до исходной expiry.
21. Replay не вызывает Telegram cancellation и не активирует entitlement.
22. Unknown legacy mapping не угадывается, а переводится в quarantine/review.

### Operations
23. Sequence gap/key version mismatch блокирует startup.
24. Одна повреждённая operation не блокирует обработку независимых безопасных операций.
25. Retry-After и backoff соблюдаются; нет tight loop.
26. Никакой unknown outcome не становится retryable только из-за истечения lease.
27. Operator action без допустимого evidence отклоняется.
28. Метрики не содержат user/charge identifiers.

Тесты должны проверять конечное состояние всех связанных таблиц, число внешних вызовов, idempotency key, fencing token и содержимое безопасного audit trail. Нужны fault injection на реальных границах commit/network/commit, не только mock возвратов.

## 13. Порядок реализации

1. Утвердить operation state machine, operation/step schema и единый lock order.
2. Реализовать чистые типы, error classification и canonical fingerprint.
3. Реализовать SQLite/PostgreSQL operation journal и lease repository.
4. Реализовать contract tests и fault injection в разрешённое окно.
5. Реализовать provider-independent Coordinator на fake ledger/Telegram adapters.
6. Реализовать внешний ledger adapter после выбора провайдера и key management.
7. Реализовать Telegram cancellation reconciliation только после подтверждения поддерживаемого авторитетного механизма.
8. Подключить cleanup batch к GenerationRepository и полному callsite inventory.
9. Подключить recovery worker и startup readiness gates.
10. Провести restore/replay tests, concurrency tests и end-to-end regression.
11. Провести security/privacy review и утвердить retention.
12. Только после acceptance и отдельного разрешения подключать runtime handlers/production.

## 14. Открытые решения

- Физическая схема operation/step journal и UUID representation.
- Точная модель DB lease/locking с учётом синхронного/асинхронного runtime.
- Внешний ledger provider, consistency guarantees, регион, цена и SLA.
- HMAC/encryption key ownership, rotation и recovery.
- Авторитетный Telegram read-only механизм для проверки cancellation после timeout.
- Retention локального operation journal и operator audit.
- SLO, retry ceilings, backoff caps и алертинг.
- Допустимый degraded startup mode при needs_review.
- Политика повторного consent и нового generation после revoke/delete.

До закрытия этих решений нельзя подменять неизвестные гарантии предположениями в runtime-коде.

## 15. Ограничения текущего этапа

Этот документ — контракт проектирования, не реализация. Он не создаёт таблицы, ключи, ledger provider, workers или Telegram API calls. Он не разрешает production migrations, destructive operations, изменение окружения, deployment или принятие платежей. До разрешённого окна не запускать runtime tests и GitHub Actions. Все функции продукта сохраняются в согласованном объёме.

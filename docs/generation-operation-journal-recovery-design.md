# G5 — Durable operation journal and recovery protocol

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: design-only; DDL, runtime workers и внешние adapters не создавались.

Связанные документы:
- `docs/generation-operation-coordinator-contract.md`
- `docs/generation-coordinator-design.md`
- `docs/generation-postgres-adapter-design.md`
- `docs/generation-sqlite-adapter-design.md`
- `docs/generation-close-saga.md`
- `docs/generation-transaction-concurrency-audit.md`
- `docs/backup-restore-runbook.md`
- `docs/startup-readiness.md`

## 1. Задача G5

G5 уточняет durable журнал операций, журнал шагов, lease/fencing, очередь уведомлений и восстановление после crash. Это не реализация и не разрешение на создание таблиц.

Цель: после любого падения процесса следующий запуск определяет дальнейшее действие только по зафиксированному состоянию БД и подтверждённым внешним evidence. Нельзя полагаться на локальную память, FSM, in-flight coroutine или предположение «запрос, вероятно, не дошёл».

## 2. Сущности и владение

Минимальный набор логических сущностей:

1. `generation_operations` — неизменяемая идентичность операции и её текущее агрегированное состояние.
2. `generation_operation_steps` — один durable record на каждый шаг операции.
3. `generation_operation_audit` — append-only журнал операторских и системных решений с минимальными безопасными полями.
4. `generation_notification_outbox` — независимая доставка пользовательских уведомлений после бизнес-завершения.
5. `generation_recovery_checkpoints` — только если batch cleanup/replay не может хранить checkpoint непосредственно в step record; не создавать дублирующий источник истины.

Операция/шаги принадлежат Generation Foundation. Платёжный журнал остаётся в payment bounded context. Deletion ledger — независимый внешний источник подтверждённых событий. Notification outbox не является источником истины о закрытии поколения.

## 3. Immutable operation identity

Обязательные неизменяемые поля:
- operation_id UUID;
- user_id (локально, доступ строго ограничен);
- generation_id UUID;
- generation_no;
- operation_type;
- request_fingerprint SHA-256;
- procedure_version;
- created_at UTC.

Изменяемые поля:
- state;
- row_version;
- current_step;
- next_attempt_at;
- attempt_count;
- last_safe_error_code;
- completed_at;
- reviewed_at / reviewed_by (если ручное решение разрешено).

Запрещено обновлять immutable identity при retry, восстановлении, backfill или операторском вмешательстве. Повтор operation_id с тем же fingerprint возвращает существующую операцию; с другим fingerprint — conflict и audit event.

Fingerprint строится из canonical JSON с фиксированным порядком ключей, UTF-8, однозначным форматом UUID/time/enums и запретом float/произвольных объектов. В fingerprint не включать финансовые ответы, свободный текст, Telegram charge ID, invoice payload, токены или секреты. Изменение procedure_version не переписывает старую операцию: recovery продолжает её по совместимой процедуре или переводит в needs_review.

## 4. Durable step record

Обязательные поля:
- step_id UUID;
- operation_id UUID;
- step_name из versioned allowlist;
- step_state;
- idempotency_key;
- side_effect_class: local_transaction / external_idempotent / external_non_idempotent / read_only;
- attempt_count;
- lease_owner opaque worker instance ID;
- lease_token UUID;
- fencing_version BIGINT;
- lease_until UTC;
- started_at / last_attempt_at / completed_at;
- outcome_class;
- safe_result_code;
- retry_after UTC;
- row_version.

Ограничения:
- UNIQUE(operation_id, step_name);
- UNIQUE(idempotency_key);
- FK operation_id → generation_operations;
- step_name принадлежит allowlist конкретной procedure_version;
- fencing_version строго возрастает при каждом claim;
- lease_token меняется при каждом новом claim;
- result/complete допускается только при точном operation_id + step_id + lease_token + fencing_version;
- immutable step identity (operation_id, step_name, idempotency_key, side_effect_class) не меняется.

Не сохранять в общем журнале charge ID, invoice payload, provider request body, финансовые ответы, AI prompts, access tokens или connection strings. Для защищённого payment action допустима только opaque reference, если отдельная политика хранения это разрешит.

## 5. Step state machine

Разрешённые переходы:

| From | To | Условие |
|---|---|---|
| pending | claimed | due, операция допускает этот шаг |
| retryable_failure | claimed | наступил retry_after, доказано отсутствие side effect либо шаг безопасно идемпотентен |
| claimed | running | claim token всё ещё актуален; перед внешним side effect durable intent committed |
| running | succeeded | есть подтверждённый результат шага |
| running | retryable_failure | доказано, что side effect не начинался/не состоялся |
| running | unknown | side effect мог состояться, но подтверждения нет |
| unknown | succeeded | reconciliation нашла авторитетное точное подтверждение |
| unknown | retryable_failure | reconciliation доказала, что side effect не состоялся и повтор безопасен |
| unknown | needs_review | исход невозможно определить автоматически |
| any nonterminal | needs_review | integrity/policy/operator gate |
| needs_review | pending/claimed | только после конкретного допустимого evidence и audit trail |

Запрещено:
- unknown → running без reconciliation;
- просроченный lease автоматически превращать в retryable_failure для external side effect;
- менять succeeded на failed;
- переиспользовать старый lease token;
- считать timeout доказательством отсутствия side effect.

Состояния terminal для step: succeeded и skipped. needs_review — остановка автоматического продвижения, но не успех.

## 6. Claim algorithm и fencing

Каждый claim — короткая write transaction, без сети:

1. Выбрать ограниченную порцию due candidates с детерминированным порядком.
2. Заблокировать одну операцию и один шаг в согласованном lock order.
3. Проверить operation state, generation state, dependency steps, next_attempt_at и допустимость side_effect_class.
4. Если lease действующий — пропустить.
5. Если lease истёк:
   - local_transaction/read_only: reclaim после проверки commit/checkpoint;
   - external_idempotent: только по прежнему idempotency_key и документированной гарантии провайдера;
   - external_non_idempotent: перевести в unknown/reconciliation, не выполнять side effect повторно.
6. Увеличить fencing_version, создать новый lease_token, назначить lease_until и owner.
7. Увеличить attempt_count и сохранить claimed state.
8. Commit.
9. Выполнить один шаг вне транзакции.
10. Завершить шаг отдельной короткой транзакцией с точным fencing predicate.

Старый worker после истечения lease не может завершить шаг, даже если его coroutine продолжила работу. Внешний side effect, уже отправленный старым worker, всё равно требует reconciliation: fencing защищает локальную запись, но не отменяет внешний вызов.

Для PostgreSQL — row locks/условный UPDATE; для SQLite — единый BEGIN IMMEDIATE. Семантика одна и та же. Нельзя держать транзакцию открытой во время Telegram/ledger/AI/network calls.

## 7. Dependency graph и продвижение операции

Каждая `procedure_version` задаёт упорядоченный граф шагов. Пример privacy_revoke:
1. prepare_close_and_create_intent;
2. invalidate_local_drafts;
3. append_deletion_event;
4. verify_ledger_receipt;
5. cleanup_product_batch (повторяемый batch с cursor/checkpoint);
6. verify_product_postconditions;
7. finalize_generation;
8. enqueue_user_notification.

Пример account_delete дополнительно включает inspect_exact_subscription, telegram_cancel_exact_subscription, reconcile_telegram_cancellation и sync_exact_subscription_chain до ledger/cleanup, как установлено close saga.

Worker не выводит следующий шаг по номеру попытки или порядку строк в таблице. Он читает versioned graph и проверяет, что все dependencies имеют подтверждённый terminal outcome. Пропущенный шаг требует явного policy result (например, not_required), а не отсутствующей строки.

Одна операция продвигается ограниченно: максимум один side-effect step за один claim. Read-only reconciliation может иметь собственный bounded loop, но с лимитом страниц/времени и persisted cursor.

## 8. Batch cleanup и checkpoints

Cleanup обязан быть:
- generation-scoped;
- deterministic;
- bounded по количеству строк/времени;
- повторяемым;
- изолированным от payment tables;
- атомарным внутри каждого batch.

Варианты:
- Если весь cleanup помещается в одну транзакцию и блокировки/объём приемлемы — один transaction step.
- Если cleanup большой — каждый batch имеет устойчивый cursor и batch sequence. Batch delete и checkpoint commit должны происходить в одной транзакции. Повтор после crash не пропускает строки.
- Cursor не должен быть user-provided; допустим стабильный primary-key cursor или таблица batch markers.
- Нельзя использовать OFFSET для изменяющегося набора.
- Финальный postcondition — отдельный шаг после всех batch commits, который проверяет нулевые остатки по утверждённому inventory и отсутствие активных worker/AI/reminder leases для generation.

Если неизвестно, все ли таблицы включены в inventory, cleanup запрещён.

## 9. Notification outbox

Бизнес-операция завершается независимо от доставки Telegram-сообщения.

При finalize:
- в одной транзакции generation → CLOSED, operation → COMPLETED и запись notification outbox с unique key `(operation_id, notification_kind)`;
- сообщение формируется из безопасного шаблона и подтверждённых итоговых полей;
- outbox worker отправляет сообщение вне транзакции;
- после подтверждённого send помечает delivered;
- timeout после отправки = delivery_unknown; повтор может дать duplicate, поэтому сообщение должно быть безопасным к повтору;
- повторная доставка не запускает cleanup/Telegram cancellation/ledger append.

Нельзя хранить в outbox чувствительные подробности удаления; только recipient reference и минимальный template key/approved variables. Retention и необходимость хранения Telegram user ID должны быть отдельно утверждены. Outbox не должен создавать generation consent или активировать новую generation.

## 10. Recovery matrix по crash windows

| Crash window | Recovery action |
|---|---|
| до prepare commit | операции нет; начать только по повторному подтверждённому запросу |
| commit состоялся, ответ handler потерян | найти exact operation_id/fingerprint; не создавать новую |
| claim commit, worker не начал шаг | reclaim после истечения lease по side_effect_class |
| running local transaction, process crash | DB rollback/commit определяется БД; перечитать постусловия |
| Telegram request отправлен, ответ потерян | unknown; авторитетная read-only reconciliation; не повторять cancel |
| ledger append committed, receipt потерян | get exact event_id и verify; тот же idempotency key |
| cleanup batch commit, checkpoint commit не случился | невозможно при атомарном batch+checkpoint; если наблюдается — integrity incident |
| cleanup commit, finalize не выполнен | повторить postcondition verification и finalize, не повторять внешние шаги |
| finalize commit, handler ответ потерян | вернуть persisted COMPLETED status |
| notification send timeout | delivery_unknown; безопасная повторная доставка по отдельной policy |
| worker lease истёк, старый worker продолжил работу | fencing rejects stale local completion; side effect reconciled separately |
| backup restore предшествует deletion | до запуска workers replay external deletion ledger/tombstones, затем verify |

## 11. Startup and recovery gate

До polling, handlers и любых writers:
1. проверить версию схемы и operation journal;
2. проверить наличие всех обязательных индексов/constraints;
3. проверить доступность ключей/ledger provider, если они обязательны для незавершённых операций;
4. выполнить deletion-ledger restore replay до допуска product reads/writes;
5. классифицировать просроченные leases и unknown steps;
6. загрузить ограниченную очередь due operations;
7. блокировать автоматические внешние side effects, если их outcome неизвестен;
8. разрешить безопасные read-only health/status endpoints отдельно от product operations.

Не всякая needs_review блокирует весь сервис: независимая безопасная операция может продолжаться, если startup policy доказывает изоляцию. Но integrity failure, unknown deletion replay, missing key version или возможность resurrect deleted data — global No-Go.

## 12. Audit trail and operator review

Операторское действие фиксирует:
- audit_event_id;
- operation_id/step_id;
- actor opaque ID;
- action code;
- prior/resulting state;
- evidence reference (opaque);
- reason code;
- timestamp UTC.

Audit trail append-only на уровне API; DB privileges должны запрещать обычному worker произвольное переписывание исторических событий. Не записывать содержимое evidence, secrets, charge IDs или финансовые данные.

Review actions требуют allowlist и preconditions. Нельзя вручную выставить completed, менять immutable fingerprint, менять generation_id, создавать новый event ID для старого шага или снимать close fence без утверждённого доказательства.

## 13. Metrics and alerting

Минимальные агрегированные метрики:
- operations by state/type;
- oldest due operation age;
- steps by state/side_effect_class;
- expired leases count;
- unknown external outcomes count/age;
- retries and retry exhaustion;
- cleanup batches remaining;
- notification delivery pending/unknown;
- startup replay duration/status;
- integrity/schema gate status.

Не использовать user_id, generation_id, operation_id, charge ID, payload или prompt как metric labels. Логи — только correlation reference с ограниченным доступом и редактированием.

Пороги алертов, SLO, retry caps, retention и on-call procedure требуют отдельного решения после выбора инфраструктуры.

## 14. Required tests (не запускались)

1. Immutable operation identity and fingerprint mismatch.
2. Unique operation/step and idempotency keys.
3. Step transition matrix rejects forbidden transitions.
4. Two workers claim one due step — exactly one lease wins.
5. Expired local lease reclaim.
6. Expired external non-idempotent lease becomes unknown, never replays.
7. Stale fencing token cannot finish step.
8. Heartbeat requires exact token/version and cannot revive expired lease.
9. Dependency graph blocks out-of-order steps.
10. Unknown → succeeded only with exact reconciliation evidence.
11. Cleanup batch and cursor checkpoint atomicity.
12. Re-running committed cleanup batch is idempotent.
13. Missing inventory table blocks cleanup.
14. Outbox uniqueness per operation/kind.
15. Send timeout is delivery_unknown and never re-runs business operation.
16. Operation completion and outbox insert are atomic.
17. Restore replay runs before workers/polling.
18. One needs_review operation does not corrupt independent operation.
19. Integrity/key/sequence mismatch blocks required startup mode.
20. SQLite/PostgreSQL contract parity.
21. PostgreSQL real concurrent claim test with independent connections.
22. Crash injection at every DB/network/DB boundary.
23. Audit events append-only and redacted.
24. Metrics contain no user or payment identifiers.

Fake DBs are insufficient for row-lock/lease race proofs. Real backend tests are required in an isolated test environment and only in the permitted test window.

## 15. Open decisions and gates

- Actual DB driver sync/async mode and worker execution model.
- Operation/step/audit/outbox retention and legal purpose.
- Provider idempotency/read-after-write guarantees.
- Authoritative Telegram cancellation reconciliation.
- Lease duration, heartbeat, retry caps, backoff and SLO.
- External deletion ledger provider, key rotation and restore access.
- Exact cleanup inventory and generation-scoped query coverage.
- Whether user notification outbox may retain Telegram recipient reference and for how long.
- Backup restore ordering and operational ownership.

До решения этих пунктов нельзя создавать production schema, запускать внешние операции или подключать worker к production.

## 16. Verified status

G5 document only. No `generation_operation_journal.py`, adapters, SQL migrations, recovery worker, outbox, provider credentials or DB connections were created. No runtime tests/Actions run. Production, Infrlo and Neon were not changed.

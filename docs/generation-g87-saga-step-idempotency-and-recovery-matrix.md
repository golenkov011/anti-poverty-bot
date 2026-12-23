# G87 — Матрица Saga-шагов, идемпотентности и восстановления

**Статус:** STATIC DESIGN / RECOVERY MATRIX  
**Дата:** 2026-12-23  
**Ветка:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Основа:** G86, G41–G44, G34, GenerationOperationCoordinator contract, ExternalOperation domain model/repository protocol.  
**Ограничения:** документирование и статическое сопоставление; runtime-код, схемы, БД, тесты, Actions, Telegram, AI provider, Neon, Infrlo, production и PR workflow не запускались/не менялись.

## 1. Назначение

G87 превращает обнаруженные в G86 разрывы транзакций в конкретную матрицу шагов: что должно быть сохранено до внешнего вызова, какой идентификатор остаётся неизменным при повторе, что считать неопределённым исходом, когда допустим retry и какие postconditions обязательны.

G87 не является разрешением на реализацию или destructive operations. D-01–D-10 и G34 остаются отдельными owner gates.

## 2. Базовые правила восстановления

1. **Один логический процесс — один стабильный operation_id.** Все повторные попытки продолжают ту же операцию, не создавая новую.
2. **Один шаг — стабильный step_id/idempotency_key.** Повтор не меняет предмет операции, charge/request/occurrence reference или canonical fingerprint.
3. **Сначала durable intent, потом внешний side effect.** Для сетевого действия состояние намерения фиксируется в БД до вызова Telegram/провайдера.
4. **Сеть выполняется вне DB transaction.** До и после неё — короткие транзакции claim/finish/reconcile.
5. **Timeout не равен failure.** Если внешний эффект мог состояться, результат UNKNOWN, а не retryable_failure.
6. **UNKNOWN не reclaim-ится автоматически.** Сначала требуется авторитетное доказательство SUCCEEDED или доказательство безопасного RETRYABLE_FAILURE.
7. **Lease expiry не отменяет side effect.** Истечение lease для CLAIMED/RUNNING переводит запись в UNKNOWN, не в очередь автоматического повтора.
8. **Каждый write защищён fencing.** Завершение шага требует совпадения operation_id + lease_token + fencing_version + ожидаемого статуса.
9. **Business completion не зависит от уведомления.** Ошибка отправки сообщения пользователю не запускает повторно удаление, отмену или возврат.
10. **Минимизация данных.** В журналах — opaque IDs, безопасные коды и хешированные ссылки; без финансового профиля, prompt/answer, токенов, секретов и лишних Telegram данных.

## 3. Состояния внешней операции

В текущем pure domain model `external_operation.py` определены:
- PREPARED — durable intent создан;
- CLAIMED — worker получил lease;
- RUNNING — внешний шаг начат;
- SUCCEEDED — эффект подтверждён;
- RETRYABLE_FAILURE — доказано, что шаг можно безопасно повторить;
- UNKNOWN — эффект мог произойти, исход не установлен;
- NEEDS_REVIEW — нужна ручная/специальная проверка;
- CANCELLED — операция отменена до начала внешнего эффекта.

Переходы модели не допускают автоматический claim из UNKNOWN. UNKNOWN/NEEDS_REVIEW можно разрешить только через reconciliation с verified evidence и точной fencing version. Истёкший lease CLAIMED/RUNNING превращается в UNKNOWN. Это поведение относится к pure модели; persistence adapter и интеграция с production handlers пока отсутствуют.

## 4. Сводная матрица Saga

| Saga | Шаги до внешнего действия | Внешний шаг | Локальная фиксация после | UNKNOWN/recovery | Конечные проверки |
|---|---|---|---|---|---|
| Privacy revoke | close intent + generation fence; invalidate drafts | deletion-ledger append | receipt verify; generation cleanup; close complete | exact get_event/receipt, тот же event_id; без нового append ID | consent invalid, product rows закрытого generation недоступны, leases закрыты |
| Account delete | close intent; exact subscription read; persist cancellation step | Telegram auto-renew cancellation, только если требуется | exact subscription/chain sync; ledger append/receipt; cleanup | проверить Telegram cancellation; затем продолжить локальный sync/ledger/cleanup без повтора подтверждённого Telegram шага | product cleanup, payment history retained, chain auto-renew state exact, ledger receipt |
| User subscription cancellation | persist exact charge-scoped cancellation intent | Telegram cancellation | sync exact local subscription + chain | read-only authoritative status check; no blind second cancellation | only exact chain disabled; paid expiry preserved |
| Stars refund | persist refund intent/refund_pending; exact payment/user check | Telegram refund request | mark refunded + review/inbox + subscription/chain reconciliation | inspect Telegram Stars history; if confirmed finalize locally, otherwise remain unknown/pending | exact charge refunded once; newer paid entitlement preserved |
| AI request | immutable context + consent/entitlement; quota reservation + global budget reserve; external operation intent | AI provider request | settle usage/cost or UNKNOWN; final delivery authorization; Telegram send | provider evidence by stable request correlation; no blind provider retry; delivery receipt/reconcile | user quota + global spend consistent; no response after close/revoke |
| Reminder delivery | create/claim exact occurrence + generation/consent/entitlement fence | Telegram send | durable delivery receipt; advance exact occurrence | send timeout → UNKNOWN; dedupe/read evidence if available; otherwise review/policy-controlled duplicate risk | no stale generation delivery; no accidental skipped recurrence |
| Premium post-payment plan expansion | payment activation commit + durable post-activation job | No external provider required; product task creation | exact plan expansion receipt + job completion | retry same expansion operation_id; no duplicate tasks | subscription active and all promised plan checkpoints exist |

## 5. Подробные процедуры

### 5.1 Privacy revoke

| № | Step | Durable precondition | Safe retry? | UNKNOWN handling |
|---|---|---|---|---|
| 1 | prepare_close | current generation ACTIVE; primary consent state valid; operation fingerprint exact | Idempotent only for same operation_id/fingerprint | DB commit unknown → read exact operation by ID |
| 2 | invalidate_drafts | generation is CLOSING | Yes, scoped to exact generation | Local idempotent read/write reconciliation |
| 3 | append_deletion_event | stable event_id derived from operation_id; canonical payload fixed | Only same event_id and same payload if ledger guarantees idempotent append | get_event + receipt/checkpoint; do not generate new event ID |
| 4 | verify_receipt | exact subject/generation/operation/procedure version | Read-only retry | Remain ledger_pending/needs_review |
| 5 | cleanup_batches | verified receipt; ownership manifest approved; batch checkpoint | Yes, exact generation and deterministic batches | Read checkpoint and verify row counts before continuing |
| 6 | postconditions | cleanup checkpoint complete | Read-only retry | Keep generation closed |
| 7 | finalize | all mandatory evidence present | Same operation_id only | Re-read aggregate state, never infer from absence of progress |
| 8 | notify | operation completed | Safe content retry; no business replay | delivery_unknown; operation remains completed |

**Hard rule:** revoke cannot reopen generation or silently transfer consent to a new generation.

### 5.2 Account deletion

| № | Step | Durable precondition | Safe retry? | UNKNOWN handling |
|---|---|---|---|---|
| 1 | prepare_close | exact generation and operation fingerprint | Same operation only | read operation state |
| 2 | inspect_subscription | payment scope lock/read; exact current subscription | Read-only retry | DB unavailable ≠ no subscription |
| 3 | telegram_cancel | exact original charge ID, operation step persisted before call | No blind retry | authoritative Telegram read; else NEEDS_REVIEW |
| 4 | sync_subscription | Telegram cancellation confirmed; exact charge and chain match | Yes, exact CAS/rowcount | reread local projection; Telegram is not called again |
| 5 | ledger_append | stable event_id and verified cancellation evidence | Same idempotency key only | exact ledger read/receipt |
| 6 | cleanup | ledger receipt verified | Deterministic batches | resume from durable checkpoint |
| 7 | finalize | payment audit retained, product cleanup complete | Same operation only | operator review if any invariant differs |
| 8 | notify | completed postconditions | Delivery retry only | notification state separate |

**Payment rule:** deletion does not erase confirmed payment history. Turning off auto-renew does not mean already-paid access should be silently shortened; the product/legal policy for paid access must be explicitly approved.

### 5.3 Subscription cancellation

1. Read exact active subscription and original Telegram charge reference.
2. Create durable PAYMENT operation with stable operation_id, exact charge reference hash and fingerprint.
3. Claim lease and persist RUNNING.
4. Commit/close DB transaction.
5. Call Telegram cancellation.
6. On definite confirmation, persist SUCCEEDED evidence.
7. In a separate payment UoW, update only the exact subscription and matching chain, requiring exact rowcount.
8. If step 7 fails, retry only local sync; do not call Telegram again.
9. If Telegram outcome is uncertain, set UNKNOWN and reconcile from authoritative state; if unavailable, NEEDS_REVIEW.
10. Preserve expires_at/paid access.

A new operation must not be created simply because the user repeated the command while the original is unresolved.

### 5.4 Stars refund

1. Verify charge_id, user_id, payload, currency, amount and payment status.
2. If the refund affects an auto-renewing subscription, create/link a cancellation sub-step with its own exact original charge reference.
3. Persist refund intent/refund_pending before Telegram refund.
4. Call Telegram outside transaction.
5. If response confirms refund, finalize local refund ledger in one UoW.
6. If response is timeout/uncertain, query Telegram transaction history.
7. If history confirms refund, finalize locally without another refund request.
8. If history proves no refund was made and Telegram's semantics guarantee retry safety, move to RETRYABLE_FAILURE.
9. If proof is unavailable/conflicting, remain UNKNOWN/NEEDS_REVIEW.
10. A refund for an older payment must not revoke a later subscription.

Cancellation and refund should be linked by parent operation_id so that “auto-renew cancelled, refund not started” is visible and recoverable rather than appearing as unrelated operations.

### 5.5 AI request

1. Capture immutable UserDataContext once after verifying primary consent and active generation.
2. Verify AI consent, paid entitlement and request quota in the same lifecycle-fenced reservation transaction.
3. Reserve user quota and global provider budget as separate accounting facts, linked by stable operation_id.
4. Create external operation intent before provider call; persist route/model/pricing version and safe request fingerprint.
5. Claim exact lease; persist RUNNING; close DB transaction.
6. Call provider with stable provider-supported idempotency/correlation reference where supported.
7. On definite success, settle actual tokens/cost and release/move unused reservation in one accounting UoW.
8. On definite no-charge failure, release reservation exactly once.
9. On timeout/unknown provider outcome, preserve conservative exposure as UNKNOWN; no automatic second provider call.
10. Before Telegram delivery, revalidate same generation, primary consent, AI consent, entitlement and delivery authorization.
11. Send outside transaction; record delivery result separately.
12. If generation/consent/entitlement fence fails, do not deliver; keep provider cost settled and mark delivery blocked.

If provider does not support idempotency/correlation, stable local request identity is still required, but it does not create exactly-once provider execution. Budget and exposure must remain conservative.

### 5.6 Reminder delivery

1. Materialize a deterministic reminder occurrence ID from owner, source reminder/task and scheduled occurrence.
2. Claim occurrence with lease/fencing and immutable UserDataContext.
3. Re-check generation state, primary consent, active entitlement, reminder settings and task state under the delivery fence.
4. Commit authorization; close transaction.
5. Send Telegram message.
6. Persist SUCCEEDED receipt only with a confirmed response.
7. On definite failure before send, retry with bounded backoff.
8. On timeout/crash after request may have been accepted, mark UNKNOWN. Do not silently advance or blindly repeat.
9. Advance recurrence only for the exact occurrence/lease, and only after policy-approved outcome.
10. If generation closed or consent revoked, cancel pending occurrences for that exact generation.

Telegram message delivery may not offer a universal idempotency key; exactly-once delivery must not be promised. The design must choose and document a bounded at-most-once/at-least-once trade-off for uncertain sends.

### 5.7 Premium post-activation work

Payment activation must not be rolled back because product plan expansion failed. After payment commit, enqueue a durable job keyed by the exact charge_id + operation_id. The expansion must have a stable plan_id/task identity or a durable receipt so retries cannot duplicate 90-day checkpoints. Job failure is visible as a fulfillment issue, not as payment failure.

## 6. Retry and reconciliation decision table

| Evidence | Target state | Automatic action |
|---|---|---|
| Failure occurred before external call and step is still PREPARED/CLAIMED | RETRYABLE_FAILURE | Retry after backoff |
| Explicit provider/Telegram response proves no side effect occurred | RETRYABLE_FAILURE | Retry only if policy permits |
| Explicit success response and exact local evidence persisted | SUCCEEDED | Continue next step |
| Timeout after request may have left process | UNKNOWN | Reconcile only |
| Worker lease expired while CLAIMED/RUNNING | UNKNOWN | Reconcile only |
| Authoritative history proves effect succeeded | SUCCEEDED | Continue local sync |
| Authoritative history proves no effect, with consistency guarantees | RETRYABLE_FAILURE | Retry same operation/step key |
| Conflicting identifiers, amount, generation, fingerprint or receipt | NEEDS_REVIEW | Stop and require operator |
| Evidence source unavailable or consistency unknown | UNKNOWN / NEEDS_REVIEW | Keep access fence; no blind retry |
| Notification failed after business operation completed | Business SUCCEEDED; notification pending/unknown | Retry notification only |

## 7. Required invariants per repository/UoW

### External operation repository
- Insert operation and creation audit in one UoW.
- Claim operation + persist lease + audit atomically.
- Transition requires exact expected status, lease_token and fencing_version.
- Expire lease to UNKNOWN, never auto-reclaim unknown.
- Reconcile only with evidence reference and expected fencing version.
- Append-only audit; duplicate event ID with different content conflicts.
- Due scan bounded and excludes UNKNOWN/NEEDS_REVIEW.
- No DDL or implicit schema migration in repository.

### Lifecycle operation repository
- One unresolved close operation per exact generation.
- Generation ACTIVE → CLOSING and durable operation intent in one transaction.
- Operation step updates and audit are atomic.
- Close cleanup and ledger receipt have explicit durable checkpoints.
- New generation is not opened until previous close operation is complete and new explicit consent is captured.

### Payment repository
- Payment lock independent of product generation lock.
- PAYMENT operations carry user_id/exact charge reference, never generation_id by default.
- Activation, subscription projection and chain changes remain one UoW.
- Refund finalization updates exact payment/review/inbox/subscription/chain state atomically.
- No product deletion cascades into confirmed payment history.

### Product repository
- All product queries/writes use immutable UserDataContext.
- Task, schedule event and reminder local writes remain one UoW.
- Every final data-bearing delivery checks current generation and consent.

## 8. Required fault-injection cases

**Lifecycle / deletion**
1. crash before prepare commit;
2. crash after prepare commit but before first step;
3. revoke concurrent with diagnostic finalization;
4. account delete after Telegram cancellation but before local sync;
5. account delete after local sync but before ledger append;
6. ledger append committed but receipt response lost;
7. cleanup crashes after each batch;
8. restore from backup predating deletion;
9. duplicate operation ID with same fingerprint;
10. duplicate operation ID with different fingerprint.

**Payment**
11. successful_payment inbox saved, activation not run;
12. activation committed, inbox processed not saved;
13. duplicate payment update;
14. cancellation confirmed, local sync fails;
15. refund request timeout but Telegram history shows refunded;
16. refund request timeout and history unavailable;
17. refund of old charge while a newer subscription is active;
18. Premium plan expansion fails after payment activation.

**AI**
19. provider timeout before known acceptance;
20. provider accepted, worker crashes before settlement;
21. settlement commit response lost;
22. consent revoke while provider request is in flight;
23. generation closes after provider success but before Telegram delivery;
24. provider success, Telegram send timeout;
25. stale worker attempts settlement after lease/fence changes;
26. global budget and per-user quota race across concurrent requests.

**Reminders**
27. two workers claim same occurrence;
28. lease expires during send;
29. Telegram accepted send, process crashes before receipt;
30. consent revoke between authorization and send;
31. subscription expires between selection and delivery;
32. task completed between due query and send.

All cases must be run against both SQLite and PostgreSQL adapters after explicit authorization, with deterministic clock/IDs and assertions on final database state, side-effect call count, operation state and audit chain.

## 9. Dependency order

1. Owner decisions G34 and D-01–D-10; freeze approved domain/retention/key/payment policies.
2. S0 readiness/migration receipts.
3. OPS1-F + C1 shared lifecycle fence and durable journal.
4. Payment UoW + payment Saga journal, independent from product generation.
5. P1 Product UoW and diagnostic/task receipts.
6. P2 reminder occurrence queue and delivery fencing.
7. G42 global provider accounting + G44 AI coordinator and provider correlation.
8. OPS1-C close Saga and deletion replay.
9. SQLite/PostgreSQL parity, concurrency/fault injection, recovery/restore rehearsal, release evidence.

Parallel work is allowed only for pure contracts/docs and isolated domain implementations after their shared contracts are frozen. No production cutover before all dependent tracks and owner gates pass.

## 10. Current readiness status

| Component | Current evidence | Missing before runtime |
|---|---|---|
| External operation domain model | Pure model exists; statuses/lease/fencing/UNKNOWN rules statically reviewed | Concrete SQLite/PG adapters, tests, callers |
| External operation repository | Protocol exists | DB UoW implementation, schema, constraints, parity |
| External operation coordinator | Pure coordinator exists | Integration with product/payment/AI/reminder handlers |
| Lifecycle close coordinator | Contract/design exists | Approved G34, DB adapters, deletion ledger, cleanup/replay |
| Product repositories | Pure DTOs/Protocols and fake harness source exist | Concrete adapters and all caller migrations |
| Payment Saga | Current payment inbox/refund pending/reconciliation pieces exist | Unified operation journal, cancellation recovery, post-activation job |
| Reminder delivery | Reminder repository Protocol exists | Durable queue/lease/receipt, final fence, worker integration |
| AI | Existing request reservation/settlement exists; G42/G44 design exists | Global accounting ledger, external operation correlation, generation/consent fence, final delivery authorization |

No test functions were executed and no runtime behavior was proven in G87.

## 11. Итог

G87 определяет единый способ безопасного восстановления: локальные записи остаются короткими атомарными UoW, а каждый внешний side effect оборачивается durable operation, lease/fencing и reconciliation. Неопределённый исход не превращается в автоматический повтор. Платёжная область остаётся независимой от product generation. Уведомления отделены от бизнес-завершения. Это связывает G86 с существующими G34/G41–G44 и задаёт проверяемую основу для реализации без упрощения функциональности.

**Изменение репозитория в G87:** только этот документ. Runtime-код и поведение продукта не менялись.

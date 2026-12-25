# WP-B4.3 — контракт отмены автопродления через ExternalOperation

Статус: **проектное предложение; решения владельца не утверждены**.
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`.

Документ фиксирует проектирование WP-B4.3. Он не разрешает изменение исходного кода, тестов, SQL/DDL, миграций, БД/Neon/Infrlo, secrets, production, Telegram live state, deployment, restart или merge.

## 1. Цель и границы

Перевести пользовательскую и административную отмену Telegram Stars auto-renew на общий жизненный цикл ExternalOperation. Локальный оплаченный срок и история платежей сохраняются. Операция касается только одной точно идентифицированной цепочки по исходному Telegram charge ID.

Внешний Telegram API вызывается только после durable reservation и перехода ExternalOperation в RUNNING. Любой неопределённый исход блокирует слепой повтор.

Пользовательская команда `/cancel_subscription` и административная команда `/confirm_cancel_chain` используют один application service. Различаются только проверка полномочий, actor audit hash и текст ответа.

## 2. Предлагаемый ExternalOperation identity

- domain: `PAYMENT`;
- provider: `telegram`;
- operation_type: `telegram_subscription_auto_renew_cancel`;
- reference_kind для HMAC: `telegram_subscription_chain_cancel`;
- provider_reference: исходный `initial_charge_id` / `telegram_payment_charge_id`;
- user scope: точный Telegram user ID;
- aliases: все активные и retained HMAC key versions через существующий `PaymentHMACKeyring.payment_identity_aliases()`;
- fingerprint: фиксированная схема с user ID, исходным charge ID как логическим параметром, действием `disable_auto_renew`, currency/plan/amount только если они доступны и подтверждены из выбранной цепочки. Не включать изменяемые поля вроде expires_at, auto_renew или текущего состояния подписки.

Нельзя хранить raw charge ID в ExternalOperation identity/audit. Внешний идентификатор должен быть представлен HMAC alias. Нельзя повторно использовать invoice-link reference kind: отмена цепочки — отдельный логический внешний эффект.

Одна логическая отмена на одну пару (user, original charge ID). Если aliases разных key versions указывают на разные operation IDs, fail closed и NEEDS_REVIEW; не создавать новую операцию.

## 3. Состояния и транзакционные границы

### T1 — reservation

Один purpose-bound PAYMENT UoW:
1. lock AuthorizationFence;
2. отсутствующая fence — fail closed; blocked fence — запрет нового внешнего dispatch;
3. lock Payment scope;
4. перечитать exact subscription и chain; проверить user, original charge ID, active status, auto_renew enabled и совпадение обеих записей;
5. подготовить ExternalOperation PREPARED с HMAC alias set и fingerprint;
6. commit.

Никакого Telegram API внутри транзакции. Если операция уже существует:
- SUCCEEDED — вернуть «уже отключено» без вызова Telegram;
- RUNNING/CLAIMED — не запускать параллельный вызов;
- UNKNOWN/NEEDS_REVIEW — остановить и направить на сверку;
- PREPARED — разрешить claim по существующей операции после повторной проверки fence и цепочки;
- RETRYABLE_FAILURE — разрешить повтор только если предыдущий исход доказан как NO_EFFECT_CONFIRMED и все остальные проверки пройдены.

### T2 — claim и RUNNING

Отдельный PAYMENT UoW:
1. lock AuthorizationFence и проверить, что dispatch не заблокирован;
2. lock Payment scope;
3. claim exact operation (lease + fencing version);
4. перейти CLAIMED → RUNNING в той же транзакции;
5. commit.

Вызов Telegram допускается только после успешного commit T2. Если приложение упало после RUNNING, результат считается UNKNOWN, даже если фактически запрос мог ещё не уйти. Это намеренно консервативно.

### Внешний вызов

Вызвать `edit_user_star_subscription(user_id, telegram_payment_charge_id, is_canceled=True)` строго один раз для данной попытки и вне DB-транзакции.

- Явное подтверждение Telegram `True`: кандидат на SUCCEEDED.
- Тайм-аут, disconnect, отмена coroutine, 5xx, неизвестная ошибка, потеря ответа или неоднозначный результат: UNKNOWN.
- Значение `False` не считать доказательством отсутствия эффекта без отдельного подтверждённого контракта Telegram для этой операции.
- RETRYABLE_FAILURE допустим только при доказанном NO_EFFECT_CONFIRMED. Само наличие исключения или HTTP/API ошибки недостаточно.

### T3 — финализация

Новый PAYMENT UoW:
1. lock AuthorizationFence, затем Payment scope;
2. для уже начатой операции разрешить локальную финализацию даже при blocked fence; отсутствие fence — fail closed;
3. проверить operation ID, lease token, fencing version и ожидаемый статус;
4. при подтверждённом успехе атомарно:
   - установить `subscriptions.auto_renew=0` для точной активной строки;
   - установить `telegram_subscription_chains.auto_renew='disabled'` для точной цепочки;
   - сохранить `expires_at`, статус доступа, payment ledger и все платежи без изменений;
   - завершить ExternalOperation как SUCCEEDED;
   - записать audit.
5. при UNKNOWN — только перевести ExternalOperation в UNKNOWN; не утверждать локально, что Telegram отменил автопродление.
6. commit.

Обе локальные записи должны обновиться ровно по одной строке; иначе вся транзакция откатывается. Нельзя удалять подписку, менять expires_at, отзывать доступ, переписывать payment ledger или затрагивать соседние цепочки.

## 4. Повторный запуск и lease

- PREPARED без внешнего вызова можно безопасно claim после повторной проверки.
- CLAIMED не переводится в повторный dispatch по истечении lease без repository-issued ClaimNotStartedProof.
- RUNNING с истёкшим lease становится UNKNOWN; никакой автоматической повторной отправки.
- UNKNOWN/NEEDS_REVIEW разрешается только через существующий typed `VerifiedExternalOperationEvidence`, совпадающие operation/provider/reference hash и полный проверенный evidence scope.
- После EFFECT_CONFIRMED — SUCCEEDED; после NO_EFFECT_CONFIRMED — RETRYABLE_FAILURE. Отсутствие события или отсутствие транзакции не доказывает NO_EFFECT.
- Старый lease/fencing token не может завершить операцию после смены fencing version.

## 5. Связь с WP-B4.2 incoming updates

Ветка уже содержит T1/T2 для `BotSubscriptionUpdated`, но текущая композиция T2 не предоставляет ExternalOperation capability и не reconciles UNKNOWN cancellation operation. Это отдельный интеграционный пробел, который необходимо закрыть до end-to-end готовности WP-B4.

Предлагаемая безопасная связь:
1. T1 receipt сохраняется независимо от fence.
2. T2 точно сопоставляет HMAC invoice payload, user и chain.
3. Для `canceled` событие может подтвердить desired effect уже существующей отмены, если совпадает та же цепочка и событие не конфликтует с sequence epoch.
4. Специализированный verifier должен выпустить typed `VerifiedExternalOperationEvidence` только после проверки receipt, chain, user, operation identity и состояния `canceled`. Нельзя конструировать evidence непосредственно из handler или из одного факта наличия receipt.
5. Reconciliation UNKNOWN/NEEDS_REVIEW выполняется отдельной fenced транзакцией с ExternalOperation capability и audit. При blocked fence разрешена только эта локальная сверка; Telegram API не вызывается.
6. Если receipt не позволяет доказать exact match/order, операция остаётся UNKNOWN/NEEDS_REVIEW.

Это требует узкого интеграционного интерфейса или purpose-bound UoW, а не превращения SubscriptionUpdateApplicationCapability в общий доступ к ExternalOperation repository.

## 6. AuthorizationFence matrix (применение утверждённого F1)

| Сценарий | Fence отсутствует | Fence разблокирован | Fence заблокирован |
|---|---|---|---|
| Новая пользовательская/административная отмена | Fail closed | Разрешить после проверки полномочий | Запретить новый dispatch |
| Claim → RUNNING | Fail closed | Разрешить | Запретить |
| Telegram API call | Не начинать | Разрешить после durable RUNNING | Не начинать |
| Финализация уже начатого вызова | Fail closed | По точному lease/fencing | Разрешить только локальную фиксацию подтверждённого результата |
| Reconciliation UNKNOWN/NEEDS_REVIEW | Fail closed | Только typed evidence | Только локальное typed-evidence reconciliation; без внешнего вызова |
| Incoming canceled update | Receipt T1; T2 review | Узкое локальное выключение auto-renew | Только узкое локальное выключение auto-renew по утверждённому F2 |

Ни один сценарий не снимает AuthorizationFence и не меняет его причину.

## 7. Пользовательские и административные ответы

- SUCCEEDED: «Автопродление отключено. Доступ сохранится до [expires_at]».
- Уже SUCCEEDED: «Автопродление уже отключено. Доступ сохранится до [expires_at]».
- PREPARED/RUNNING/UNKNOWN/NEEDS_REVIEW: «Не удалось однозначно подтвердить результат. Повторная команда не отправлялась; требуется сверка».
- Blocked/missing fence: сообщить, что действие сейчас недоступно; Telegram не вызывался.
- Не раскрывать lease tokens, operation IDs, HMAC aliases, сырые charge IDs в технических логах.

Для администратора сохраняется двухшаговое подтверждение и проверка ADMIN_TELEGRAM_ID. Старый `subscription_cancel_confirmations` не должен оставаться вторым независимым механизмом блокировки после перехода на ExternalOperation; его удаление/DDL не входит в WP-B4.3 source scope и требует отдельной миграции/решения.

## 8. Открытые решения перед реализацией

1. **C1 — один общий сервис:** подтвердить, что пользовательская и административная отмены используют один cancellation service, а различаются только authorization/actor context.
2. **C2 — false response:** принять консервативное правило: Telegram `False` => UNKNOWN, пока отдельный контракт API не докажет отсутствие эффекта.
3. **C3 — повтор после UNKNOWN:** только verifier-issued `NO_EFFECT_CONFIRMED`; никогда не повторять по тайм-ауту, generic exception, отсутствию update или истечению lease.
4. **C4 — update-to-operation reconciliation:** подтвердить отдельный узкий verifier + purpose-bound reconciliation UoW; не расширять T1 inbox capability и не давать handler право конструировать evidence.
5. **C5 — старое admin confirmation:** сохранять двухшаговое подтверждение и права администратора; legacy confirmation storage не использовать как второй operation state machine. Физическое удаление/DDL — отдельно.
6. **C6 — actor audit:** хранить только необратимый hash actor reference; не писать Telegram user/admin IDs в audit actor field.

## 9. Предлагаемая декомпозиция

- WP-B4.3.1: typed cancellation contract, fingerprint schema, operation identity and HMAC alias semantics.
- WP-B4.3.2: reserve/claim/RUNNING/finalize service using existing Payment UoW and ExternalOperation coordinator.
- WP-B4.3.3: user and admin handlers route through the same service; Telegram call outside transaction.
- WP-B4.3.4: typed reconciliation verifier for incoming `canceled` receipt and UNKNOWN cancellation operations.
- WP-B4.3.5: tests for idempotency, exact-chain isolation, blocked/missing fence, timeout/UNKNOWN, stale lease, duplicate admin/user attempts, and atomic local finalization.
- WP-B4.3.6: static audit and later integration verification.

## 10. Разрешение

До отдельного утверждения решений C1–C6 и отдельного разрешения владельца не менять source code, tests, SQL/DDL, migrations, database, secrets, production, Telegram state, deployment, restart or merge.

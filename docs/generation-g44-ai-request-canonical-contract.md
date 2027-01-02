# G44 — canonical AI request contract and repository boundary

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: архитектурный контракт для owner review. Документ не разрешает реализацию, DDL, миграцию, запуск тестов или изменение production.

## 1. Цель и исходные факты

G44 сводит G41 (сквозной lifecycle AI-запроса), G42 (глобальный provider accounting) и G43 (caller inventory) в единый прикладной контракт. Цель — исключить конкурирующие API, при которых пользовательская квота, глобальный расход, внешний вызов и согласие обновляются независимо.

По G43 production handler `commercial.py` использует современный request-ledger API: `begin_ai_request`, `settle_ai_request_by_id`, а также административные операции reconciliation. Пять legacy aggregate API не имеют обнаруженных прямых вызовов в приложении, но остаются зависимостями тестов. Поэтому G44 не удаляет и не переименовывает их: это отдельный compatibility/deprecation этап после переноса тестовых гарантий.

## 2. Каноническая граница

Верхний слой вызывает один сервисный контракт `AIRequestCoordinator`; handler не обращается напрямую к SQL/storage-функциям и не управляет отдельными резервами.

Coordinator использует отдельные порты:
1. `AIRequestRepository` — пользовательская квота и request state.
2. `ConsentGenerationFence` — атомарная проверка активного поколения, primary privacy consent и отдельного AI consent.
3. `GlobalProviderAccountingRepository` — глобальный бюджет и append-only accounting events без user identity.
4. `ExternalOperationRepository` — lease, fencing, provider attempt, UNKNOWN и reconciliation.
5. `AIProvider` — внешний вызов вне DB-транзакции.
6. `DeliveryGateway` — отправка ответа в Telegram после финального fence.
7. `Clock` и `IDFactory` — внедряемые зависимости для детерминированных тестов.

Ни один порт не должен скрыто создавать соединение, читать env/секреты или выбирать production/test database самостоятельно. Конкретный SQLite/PostgreSQL adapter получает connection factory явно.

## 3. Типизированные DTO (логическая форма)

### 3.1 Immutable request context

`AIRequestContext`:
- `operation_id: UUID` — стабильный ID логической операции во всех связанных журналах;
- `user_context: UserDataContext` — неизменяемые user_id, generation_id, generation_no, consent_version, captured_at;
- `ai_consent_evidence_id: OpaqueId` и `ai_consent_policy_version: str`;
- `entitlement_snapshot: EntitlementSnapshot` — тариф, feature code, expiry/period, без повторного чтения «текущего» тарифа в середине операции;
- `quota_period: PeriodKey`;
- `provider_route: ProviderRoute` — allowlisted provider/model route и pricing version;
- `request_fingerprint: SHA256Fingerprint` — только разрешённые нормализованные метаданные, никогда не prompt/answer.

Context создаётся один раз при старте операции. Нельзя заменять его новым `get_active_generation()` на каждом шаге. Для resume/reconciliation контекст восстанавливается по durable record и проверяется на точное совпадение.

### 3.2 Commands

- `PrepareAIRequest(context, quota_limit, reserve_minor, global_budget_period)`
- `ClaimProviderAttempt(operation_id, lease_owner, lease_ttl)`
- `RecordProviderStarted(operation_id, lease_token, fencing_version)`
- `SettleAIRequest(operation_id, lease_token, fencing_version, usage_evidence)`
- `MarkAIRequestUnknown(operation_id, lease_token, fencing_version, safe_reason_code)`
- `ReleaseAIReservation(operation_id, verified_no_charge_evidence)`
- `PrepareAIReconciliation(operation_id, actor_id, reason_code)`
- `ConfirmAIReconciliation(operation_id, confirmation_id, evidence_code, verified_outcome)`
- `AuthorizeAIDelivery(operation_id)`

Любая команда изменяющая состояние принимает стабильный operation_id и ожидаемые версии/lease identity. Запрещены settlement/release только по user_id + сумме резерва + периоду.

### 3.3 Results

- `PreparedAIRequest`: operation_id, request_id, reserve amount, quota period, global budget reservation reference, current state.
- `ProviderAttemptClaim`: operation_id, lease_owner, opaque lease_token, fencing_version, expires_at.
- `ProviderUsageEvidence`: provider route, provider event identity (если доступна), input/output tokens, amount/currency, pricing version, evidence reference; без prompt/answer.
- `AIRequestOutcome`: SETTLED | FAILED_NO_CHARGE | UNKNOWN | NEEDS_REVIEW | DELIVERY_BLOCKED | DELIVERED.
- `DeliveryAuthorization`: краткоживущий одноразовый fencing token; не самостоятельное разрешение после истечения/смены generation state.

Суммы — целые minor units (для RUB — копейки), токены — целые неотрицательные значения. Float для денег запрещён.

## 4. Каноническая state machine

`PREPARED → RESERVED → CLAIMED → PROVIDER_STARTED → SETTLED`

Альтернативные исходы:
- до подтверждённого provider start: `FAILED_NO_CHARGE` с точным освобождением обоих резервов;
- после возможного provider start и timeout/потери ответа: `UNKNOWN`, резерв глобального бюджета не освобождается;
- противоречивое/недостаточное доказательство: `NEEDS_REVIEW`;
- провайдер подтвердил отсутствие списания: `FAILED_NO_CHARGE` и компенсирующие accounting events;
- успешная оплата provider usage: `SETTLED`; пользовательская квота и global accounting закрываются атомарно внутри своих согласованных транзакционных границ;
- после settlement доставка отдельно проходит final fence; отзыв согласия может привести к `DELIVERY_BLOCKED`, не отменяя фактическую стоимость provider.

Состояния внешней операции остаются отдельными от AI request state. Не выводить `SETTLED` из `external_operation.SUCCEEDED` и наоборот: каждое подтверждение относится к разным bounded contexts.

## 5. Транзакционные границы и порядок

### T1 — prepare/reserve (одна локальная транзакция с согласованным lock protocol)
1. Захватить global budget bucket lock (только reserve/settle, не revoke).
2. Захватить durable per-user lifecycle mutex.
3. Проверить точный generation ACTIVE, primary consent, AI consent, policy versions и entitlement.
4. Проверить quota и глобальный available budget.
5. Создать AI request intent с operation_id и immutable context reference.
6. Создать пользовательский quota reservation.
7. Создать global accounting `RESERVATION_CREATED` и обновить bucket projection.
8. Создать external operation intent (или согласованную запись с тем же operation_id) с domain PRODUCT и точным generation_id.
9. Commit; любые частичные изменения откатываются.

Порядок блокировок должен быть одинаковым во всех адаптерах. Согласие revoke/delete берёт per-user lifecycle mutex; оно не берёт global budget lock, если не меняет global bucket. При пересечении с резервированием операции сериализуются на per-user mutex без обратного lock order.

### T2 — claim/start
1. Короткая транзакция захватывает operation lease с точным owner/token/fencing_version.
2. Перед внешним вызовом проверяются lease и неизменяемая operation identity.
3. Фиксируется durable `PROVIDER_STARTED` до сетевого вызова.
4. Commit. Сеть выполняется без открытой DB-транзакции.

Если процесс падает после PROVIDER_STARTED, но до вызова, состояние может быть UNKNOWN: автоматический повтор запрещён, пока нет проверяемого доказательства отсутствия первого вызова.

### T3 — provider result / settlement
- Проверить точный operation_id, lease token, fencing_version и request state.
- В одной согласованной транзакционной операции зафиксировать provider evidence, immutable accounting event и новые bucket totals; settlement пользовательской квоты/AI request — по exact CAS.
- Если адаптеры физически разделены, использовать durable operation journal + recovery protocol; нельзя обещать атомарность между независимыми БД/транзакциями.
- Повтор того же provider event должен быть идемпотентен по provider_event_key. Без стабильного provider identity повторный evidence не считается автоматически новым расходом.

### T4 — final delivery fence
Непосредственно перед Telegram send coordinator повторно проверяет:
- generation_id/no всё ещё ACTIVE и совпадает с исходным context;
- primary consent и AI consent действуют для того же поколения и policy version;
- entitlement/право на функцию сохраняется по утверждённой политике;
- operation не отменена и delivery token не устарел.

Сетевой Telegram send выполняется вне DB-транзакции. Неизвестный исход send фиксируется как delivery UNKNOWN и reconciles отдельно; не отправлять повторно слепо, если это может создать дубликат.

## 6. Revoke/delete concurrency

AI-only revoke, primary privacy revoke, account deletion и generation close используют тот же durable per-user lifecycle mutex, что и T1 prepare. Владелец должен утвердить семантику in-flight:
- если revoke выигрывает lock до T1 — запрос не резервируется;
- если T1 завершился раньше revoke — уже созданный provider attempt обрабатывается по утверждённой политике, но final delivery fence после revoke блокирует отправку;
- фактический расход provider всегда остаётся в global ledger даже после удаления пользовательской квоты;
- UNKNOWN не освобождается из-за удаления профиля и передаётся в ограниченный reconciliation workflow без prompt/answer/user identity в глобальном accounting.

Удаление пользовательских AI rows не должно удалять global accounting event, provider reconciliation identity или external operation evidence. Точная минимизация и срок хранения требуют owner/legal решения.

## 7. Backend parity: обязательные гарантии

SQLite и PostgreSQL должны реализовывать одинаковые бизнес-инварианты, хотя используют разные механизмы:
- SQLite: `BEGIN IMMEDIATE` до чтения lifecycle/quota state; один connection/UoW на локальную атомарную группу.
- PostgreSQL: durable per-user mutex row + row locks + exact CAS/rowcount; единый документированный lock order.
- оба: уникальность operation_id, идемпотентность provider event, невозможность двойного settlement/release, UNKNOWN не auto-retry, revoke/reserve serialization, rollback при частичном изменении, final delivery fence.
- ошибка/недоступность consent, generation, quota, accounting или journal приводит к fail-closed.

Нельзя считать parity доказанной только потому, что отдельные storage-функции имеют тесты. Нужны одинаковые contract test vectors и concurrency/fault-injection сценарии для обоих adapters.

## 8. Legacy compatibility и миграция интерфейса

Legacy функции `can_spend_ai_budget`, `record_ai_cost`, `reserve_ai_request`, `settle_ai_request`, `consume_ai_quota`:
1. пока сохраняются без изменения;
2. помечаются deprecated только после owner approval и подтверждения отсутствия внешних consumers;
3. тестовые сценарии переносятся на canonical coordinator contract, сохраняя проверяемые гарантии лимитов и конкурентности;
4. старые API удаляются только отдельным изменением после периода совместимости и полного caller inventory;
5. нельзя реализовывать legacy wrappers так, чтобы они создавали неидентифицируемый operation_id или обходили consent/generation fence.

Текущие modern storage functions также становятся внутренней деталью adapter/repository, а не публичным интерфейсом handlers. Переход не должен менять тарифные лимиты, пользовательский UX или цену без отдельного решения владельца.

## 9. Минимальный acceptance matrix (проект тестов, не выполненные тесты)

1. Два параллельных prepare одного пользователя: не более одного разрешённого запроса/резерва по политике.
2. Два разных пользователя при исчерпанном global budget: второй не получает резерв.
3. Одновременный reserve и AI revoke: результат соответствует порядку mutex, нет вызова без consent.
4. Одновременный reserve и account delete: нет orphan product request и нет потерянного global reservation.
5. Дублированный provider event: один accounting charge.
6. Settlement повторен тем же operation_id: no-op/idempotent; stale token: rejected.
7. Lease expiry после provider start: UNKNOWN, без автоматического повторного вызова.
8. Provider подтверждает no-charge: точный release, без двойного возврата.
9. Ошибка между user quota и global accounting: rollback или durable recoverable intent, никогда silent partial commit.
10. Privacy deletion не уменьшает global settled spend и не удаляет reconciliation evidence.
11. AI revoke после provider response до Telegram send: final fence блокирует доставку.
12. Telegram send timeout: delivery UNKNOWN и отдельная reconciliation.
13. Изменение generation между шагами: stale context rejected.
14. SQLite/PostgreSQL одинаковые результаты для всего набора выше.
15. Невалидная pricing version/currency/negative amount: reject before commit.
16. Legacy API не может обойти coordinator на runtime path.

Все сценарии должны иметь unit/contract, backend integration и fault-injection уровни; до разрешённого окна тестирования их статус — NOT RUN.

## 10. Owner decisions и блокирующие вопросы

G44 не закрывает решения владельца:
- D-02: глобальный бюджет, provider cost evidence и пределы UNKNOWN exposure;
- D-03: точная модель consent evidence и policy version;
- D-05: in-flight поведение при AI revoke/privacy revoke/delete;
- D-08: минимизация, retention, доступ и reconciliation данных;
- D-09: внешняя provider correlation/usage evidence и правила UNKNOWN;
- D-10: delivery semantics, admin authority и audit;
- G34: утверждение lifecycle aggregate states, procedure registry и deletion ledger prerequisite.

До этих решений запрещены реализация lifecycle adapter, физический DDL, backfill, provider integration changes и переключение production. Отдельно требуется утвердить цены/лимиты тарифов, если реализация затрагивает коммерческую конфигурацию.

## 11. Что G44 не утверждает

- Не утверждает, что код уже реализует описанный контракт.
- Не доказывает транзакционную атомарность между отдельными базами.
- Не считает UNKNOWN расходом, подтверждённым провайдером; он учитывается как риск/резерв до evidence.
- Не считает успешный provider response разрешением на Telegram delivery.
- Не подтверждает юридическую достаточность retention/consent policy.
- Не разрешает запуск тестов, Actions, миграцию, deployment или реальные платежи.

## 12. Следующий этап

G45 — составить проверяемую матрицу соответствия текущих функций/таблиц/транзакций каноническому G44 contract: для каждого метода указать существующую реализацию, недостающие поля/lock/CAS, backend parity, вызывающий слой, тесты и порядок миграции. Результат должен выделить минимальные безопасные вертикальные срезы реализации после owner review, не меняя production и не удаляя согласованные функции.

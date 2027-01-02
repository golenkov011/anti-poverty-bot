# GenerationRepository — контракт хранилища поколений

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: архитектурная спецификация интерфейса. Runtime-код, схемы БД и окружения не изменялись. Тесты/Actions не запускались.

Связанные документы:
- docs/generation-foundation-spec.md
- docs/generation-migration-matrix.md
- docs/generation-callsite-inventory.md
- docs/deletion-ledger-implementation-design.md

## 1. Назначение и границы

GenerationRepository — единственная точка, управляющая состояниями generation и проверяющая право продуктового запроса читать/изменять данные данного поколения.

Он не хранит Telegram Stars transactions, не отменяет/возвращает платежи, не является независимым внешним deletion ledger, не решает юридическую действительность согласия и не запускает destructive delete без saga coordinator.

SQLite и PostgreSQL реализуют одинаковый логический контракт. Различия транзакций и блокировок остаются внутри адаптеров.

## 2. Основные типы

Псевдокод Python для контракта, не готовая реализация:

```python
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

class GenerationState(StrEnum):
    OPENING = "opening"
    ACTIVE = "active"
    CLOSING = "closing"
    CLOSED = "closed"
    REPLAY_REQUIRED = "replay_required"

@dataclass(frozen=True, slots=True)
class UserDataContext:
    user_id: int
    generation_id: UUID
    generation_no: int
    consent_version: str
    captured_at: datetime

class GenerationRepository(Protocol):
    def get_active_context(self, user_id: int) -> UserDataContext | None: ...
    def get_generation(self, user_id: int, generation_id: UUID): ...
    def require_active(self, ctx: UserDataContext, *, for_update: bool = False): ...
    def create_opening_generation(self, user_id: int, consent_version: str, operation_id: UUID): ...
    def activate_generation(self, user_id: int, generation_id: UUID, operation_id: UUID): ...
    def prepare_close(self, ctx: UserDataContext, reason: str, operation_id: UUID): ...
    def mark_replay_required(self, user_id: int, generation_id: UUID, operation_id: UUID) -> None: ...
    def finalize_close(self, intent, ledger_receipt_id: str): ...
    def list_unresolved_operations(self, *, limit: int = 100): ...
```

Правила:
- UserDataContext immutable и создаётся на границе одного update/command/callback/job.
- captured_at — диагностическая метка, не TTL и не доказательство active state.
- Низкоуровневый storage не ищет текущее поколение по user_id.
- consent_version связан с поколением, но сам по себе не является юридическим доказательством согласия.
- Не сериализовать полный context в логи или callback_data. В FSM хранить только необходимый opaque generation_id и валидировать его при каждом переходе.

## 3. Типизированные ошибки

- GenerationNotFound — точная пара user_id/generation_id отсутствует.
- GenerationNotActive — состояние не active.
- GenerationContextMismatch — user_id/generation_id/number/consent version не соответствует записи.
- GenerationConflict — конкурентный переход или устаревшая row_version.
- GenerationAlreadyExists — попытка создать второе незакрытое поколение.
- GenerationOperationConflict — повтор operation_id с другим payload.
- GenerationStorageUnavailable — DB недоступна/timeout.
- GenerationSchemaNotReady — migration gate не пройден.
- GenerationLedgerUnavailable — внешний ledger не подтвердил операцию.
- GenerationIntegrityError — повреждённая или неоднозначная запись.

На любой такой ошибке продуктовая операция fail closed. Нельзя подменять инфраструктурную ошибку значением None. Пользовательский ответ не содержит SQL, user_id, generation_id, платёжных идентификаторов или connection strings. В логах допустимы только безопасный error code, exception class и correlation ID.

## 4. State machine

| From | To | Инициатор | Предусловие |
|---|---|---|---|
| отсутствует | opening | consent flow | явное действующее согласие зафиксировано, уникальный operation_id |
| opening | active | generation coordinator | schema ready, consent evidence проверено |
| active | closing | close saga | active context совпадает; close intent durable |
| closing | closed | close saga | external ledger receipt проверен; локальная изоляция завершена |
| closing | replay_required | recovery coordinator | внешний результат неизвестен или требуется сверка |
| replay_required | closing | recovery coordinator | точный ledger event/receipt и checkpoint сверены |
| closed | — | — | терминальное состояние |

Запрещено:
- closed -> active;
- closed -> opening на том же generation_id;
- автоматическое opening -> active по наличию старых данных;
- автоматическое replay_required -> active;
- создание второго поколения, пока предыдущее находится в opening/active/closing/replay_required.

Новое поколение получает новый UUID и generation_no после явного нового consent flow. Старые данные и AI consent не копируются.

## 5. Атомарность и locking

### Product write
1. Начать транзакцию.
2. Заблокировать/сериализовать строку generation.
3. Проверить user_id, generation_id, generation_no, consent_version и state=active.
4. Выполнить product SQL с обоими ключами user_id + generation_id.
5. Проверить rowcount/ожидаемую версию.
6. Commit.

Нельзя выполнить require_active в отдельной транзакции, а затем запись — в другой без повторной проверки. Все чувствительные чтения также проверяют active state.

### PostgreSQL
- В write unit-of-work: SELECT exact user_id + generation_id FOR UPDATE.
- Проверка state/version и изменения выполняются в той же транзакции.
- Единый lock order: generation row → product rows в стабильном порядке → commit.
- Не держать блокировку во время Telegram/AI/ledger HTTP.
- Для внешнего вызова сначала зафиксировать durable intent; после ответа повторно проверить поколение.
- Deadlock/serialization failure повторять только если операция идемпотентна и повторяет всю транзакцию.

### SQLite
- Для write unit-of-work начать BEGIN IMMEDIATE до чтения generation state.
- Все product writers и close coordinator используют тот же protocol.
- Не выполнять network I/O внутри write transaction.
- Проверить busy_timeout, WAL mode и единое управление connection/transaction.
- Вложенные helper функции принимают уже открытый connection/unit-of-work; не открывают независимую транзакцию и не делают скрытый commit.

## 6. Защита от stale FSM и callbacks

FSM state хранит generation_id, версию сценария и минимальный draft, если он необходим.

На каждом следующем сообщении:
1. Прочитать generation_id из FSM.
2. Загрузить точное поколение по user_id + generation_id.
3. Проверить state active и consent version.
4. Только затем продолжить сценарий.
5. При closed/mismatch очистить только draft FSM и сообщить, что сценарий завершён и его нужно начать заново.

Нельзя при устаревшем FSM автоматически заменять generation_id на текущий active generation: это переносит старые ответы/черновик в новое согласие.

Inline callbacks должны сопоставляться сервером с сохранённой записью, user_id и generation_id. Callback_data не является авторитетным identity.

## 7. Workers и внешние вызовы

### Reminders
- Due query возвращает generation_id вместе с reminder.
- Перед Telegram send coordinator повторно проверяет active state.
- Одной второй SELECT-проверки недостаточно: между SELECT и Telegram send остаётся race.
- Для строгого close/send race требуется send lease/operation intent: close блокирует новые leases и согласованно завершает/отменяет уже claim-нутые операции.
- Если внешняя отправка уже началась, исход может быть неизвестен; это должно быть отражено в runbook.

### AI
- До provider request: active generation + privacy consent + AI consent + subscription + budget.
- До вызова фиксируются request id и generation id.
- После ответа проверяется тот же generation. Если он closing/closed — ответ не доставляется и не списывается в новое поколение; внешняя стоимость остаётся reconciliation case.
- Не делать автоматический повтор provider request при timeout/unknown outcome.

### External deletion ledger
- Ledger вызов не выполняется под DB row lock.
- Сначала создать durable local intent и перевести поколение в closing.
- Записать событие во внешний ledger с idempotency key.
- Проверить receipt/checkpoint.
- Затем удалить/изолировать продуктовые данные и отметить closed.
- Timeout = unknown; состояние остаётся closing/replay_required.

## 8. Idempotency

Для каждого изменения состояния требуется operation_id (UUID) и canonical request fingerprint:
- повтор того же operation_id + fingerprint возвращает прежний результат;
- тот же operation_id с другим fingerprint -> GenerationOperationConflict;
- activate/close проверяют exact generation_id;
- нельзя генерировать новый operation_id автоматически после таймаута внешнего вызова;
- idempotency journal хранит минимальные технические поля и подчиняется отдельному retention policy.

## 9. Границы методов

- get_active_context используется только на входной границе нового пользовательского сценария.
- require_active не выдаёт новый context и не меняет generation.
- create_opening_generation вызывается только после явного consent evidence.
- activate_generation не удаляет старые данные и не переносит consent.
- prepare_close фиксирует durable intent + state transition; внешний ledger и физическое удаление выполняет coordinator.
- finalize_close допускается только после проверенного ledger receipt и успешного local cleanup/verification.
- mark_replay_required не делает данные active и не удаляет их.

## 10. Контрактные тесты

Параметризовать один behavioral contract для SQLite и PostgreSQL.

### State transitions
1. create opening — ровно одна generation для operation_id.
2. повтор того же operation_id возвращает ту же запись.
3. повтор с другим payload — conflict.
4. activate только opening; closed не активируется.
5. два параллельных create для одного user — только один проходит.
6. close vs product write — нет записи после закрытия.
7. stale row_version — conflict, данные не меняются.
8. неактивное/неизвестное состояние — fail closed.

### Context isolation
9. Context user A не читает/меняет generation user B.
10. Context generation 1 не читает/меняет generation 2 того же user.
11. старый FSM update после нового consent не пишет в новое поколение.
12. AI settlement старого generation не меняет quota нового.
13. reminder старого generation не отправляется после close.
14. payment event старого intent не активирует новый generation.

### Failure/recovery
15. crash после local close intent до ledger append.
16. ledger append committed, но receipt потерян/timeout.
17. ledger unavailable.
18. DB unavailable после receipt.
19. replay повторён несколько раз — один результат.
20. неизвестная key version/checkpoint — startup blocked.

### Data migration
21. legacy mapping ambiguous -> quarantine, не угадывать.
22. partial batch backfill + restart.
23. duplicate key после backfill -> migration fails before constraint swap.
24. SQLite rebuild сохраняет custom index/trigger/view.
25. PostgreSQL lock timeout/deadlock не оставляет partial state.

Тесты проверяют фактическое состояние всех затронутых таблиц, а не только exception.

## 11. Implementation sequence

1. Реализовать чистые dataclasses/enums/error types без DB side effects.
2. Реализовать SQLite adapter на тестовых копиях.
3. Реализовать PostgreSQL adapter на отдельной тестовой БД.
4. Запустить contract tests и fault injection в разрешённое окно.
5. Только затем подключить storage API; migration expand остаётся выключенным до разрешения.
6. Перевести FSM/handlers/workers на явный context.
7. Проверить полный callsite inventory.
8. Подключить внешний ledger adapter после выбора провайдера и key management.
9. Отдельно согласовать destructive activation.

## 12. Открытые решения

- UUID type: PostgreSQL UUID vs portable TEXT.
- Синхронный/асинхронный интерфейс под фактическую архитектуру.
- Стратегия send lease для reminder vs close.
- Модель consent evidence и срок хранения.
- Независимый ledger provider, region, ключи и восстановление ключей.
- Политика старого checkout/paid entitlement при закрытии generation.
- Retention платежных/операционных таблиц.

Эти решения не должны подменяться предположениями в runtime-коде.

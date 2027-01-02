# G4 — Generation Coordinator design and implementation gate

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: design-only; runtime handlers/workers не подключены.

Связанные документы:
- `generation_models.py`
- `generation_repository.py`
- `docs/generation-foundation-implementation-blueprint.md`
- `docs/generation-postgres-adapter-design.md`
- `docs/generation-sqlite-adapter-design.md`
- `docs/generation-close-saga.md`
- `docs/generation-operation-coordinator-contract.md`
- `docs/generation-consent-lifecycle.md`
- `docs/deletion-ledger-implementation-design.md`

## 1. Назначение

G4 — orchestration layer поверх backend-neutral repository. Он управляет lifecycle generation, но не содержит SQL, Telegram API, AI provider calls, payment mutation или provider-specific deletion-ledger implementation.

Планируемый модуль: `generation_coordinator.py`.

Цели:
- создание нового поколения только после отдельного явного согласия;
- создание неизменяемого `UserDataContext` на границе сценария;
- точные проверки active state и consent version;
- durable close intent и fence до любых внешних вызовов;
- идемпотентное продвижение close saga;
- безопасная остановка при неизвестном результате;
- запрет повторного открытия/продолжения старого поколения.

## 2. Зависимости и границы

Coordinator получает зависимости через constructor injection:
- `GenerationRepository`;
- `ConsentEvidenceRepository` (контракт, не текущая consent projection напрямую);
- `DeletionLedger` Protocol (без выбранного provider adapter);
- `GenerationCleanupService` (generation-scoped local cleanup);
- `ExternalSubscriptionCancellation` adapter только для account_delete, который использует точный защищённый payment context;
- `Clock` и UUID factory для детерминированных тестов.

Никаких глобальных singleton connections, env reads, implicit default DB paths, секретов в логах или скрытых Telegram API вызовов.

Coordinator не выбирает:
- deletion ledger provider/region/key custody;
- юридические сроки хранения;
- судьбу payment intents и operational records;
- legacy backfill policy;
- автоматическое перенесение старых задач/профилей/AI consent;
- тарифы или платежные условия.

Пока эти решения не утверждены, production integration остаётся закрытой.

## 3. Публичный use-case контракт

Проектируемые методы:

```python
create_generation_after_explicit_consent(
    *, user_id, consent_evidence_id, operation_id
) -> UserDataContext

capture_active_context(*, user_id) -> UserDataContext

require_active_context(*, context) -> UserDataContext

prepare_close(
    *, context, reason, operation_id
) -> GenerationOperationRecord

advance_close(
    *, operation_id
) -> GenerationOperationRecord

get_operation_status(*, operation_id) -> GenerationOperationRecord
```

Методы возвращают domain records, а не Telegram message text. Handler отображает результат отдельно и никогда не формирует success message до COMPLETED + postcondition verification.

## 4. Создание поколения

1. Получить evidence ID отдельного explicit consent event. Просмотр уведомления или команда /start не подходит.
2. Создать operation UUID и fingerprint из безопасных параметров (user, consent version, policy digest reference; без финансовых ответов).
3. В одной write UoW:
   - взять per-user mutex;
   - убедиться, что нет unresolved generation/close operation;
   - проверить consent evidence через локальный согласованный contract;
   - вычислить generation_no = max(existing generation_no) + 1 под mutex;
   - создать generation OPENING и operation intent атомарно;
   - проверить rowcounts/unique constraints.
4. Вне транзакции выполнить обязательные evidence/ledger steps только если выбранная политика делает их условием активации.
5. В отдельной write UoW взять mutex + exact generation lock, повторно проверить evidence, operation fingerprint/status, затем OPENING → ACTIVE через CAS.
6. Вернуть context из persisted row; context не синтезируется только из входных параметров.

Если consent evidence недоступно/неоднозначно, ничего не активировать. Повтор с тем же operation_id/fingerprint возвращает то же поколение; тот же ID с другим fingerprint — conflict.

Вопрос о том, нужен ли ledger receipt для открытия поколения, остаётся policy decision; Coordinator не придумывает этот обязательный шаг.

## 5. Capture и использование UserDataContext

`capture_active_context`:
1. Read UoW читает ровно одну ACTIVE generation для user.
2. Проверяет актуальную privacy consent evidence/version.
3. Создаёт immutable context с точными user_id, generation_id, generation_no, consent_version и captured_at.
4. Возвращает его вызывающему use case.

Это capture — не lock и не гарантия будущей записи. Любая запись/чувствительное чтение обязаны повторно проверить exact context внутри write/read transaction, где выполняется сам SQL.

`require_active_context` внутри write UoW:
- lock per-user mutex;
- lock exact generation row;
- сравнить все поля context;
- проверить state ACTIVE и consent evidence;
- выполнить конкретную product operation в той же транзакции (не разрывать check и write на разные UoW).

Старый context никогда не заменяется автоматически на новый. При mismatch вызывающий сценарий прекращается и начинает новый flow только после нового явного согласия.

## 6. Close lifecycle — durable saga

### 6.1 Prepare fence (одна локальная транзакция)

Для `privacy_revoke` и `account_delete`:
1. Взять per-user mutex.
2. Заблокировать exact generation row.
3. Проверить immutable context и ACTIVE state.
4. Создать immutable operation intent (operation_id + fingerprint + procedure version).
5. Выполнить ACTIVE → CLOSING CAS с row_version.
6. Commit.

После commit:
- новые product reads/writes для generation запрещены;
- новые AI requests и reminder leases не выдаются;
- старые FSM/callback/jobs остаются привязаны к старому generation и отвергаются;
- старые внешние операции не повторяются вслепую, а уходят в reconciliation.

Нельзя держать DB lock при вызове Telegram/ledger/AI.

### 6.2 Внешние шаги

Для account_delete:
- cancellation auto-renew только через exact original charge ID из защищённого payment context;
- external call выполняется вне DB transaction;
- подтверждённый результат синхронизируется точной локальной subscription chain;
- timeout/unknown означает reconciliation, не слепой повтор.

Для обоих типов:
- append deletion ledger event с неизменным operation_id/idempotency key;
- проверить receipt, subject token, generation, sequence/checkpoint, schema/key version и integrity;
- timeout или неопределённый ответ — состояние LEDGER_PENDING/NEEDS_REVIEW; cleanup не запускается, если политика требует подтверждённый receipt.

Внешние шаги оформляются durable step records с lease_token + fencing_version по отдельному operation-coordinator contract. Coordinator не трактует истечение lease как доказательство отсутствия внешнего side effect.

### 6.3 Local cleanup и close

После подтверждённого ledger receipt и требуемых внешних действий:
1. начать write UoW;
2. lock user → generation → operation;
3. проверить operation id/fingerprint/state, generation CLOSING и ledger receipt;
4. удалить/изолировать только product rows точного generation_id;
5. не трогать payment bounded context, кроме точной отдельно утверждённой процедуры;
6. проверить postconditions: ноль доступных product rows, нет активных reminders/AI work, нет доступного product read;
7. CLOSING → CLOSED и operation → COMPLETED атомарно;
8. commit.

Если cleanup частично невозможен — транзакция rollback целиком, operation остаётся retryable/needs_review по классификации ошибки.

## 7. Повторное согласие

Новое поколение создаётся отдельным user action после:
- отображения актуального privacy notice;
- явного affirmative action;
- фиксации нового consent evidence;
- завершения предыдущего close operation и закрытия старого generation.

Запрещено:
- открывать новое поколение при старом CLOSING/REPLAY_REQUIRED;
- автоматически копировать profile, diagnostic progress, financial snapshots, plans, tasks, reminders, expense breakdown, AI consent/usage или FSM;
- трактовать paid subscription как consent;
- трактовать /start, возврат пользователя или успешный платёж как consent.

Перенос отдельных задач/настроек может быть отдельной функцией только после явного решения, явного действия и generation-safe copy contract; по умолчанию ничего не переносится.

## 8. Ошибки и пользовательские статусы

| Ситуация | Domain outcome | User-facing status |
|---|---|---|
| exact active context | success | сценарий продолжается |
| generation mismatch/closed | GenerationContextMismatch / NotActive | попросить начать согласие заново; старые данные не открывать |
| storage unavailable | GenerationStorageUnavailable | временно недоступно; операция не подтверждена |
| same operation/fingerprint | existing operation | показать фактический текущий статус |
| same ID/different fingerprint | OperationConflict | безопасный отказ |
| ledger timeout/unknown | LedgerUnavailable / NEEDS_REVIEW | отзыв/удаление ещё не завершены |
| Telegram cancellation unknown | external step unknown | не повторять отмену; требуется сверка |
| cleanup failed | retryable/needs_review | не сообщать об удалении |
| completed + postconditions | completed | сообщить только фактически подтверждённый результат |

Сообщения пользователю не должны включать SQLSTATE, exception detail, charge ID, operation secret, payload или данные другого bounded context.

## 9. Locking и deadlock protocol

Общий порядок:
1. per-user mutex;
2. generation row;
3. operation row;
4. product rows;
5. никаких payment locks одновременно, если нет отдельного доказанного lock order.

Внешние вызовы — только после commit и освобождения всех locks.

Если account_delete требует payment lock, payment этап выполняется отдельной транзакцией с отдельным documented lock order; generation locks при этом не удерживаются. После внешнего вызова Coordinator заново читает точные operation/generation records и продолжает через fencing token.

## 10. Required tests (не запускались)

### Unit
1. Создание требует explicit consent evidence.
2. /start/notice viewed не может создать generation.
3. Operation idempotency exact fingerprint.
4. Новый generation_no монотонен.
5. Нет открытия при unresolved previous generation.
6. Context immutable и exact.
7. Stale context отвергается после close/re-consent.
8. Нет автоматического переноса продуктовых данных.
9. Ledger unknown не запускает cleanup.
10. Telegram cancellation unknown не запускает слепой повтор.
11. Только COMPLETED + postconditions выдаёт success result.

### Transaction/concurrency
12. Два simultaneous first-generation creates дают не более одного ACTIVE/unresolved.
13. Product write и close сериализуются.
14. Старый worker lease не завершает шаг после fencing_version change.
15. Повторный close не создаёт второе ledger event.
16. Cleanup rollback не оставляет частично удалённые product rows.
17. Restore replay закрывает доступ до запуска workers.
18. Ошибка между каждым шагом saga восстанавливается по прежнему operation_id.

### Integration
19. Одинаковый coordinator contract для SQLite и PostgreSQL.
20. Реальные PostgreSQL concurrency tests на отдельных соединениях.
21. Проверка account_delete с exact payment chain mock/contract, без реальных платежей.
22. Проверка privacy revoke без отмены подписки.
23. Redaction logs и user-facing errors.

## 11. Открытые решения — блокирующие production

- deletion ledger provider, region, key custody, encryption and independent failure domain;
- consent event retention, evidence schema and legal basis;
- payment retention and pending checkout treatment;
- policy: ledger receipt requirement for opening vs closing;
- legacy data backfill: mapping old records to first generation or quarantine;
- restore replay and deletion tombstone implementation;
- product data retention after revoke/delete;
- migration window, backup, rollback and production approval.

## 12. Current status

G4 пока описан как design-only. `generation_coordinator.py` не создан; handlers, workers, FSM и storage не интегрированы. Ни одна новая generation schema не применялась. Neon/production не подключались. Tests/Actions не запускались.

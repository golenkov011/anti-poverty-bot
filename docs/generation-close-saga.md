# Generation Close Saga — отзыв согласия и удаление аккаунта

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: проектирование по статическому аудиту. Runtime-код/схемы/окружения не изменялись. Тесты и GitHub Actions не запускались.

Связанные документы:
- generation-foundation-spec.md
- generation-repository-contract.md
- generation-consent-lifecycle.md
- deletion-ledger-implementation-design.md
- backup-restore-runbook.md
- privacy-data-inventory.md
- startup-readiness.md

## 1. Цель и критические инварианты

Закрытие поколения — распределённая операция между прикладной БД, независимым deletion ledger, Telegram API (только для account_delete с активной подпиской) и последующим restore replay. Общей ACID-транзакции между ними нет. Процесс должен быть saga с durable intent, idempotency и восстановлением после каждого crash point.

Инварианты:
1. После подтверждённого запроса новые product reads/writes для поколения блокируются сразу после durable перехода active -> closing.
2. Нельзя сообщить «удалено», пока не подтверждены необходимые этапы локального удаления и ledger receipt.
3. Ledger недоступен/timeout — результат неизвестен; не выдавать успех и не запускать необратимую очистку без подтверждённого durable event по выбранной политике.
4. Повтор операции не создаёт второе событие, не отменяет другую подписку и не удаляет новое поколение.
5. Все запросы и workers используют точный generation_id; никакого удаления только по user_id после внедрения поколений.
6. Payment journals и subscription chains не удаляются механически; они остаются отдельным bounded context с утверждённой retention policy.
7. Replay не вызывает Telegram cancellation API и не восстанавливает/не меняет entitlement без точного подтверждённого evidence.
8. Неизвестный результат внешнего вызова всегда требует reconciliation, а не слепого повтора.

## 2. Два разных сценария

### 2.1 /revoke_privacy — отзыв согласия на продуктовую обработку

- Пользователь отзывает privacy consent.
- Подписка и автопродление не отменяются этой командой.
- Закрывается только текущее product-data generation.
- AI consent для поколения становится недействительным; отдельное отключение будущих AI запросов обязательно.
- Payment ledger, Telegram payment inbox/reviews и subscription journal не очищаются; точный объём и сроки хранения требуют утверждения.
- После завершённого revoke новое поколение возможно только после нового показа актуального уведомления и отдельного явного consent.

### 2.2 /delete_me — удаление аккаунта

- Закрывается текущее product-data generation.
- Если есть активная подписка с auto-renew, требуется отключить автопродление в Telegram по точному original charge ID и синхронизировать exact local subscription + chain.
- Платёжные/операционные записи сохраняются только в объёме, для которого утверждены цель, доступ и retention.
- Внешняя Telegram отмена не повторяется в ходе deletion replay.
- Повторная регистрация/новое поколение — отдельное продуктовое и юридическое решение; не считать автоматически разрешённым.

## 3. Статический аудит текущего поведения

Проверены текущие bot.py и commercial_storage.py в целевой ветке.

### /revoke_privacy
- Handler просит отдельное текстовое подтверждение ОТКАЗ/ОТМЕНИТЬ.
- При входе в команду сразу очищает FSM state до получения подтверждения.
- После подтверждения вызывает revoke_privacy_consent(user_id).
- Storage одной транзакцией удаляет privacy_acceptances, профиль/прогресс, финансовые snapshots, планы/задачи/напоминания, AI consent/usage/requests, expense breakdown, payment intents и recovery confirmations; payment ledger/subscription records сохраняются.
- Сейчас независимый ledger, generation state и durable close intent в runtime не реализованы.

### /delete_me
- Handler просит подтверждение УДАЛИТЬ/ОТМЕНА.
- После подтверждения читает текущую подписку.
- Если она есть, вызывает Telegram edit_user_star_subscription с exact charge ID, затем mark_subscription_cancelled(user_id, exact_charge_id).
- Только после подтверждённой локальной синхронизации вызывает delete_account_data(user_id).
- delete_account_data удаляет продуктовые данные и помечает subscriptions cancelled/auto_renew=0, но не синхронизирует telegram_subscription_chains самостоятельно.
- При ошибке после успешной Telegram отмены handler сообщает, что автопродление могло отключиться, и запрещает считать удаление завершённым.
- Durable deletion intent, независимый ledger и replay отсутствуют.

Это описание текущего кода, не утверждение о реализованном saga.

## 4. Durable operation record

До первого внешнего вызова или очистки создаётся локальный durable intent:

- operation_id UUID PRIMARY KEY;
- user_id локально, доступ ограничен;
- generation_id UUID;
- operation_type: privacy_revoke / account_delete;
- state: requested / closing / external_pending / ledger_pending / cleanup_pending / completed / needs_review / failed_retryable;
- request_fingerprint;
- created_at / updated_at UTC;
- expected_generation_row_version;
- exact external action status (для account_delete): not_required / not_started / confirmed / unknown / failed;
- ledger_event_id, ledger_receipt_id, ledger_sequence;
- local_cleanup status/checkpoint;
- sanitized failure code and retry_after;
- operator review metadata where needed.

Никаких финансовых ответов, AI prompt, Telegram charge ID, invoice payload, суммы, текста чата или секретов в общем deletion ledger. Charge ID для точной синхронизации подписки может храниться только в защищённом локальном payment/operation context с утверждённым доступом/retention; внешний ledger получает только opaque reference, если это необходимо и отдельно утверждено.

Один operation_id имеет один immutable request_fingerprint. Повтор того же запроса возвращает текущее состояние; тот же ID с иным содержимым — conflict.

## 5. Общий протокол: prepare и close fence

1. Получить актуальный UserDataContext на входе подтверждённого действия.
2. В одной локальной транзакции:
   - lock exact generation row;
   - проверить state=active и consent/context;
   - создать operation intent с idempotency key;
   - перевести generation active -> closing;
   - закрыть возможность новых product writes и новых worker leases;
   - зафиксировать commit.
3. Очистить/инвалидировать FSM drafts и pending callbacks только для закрываемого generation; не переносить их в новое поколение.
4. Workers, AI settlements и reminders должны уважать closing fence; уже начатые внешние операции переводятся в reconciliation state.
5. Не держать DB lock при вызове ledger/Telegram.

Если шаг 2 не завершился — не запускать внешние операции и не утверждать, что запрос принят к исполнению. Если DB outcome неизвестен из-за connection loss, сначала перечитать operation_id, не создавать новую операцию.

## 6. /revoke_privacy sequence

1. Пользователь подтверждает отзыв.
2. Выполнить общий prepare/close fence.
3. Записать во внешний deletion ledger событие privacy_revoke для exact generation с idempotency key operation_id; проверить durable receipt, subject token, generation, sequence/checkpoint и integrity.
4. Если ledger append timeout/unknown: оставить operation в ledger_pending/needs_review; product generation остаётся closing; не говорить об успешном удалении; не создавать новое поколение.
5. После подтверждённого receipt выполнить локальный cleanup в транзакции:
   - удалить только product rows точного generation;
   - удалить/закрыть незавершённые product intents согласно утверждённой политике;
   - сохранить отдельно утверждённые payment/operational records;
   - записать cleanup checkpoint;
   - перевести generation в closed и operation в completed.
6. Проверить postconditions: ноль продуктовых строк в закрытом generation; нет активных reminders/AI requests; нет доступного product read.
7. Только после успешной проверки сообщить об отзыве и перечислить фактически выполненные действия/исключения.
8. Повторное согласие — отдельный flow: новая policy version, новый generation UUID, явное действие пользователя. Не активировать старый generation.

## 7. /delete_me sequence с Telegram subscription cancellation

1. Пользователь подтверждает удаление.
2. Выполнить общий prepare/close fence и записать durable intent до обращения к Telegram.
3. Проверить наличие подписки и получить точный original charge ID через защищённый payment storage. Не брать ID из пользовательского сообщения.
4. Если активной подписки/автопродления нет — пометить external action not_required.
5. Если требуется отмена:
   - передать exact charge ID в Telegram API вне DB transaction;
   - при положительном однозначном ответе записать external action confirmed;
   - в отдельной локальной транзакции под payment_user_lock синхронизировать только exact subscriptions row и exact telegram_subscription_chains row;
   - сохранить paid access до исходной expiry; отмена auto-renew не должна сама по себе обнулять уже оплаченный срок.
6. Если Telegram ответил ошибкой — не удалять локальные данные; оставить closing/needs_review согласно типу ошибки.
7. Если Telegram timeout/connection loss и исход неизвестен:
   - не повторять отмену автоматически;
   - не менять другую/новую subscription chain;
   - запросить авторитетную сверку состояния точной подписки/charge через поддерживаемый механизм;
   - оставить operation pending и передать оператору, если однозначная проверка недоступна.
8. После подтверждения external action (или not_required) записать/подтвердить ledger event account_delete и получить receipt.
9. Выполнить локальный cleanup exact generation; отдельно убедиться, что subscriptions и chain отражают точное подтверждённое отключение auto-renew.
10. Проверить postconditions и завершить operation.
11. В ответе пользователю отдельно сообщить: product data deleted; payment records retained as specified; auto-renew state; оплаченный доступ сохраняется до expiry, если применимо; внешняя история Telegram не удалена приложением.

Важный порядок для внешних сбоев: если Telegram cancellation confirmed, а локальная синхронизация/ledger/cleanup упали, не повторять Telegram call. Продолжить ту же operation_id через reconciliation.

## 8. Состояния и восстановление

| Сбой после шага | Сохраняемое состояние | Восстановление |
|---|---|---|
| До durable prepare | generation active | Пользователь может повторить подтверждение |
| После prepare, до внешнего вызова | closing + requested | Coordinator продолжает по тому же operation_id |
| После Telegram запроса, результат неизвестен | closing + external unknown | Только авторитетная сверка; без blind retry |
| Telegram confirmed, local sync не прошла | closing + external confirmed | Повторить exact local sync идемпотентно; Telegram не вызывать |
| Local sync прошла, ledger ещё не записан | closing + external confirmed | Ledger append с тем же event/operation ID |
| Ledger append committed, receipt потерян | closing + ledger unknown | get_event/verify_receipt/checkpoint; не append с новым ID |
| Ledger подтверждён, cleanup не начат | closing + receipt | Запустить local cleanup exact generation |
| Cleanup частично выполнен | closing + cleanup checkpoint | Повторить batch cleanup идемпотентно; сверить row counts |
| Cleanup committed, operation status не обновлён | closed или closing + checkpoint | Проверить postconditions и завершить status |
| Backup восстановлен до удаления | restore gate blocked | Replay ledger до polling/workers |
| Ledger/key/checkpoint недоступен | startup blocked | Не принимать пользовательский трафик |

## 9. External ledger event contract

Обязательные поля события:
- schema_version;
- event_id (стабильный idempotency key);
- event_type privacy_revoke/account_delete;
- subject_token (HMAC псевдоним с key_version);
- generation_id и generation_no;
- operation_id;
- occurred_at UTC;
- procedure_version;
- prior_digest / integrity MAC;
- минимальный статус результата внешней отмены автопродления без charge ID и суммы.

Ledger API должен обеспечивать create-only idempotent append, durable receipt, exact get_event, monotonic sequence/checkpoint и проверку целостности. Timeout означает unknown. Никакого fallback на ту же основную БД.

Не включать прямой Telegram user ID, username, phone, финансовые ответы, AI prompts, charge ID, invoice payload, суммы и токены доступа. Любое дополнительное поле требует обоснования и согласования.

## 10. Local cleanup и postconditions

Cleanup должен выполняться по generation_id и ограниченным batch, с транзакционным checkpoint. Для каждой таблицы требуется явный владелец и политика:
- профиль/диагностика/progress/snapshots;
- plan links/revisions/tasks/schedule events;
- reminders/settings;
- AI consents/usage/requests/reconciliation metadata;
- expense breakdowns;
- незавершённые payment intents/recovery confirmations;
- consent projection/events — отдельная утверждённая retention policy;
- payment journals/subscriptions/chains/locks — отдельный bounded context, не удалять общим product cleanup.

Postconditions:
1. Ни одна product table не содержит строк exact closed generation.
2. Нет worker lease или pending delivery, способной обратиться к закрытому поколению.
3. Нет AI response/settlement, записываемого в новое поколение.
4. Незавершённые платежные намерения обработаны по явной payment policy, а не удалены без проверки.
5. Payment journal/chain не изменены, кроме точной отмены auto-renew в account_delete.
6. Ledger receipt/checkpoint проверен.
7. Operation status и cleanup checkpoint согласованы.

## 11. Restore replay

1. Restore только в изолированную базу.
2. До запуска polling, checkout, reminder worker и любых writers проверить ledger credentials/key versions/checkpoint.
3. Получить события после последнего подтверждённого checkpoint.
4. Проверить sequence continuity, integrity, schema version и subject/generation mapping.
5. Для каждого события применить идемпотентный cleanup только к указанному generation.
6. Для account_delete синхронизировать exact local subscription + chain только по отдельному сохранённому доказательству exact Telegram cancellation; Telegram API не вызывать.
7. Повторно проверить все postconditions.
8. Запуск приложения разрешается только после полного replay и ручного Go.
9. Если ledger, ключ, sequence или mapping неизвестны — startup остается blocked.

## 12. Минимальный fault-injection matrix

Общие:
1. два параллельных revoke одного generation;
2. revoke и diagnostic write одновременно;
3. revoke и reminder claim/send одновременно;
4. старый FSM/callback после close;
5. duplicate operation_id, identical payload;
6. duplicate operation_id, different payload;
7. DB crash до/после prepare commit;
8. ledger timeout до/после durable append;
9. cleanup crash после каждой таблицы/batch;
10. повторный replay тех же событий;
11. backup restore до revoke и до account_delete;
12. отсутствующая generation mapping / ambiguous legacy row;
13. ledger unavailable, corrupted event, sequence gap, unknown key version.

Account delete:
14. нет подписки;
15. подписка уже не auto-renew;
16. Telegram cancellation confirmed;
17. Telegram cancellation definite failure;
18. Telegram timeout/unknown outcome;
19. Telegram confirmed, local chain sync fails;
20. local sync succeeds, ledger append fails;
21. ledger receipt exists, cleanup fails;
22. replay после deletion не вызывает Telegram API и не включает subscription;
23. concurrent new checkout/renewal blocked while account_delete pending.

Для SQLite и PostgreSQL проверять одинаковые итоговые данные и отсутствие частичного состояния. Тестировать реальные fault points, не только mock возвраты.

## 13. Открытые решения до runtime реализации

- Независимый ledger provider, регион, цена и доступность; ничего не создавать до согласования.
- HMAC/encryption key ownership, rotation, escrow/recovery, access control.
- Юридическое основание и retention consent events, deletion ledger, payment/operational records.
- Можно ли повторно регистрироваться после /delete_me и как связать новые данные с новой generation.
- Политика активного оплаченного доступа после privacy revoke и account delete; технически отмена auto-renew не равна прекращению уже оплаченного срока.
- Как авторитетно проверять исход Telegram cancellation после timeout.
- Таблица соответствия всех product tables -> generation_id и политика ambiguous legacy rows.
- Правила удаления FSM/Telegram chat messages и внешних provider logs; текущая команда их не удаляет.
- Лимиты batch cleanup, RPO/RTO, мониторинг и операторская ответственность.

## 14. Реализационный порядок и ограничения

1. Утвердить внешний ledger/key/retention policy.
2. Реализовать generation foundation и consent event model в тестовом контуре.
3. Добавить durable operation journal и repository transaction contract.
4. Реализовать saga coordinator без включения production handlers.
5. Написать SQLite/PostgreSQL contract + fault-injection tests.
6. Проверить backup/restore + replay в изолированном контуре.
7. Провести полный callsite audit и проверить workers/FSM/payment boundary.
8. Только после acceptance и отдельного согласования включать runtime handlers.
9. Production миграции, инфраструктура, secrets, Telegram API и deployment требуют отдельного разрешения.

Никакие функции продукта не вырезаются и не откладываются: этот механизм повышает безопасность всех сценариев управления данными. Документ не является реализацией и не разрешает destructive operations.


## 15. Сверка контрактов и реализационного статуса (28.12.2026)

Повторная сверка чистых Python-контрактов выявила, что названия состояний в документах разных этапов проектирования пока не сведены к единому исполняемому контракту. До реализации требуется отдельная согласованная таблица переходов; нельзя механически переносить значения между документами.

### 15.1. Что сейчас определено в Python-модели

В `generation_models.py`:

- Generation state: `OPENING`, `ACTIVE`, `CLOSING`, `CLOSED`, `REPLAY_REQUIRED`.
- Generation operation status: `PREPARED`, `CLOSING`, `LEDGER_PENDING`, `APPLIED`, `COMPLETED`, `NEEDS_REVIEW`.
- Close reason: `PRIVACY_REVOKE`, `ACCOUNT_DELETE`.

В `generation_repository.py` operation хранит ссылку на точное поколение, fingerprint и один `GenerationOperationStatus`; это Protocol/DTO, не адаптер БД.

### 15.2. Расхождения, которые нельзя разрешать догадкой

- В разделе 4 этого документа operation state описан как `requested / closing / external_pending / ledger_pending / cleanup_pending / completed / needs_review / failed_retryable`.
- В разделе 15.1 `deletion-ledger-implementation-design.md` для generation указаны `active / revoking / deleted / superseded`, а для внешнего события — `prepared / applied / verified / failed_retryable / quarantined`.
- Эти значения не совпадают с текущими enum в `generation_models.py`. В частности, нельзя без решения приравнять `revoking` к `CLOSING`, `deleted` к `CLOSED`, `superseded` к `CLOSED` или `verified` к `COMPLETED`: их смысл и допустимые переходы должны быть закреплены отдельно.
- Следует разделить четыре независимые оси: состояние поколения, состояние close operation, состояние внешнего ledger event и результат restore replay. Один enum не должен подменять остальные.

### 15.3. Обязательное условие до source/schema implementation

До создания адаптеров и миграций необходимо утвердить:
1. Канонический словарь состояний и их владельцев.
2. Полную таблицу разрешённых переходов с expected row version и idempotency semantics.
3. Отдельные состояния неопределённого внешнего вызова, отсутствующей квитанции, подтверждённого ledger append и незавершённой локальной очистки.
4. Mapping между close operation и ledger event, включая повтор после потери ответа и восстановление после restore.
5. Терминальные и повторяемые состояния, включая правила для `REPLAY_REQUIRED`, `NEEDS_REVIEW` и quarantine.
6. Тесты, доказывающие, что повторный шаг не создаёт второе событие, не вызывает Telegram повторно и не открывает закрытое поколение.

Пока это не согласовано, существующие enum и документы являются проектными артефактами, а не разрешением реализовать close saga.

### 15.4. Текущая граница

На 28.12.2026 проверены чистые модели, Protocol, классификатор legacy-строк и planner миграционных партий. Конкретный GenerationRepository, GenerationUnitOfWork, close coordinator, внешний ledger adapter, миграции, replay worker и runtime startup gate не обнаружены в проверенной структуре ветки. Пользовательские handlers и storage продолжают работать по прежнему `user_id`-контракту.

Никакие source/schema/DB/provider/production изменения этим аудитом не выполнялись.

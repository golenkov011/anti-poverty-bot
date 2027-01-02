# Контракт восстановления после перезапуска и восстановления backup

Статус: архитектурная спецификация; runtime-реализация отсутствует.  
Область: recovery локального operation journal, generation state, независимого deletion ledger, локальных product данных и отдельного платёжного контура.

## 1. Цель и границы

Документ задаёт единый безопасный порядок:
- обычный перезапуск процесса без восстановления backup;
- продолжение незавершённых generation close/revoke/delete операций;
- восстановление SQLite/PostgreSQL из резервной копии;
- replay независимого журнала удалений до допуска приложения к обработке пользователей;
- отдельную сверку платежей и подписок без повторного вызова необратимых внешних операций.

Контракт дополняет:
- `generation-operation-coordinator-contract.md`;
- `generation-close-saga.md`;
- `generation-foundation-spec.md`;
- `generation-migration-matrix.md`;
- `backup-restore-runbook.md`;
- `deletion-ledger-implementation-design.md`.

Это не разрешение на миграцию production, подключение внешнего ledger, изменение инфраструктуры или запуск бота. Реальные provider, ключи, retention и юридические основания пока не утверждены.

## 2. Основные инварианты

1. **Fail closed:** пока состояние восстановления не доказано, polling, пользовательские handlers, AI, напоминания и другие workers не запускаются.
2. **Replay before serve:** после restore сначала проверяется целостность backup и replay deletion ledger, затем сверяются локальные операции; только после этого возможен startup.
3. **No blind external retry:** восстановление не повторяет Telegram cancellation/refund/payment API calls только потому, что локальная запись отсутствует или процесс завершился.
4. **Generation scoped:** deletion/revoke относится к конкретному generation ID, а не ко всем будущим данным того же субъекта.
5. **No resurrection:** закрытое поколение не может снова стать active из-за старого backup, старой FSM, очереди или отложенного события.
6. **Monotonic evidence:** sequence/checkpoint внешнего ledger не может быть уменьшен или заменён значением из backup.
7. **Payment isolation:** payment journal и entitlement не являются доказательством согласия на обработку product data; generation replay не должен автоматически выдавать/отзывать оплаченный доступ.
8. **Unknown means review:** неизвестный результат внешнего вызова, отсутствующий ключ, пропуск sequence, повреждённая подпись или неоднозначный charge ID переводят систему в ручную проверку.
9. **No network inside DB transaction:** внешние ledger/Telegram calls выполняются вне открытой транзакции; локальные изменения после ответа фиксируются отдельными короткими транзакциями.
10. **Idempotent recovery:** повторный запуск каждого recovery этапа безопасен и не создаёт дубликаты/повторные внешние эффекты.

## 3. Различать restart и restore

### 3.1 Обычный restart

Обычный restart использует ту же базу данных и тот же durable operation journal. При старте:
- проверить схему и версию приложения;
- получить recovery lease;
- найти операции в незавершённых состояниях;
- проверить lease expiry/fencing token;
- возобновить только шаги, для которых следующий эффект доказуемо безопасен;
- неизвестные внешние результаты отправить в review;
- проверить отсутствие generation в состоянии closing/replay_required без зарегистрированной операции;
- разрешить startup только при выполнении readiness gate.

Обычный restart не требует полного replay всей истории ledger, если локальный checkpoint и подписанная receipt цепочка доказуемо непрерывны и свежи. Политика максимального возраста checkpoint должна быть утверждена отдельно. При сомнении выполняется полный replay или startup блокируется.

### 3.2 Restore из backup

Restore считается отдельным режимом, даже если оператор восстановил базу в тот же endpoint. До подключения приложения необходимо явно установить recovery mode. Backup может быть старше последнего удаления, платежа, отмены подписки или локального checkpoint.

Восстановленная база считается недоверенной к запуску до:
- определения времени и идентификатора backup;
- проверки схемы и контрольных сумм;
- получения авторитетного checkpoint независимого ledger вне восстановленной БД;
- полного чтения ledger событий после checkpoint backup;
- применения всех относящихся к поколениям событий;
- сверки operation journal, generation states и внешних receipts;
- отдельной сверки payment/subscription bounded context;
- итоговой проверки постусловий и фиксации recovery report.

Нельзя брать «последний известный checkpoint» только из самой восстановленной БД: он может быть откатан вместе с backup.

## 4. Startup state machine

Предлагаемые состояния процесса:

- `BOOTSTRAP` — процесс запущен, внешние пользовательские входы закрыты.
- `SCHEMA_CHECK` — проверка схемы и совместимости.
- `RECOVERY_LEASED` — получена эксклюзивная recovery lease с fencing token.
- `LOCAL_JOURNAL_SCAN` — проверка незавершённых операций.
- `LEDGER_VERIFY` — проверка внешней цепочки, receipt и checkpoint.
- `DELETION_REPLAY` — применение событий к точным поколениям.
- `PAYMENT_RECONCILIATION` — только read-only сверка платёжных доказательств и локальных записей.
- `POSTCONDITION_CHECK` — агрегатные проверки и проверка инвариантов.
- `READY` — допускаются polling и workers.
- `NEEDS_REVIEW` — запуск пользовательского трафика запрещён; доступна только защищённая операторская диагностика.
- `FATAL_RECOVERY_ERROR` — автоматическое продолжение запрещено до исправления причины и нового recovery run.

Переходы только вперёд в рамках одного recovery run. Повторный запуск создаёт новый run ID, но использует idempotency keys исходных операций.

## 5. Recovery run и контрольные точки

Каждый запуск восстановления должен иметь durable идентификатор `recovery_run_id` и хранить:
- режим: restart или restore;
- идентификатор backup/snapshot, если применимо;
- schema version и application build/commit;
- начало/окончание этапов;
- внешний ledger checkpoint и максимальный проверенный sequence;
- число найденных/применённых/пропущенных событий;
- число закрытых поколений и оставшихся review items;
- результаты проверок платежей и подписок;
- итоговый статус, причины блокировки и оператора, принявшего ручное решение.

Recovery run не должен содержать Telegram ID, имена, телефоны, финансовые ответы, AI prompts, charge IDs или платёжные суммы в незашифрованном техническом логе. Для корреляции использовать operation ID, generation UUID и безопасный псевдоним в пределах утверждённой модели доступа.

Контрольная точка считается подтверждённой только после durable commit локального результата и проверки соответствующей внешней receipt. Внешний ledger checkpoint хранится вне backup domain и не может быть понижен восстановленной базой.

## 6. Алгоритм replay deletion ledger

1. Открыть приложение в recovery-only режиме; не запускать polling, AI и напоминания.
2. Проверить доступность ledger и получить подписанный/аутентифицированный checkpoint.
3. Сопоставить checkpoint backup с внешним checkpoint. Если база восстановлена из старого состояния, получить все события строго после сохранённого sequence.
4. Проверить непрерывность sequence, уникальность event ID, MAC/signature, schema version, key version, prior digest и receipt.
5. Проверить subject token + generation UUID/number. Не применять событие только по user ID/HMAC без поколения.
6. Для каждого события проверить допустимый переход состояния и точную привязку к поколению.
7. Записать локальный replay intent/receipt idempotently.
8. Установить поколению `closing` или `closed` согласно событию и завершить удаление только его product rows.
9. Удалить/инвалидировать связанные локальные FSM/session/cache artifacts, если они входят в реализованный и утверждённый scope.
10. Сохранить локальную ссылку на внешний receipt и applied sequence.
11. Проверить постусловия: нет product rows закрытого поколения; нет отправляемых задач/AI jobs; поколение нельзя реактивировать; новый generation разрешён только отдельным явным consent flow.
12. Продолжить со следующим событием. Любая неоднозначность переводит run в `NEEDS_REVIEW`.

Replay не должен вызывать Telegram cancellation API. Если событие удаления содержит ссылку на точное подтверждение отмены подписки, локальные subscription/chain projections синхронизируются отдельным идемпотентным шагом по exact original charge ID. Если подтверждение отсутствует, chain не угадывается и случай отправляется оператору.

## 7. Незавершённые операции и неизвестный исход

| Ситуация | Автоматическое действие | Запрещено |
|---|---|---|
| Операция создана, внешний вызов ещё не начат | Захватить lease и продолжить подготовленный шаг | Пропускать обязательные проверки |
| Ledger append вернул подтверждённую receipt | Проверить receipt и продолжить локальную фиксацию | Создавать новое событие с другим ID |
| Ledger append timeout / ответ потерян | Запросить событие по тому же event ID и проверить receipt | Слепо append с новым event ID |
| Telegram cancellation timeout | Read-only reconciliation авторитетным источником; иначе review | Повторять cancellation вслепую |
| Локальная очистка частично выполнена | Повторить exact-generation idempotent cleanup | Удалять по одному user ID без generation |
| Restore вернул active generation, а ledger содержит close | Применить close/replay до READY | Обслуживать пользователя из старой базы |
| Отсутствует HMAC/encryption key | Остановить recovery | Генерировать новый ключ и продолжать |
| Sequence gap / invalid MAC / unknown schema | Остановить recovery, review | Пропускать событие |
| Платёж есть в Telegram, но отсутствует локально | Поместить в payment reconciliation | Автоматически выдавать entitlement |
| Старый charge ID не совпадает с текущей chain | Review точной цепочки | Менять новую подписку |

## 8. Отдельная сверка платежей и подписок

Платёжный контур остаётся отдельным bounded context. После restore:
- не считать наличие платежа согласием на хранение финансового профиля;
- не считать отсутствие product generation основанием для автоматического возврата/отмены платежа;
- не выдавать entitlement по непроверенному orphan event;
- сверять exact charge ID, invoice payload, user, currency, amount, plan, expiry и цепочку подписки;
- не отменять повторно подписку в Telegram в ходе replay;
- если внешний статус auto-renew неизвестен, не перезаписывать его предположением из backup;
- сохранять paid-through expiry, если отмена renewal подтверждена, но срок уже оплаченного доступа ещё не истёк;
- любые несогласованные платежи, refunds или chain records переводить в operator review.

Результат сверки должен быть read-only до отдельной авторизованной операции. Recovery worker не является платёжным оператором и не принимает коммерческие решения.

## 9. Fencing, параллелизм и старые workers

- В каждый recovery run выдаётся возрастающий fencing token.
- Все операции записи recovery проверяют актуальность token непосредственно перед commit.
- Истёкшая lease не означает, что предыдущий процесс не выполнил внешний вызов.
- Новый владелец lease сначала проверяет operation journal и внешний результат по прежнему idempotency key.
- Старый worker с устаревшим token не может изменить generation, checkpoint или recovery status.
- На время recovery блокируются обычные product workers и пользовательские handlers.
- Если несколько экземпляров процесса стартовали одновременно, только один получает recovery lease; остальные остаются в закрытом режиме.
- Нельзя держать DB lock во время сетевого вызова ledger/Telegram.

## 10. Postcondition и readiness gates

Переход в `READY` разрешён только если все обязательные проверки true:

- schema migration завершена и совместима с текущим build;
- нет незавершённого recovery run с неизвестным статусом;
- внешний ledger доступен и цепочка проверена до требуемого checkpoint;
- нет sequence gaps, signature/MAC errors или неизвестных событий;
- все deletion events до checkpoint применены;
- нет активных product rows у закрытых поколений;
- нет незаблокированных workers/jobs для закрытых поколений;
- локальные operation intents согласованы с ledger receipts;
- все Telegram cancellation outcomes либо подтверждены, либо вынесены в блокирующий review;
- payment reconciliation не содержит критических неразрешённых расхождений;
- восстановление backup не нарушило политику удаления и retention;
- recovery report сохранён и доступен уполномоченному оператору.

Любое неисполненное условие означает `NEEDS_REVIEW` или `FATAL_RECOVERY_ERROR`, а не warning-only startup.

## 11. Наблюдаемость и операторская процедура

Минимальные метрики:
- recovery runs по режиму и итоговому статусу;
- длительность каждого этапа;
- ledger sequence lag;
- количество replay events и generations;
- количество retry/unknown outcomes;
- размер и возраст review queue;
- количество generation fence denials;
- payment/subscription mismatches;
- время до READY и количество блокировок startup.

Алерты:
- любой sequence gap или invalid signature;
- недоступность ledger при необходимости проверки;
- старение recovery lease и конкурирующие owners;
- повторяющийся unknown external outcome;
- закрытое поколение с оставшимися product rows;
- попытка worker отправить сообщение закрытому поколению;
- restore без успешного replay;
- длительный `NEEDS_REVIEW`.

Операторские решения должны быть аудируемыми: кто, когда, на каком доказательстве и какое точное действие разрешил. Ручное решение не должно стирать исходное событие или менять историю задним числом.

## 12. Проверки и fault injection

Перед runtime-внедрением необходимы SQLite и PostgreSQL contract tests, включая:

1. обычный restart без незавершённых операций;
2. restart после создания intent, но до внешнего вызова;
3. crash после внешнего ledger append до локального commit;
4. timeout ledger append при фактически сохранённом событии;
5. повторный replay того же event ID;
6. crash между двумя cleanup batches;
7. backup до deletion event и успешный replay после restore;
8. backup после части replay и повторный restore/replay;
9. restore с уменьшенным локальным checkpoint;
10. sequence gap и повреждённый MAC;
11. отсутствующий ключ и неизвестная schema version;
12. active generation в backup при close event во внешнем ledger;
13. повторный consent с новым generation после закрытого старого;
14. старый FSM callback после закрытия generation;
15. старый reminder worker после закрытия generation;
16. параллельный startup двух экземпляров;
17. истёкшая lease и устаревший fencing token;
18. Telegram cancellation timeout и последующее подтверждение;
19. отсутствие авторитетного Telegram cancellation evidence;
20. несовпадающий exact charge ID в subscription chain;
21. orphan Telegram payment без локальной записи;
22. refund pending во время backup/restore;
23. сохранение paid-through expiry при отменённом renewal;
24. частичная локальная синхронизация subscription и chain;
25. ledger недоступен при обычном restart;
26. ledger недоступен после restore;
27. review queue содержит нерешённый критический элемент;
28. worker не стартует до READY;
29. readiness не открывает polling при одном failed gate;
30. восстановление повторно не создаёт уведомления или платежные эффекты.

Тесты должны проверять и данные, и отсутствие запрещённых внешних вызовов. Использовать fake ledger/Telegram adapters; реальные provider calls в тестах не выполнять.

## 13. Решения, требующие отдельного утверждения

- Конкретный независимый ledger provider, регион, SLA, цена и failure domain.
- Хранение checkpoint/receipt и максимальный допустимый возраст checkpoint.
- Владение, резервирование, ротация и восстановление HMAC/encryption keys.
- Формат подписанного recovery report и полномочия оператора.
- Авторитетный read-only источник статуса Telegram subscription cancellation.
- Политика retention payment reconciliation и операционного журнала.
- Допустимость ограниченного operator-only режима при недоступном ledger.
- RPO/RTO, backup frequency, retention и независимое хранилище.
- Политика внешних Telegram messages/provider logs и FSM artifacts.
- Юридические основания и процедура ручного решения по спорным событиям.

## 14. Реализационный порядок

1. Утвердить ledger provider и key lifecycle.
2. Утвердить формат checkpoint, receipt и recovery run.
3. Реализовать recovery-only startup gate без подключения production handlers.
4. Реализовать fake adapters и контрактные тесты.
5. Реализовать локальный operation journal и fencing.
6. Реализовать ledger verification и generation-scoped replay.
7. Реализовать payment reconciliation как отдельный read-only этап.
8. Добавить мониторинг, review queue и операторский audit.
9. Провести restore из backup до deletion event и доказать отсутствие resurrection.
10. Провести fault injection и полный регрессионный прогон.
11. Провести privacy/security review и только затем рассматривать отдельное разрешение на runtime/production.

## 15. Текущий статус и запреты

Документ фиксирует проектный контракт, а не реализованное поведение. На момент создания:
- recovery state machine и startup gate в runtime не реализованы;
- внешний deletion ledger и key management не выбраны;
- backup schedule, независимое хранилище и автоматический restore/replay не подтверждены;
- Telegram cancellation read-only reconciliation не утверждён;
- fault-injection tests не выполнены;
- runtime tests и GitHub Actions не запускались;
- production, Infrlo, Neon production и secrets не изменялись.

До реализации и проверки нельзя считать безопасным восстановление старого backup для обслуживания реальных пользователей. Нельзя запускать polling/workers при незавершённом recovery. Никакие согласованные функции продукта не удаляются и не замораживаются этим контрактом.

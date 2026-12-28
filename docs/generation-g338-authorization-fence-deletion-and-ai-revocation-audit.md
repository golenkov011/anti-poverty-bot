# G338 — Аудит Authorization Fence, удаления аккаунта и отзыва согласий

Статус: статический аудит исходного кода активной ветки; runtime-изменения не выполнялись.
Дата: 28.12.2026.
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`.

## 1. Область и метод

Проверены:
- `user_authorization_fence.py`: модель и допустимые переходы fence;
- `transaction_uow.py`: интерфейсы purpose-bound UoW и lock order;
- `sqlite_payment_capabilities.py`: обязательность существующего fence и порядок fence -> payment lock;
- `payment_confirmation_service.py`: T2 settlement;
- `commercial_storage.py`: `revoke_privacy_consent`, `delete_account_data`, `revoke_ai_consent`, `begin_ai_request`, `_finish_ai_request`;
- `bot.py`: `/revoke_privacy`, `/delete_me`;
- `commercial.py`: `/ai_revoke`, `/ask`.

Это статический анализ GitHub-ветки. Не проверялись production DB, активные Telegram-сессии, реальные пользовательские записи, PostgreSQL runtime или параллельное исполнение тестов.

## 2. Что уже защищено

### 2.1 Платёжные UoW

Платёжные capabilities требуют существующую запись `user_authorization_fences`. Отсутствие записи приводит к fail-closed `AuthorizationFenceConflict`; автоматическое создание незаблокированной записи при чтении не выполняется.

В payment UoW установлен порядок:
1. lock существующего Authorization Fence;
2. lock payment scope;
3. читать/изменять платёжные данные и ExternalOperation.

T2 settlement проверяет `dispatch_blocked`. При заблокированном fence подтверждённое событие переводится в ручную проверку и не активирует entitlement.

### 2.2 Модель fence

Начальное состояние версии 0 должно быть заблокировано. Переходы используют expected version и compare-and-swap. `PRIVACY_REVOKE`, `AI_REVOKE` и `ACCOUNT_CLOSE` являются блокирующими причинами; только `AUTHORIZED_RESTORE` снимает блокировку.

Эти свойства полезны, но сами по себе не защищают от операций, которые не входят в тот же UoW и не меняют fence.

## 3. Подтверждённые пробелы

### 3.1 Отзыв общего согласия не устанавливает Authorization Fence

`revoke_privacy_consent(user_id)` открывает обычную транзакцию, удаляет согласие, профильные данные, AI-учёт, незавершённые intents и связанные записи, затем commit.

Внутри этой операции:
- не блокируется Authorization Fence;
- не выполняется переход `PRIVACY_REVOKE`;
- не приобретается payment lock;
- нет общей транзакционной границы с T2 settlement.

Следствие: отсутствие строки согласия останавливает последующие обычные проверки handler-ов, но не гарантирует остановку операции, прошедшей проверку до отзыва. Платёжная T2 операция, уже захватившая unblocked fence, может конкурировать с удалением данных. Для PostgreSQL это отдельная транзакционная гонка; фактическое состояние production не проверялось.

### 3.2 Удаление аккаунта не устанавливает Authorization Fence

`delete_account_data(user_id)` удаляет профильные и коммерческие пользовательские данные и помечает локальную subscription cancelled/auto_renew=0. Но сама функция не блокирует fence и не приобретает payment lock.

Команда `/delete_me` сначала вызывает внешний cancellation service (если найдена подписка), ждёт подтверждённый терминальный результат, а затем вызывает `delete_account_data`. Между этими шагами нет постоянного перехода fence в `ACCOUNT_CLOSE`.

Следствие: закрытие аккаунта не создаёт устойчивый запрет на новые payment/renewal операции. Особенно опасно окно после подтверждённой внешней отмены и до/после локального удаления, а также поздний recurring update. Внешняя отмена и удаление данных не составляют единую транзакцию, что нормально для распределённой операции, но для этого нужен заранее установленный fence и явное состояние восстановления.

### 3.3 Отзыв отдельного AI-согласия не устанавливает fence

`revoke_ai_consent(user_id)` только удаляет строку из `ai_consents` и фиксирует транзакцию. Он не использует `AI_REVOKE` и не синхронизирован с `begin_ai_request` или финализацией AI-запроса.

### 3.4 AI request может уйти провайдеру после отзыва согласия

В `/ask` проверки privacy consent, подписки и AI consent выполняются до подготовки запроса. Затем:
1. `begin_ai_request` создаёт durable reservation без повторной атомарной проверки обоих согласий;
2. выполняется внешний вызов `answer_financial_question`;
3. `settle_ai_request_by_id` закрывает usage reservation;
4. ответ отправляется пользователю.

Между проверками и внешним вызовом, а также во время ожидания ответа, пользователь может отозвать AI/privacy consent. Текущий код не устанавливает AI/privacy fence перед dispatch и не проверяет версию/состояние согласия после возврата провайдера перед доставкой ответа.

Возможные результаты:
- после удаления AI consent, но до вызова провайдера, запрос всё ещё может быть отправлен;
- после отзыва privacy consent, но до вызова провайдера, запрос всё ещё может быть отправлен;
- если revoke/delete удалил AI request ledger во время внешнего вызова, settlement может вернуть False, и ответ не будет отправлен, но сам запрос провайдеру уже ушёл;
- если settlement успел завершиться до отзыва, но отзыв произошёл до Telegram delivery, текущий handler всё равно отправит ответ, поскольку post-settlement consent/fence check отсутствует.

Это статически выводимые race windows, не подтверждённые инциденты production.

## 4. Сопутствующие наблюдения

- `revoke_privacy_consent` намеренно сохраняет payment ledger и subscription records; подписку пользователь должен отменять отдельно. Это отражено в пользовательском сообщении.
- `delete_account_data` сохраняет платёжный ledger, но удаляет payment intents; subscription row остаётся и помечается cancelled. Telegram chat history и provider logs остаются вне контроля этой функции.
- Обычные проверки согласия в handler-ах полезны для раннего отказа, но не заменяют атомарную fence-проверку в точке внешнего dispatch.
- Наличие fence в payment settlement не означает, что все пользовательские lifecycle writers используют его.
- `begin_ai_request` и `_finish_ai_request` имеют собственные транзакции/блокировки usage ledger, но они не разделяют lifecycle lock с отзывом согласия.
- Текущая обработка удаления сначала отменяет подписку, но не переводит fence в `ACCOUNT_CLOSE` перед внешним вызовом. Поэтому новый платёжный/renewal путь может конкурировать с удалением до устойчивого закрытия.

## 5. Приоритет

**P0 — lifecycle fence не охватывает revoke/delete.** Перед PostgreSQL production activation и реальными платными пользователями все пути отзыва согласия и удаления должны атомарно блокировать пользователя через один и тот же fence/lock order, иначе гарантия T2 settlement неполна.

**P0 — AI consent race.** Отдельное AI-согласие и общее privacy-согласие должны проверяться атомарно в точке reservation/dispatch; до внешнего AI вызова должен быть durable dispatch claim, связанный с версией fence/consent. После provider response требуется повторная проверка перед отправкой ответа пользователю. Политика по уже отправленному провайдеру запросу должна быть явной: revoke не может отменить уже выполненный внешний вызов, но должен блокировать новые вызовы и дальнейшую доставку, где это ещё возможно.

**P0 — account-close race.** `ACCOUNT_CLOSE` должен блокировать новые dispatch до начала внешней отмены подписки; подтверждённая отмена и локальное удаление должны продолжать контролируемую saga. Неопределённый внешний результат должен сохранять данные и fence в blocked/manual-review, а не снимать блокировку.

**P1 — восстановление и повторное согласие.** Снятие fence после нового согласия должно быть отдельным авторизованным переходом, не автоматическим побочным эффектом вставки строки согласия. Нужно определить, какие незавершённые операции могут продолжиться, а какие должны остаться в review.

## 6. Рекомендуемая последовательность реализации

1. Утвердить единый lifecycle contract для `PRIVACY_REVOKE`, `AI_REVOKE`, `ACCOUNT_CLOSE` и `AUTHORIZED_RESTORE`.
2. Ввести purpose-bound lifecycle UoW, который использует тот же физический transaction manager и lock order: Authorization Fence -> payment scope -> domain writes. Не добавлять независимый параллельный lock.
3. Для privacy revoke: в одной транзакции заблокировать fence, удалить разрешённые пользовательские данные/intents и зафиксировать revoke. Не удалять fence и не разблокировать его.
4. Для AI revoke: атомарно заблокировать AI dispatch/обновить AI consent state и зафиксировать revoke. Согласовать, блокирует ли AI revoke только AI или также общий финансовый обработчик; не использовать общий fence, если это без необходимости останавливает оплату.
5. Для account close: сначала durable `ACCOUNT_CLOSE` fence, затем saga отмены подписки; только после безопасного терминального результата удалить пользовательские данные. UNKNOWN/NEEDS_REVIEW сохраняет blocked fence и данные.
6. Для AI: `begin_ai_request` должен атомарно проверить согласия и захватить dispatch capability перед provider call; reservation ledger не должен считаться доказательством согласия. После ответа провайдера проверить актуальность fence/consent перед доставкой. Не делать сетевой вызов внутри DB transaction.
7. Добавить тесты конкурентных interleavings для SQLite и PostgreSQL adapter contract: revoke-before-claim, revoke-after-claim-before-provider, revoke-during-provider, revoke-after-settlement-before-delivery; delete-vs-T2 settlement; delete-vs-recurring update; restart/unknown outcomes.
8. Проверить все writers/handlers и фоновые задачи на общий lifecycle contract. Один лишь grep по именам функций не заменяет проверку транзакционных границ.

## 7. Что не менялось

- Исходный код и тесты не изменялись.
- Не добавлялись DDL, миграции, таблицы или bootstrap logic.
- Не менялись production DB, Neon, Infrlo, Telegram API, env flags, CI, `main`.
- Не выполнялись merge, deploy или внешние действия.
- Python tests не запускались.
- Не проверялись реальные пользовательские записи или production race outcomes.

## 8. Связанные контракты

- G325 — Authorization Fence bootstrap blocker.
- G326 — lifecycle contract.
- G327 — writer coverage.
- G323/G324 — privacy revoke gate and race audits.
- G328 — legacy payment locks audit.
- G329 — fenced admin payment review.
- G330 — recovery policy.

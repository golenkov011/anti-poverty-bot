# G334 — Возвраты, продления и расхождения состояния Telegram (28.12.2026)

## Область проверки

Проверена активная ветка `integration/final-diagnostic-polling-postgres-2026-12-21`:
- `commercial.py`: административная команда `/refund`, предварительная отмена автопродления и сверка истории Telegram Stars;
- `payment_refund_service.py`: резервирование, dispatch и reconciliation возврата;
- `subscription_cancellation_service.py`: единая операция отключения автопродления;
- `sqlite_payment_capabilities.py`: финализация возврата и корреляция платежа с цепочкой;
- `transaction_uow.py`: контракт RefundChainCandidate;
- тесты возврата и pure resolver.

Это статический аудит исходников и тестовых сценариев. Production DB, реальные Telegram Stars transactions и production-поведение не проверялись.

## Основной вывод

Основная модель возврата безопасна в нескольких важных отношениях:
- платёж резервируется до вызова Telegram;
- внешний refund вызывается не более одного раза при неопределённом исходе;
- подтверждённый возврат атомарно фиксирует payment ledger, связанные inbox/review записи и ExternalOperation;
- возврат промежуточного платежа не отзывает более поздний активный entitlement;
- отсутствие положительного доказательства в Telegram history не трактуется как доказательство отсутствия возврата.

При этом обнаружен разрыв в защите от рассогласования локального флага подписки и состояния самой subscription chain. Он закрыт source-only изменением в этой ветке.

## G334.1 — Найденный дефект: локально выключено, в chain всё ещё enabled

До исправления:
1. `/refund` перед возвратом проверял локальное поле `subscriptions.auto_renew`.
2. Если оно было false, предварительная отмена Telegram могла быть пропущена.
3. `payment_refund_service._reserve` проверял существующую cancellation ExternalOperation, если она найдена, но не требовал доказанного выключения автопродления в самой chain, когда такой операции не было.
4. Поэтому текущий или исходный charge мог пройти в Telegram refund при состоянии chain `auto_renew='enabled'` или `unknown`, несмотря на локальное `subscriptions.auto_renew=0`.

Это не доказывает, что в production есть такая запись. Это доказанный статическим анализом небезопасный путь при наличии такого расхождения.

Риск: локальная система может зафиксировать возврат и закрыть entitlement, хотя внешняя цепочка Telegram всё ещё допускает последующие списания. Следующий charge тогда попадёт в конфликт или ручную проверку, но пользователь уже мог быть списан повторно.

## G334.2 — Исправление в активной ветке

Изменены:
- `transaction_uow.py`: RefundChainCandidate теперь содержит `auto_renew` из provider-chain ledger.
- `sqlite_payment_capabilities.py`: чтение refund chain candidate включает точное поле `c.auto_renew`.
- `payment_refund_service.py`: если возвращаемый charge является исходным charge цепочки или её текущим последним charge, dispatch разрешается только при `candidate.auto_renew == 'disabled'`. Значения `enabled` и `unknown` переводят запрос в `NEEDS_REVIEW` до создания refund ExternalOperation и до вызова Telegram.
- `tests/test_payment_refund_service.py`: добавлен regression test для локального `auto_renew=0` при provider-chain `enabled` и `unknown`; ожидается `NEEDS_REVIEW`, ноль provider calls, payment остаётся `paid`, ExternalOperation не создаётся.
- Тестовые fixtures приведены к согласованному состоянию «автопродление выключено»; сценарий промежуточного платежа отдельно сохраняет включённую более позднюю цепочку.
- `tests/test_refund_chain_resolver.py`: обновлён контракт тестового кандидата.

Изменение не требует DDL или миграции: поле `auto_renew` уже хранится в `telegram_subscription_chains`.

## G334.3 — Возврат текущего и промежуточного платежа

### Возврат текущего последнего charge

- Финализатор отзывает entitlement только при точном совпадении `subscriptions.last_payment_charge_id` с возвращаемым charge.
- Для текущего charge теперь дополнительно требуется provider-chain `auto_renew='disabled'`.
- Если состояние неизвестно или включено, возврат автоматически не отправляется.

### Возврат исходного charge после последующих продлений

- Исходный charge связан с chain, даже если позже появился более новый платёж.
- В пользовательском handler исходный charge считается связанным с подпиской; при локально включённом автопродлении сначала выполняется cancellation.
- При успешном возврате исходного платежа более поздний entitlement не должен автоматически отзываться, если `last_payment_charge_id` уже указывает на другой charge.
- Chain переводится в `review_required`, чтобы оператор проверил последствия возврата для всей последовательности.

### Возврат промежуточного renewal

- Если charge не является ни `initial_charge_id`, ни `last_charge_id`, он не должен отключать актуальное автопродление только из-за возврата старого платежа.
- Текущий код отзывает entitlement только при совпадении последнего charge; более поздний оплаченный доступ сохраняется.
- Chain помечается `review_required` для ручной сверки.
- Существующий тест `test_refunding_intermediate_renewal_preserves_newer_active_entitlement` проверяет сохранение более позднего доступа.

## G334.4 — Неопределённый исход и история Telegram

Подтверждено по коду:
- `True` от refund API ведёт к атомарной локальной финализации.
- `False`, исключение или отмена coroutine переводят ExternalOperation в `UNKNOWN`; повторный вызов refund API не выполняется вслепую.
- При `UNKNOWN` / `NEEDS_REVIEW` handler пытается получить положительное подтверждение через Telegram Stars history.
- Доказательство принимается только при точном transaction ID, совпадающем с исходным charge ID, и receiver user ID, совпадающем с владельцем платежа; требуется завершённая выборка истории.
- Отсутствие совпадения или неполная выборка не создают `NO_EFFECT` и не разрешают повторный refund.

## G334.4.1 — Уже подтверждённый возврат при включённой chain

Отдельно важно различать новый dispatch и reconciliation уже совершённого внешнего эффекта:
- новый refund dispatch блокируется, если current/original charge связан с chain, у которой `auto_renew` не равно `disabled`;
- если refund уже был отправлен до этого guard и Telegram history теперь содержит точное положительное доказательство, reconciliation должна зафиксировать состоявшийся возврат, а не скрывать его;
- локальный финализатор переводит chain в `review_required`; при совпадении текущего last charge он также закрывает локальный entitlement и ставит локальный `auto_renew=0`;
- однако сам этот ledger finalize не вызывает Telegram cancellation и не доказывает, что внешнее автопродление выключено;
- существующий `/cancel_chain` не является готовым recovery-путём после refund: cancellation snapshot требует `subscriptions.status='active'`, `telegram_subscription_chains.state='active'` и исключает платежи со статусами `refund_pending/refunded`; refund finalizer переводит chain в `review_required`, а актуальный charge может перевести subscription в `cancelled`;
- cancellation claim также блокирует chain, если по тому же workflow уже существует refund ExternalOperation. Поэтому после подтверждённого refund при всё ещё включённом provider auto-renew обычная bot cancellation service не может безопасно выполнить отключение.

Это отдельный P0 recovery gap. До появления специально спроектированного и протестированного post-refund cancellation workflow оператору потребуется отдельная утверждённая процедура на стороне Telegram; нельзя считать, что команда `/cancel_chain` закроет этот случай. Такой workflow меняет внешний provider state и требует отдельного scope/approval; в G334 он не реализовывался.

Поэтому положительное доказательство возврата подтверждает только возврат конкретного платежа. Оно не подтверждает прекращение будущих списаний. До устранения расхождения нельзя сообщать пользователю, что автопродление точно отключено.

## G334.5 — Что остаётся ручной проверкой

1. Любое расхождение `subscriptions.auto_renew` и `telegram_subscription_chains.auto_renew`.
2. Chain с `auto_renew='unknown'`.
3. Cancellation ExternalOperation в `UNKNOWN`, `NEEDS_REVIEW`, `RUNNING` или с legacy identity без workflow correlation.
4. Возврат, для которого нельзя однозначно определить единственную chain.
5. Refund history, не содержащая точного положительного подтверждения.
6. Refund промежуточного платежа, после которого chain становится `review_required`.

Нельзя автоматически включать автопродление, отзывать более поздний доступ или повторять внешний refund по одному лишь локальному статусу.

## Проверка и ограничения

- Регрессионный тест сначала добавлен отдельным коммитом до реализации исправления.
- Затем изменён контракт RefundChainCandidate, SQLite reader и refund service; тесты синхронизированы с новым precondition.
- После изменений файлы повторно получены из активной ветки; наличие guard и тестовых сценариев подтверждено чтением GitHub contents.
- Python tests не запускались: локальный clone/pytest недоступен из-за DNS-сбоя GitHub, GitHub Actions quota ранее была исчерпана до 01.01.2027. Следовательно, нельзя заявлять RED/GREEN runtime verification или успешный полный suite.
- Не менялись DDL, миграции, production DB, Telegram API, Neon, Infrlo, CI-настройки, main branch; merge и deploy не выполнялись.

## Коммиты

- Regression test: `1a34cf8c2e29d65103a1ebabe945738982519b9f`
- Contract: `6c982a4696f2166ba143bccba6a613aa4e9d718f`
- SQLite reader: `3cd8a38c5bbc87d3805f15243a6d8695aceaba61`
- Refund guard: `810f573e390ee50996c3756977c5cb478b8f7233`
- Test fixture alignment: `8fb52cc079715c31dab3dd96fc105754a19223fe`
- Resolver contract test: `6939cacb442b640c34ca8bbf2d5395c83ee3a5a9`
- Fixture consistency: `93ced3a249b06178fbe7ca03a1f908327cb1f9a7`
- Enabled/unknown regression coverage: `554e6d5c3c8deb2972e505618637ab7894a8b6be`

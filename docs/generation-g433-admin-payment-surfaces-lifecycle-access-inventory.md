# G433 — актуальный inventory административных платёжных поверхностей и lifecycle-gates

Дата: 29.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Проверенный HEAD: `e93b6d12f59b885969ba35c4dff4bcaeb4c9de65`  
Проверенный snapshot: `commercial.py` `84438912c40b1c1030b1477a7b0b64c3dd07a564`; `commercial_storage.py` `c6bacd7495c06e92f901a3b50fdeba1dba7ae6e9`.

Статус: статический source audit. Код и тесты не изменялись; тесты не запускались.

## 1. Вывод

В актуальном snapshot все найденные административные message handlers проверяют `ADMIN_TELEGRAM_ID` и наследуют private-chat filter коммерческого router (ранее подтверждено G188/G190; router setup в текущем snapshot не менялся в проверенном участке).

Но это не означает lifecycle authorization. Большинство read-only payment queues читают retained evidence без проверки Authorization Fence и privacy acceptance. Это согласуется с историческим разделением: payment evidence сохраняется при privacy revoke/account close. Следовательно, администраторский просмотр retained evidence после revoke/close технически возможен.

Обнаружено и более серьёзное отдельное несоответствие: first-payment и renewal recovery runtime/storage paths по-прежнему используют отдельный `payment_user_locks` и не показывают проверку Authorization Fence в тех проверенных recovery функциях. Это уже не просто read disclosure: recovery может менять entitlement/chain и auto-renew. Исторический G330 фиксировал такой post-revoke риск; текущая проверка подтверждает, что ключевые recovery функции всё ещё начинаются с обычного `get_db()`, читают confirmation/candidate, а затем блокируют только `payment_user_locks`. Это нужно считать открытым высоким риском, а не закрытым старым аудитом.

## 2. Поверхности только для чтения

| Команда | Выводимые данные | Источник/действие | Lifecycle gate в проверенном handler |
|---|---|---|---|
| `/ops_status` | Счётчики очередей и возраст старейших записей, без user IDs/charge IDs | `get_operational_queue_summary()` | Admin ID; fence не проверяется; низкая детализация |
| `/ops_external_pending` | operation ID, домен, тип, provider, статус, timestamps | `list_unresolved_external_operations(limit=50)` | Admin ID; fence не проверяется; раскрывает внутренние идентификаторы операций |
| `/chain_cancel_pending` | initial charge ID, user ID, admin ID, timestamps, status | `list_chain_cancel_confirmations(limit=100)` | Admin ID; fence не проверяется |
| `/payment_reconcile` | charge ID, user ID, plan, amount, paid date из Telegram Stars history | Telegram history scan | Admin ID; внешний read Telegram; локальный fence не проверяется |
| `/payment_review` | charge ID, user ID, recurring class, amount, currency, expiry, free-text reason | `list_confirmed_payment_reviews()` | Admin ID; fence не проверяется; reason является untrusted text |
| `/payment_recovery_pending` | charge ID, user ID, admin ID, auto-renew selection, status, timestamp | `list_payment_recovery_confirmations()` | Admin ID; fence не проверяется |
| `/payment_events` | charge ID, user ID, invoice payload, amount/currency, recurring flags, expiry, inbox status/reason/time | `list_pending_telegram_payment_events()` | Admin ID; fence не проверяется; payload раскрывается |
| `/subscription_chains` | user ID, plan, initial/last charge IDs, expiry, auto-renew, chain state | `list_telegram_subscription_chains()` | Admin ID; fence не проверяется |
| `/subscription_audit` | user IDs, plan, amount, payment counts, invoice payloads, sample charge IDs, dates | Telegram Stars history scan + local correlations | Admin ID; fence не проверяется; внешний read Telegram |

`/ops_status` — единственная из перечисленных поверхностей с агрегированным ответом без прямых идентификаторов пользователя/платежа. Это не делает её универсально безопасной для всех будущих полей: любое расширение должно пройти отдельный review.

## 3. Поверхности с изменением состояния или внешним эффектом

| Команда | Что делает | Подтверждённая граница | Нерешённый lifecycle вопрос |
|---|---|---|---|
| `/payment_event_review CHARGE_ID` | Переводит exact inbox event в review | Текущий handler вызывает fenced `review_telegram_payment_event()`; G329 bypass исправлен | Review-only операция после revoke допустима ли и какой минимальный evidence нужен? |
| `/payment_event_reconcile CHARGE_ID` | Помечает inbox processed только при доказанном уже существующем entitlement | G412 fenced UoW, exact entitlement proof; не выдаёт доступ | Требуется явная policy для доступа к retained evidence после revoke/close |
| `/payment_recover` + `/confirm_payment_recover` | Может создать payment row и восстановить first-payment subscription/entitlement, принимает операторское auto-renew | Two-step admin confirmation, повторная сверка immutable evidence, payment_user_locks | В проверенных prepare/claim/recover functions отсутствует Authorization Fence; post-revoke/close recovery риск остаётся |
| `/payment_renewal_recover` + `/confirm_payment_renewal_recover` | Может восстановить renewal payment и продлить текущую chain/subscription | Two-step confirmation, exact renewal evidence и per-user payment lock | Та же проблема: проверенные функции используют payment_user_locks; fence gate не обнаружен |
| `/cancel_chain` + `/confirm_cancel_chain` | Отключает auto-renew в Telegram | Two-step admin confirmation; execution идёт через unified cancellation service с fence-first/payment lock contract | Подготовка confirmation читает chain и создаёт confirmation без явной fence-проверки; нужна policy для revoke/close |
| `/refund USER_ID CHARGE_ID` | Может отменить auto-renew, вызвать Telegram refund, изменить payment/entitlement и уведомить пользователя | Unified refund/cancellation services с ExternalOperation, точной сверкой и неизвестный исход не повторяется вслепую | Нужен lifecycle policy для действий после revoke/close и для account-close compensation |

Для `/payment_event_review` подтверждён fenced service путь; G329 документировал прежний обход и его исправление. Не следует повторно считать этот обход открытым.

## 4. Что не следует смешивать

1. **Администраторская аутентификация** — sender ID и private-chat router filter.
2. **Lifecycle authorization** — Authorization Fence, privacy consent, account-close state.
3. **Доказательство оплаты** — exact Telegram event/Stars history/payment ledger.
4. **Разрешение внешнего эффекта** — отдельная capability и workflow для refund/cancellation.
5. **Правовое основание и retention** — цель/основание/минимальный набор/срок хранения и доступ.

Наличие первого и третьего не заменяет второе, четвёртое или пятое.

## 5. Приоритеты и рекомендуемый порядок исправления

### P0 — recovery mutation после revoke/close

До продаж нельзя считать безопасным recovery только потому, что оператор дважды подтвердил команду. Требуется отдельный узкий fenced recovery UoW:
- определить допустимость recovery при `PRIVACY_REVOKE` и `ACCOUNT_CLOSE`;
- блокировать Authorization Fence перед payment lock;
- в одной транзакции повторно читать confirmation, event/review/payment/intent/chain и fence;
- если account close fence уже победил до entitlement commit, не восстанавливать доступ;
- если Telegram payment доказан, но выдача доступа запрещена, сохранить evidence и направить в предусмотренный compensation/refund/manual-review путь, не теряя платеж;
- auto-renew не включать только на основании операторского значения, если нет доказательства пользовательского основания;
- покрыть race-тестами с privacy revoke/account close и обоими recovery workflow.

Не менять эти пути без отдельного implementation approval и исполнимого TDD gate.

### P1 — унифицированный доступ к retained payment evidence

До появления `/payment_case` определить централизованную read policy и применить её ко всем персональным очередям/досье:
- после `PRIVACY_REVOKE` обычный admin dossier по умолчанию закрыт до legal/owner decision;
- после `ACCOUNT_CLOSE` обычный read path закрыт; только purpose-bound recovery/close workflow может читать минимальные нужные поля;
- не делать общий запрет, который мешает законному возврату/обязательному учёту;
- не использовать privacy consent как единственное юридическое основание для бухгалтерского хранения; это требует legal review;
- audit sensitive reads без payload, raw charge details в общих логах, HMAC/fingerprint или финансового профиля.

### P2 — минимизация существующих очередей

- убрать invoice payload из обычного `/payment_events` output, если оператору достаточно charge ID + короткого безопасного reference;
- не выводить свободный `reason` из `/payment_review` без sanitization/allow-list;
- рассмотреть замену глобальных очередей на агрегированное состояние + exact-case lookup;
- ограничить поля `/ops_external_pending` и `/chain_cancel_pending` минимально необходимыми;
- не менять поведение до оценки операторского runbook и тестов.

## 6. Открытые решения владельца

Нужно отдельно утвердить:
1. Может ли оператор после `PRIVACY_REVOKE` только сверить retained payment evidence, не меняя доступ?
2. Разрешено ли recovery/renewal entitlement после `PRIVACY_REVOKE`, если exact Telegram payment подтверждён?
3. Разрешено ли менять auto-renew после revoke без нового явного пользовательского действия?
4. Что окончательно запрещает `ACCOUNT_CLOSE`: восстановление entitlement, изменение auto-renew, оба действия или только обычное пользовательское использование?
5. Какие минимальные payment fields и сроки хранения нужны для accounting/refund/dispute по применимому российскому праву?

До этих решений безопасная инженерная граница: не реализовывать dossier read access после revoke/close и не запускать recovery mutations после blocked fence; сохранять доказательства и направлять неопределённые случаи в manual review. Это временная fail-closed рекомендация, не юридическое заключение.

## 7. Проверки и ограничения

- Проверены актуальные handler slices в `commercial.py` и точные storage functions в `commercial_storage.py`.
- Сверены G329, G330, G187, G188, G190; более старые findings не приняты автоматически — проверены по текущим call sites.
- Router-level private-chat filter и admin sender checks остаются отдельными границами.
- Не проверялись callback handlers, Telegram production, реальные admin chat logs, DB contents, Neon, provider dashboard или legal advice.
- Тесты не запускались. Не выполнялись изменения кода, SQL/DDL, миграции, DB/Neon, Telegram calls, CI, merge или deploy.

## 8. Следующий этап

G434 — узкий adversarial audit recovery/fence race: определить exact transaction boundaries для first-payment и renewal recovery, кто должен выигрывать при гонке с `PRIVACY_REVOKE`/`ACCOUNT_CLOSE`, и какой compensation path сохраняет подтверждённый платёж без повторной выдачи доступа. Только контракт и тестовая матрица; без кода и DDL.

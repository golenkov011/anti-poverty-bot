# G434 — adversarial recovery / Authorization Fence race contract

Дата: 29.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Базовый HEAD: `64690c1e20d7780abc4150bd31742ebb1bacc3e1`  
Статус: архитектурный контракт и тестовая матрица; implementation approval не запрашивался и не предполагается.

## 1. Цель и подтверждённая поверхность

Проверить first-payment и renewal recovery против `PRIVACY_REVOKE` и `ACCOUNT_CLOSE`, включая гонки между подготовкой/подтверждением recovery и lifecycle transition.

Проверены текущие функции `commercial_storage.py`:
- `prepare_payment_recovery_confirmation` (строки около 1172);
- `claim_payment_recovery_confirmation` (около 1237);
- `recover_confirmed_first_payment` (около 1286);
- `prepare_payment_renewal_recovery_confirmation` (около 4053);
- `recover_confirmed_renewal_payment` (около 4086);
- A3 lifecycle capability в `sqlite_user_data_capabilities.py`.

Текущие recovery функции используют `get_db()`, `payment_user_locks`, повторное чтение confirmation/evidence и атомарно коммитят payment/review/inbox/subscription/chain изменения. Но они не читают и не блокируют `user_authorization_fences`. Наличие per-user payment lock не сериализует recovery с A3 privacy/account-close переходом, если lifecycle transaction не использует ту же блокировку в одном порядке.

## 2. Точная семантика гонок

### 2.1 Общая точка сериализации

Все операции, которые могут изменить entitlement, payment recovery state, subscription chain или auto-renew, должны участвовать в одном per-user serialization order:

1. открыть одну транзакцию;
2. определить owner только по минимальному идентификатору, который ещё не считается полномочием;
3. получить Authorization Fence для этого user;
4. повторно прочитать owner и все источники после fence;
5. если fence отсутствует/повреждён/неразрешён — fail closed;
6. проверить lifecycle state;
7. только затем получить payment lock;
8. заблокировать и повторно прочитать recovery confirmation;
9. повторно проверить exact event/review/payment/intent/subscription/chain evidence;
10. выполнить все локальные mutations в той же транзакции и commit.

Ни подготовка, ни claim, ни ранее выданный admin confirmation не являются authorization на момент commit. Подготовка может устареть; claim только резервирует одноразовое подтверждение; финальная транзакция должна принять решение заново.

Для SQLite используемый write transaction должен сохранять serialization semantics `BEGIN IMMEDIATE` до чтения fence. Для PostgreSQL нужна реальная row lock/serialization policy на fence и точный порядок `fence -> payment scope -> confirmation`; простое чтение без `FOR UPDATE` не является эквивалентом. PG recovery adapter сейчас не считается реализованным этим контрактом.

### 2.2 Кто выигрывает

- Если recovery первым получил и удерживает fence lock, проверил разрешённое состояние и закоммитил entitlement, то последующий revoke/close выполняется после него. Revoke удаляет revocable product data; account close начинает закрытие и далее отменяет автопродление. Уже завершившаяся до lifecycle transition операция не должна задним числом объявляться несуществовавшей.
- Если revoke/close первым закоммитил blocked fence, recovery после получения fence обязан остановиться до изменения payment/intent/subscription/chain/review/inbox. Нельзя восстановить entitlement, продлить подписку или включить auto-renew.
- Если результат lifecycle transition или commit неизвестен, recovery не повторяет mutation вслепую. Оно возвращает manual review / NEEDS_REVIEW и сохраняет платёжные evidence.
- Нельзя принимать решение по времени на клиенте, времени Telegram update или порядку сообщений администратора. Победитель определяется только сериализованным commit в БД.

### 2.3 Отдельно: подготовка и claim

`prepare_payment_recovery_confirmation` и `prepare_payment_renewal_recovery_confirmation` сейчас создают/обновляют pending confirmation без fence. Они должны быть read/write fenced operations: сначала fence, затем exact evidence. При blocked fence они не должны создавать pending confirmation.

`claim_payment_recovery_confirmation` сейчас переводит pending в processing без fence. Claim не выдаёт entitlement, но позволяет продолжать workflow после lifecycle transition. Поэтому claim должен также проверять fence и lifecycle state, либо быть чисто технической резервацией, которая в любом случае не обходит обязательный финальный fence check. Рекомендуется fence-check и здесь для сокращения бесполезных claims, при обязательном повторном check в финальной транзакции.

## 3. Различия политик для трёх lifecycle states

### 3.1 Разрешённый fence / действующий аккаунт

- First-payment recovery может восстановить локальный entitlement только при exact Telegram payment evidence, точном intent и review/inbox identity, валидном сроке и отсутствии другого conflicting entitlement.
- Renewal recovery может изменить expiry только для уже существующей active subscription/chain и только при exact renewal evidence.
- Эти recovery пути не должны автоматически включать auto-renew из выбора администратора. Admin-selected `enabled` не доказывает волеизъявление пользователя.
- До отдельного proof contract safest behavior: сохранять ранее доказанное состояние auto-renew; если его нельзя доказать — не включать его и переводить несовпадение в manual review. Отдельная команда/пользовательское действие может изменить auto-renew только через утверждённый provider workflow.

### 3.2 `PRIVACY_REVOKE`

A3 удаляет product rows и consent, но намеренно сохраняет payment ledger, subscriptions, ExternalOperation и Telegram payment evidence. Обычный revoke не переводит subscription в cancelled.

Рекомендуемая политика до owner/legal decision:
- не восстанавливать и не продлевать entitlement через административный recovery;
- не включать и не менять auto-renew;
- не удалять подтверждённый платёж и не превращать его в «неуспешный»;
- оставить inbox/review evidence в текущем unresolved/manual-review состоянии;
- если подтверждённый платёж требует возврата, использовать отдельный approved refund workflow с его собственными lifecycle/actor правилами, а не recovery;
- повторное пользовательское согласие после `PRIVACY_REVOKE` — отдельная явная операция. После неё возможный recovery должен быть заново разрешён и проверен; старое admin confirmation не переиспользуется.

Это временная защитная продуктовая рекомендация. Юридическое основание сохранения payment evidence и точный срок хранения должны быть определены отдельно.

### 3.3 `ACCOUNT_CLOSE`

A3 начинает close с durable blocked fence до внешней отмены Telegram. Поэтому `ACCOUNT_CLOSE` является необратимым для обычного consent restore и должен блокировать entitlement recovery независимо от того, успела ли account-close процедура удалить product rows.

Рекомендуемая политика:
- запретить first-payment recovery, renewal recovery и любые entitlement UPSERT/expiry updates;
- запретить административное изменение auto-renew через recovery;
- не удалять payment ledger/inbox/review/ExternalOperation evidence;
- разрешить только отдельные purpose-bound close/refund/cancellation workflows, нужные для завершения close или возврата денег; они не должны восстанавливать доступ;
- если close cancellation outcome UNKNOWN/NEEDS_REVIEW, оставлять account закрытие в незавершённом review состоянии, не разрешая recovery «починить» его включением entitlement;
- обычная повторная регистрация не снимает старый close fence автоматически. Re-link/re-registration требует отдельной owner-approved процедуры identity binding, не входит в этот контракт.

## 4. First-payment vs renewal: точные последствия

| Сценарий | First-payment recovery | Renewal recovery |
|---|---|---|
| Fence разрешён | Может создать/обновить entitlement при exact evidence | Может продлить только уже active entitlement |
| `PRIVACY_REVOKE` | Блокировать recovery до явного нового разрешения | Блокировать recovery до явного нового разрешения |
| `ACCOUNT_CLOSE` начат, Telegram cancellation ещё выполняется | Блокировать; не допускать subscription UPSERT | Блокировать; не допускать expiry/chain update |
| `ACCOUNT_CLOSE` завершён, subscription cancelled | Блокировать; не допускать повторный status=active | Уже отсекается active-status predicate, но fence check всё равно обязателен |
| Точный платёж доказан, entitlement запрещён | Сохранить evidence, manual review/refund path | Сохранить evidence, manual review/refund path |
| auto-renew выбран администратором | Это не пользовательское разрешение | Это не пользовательское разрешение |

G330 корректно уточняет историческое поведение: renewal recovery после полностью завершённого старого account-delete сам по себе не проходит `status='active'` predicate; first-payment UPSERT исторически мог восстановить cancelled subscription. Текущий A3 durable `ACCOUNT_CLOSE` fence должен стать главным запретом для обоих путей, а не полагаться только на status predicate.

## 5. Сохранение подтверждённого платежа без выдачи доступа

Платёжное событие и право на продукт — разные факты.

Если Telegram payment evidence exact и подтверждён, но lifecycle fence запрещает entitlement:
1. сохранить immutable Telegram event и provider identity;
2. не переводить event в `processed` как будто entitlement уже settled;
3. не создавать/не менять payment intent на `paid`, если это изменение является частью запрещённого recovery settlement; если отдельный immutable payment receipt storage contract существует, использовать его только для записи факта получения, не entitlement;
4. не создавать subscription/chain и не менять expiry;
5. оставить `needs_review` / unresolved state с безопасным reason code;
6. операторский case должен показывать «платёж подтверждён, предоставление доступа заблокировано lifecycle state; требуется возврат или ручное решение», а не «оплата не прошла»;
7. refund выполняется отдельной approved ExternalOperation workflow, с точной связью refund -> original charge и без активации entitlement;
8. отсутствие refund proof не означает, что возврат не был выполнен; UNKNOWN/NEEDS_REVIEW остаётся на ручной сверке.

Не создавать искусственную ExternalOperation для recovery и не помечать событие refunded без точного positive provider evidence.

## 6. Обязательные инварианты

- **F1:** ни одна recovery mutation не коммитится при `PRIVACY_REVOKE` или `ACCOUNT_CLOSE`.
- **F2:** проверка fence и mutation находятся в одной транзакции/serialization boundary.
- **F3:** fence проверяется раньше payment lock; confirmation и evidence повторно читаются после fence/payment locks.
- **F4:** prepared/claimed confirmation не переживает изменение lifecycle authorization как reusable authority.
- **F5:** first-payment UPSERT никогда не может обходить durable `ACCOUNT_CLOSE`.
- **F6:** renewal recovery не меняет expiry/chain после blocked fence.
- **F7:** admin-selected auto-renew не считается proof пользовательского разрешения.
- **F8:** точное платёжное доказательство сохраняется независимо от решения о доступе.
- **F9:** blocked recovery не переводит inbox/review в processed/resolved и не выдаёт entitlement.
- **F10:** account-close cancellation/refund workflows могут выполнять только свои узкие действия; не могут менять fence на allowed или восстанавливать subscription.
- **F11:** любая неизвестность commit/provider outcome приводит к manual review, не к blind retry.
- **F12:** повторные команды и параллельные администраторы не создают повторный entitlement или второй provider effect.

## 7. TDD матрица до реализации

### Unit/contract tests
1. Recovery purpose требует write transaction и Authorization Fence capability; readiness/read-only purpose не подходит.
2. Missing fence, malformed fence, unknown reason, blocked fence fail closed.
3. Fence must be first: попытка взять payment lock до fence завершается ошибкой порядка.
4. Confirmation admin/user/status/auto_renew повторно проверяется после lock.
5. Prepare при blocked fence не создаёт confirmation.
6. Claim при blocked fence не создаёт reusable processing claim.
7. Admin-selected `auto_renew=True` без user/provider proof не включает auto-renew.
8. First-payment recovery не выполняет subscription UPSERT при blocked fence.
9. Renewal recovery не меняет expiry/chain при blocked fence.
10. Blocked recovery не помечает review/inbox processed/resolved.
11. Exact payment evidence сохраняется в unresolved/manual-review состоянии.
12. Refund-only compensation не создаёт entitlement.

### Concurrency tests — один и тот же изолированный SQLite DB
13. Recovery получает fence/transaction первым и commits; revoke затем commits; конечное состояние соответствует порядку commit, revoke остаётся blocked и продуктовые данные удалены.
14. Revoke commits первым; first-payment prepare/claim/finalize отказываются без subscription UPSERT.
15. Revoke commits первым; renewal prepare/claim/finalize отказываются без expiry update.
16. Account close fence commits первым, пока Telegram cancellation ещё pending; оба recovery пути blocked.
17. Account close finalization commits; first-payment не может повторно активировать subscription.
18. Два параллельных recovery на один charge: ровно один claim/finalize, не более одного entitlement mutation.
19. Recovery confirmation создана до revoke, claim после revoke: blocked.
20. Claim создан до revoke, finalization после revoke: blocked.
21. Recovery finalization получает fence lock, revoke ждёт: recovery commit linearizes first; revoke затем выполняет свой переход без потери evidence.
22. DB error до commit откатывает payment/intent/subscription/chain/review/inbox/confirmation вместе.

### Provider and refund evidence
23. Payment confirmed, entitlement blocked: event remains unresolved; no Telegram refund call is made inside recovery transaction.
24. Refund positive evidence: exact refund operation reaches terminal success; entitlement remains absent/cancelled.
25. Refund UNKNOWN/NEEDS_REVIEW: no blind retry; case remains review.
26. Missing Telegram history entry is not proof of no payment/refund.

### PostgreSQL parity gate
27. PG fence row lock precedes payment scope lock; test two concurrent transactions with opposite order.
28. PG isolation/serialization errors fail closed and do not silently rerun recovery.
29. Exact same invariants F1–F12 pass against isolated PostgreSQL 17 adapter before enabling PG runtime.

Все concurrency tests должны использовать независимые соединения, barriers/latches и проверять committed final state, а не только порядок вызовов mock.

## 8. Implementation boundary

После отдельного owner approval и только при исполнимом TDD gate:
- создать узкий `PAYMENT_RECOVERY` capability/UoW, не расширять legacy generic storage;
- сначала написать failing tests на точные инварианты;
- объединить fence, payment lock, confirmation, evidence, entitlement, review/inbox updates в одну транзакцию;
- сделать SQLite adapter первым;
- PG adapter — отдельно, с PostgreSQL 17 integration tests; до этого PG fail-closed;
- вынести policy для first-payment и renewal в явные разные decision functions;
- сохранить старые recovery paths до прохождения полного gate, не удалять legacy code заранее;
- никаких live DB/Neon migrations без отдельного разрешения.

Этот документ сам по себе не разрешает implementation, DDL, миграции, DB/Neon access, Telegram calls, payment enablement, CI dispatch, merge или deploy.

## 9. Следующий безопасный шаг

G435 — проверка того, какие существующие tests и fixtures уже способны доказать G434 invariants, и какие именно concurrency/fence tests отсутствуют. Это будет test-gap inventory без изменений кода. Перед implementation отдельно потребуется owner decision по post-revoke entitlement recovery и доказательству пользовательского auto-renew opt-in.

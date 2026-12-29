# G436 — источник доказательства состояния автопродления в recovery

Дата: 29.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Базовый HEAD: `5a23a1a669c5dd80c9b3427f18f4b2c1886febc4`  
Режим: source-only audit; без изменения поведения.

## 1. Вопрос

Может ли ручное значение `enabled|disabled` в командах восстановления платежа опираться на уже имеющееся подтверждение Telegram, или оно остаётся отдельным утверждением администратора?

## 2. Что делает текущий recovery handler

В `commercial.py`:
- `/payment_recover CHARGE_ID` проверяет точный payment candidate и просит администратора сверить charge ID, пользователя, сумму, срок и фактическое состояние автопродления в Telegram.
- Вторая команда `/confirm_payment_recover CHARGE_ID enabled|disabled` требует явного значения. В коде оно преобразуется в bool и передаётся в `claim_payment_recovery_confirmation()`.
- Для renewal recovery используется аналогичная двухшаговая схема.
- Команда не получает в аргументе ID Telegram subscription-update receipt и не связывает выбранный bool с конкретной записью из `telegram_subscription_update_inbox`.

Это не скрытый выбор по умолчанию: код явно требует, чтобы администратор предварительно проверил состояние в Telegram. Но сохранённая recovery confirmation хранит выбранное значение, а не ссылку на provider receipt или отдельную запись доказательства проверки.

## 3. Уже существующий Telegram update механизм

В `subscription_update_service.py` и `sqlite_payment_capabilities.py` есть отдельный поток:

1. Handler принимает только известные состояния `canceled`, `active`, `failed`.
2. T1 сохраняет receipt с bot identity, update ID, user ID, HMAC digest invoice payload, state и временем получения.
3. T2 открывает subscription-update UoW.
4. T2 сначала блокирует Authorization Fence, затем payment scope.
5. Receipt связывается ровно с одной subscription chain через HMAC invoice payload digest.
6. Состояние применяется только к exact active payment/chain/subscription; inbox receipt переводится в processed в той же транзакции.
7. При blocked fence `canceled` допускается как узкая операция отключения автопродления; `active` переводится в needs_review.

Тест `test_blocked_authorization_fence_allows_only_canceled_local_update` доказывает: при `PRIVACY_REVOKE` Telegram update `canceled` отключает автопродление, а `active` не включает его обратно и остаётся в needs_review.

Дополнительные проверки уже покрывают invoice mismatch, wrong user, stale/out-of-order update ID, дубли и конфликтующие update identities.

## 4. Важное ограничение для recovery

Существующий provider-update механизм не является готовым доказательством для recovery во всех состояниях:

- Для применения `active` требуется подтверждённая active chain; chain со state `review_required` не может быть переведена в enabled через обычный update path.
- При blocked fence `active` update не применяется.
- Recovery же предназначен в том числе для случая, когда activation/reconciliation прервались и chain может быть review_required.
- Recovery handler не привязывает ручной выбор `enabled|disabled` к конкретному update receipt.

Следовательно, нельзя просто «прочитать последний Telegram update» и считать, что вопрос закрыт: может не быть receipt, он может быть старым/неоднозначным, либо update service по контракту не может применить active state к review-required chain.

## 5. Вывод

Существуют два разных уровня:

**A. Provider-confirmed state.** Долговечный Telegram update receipt с точным bot identity/update ID/user ID/invoice payload digest и проверенной последовательностью. Это более сильный источник, когда receipt существует и соответствует точной цепочке.

**B. Operator attestation.** Администратор вручную сверяет фактическое состояние подписки в Telegram и вводит `enabled|disabled`. Это именно то, что сейчас реализует recovery handler. В коде нет отдельного provider receipt ID, snapshot или audit record, доказывающего, что выбранное значение совпало с Telegram.

Нельзя автоматически считать B эквивалентом A. В то же время source code явно требует ручную сверку в Telegram; это не произвольное значение, выбранное без инструкции.

## 6. Рекомендуемая граница до owner decision

До решения владельца продукта:
- не убирать текущую ручную проверку и не подменять её предположением;
- не считать одно поле `auto_renew` самостоятельным доказательством user consent;
- не создавать новую таблицу или отдельный consent capability ради этой задачи;
- если точный Telegram update receipt существует, сохранить его как более сильное evidence, но не обходить ограничения update service для review-required chain или blocked fence;
- если receipt отсутствует или конфликтует с ручной сверкой, оставлять recovery в manual review; не включать автопродление автоматически.

## 7. Принятое решение владельца продукта: HYBRID

29.12.2026 пользователь утвердил гибридный вариант:

1. Если существует точный Telegram subscription-update receipt, связанный с тем же bot identity, user и invoice chain, он имеет приоритет как provider-confirmed evidence.
2. Если точного receipt нет, допускается ручная сверка администратором фактического состояния подписки в Telegram с явной фиксацией выбранного `enabled|disabled` в двухшаговом recovery workflow.
3. Если receipt конфликтует, неоднозначен, относится к другой цепочке или его состояние нельзя надёжно интерпретировать, автоматическое включение запрещено; случай остаётся в manual review.
4. Старое значение `subscriptions.auto_renew` само по себе не считается доказательством текущего состояния или согласия.
5. При blocked Authorization Fence recovery не может включить auto-renew независимо от receipt или operator attestation. Узкое подтверждённое отключение остаётся отдельным разрешённым lifecycle действием.

Решение не разрешает обходить существующие ограничения T2 для `review_required` chain и не разрешает автоматически превращать receipt `active` в право восстановления entitlement.

## 8. Следствия для тестов и реализации

До изменения кода тестами должны быть зафиксированы:
- exact matching provider receipt имеет приоритет над противоречащим ручным значением;
- receipt с неверным user/bot/chain или конфликтующей identity не используется как доказательство;
- отсутствие receipt допускает только явную operator attestation через существующий двухшаговый workflow;
- неразрешимая неоднозначность ведёт в manual review, не к включению auto-renew;
- blocked fence запрещает включение независимо от источника evidence;
- recovery не меняет действующий T2 contract и не переиспользует receipt для другой chain.

Само решение не утверждает новый consent capability, таблицу или схему хранения. Вопрос отдельного аудита operator attestation будет решён при проектировании минимального testable contract, без расширения данных без необходимости.

Это утверждённая продуктовая политика для дальнейшего проектирования; она ещё не реализована в коде.

## 8. Verification

Reviewed:
- `commercial.py`: first-payment and renewal recovery handlers; Telegram subscription update handler.
- `subscription_update_service.py`: T1/T2 receipt flow and fence checks.
- `sqlite_payment_capabilities.py`: exact chain match and application of canceled/active states.
- `tests/test_commercial_handlers.py`: two-step admin confirmation and explicit auto-renew value.
- `tests/test_subscription_update_service.py`: blocked-fence, mismatch, wrong-user, stale-update tests.

No tests run; no source code, schema, DB, Telegram, CI, merge or deployment changes.

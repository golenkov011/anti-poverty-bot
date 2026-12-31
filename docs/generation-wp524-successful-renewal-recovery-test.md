# WP524 — положительный сценарий fenced renewal recovery

Дата: 2026-12-31  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Родительский HEAD: `175803d5e65cc298f0028c7e2c36887189108bd3`

## Цель

Добавить отсутствовавший положительный сценарий восстановления уже подтверждённого Telegram renewal после прерывания локальной обработки. До WP524 в этом файле были проверки отказов при конфликте идентичности/срока, но не было полного успешного пути `prepare → claim → recover` для renewal.

## Добавленный тест

`tests/test_payment_event_finalization.py::test_confirmed_renewal_recovery_updates_subscription_and_chain_atomically`

Сценарий:

1. Создаётся действующая подписка с исходным платежом и уже применённым последним renewal.
2. Создаётся следующий Telegram renewal event с точным charge ID, payload, user, XTR amount и новым сроком.
3. Event переводится в `needs_review`; `record_confirmed_payment_for_review` сохраняет точную запись оплаченного платежа и review evidence по существующему paid intent.
4. `prepare_payment_renewal_recovery_confirmation` должен создать pending confirmation через Fence-first PAYMENT_RECOVERY UoW.
5. `claim_payment_recovery_confirmation` должен принять решение администратора с `auto_renew=False` и явной test bot identity.
6. `recover_confirmed_renewal_payment` должен применить renewal в том же fenced UoW.

Проверяемые конечные состояния:

- subscription: новый `last_payment_charge_id`, новый `expires_at`, `auto_renew=0`;
- subscription chain: новый `last_charge_id`, тот же новый срок, `auto_renew='disabled'`, `state='active'`;
- Telegram payment event: `processed`;
- confirmed payment review: `resolved`;
- recovery confirmation: удалена после успешного завершения.

Тест использует существующие SQLite capability/UoW wrappers и локальную временную базу из `payment_db`; внешние Telegram/provider вызовы не выполняются. При отсутствии точного provider receipt recovery path использует предусмотренную capability ветку operator attestation, а не утверждает, что receipt найден.

## Объём

- Изменён только тестовый файл.
- Производственный код, UoW, schema, SQL migrations, DB/provider settings и production data не менялись.
- Общее количество тестов в `test_payment_event_finalization.py` теперь 49.

## Проверка и ограничения

- Сигнатуры wrapper-функций, состояние renewal capability и необходимые candidate evidence поля сверены по текущему исходному коду.
- Изоляция `SQLITE_DB_PATH` в fixture добавлена в WP523, чтобы UoW и helper storage использовали одну временную БД.
- В текущем окружении нет полного локального checkout, поэтому pytest и RED/GREEN runtime verification не выполнены. Нельзя утверждать, что новый тест уже прошёл.
- GitHub Actions не запускались.
- Не затрагивались production, Neon, Infrlo, Telegram, платёжный провайдер, секреты, merge и deployment.

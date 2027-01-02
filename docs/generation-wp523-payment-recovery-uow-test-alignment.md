# WP523 — восстановление платежей: актуализация UoW-тестов

Дата: 2026-12-31  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Родительский HEAD: `e3c7f44deaac5ff83fc169e7402816a7673e2469`

## Что проверено

Повторно сопоставлены тесты восстановления платежей в `tests/test_payment_event_finalization.py` с текущими сигнатурами и реализацией:

- `commercial_storage.prepare_payment_recovery_confirmation`
- `commercial_storage.claim_payment_recovery_confirmation`
- `commercial_storage.recover_confirmed_first_payment`
- `commercial_storage.prepare_payment_renewal_recovery_confirmation`
- `commercial_storage.recover_confirmed_renewal_payment`

Несмотря на размещение wrapper-функций в `commercial_storage.py`, текущие prepare/claim/recover wrappers используют `payment_recovery_unit_of_work`, сначала блокируют Authorization Fence, затем payment scope, и только после этого вызывают recovery capability. Это текущий fenced UoW-путь, не прежний прямой storage путь.

## Найденные несоответствия

1. Два вызова `claim_payment_recovery_confirmation` в тестах не передавали обязательный `bot_identity`.
2. Три вызова `recover_confirmed_first_payment` не передавали обязательный `bot_identity`.
3. Тест `test_failed_intent_transition_rolls_back_with_recovery_failure` подменял `commercial_storage._execute`, хотя recovery capability выполняет SQL через собственное UoW connection. Spy не перехватывал реальную запись цепочки и не являлся надёжным доказательством rollback.

## Изменения

- В пять вызовов добавлен явный тестовый `bot_identity="test-bot"`, соответствующий обязательному контракту текущего recovery API.
- Фикстура `payment_db` теперь также задаёт `SQLITE_DB_PATH` на тот же временный файл, который использует `storage.DB_PATH`. Это исключает случайное расхождение тестовой БД и UoW connection при наличии внешней переменной окружения.
- Устаревший monkeypatch `cs._execute` удалён из rollback-теста.
- Вместо него тест создаёт SQLite trigger `fail_recovery_chain_update`, который прерывает реальный UPDATE `telegram_subscription_chains.last_charge_id` внутри UoW.
- Проверка ожидает `sqlite3.IntegrityError` с заданной причиной, после чего существующие state assertions проверяют, что транзакция не оставила частично применённые payment, review, subscription или chain изменения, а confirmation осталась в processing для ручного восстановления.

## Границы и классификация

- Изменён только `tests/test_payment_event_finalization.py`.
- Производственный код и контракт API не менялись.
- Десять recovery tests из исходной классификации WP522 следует считать fenced UoW coverage, а не legacy direct-storage tests.
- Остальные прямые вызовы `mark_telegram_payment_event_processed` и `reconcile_payment_event_as_processed` остаются legacy/direct-storage coverage и не заменяют актуальные fenced settlement/reconciliation service tests.
- Тесты подготовки renewal recovery проверяют текущий UoW wrapper; в этом файле нет полноценного положительного сценария успешного renewal recovery через `recover_confirmed_renewal_payment`. Это остаётся отдельным пробелом для будущего пакета.

## Проверка и ограничения

- GitHub source был повторно прочитан до изменения; после commit файл и branch HEAD перепроверены.
- Полный локальный checkout недоступен в текущей среде, поэтому pytest и RED/GREEN runtime verification не выполнены. Изменения подтверждены статическим сопоставлением с актуальными сигнатурами и SQL-путём.
- GitHub Actions не запускались.
- Не менялись production source, SQL/schema/migrations, БД, Neon, Infrlo, Telegram, платёжный провайдер, секреты и production settings.
- Не выполнялись merge или deployment.

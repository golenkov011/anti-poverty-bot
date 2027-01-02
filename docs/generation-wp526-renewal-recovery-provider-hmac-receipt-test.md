# WP526 — проверка HMAC Telegram receipt в renewal recovery

Дата: 2026-12-31  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Родительский HEAD: `4b683639f08a79f618efe9381a3fb80ee029c91b`

## Цель

Дополнить WP524/WP525 проверкой не только operator-attestation fallback, но и ветки, где recovery опирается на конкретное обработанное Telegram subscription-update receipt с HMAC-ссылкой на invoice payload.

## Добавленный тест

`tests/test_payment_event_finalization.py::test_renewal_recovery_uses_exact_processed_hmac_provider_receipt`

Сценарий:

1. Создаётся действующая subscription chain и следующий оплаченный renewal candidate, помещённый в review.
2. Для изолированного теста задаются HMAC keyring env-переменные `PAYMENT_HMAC_ACTIVE_KEY_VERSION=V1` и тестовый ключ `PAYMENT_HMAC_KEY_V1`. Это тестовый ключ, не production secret.
3. Через текущий `subscription_update_service.record_subscription_update` записывается Telegram receipt для точного invoice payload.
4. Через `apply_subscription_update` receipt проходит штатную проверку и получает `processed`, `chain_initial_charge_id` и `sequence_epoch`.
5. Recovery prepare/claim/recover выполняются через существующие fenced payment-recovery UoW wrappers с тем же `bot_identity`.
6. Итог проверяет, что recovery завершился, renewal charge стал последним в chain, а автопродление осталось выключенным в соответствии с provider receipt `state='canceled'`.

Тест не вставляет HMAC digest вручную и не подменяет resolver: digest создаётся текущим production service через `build_external_reference_digest` и тестовый keyring.

## Проверяемая цепочка

- `record_subscription_update` загружает версионированный HMAC keyring и сохраняет только digest, алгоритм и версию ключа.
- `apply_subscription_update` в отдельном fenced UoW сопоставляет digest с точной активной subscription chain и записывает chain identity/sequence.
- `claim_confirmation` повторно получает receipt через recovery capability и проверяет его HMAC, статус, chain identity и sequence.
- `recover_renewal_payment` повторно сравнивает источник evidence и identity receipt с сохранённым admin confirmation перед обновлением subscription/chain.

## Проверка и ограничения

- Тест добавлен в `tests/test_payment_event_finalization.py`; файл теперь содержит 52 теста.
- Исходные сервисы, capability и HMAC keyring только прочитаны; production код не менялся.
- Pytest не запускался: полного локального checkout в доступном окружении нет.
- GitHub Actions не запускались.
- Это тест на SQLite. Он не подтверждает PostgreSQL parity; recovery adapter для PostgreSQL по-прежнему отсутствует и fail closed.
- Тестовый HMAC ключ задаётся только через monkeypatch внутри теста и не является секретом production.
- Не менялись production source, schema, SQL migrations, DB/provider settings, Neon, Infrlo, Telegram, production, merge или deployment.

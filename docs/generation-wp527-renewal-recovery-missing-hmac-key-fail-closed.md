# WP527 — fail-closed при отсутствии HMAC-ключа provider receipt

Дата: 2026-12-31  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Родительский HEAD: `72baa68f69c6ff8a3fe25866b6bea88467abc067`

## Цель

Проверить, что recovery не превращает уже существующий Telegram provider receipt в operator-attestation fallback, если ключ, которым receipt был подписан, больше недоступен.

## Добавленный тест

`tests/test_payment_event_finalization.py::test_renewal_recovery_fails_closed_when_provider_receipt_hmac_key_is_missing`

Сценарий:

1. Создаётся действующая subscription chain и следующий renewal candidate в review.
2. Устанавливается отдельный тестовый HMAC keyring V1.
3. Через production service boundary записывается Telegram receipt, затем штатный T2 применяет его к конкретной chain.
4. Создаётся recovery confirmation.
5. HMAC env-ключи удаляются только для тестового процесса.
6. Claim повторно оценивает provider evidence и должен вернуть отказ.
7. Confirmation остаётся pending; subscription/chain не меняются.

Ожидаемая причина отказа: resolver видит receipt, но не может проверить его digest из-за отсутствующего retained key. Он возвращает ambiguous evidence; код не должен считать отсутствие проверяемого ключа отсутствием receipt и переходить к operator-attestation.

## Проверяемый контракт

- `_payment_recovery_hmac_keys()` при некорректной/отсутствующей конфигурации возвращает пустой набор retained keys.
- `SQLitePaymentRecoveryCapability._provider_evidence()` передаёт найденные inbox rows и доступные keys в resolver.
- `resolve_payment_recovery_provider_evidence()` при receipt с недоступной версией ключа возвращает `ambiguous=True`.
- `claim_confirmation()` отказывает при ambiguous evidence и не переводит confirmation из pending в processing.

## Проверка и ограничения

- В `tests/test_payment_event_finalization.py` теперь 53 теста.
- Pytest не запускался; полного локального checkout в доступном окружении нет.
- GitHub Actions не запускались.
- Изменён только тестовый файл; производственный код, схема и конфигурация не менялись.
- HMAC ключи тестовые и ограничены monkeypatch внутри теста.
- PostgreSQL recovery adapter отсутствует и продолжает fail closed; этот SQLite test не доказывает PostgreSQL parity.
- Не затрагивались production, Neon, Infrlo, Telegram, платёжный провайдер, merge и deployment.

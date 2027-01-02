# WP525 — fence, повторное выполнение и конкурирующие admin claims для renewal recovery

Дата: 2026-12-31  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Родительский HEAD: `fd389f552c828eaa940f97138d4528746a399228`

## Цель

Расширить тестовое покрытие WP524 тремя границами безопасности текущего пути восстановления renewal: блокировка Authorization Fence, владение подтверждением конкретным администратором и невозможность повторно применить уже завершённое восстановление.

## Изменения

Изменён только `tests/test_payment_event_finalization.py`.

### Общий seed

Добавлен `_seed_recoverable_renewal(charge_suffix, user_id)`, который подготавливает действующую цепочку подписки, следующий recurring Telegram event и точную запись `confirmed_payment_reviews` для воспроизводимых сценариев.

Положительный WP524 тест переведён на этот seed без изменения его проверок результата.

### One-shot и владение администратором

`test_renewal_recovery_claim_and_replay_are_one_shot` проверяет:

- чужой admin ID не может захватить confirmation;
- назначенный admin может захватить его один раз;
- повторный claim не проходит;
- после успешного recovery повторное применение отклоняется;
- повторная подготовка для уже разрешённого review не создаёт новое подтверждение;
- subscription и chain остаются привязаны к одному charge ID.

### Authorization Fence

`test_renewal_recovery_fence_blocks_preparation_and_claim` проверяет два порядка:

1. Confirmation подготовлен при открытом Fence, затем начинается ACCOUNT_CLOSE: claim отклоняется.
2. ACCOUNT_CLOSE уже установлен: новая подготовка recovery отклоняется.

Тест также фиксирует важную фактическую политику lifecycle: `begin_account_close` удаляет `payment_recovery_confirmations` в рамках своего разрешённого набора пользовательских данных. Поэтому после блокировки Fence тест ожидает отсутствие confirmation, а не сохранение pending-записи. Платёжный review и платёжные доказательства не трактуются как удалённые.

## Проверенные исходные контракты

- `commercial_storage.prepare_payment_renewal_recovery_confirmation` и `claim_payment_recovery_confirmation` читают владельца из `confirmed_payment_reviews`, затем берут Authorization Fence и payment scope.
- `claim_confirmation` проверяет admin ID, user ID, статус pending, срок действия и повторно оценивает provider evidence.
- `recover_confirmed_renewal_payment` повторно проверяет Fence, confirmation и evidence до изменения subscription/chain.
- ACCOUNT_CLOSE блокирует Fence и очищает `payment_recovery_confirmations`; платежные ledger/event/review таблицы не входят в этот список очистки.

## Проверка и ограничения

- Ветка и итоговый файл перечитаны через GitHub; в `test_payment_event_finalization.py` теперь 51 тест.
- Выполнение pytest не подтверждено: полного локального checkout в доступном окружении нет.
- GitHub Actions не запускались.
- Это последовательная проверка конкурирующего admin ID и one-shot статуса, а не параллельный многопоточный race test.
- Не добавлялась отдельная проверка provider-receipt HMAC happy path: этот пакет проверяет operator-attestation fallback, уже используемый WP524; точный provider receipt требует отдельного теста с реальным HMAC key fixture и цепочкой inbox receipts.
- PostgreSQL recovery adapter отсутствует и продолжает fail closed; SQLite-тесты не доказывают PostgreSQL parity.
- Не менялись production source, schema, SQL migrations, DB/provider settings, Neon, Infrlo, Telegram, production, merge или deployment.

# G447 — сохранение неопределённых подтверждений отмены подписки

Дата: 29.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Предыдущий HEAD: `9b8a6b8371992bc861f10785e22dd31632ccebd4`

## Найденная проблема

Административный handler `/confirm_cancel_chain` вызывал `finish_chain_cancel_confirmation()` после любого возвращённого результата сервиса, включая `UNKNOWN`, `IN_PROGRESS` и `NEEDS_REVIEW`. При исключении handler также пытался удалить confirmation.

Это не приводило к повторной отправке Telegram cancellation: no-redispatch fence уже хранится в `ExternalOperation`. Но запись `processing` исчезала из `/chain_cancel_pending`, лишая оператора отдельной очереди видимости для сверки.

## Исправление

Теперь confirmation удаляется только при терминальном безопасном исходе:
- `SUCCEEDED`;
- `ALREADY_DISABLED`;
- `NOT_FOUND`.

Для `UNKNOWN`, `IN_PROGRESS`, `NEEDS_REVIEW` и исключений запись остаётся в `processing`. Она видна через `/chain_cancel_pending` и требует ручной сверки. Это не разрешает повторную отправку: durable `ExternalOperation` продолжает блокировать redispatch.

Случай, когда локальная цепочка уже отсутствует до вызова сервиса, по-прежнему очищает подтверждение без обращения к Telegram.

## Регрессионное покрытие

- Обновлён тест timeout/UNKNOWN: проверяет, что Telegram вызван только один раз и confirmation не удалена.
- Добавлен параметризованный тест для `UNKNOWN`, `IN_PROGRESS`, `NEEDS_REVIEW`: confirmation остаётся для оператора.

Тесты добавлены, но не запускались.

## Коммиты

- Runtime fix: `c0c663d61a5af8f50e1c53a21126fa2e0998884d`
- Tests: `370ef9d4249ab0bbcf0e13f1109a4935b9aa6bec`

## Ограничения

Не менялись схема БД, SQL/DDL, жизненный цикл платежей, правила consent, Telegram API вне тестовых заглушек, платёжные настройки, merge или deployment. Неопределённые записи намеренно не удаляются автоматически и должны быть обработаны отдельной процедурой reconciliation.

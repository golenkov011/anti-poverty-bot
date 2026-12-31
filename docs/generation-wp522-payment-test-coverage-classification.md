# WP522 — классификация покрытия платёжных тестов

Дата: 2026-12-31  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Родительский HEAD: `5654b840c4733bcdbd47047452547522baeb6d49`

## Цель

Проверить остаток платёжных тестов после WP521: выявить устаревшие monkeypatch-границы, отделить тесты прежних прямых storage-функций от проверок актуальных сервисов/UoW и обозначить реальные пробелы покрытия. Это аудит тестового слоя; производственная логика не меняется.

## Результат по `tests/test_payment_event_finalization.py`

В файле 48 тестов. Классификация по фактическим вызовам:

- **20 тестов (1–20)** проверяют прежний прямой финализатор `commercial_storage.mark_telegram_payment_event_processed` и связанные legacy storage helpers. Это legacy/direct-storage coverage, а не текущий fenced settlement UoW.
- **3 теста (21–23)** вызывают `payment_confirmation_service.review_telegram_payment_event`. Этот метод уже открывает fenced payment UoW и вызывает settlement capability; это сервисное UoW-покрытие старой review-операции, а не прямой SQL и не замена отдельным тестам административного review service.
- **9 тестов (24–32)** проверяют прежний прямой `commercial_storage.reconcile_payment_event_as_processed`. Они не доказывают работу текущего fenced reconciliation service.
- **10 тестов (33–36, 41–45, 47)** вызывают модульные функции `commercial_storage.prepare/recover_payment...`, но эти функции в текущей ветке делегируют в `payment_recovery_unit_of_work`, берут Authorization Fence и payment scope до recovery capability. Поэтому это действующее fenced UoW-покрытие восстановления, а не legacy direct-SQL coverage. В WP523 исправлены устаревшие аргументы и неэффективная инъекция сбоя.
- **4 теста (37–40)** проверяют orchestration handler `commercial._buy` через текущие импортированные границы `reserve_payment_invoice_operation`, `start_payment_invoice_operation`, `finish_payment_invoice_operation`. WP521 исправил именно этот набор. Эти тесты проверяют последовательность и отображение исходов handler-а, но подменяют сервисы и не проверяют их реальные транзакции.
- **2 теста (46, 48)** вызывают актуальный `payment_confirmation_service.settle_telegram_payment_event` и проверяют, что несовпадающие renewal evidence не меняют существующее entitlement. Это текущий UoW service-level путь.

Итого: 29 тестов относятся к legacy/direct-storage (20 + 9); 13 тестов проверяют текущие fenced UoW-сервисы (3 review + 10 recovery); 4 — handler orchestration с подменёнными текущими service boundaries; 2 — актуальный fenced settlement. Все группы составляют 48 тестов.

## Проверка устаревших monkeypatch-атрибутов

В `tests/test_payment_event_finalization.py` не найдено monkeypatch к удалённым `commercial.create_payment_intent` или `commercial.mark_payment_intent_failed`. Четыре invoice-handler теста подменяют актуальные `reserve_payment_invoice_operation`, `start_payment_invoice_operation`, `finish_payment_invoice_operation`.

Дополнительно проверены:

- `tests/test_successful_payment_handler.py`: подменяемые `record_durable_telegram_payment_event`, `settle_telegram_payment_event` и `_ensure_premium_plan_for_payment` присутствуют в текущем модуле `commercial.py` как актуальные импортированные/локальные границы.
- `tests/test_commercial_invoice_link_flow.py`: используемые handler stubs `get_subscription`, `get_subscription_for_cancellation`, `has_accepted_terms`, `has_unresolved_payment_activity`, `_has_unrecorded_paid_invoice`, `_plan_price`, `log_exception_safely` и три invoice-operation service boundary существуют в текущем `commercial.py`. Эти тесты также остаются handler orchestration tests, не UoW integration tests.

Новых доказательств устаревшего monkeypatch в этих файлах не обнаружено.

## Актуальные специализированные наборы тестов

На текущей ветке присутствуют отдельные тестовые модули, которые проверяют актуальные сервисы и capability/UoW-пути:

- `tests/test_payment_confirmation_service.py` — durable receipt, fenced settlement, reconciliation, атомарность, конкуренция и отказ при недоступном PostgreSQL adapter.
- `tests/test_payment_intent_service.py` — reservation + PREPARED operation, Fence, claim/RUNNING, checkout identity, UNKNOWN и lease.
- `tests/test_payment_refund_service.py` — fenced refund workflow, external operation, точные provider evidence, concurrency и fail-closed PostgreSQL.
- `tests/test_admin_payment_event_review_service.py` — административная проверка actor/request, HMAC attribution и fenced review.
- `tests/test_subscription_cancellation_service.py` и `tests/test_subscription_update_service.py` — текущие cancellation/update workflows и их Fence/ExternalOperation границы.
- `tests/test_commercial_invoice_link_flow.py` и `tests/test_successful_payment_handler.py` — обработчики Telegram, но с подменой service boundaries.

Это наличие тестов в репозитории, а не утверждение, что они были запущены в WP522.

## Уточнение после WP523

Первоначальная версия этого аудита ошибочно отнесла 10 recovery tests к legacy/direct-storage только потому, что они вызывают wrapper-функции из `commercial_storage.py`. Повторная проверка реализации показала, что эти wrappers делегируют в `payment_recovery_unit_of_work` и используют Fence-first порядок. Классификация выше исправлена. В WP523 дополнительно устранены две stale API calls и устаревший failure-injection spy.

## Выводы и дальнейшие действия

1. Не удалять legacy storage tests и legacy helpers в рамках этого аудита: часть сценариев пока не имеет доказанной эквивалентной замены, а полный локальный checkout недоступен.
2. Не переписывать весь `test_payment_event_finalization.py` механически. Сначала сопоставить каждый legacy сценарий с точным текущим service/capability контрактом и перенести только там, где поведение действительно покрыто новым путём.
3. Следующий безопасный пакет — адресная миграция одного набора legacy tests на актуальные fenced services, начиная с review/reconciliation либо recovery; перед каждым изменением сначала добавить тест, который фиксирует требуемый outcome.
4. Отдельно усилить handler tests реальными локальными SQLite UoW там, где это возможно, чтобы не ограничиваться только stubbed call-order assertions.
5. PostgreSQL parity остаётся отдельным блокером: тесты generic transaction shell или legacy storage helpers не доказывают наличие конкретных PostgreSQL payment capabilities.

## Ограничения проверки

- GitHub branch/file source был прочитан напрямую; полный локальный checkout репозитория по-прежнему недоступен из-за сетевого/DNS ограничения.
- В рамках WP522 pytest, compile, GitHub Actions и PostgreSQL integration tests не запускались.
- Не менялись production source, SQL/schema/migrations, DB, Neon, Infrlo, Telegram/payment provider settings, secrets, production environment.
- Не запускались GitHub Actions; не выполнялись merge или deployment.

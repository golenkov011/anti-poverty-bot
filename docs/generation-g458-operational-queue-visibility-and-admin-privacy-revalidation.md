# G458 — operational queue visibility and admin privacy revalidation

Дата: 29.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Базовый HEAD: b751b8f95a3f02c0ff6ab0d47da300a9a10ac6c6
Статус: read-only source audit + correction of G457 documentation.

## 1. Scope

Повторно проверены /ops_status и get_operational_queue_summary(); /ops_external_pending и list_unresolved_external_operations(); актуальный private-chat filter коммерческого router; callback-query guards для accept_terms и buy_plan; тестовые сценарии callback rejection.

## 2. /ops_status — aggregate-only output

Handler требует настроенный числовой ADMIN_TELEGRAM_ID и совпадение с message.from_user.id. Он читает агрегированную сводку и не вызывает внешние API, не выдаёт доступ и не меняет статусы.

Storage function использует фиксированный статический список из десяти таблиц/условий: payment events; payment reviews; pending refunds; payment recovery; subscription cancellation; reserved AI requests; AI reconciliation confirmations; subscription chains requiring review; pending/checkout payment intents; expired payment intents.

На каждую очередь возвращаются только count и oldest_at. Handler преобразует timestamp в возраст и выводит агрегированные значения. В результат не включаются user IDs, charge IDs, invoice payloads, AI prompt/response, token counts, amounts, request IDs или provider payloads.

SQL identifiers/conditions собираются из константного tuple внутри функции, а не из пользовательского ввода. Все десять SELECT выполняются в одном connection context, но явная snapshot transaction для всей серии запросов не задаётся; поэтому при одновременных изменениях очередей сводка может отражать несколько близких моментов времени. Это допустимо для приблизительной операционной сводки и не должно трактоваться как финансовая сверка или точный консистентный snapshot.

## 3. /ops_external_pending — bounded metadata output

Handler также проверяет ADMIN_TELEGRAM_ID. Storage допускает limit только от 1 до 100; считает записи со статусами unknown и needs_review; выбирает только operation ID, domain, operation type, provider, status, created_at и updated_at; сортирует по возрасту обновления и ограничивает выборку; не возвращает user IDs или provider payloads.

Handler запрашивает limit 50 и показывает не более 12 записей. Он явно предупреждает не повторять внешнее действие только на основании строки очереди. Никаких внешних API и мутаций нет.

Count и выборка читаются двумя SELECT в одном connection context без явной snapshot transaction; при конкурентном завершении операций count и отображаемые строки могут кратковременно расходиться. Это влияет на точность счётчика, но не открывает пользовательские данные и не запускает действие.

## 4. Message privacy boundary — G457 correction

В текущем commercial.py установлен router-wide filter:

    router = Router()
    router.message.filter(F.chat.type == "private")

Все рассмотренные административные команды являются message handlers этого router. Следовательно, утверждение G457 о возможном выводе AI reconciliation данных в групповой чат было ошибочным: оно не учитывало router-level filter. G188 уже корректировал тот же false positive. Раздел 2 G457 и его утверждение о group-chat exposure отозваны; дополнение внесено непосредственно в G457 документ.

Проверка касается message updates. Router message filter сам по себе не защищает callback-query handlers.

## 5. Callback-query revalidation — G189 residual status

В актуальном source имеется helper _callback_is_from_own_private_chat(), который требует нормальное callback message, chat.type == private и chat.id == from_user.id.

Оба callback handler accept_terms_callback и buy_plan_callback вызывают этот guard до записи согласия или запуска покупки. В tests/test_commercial_handlers.py имеются тесты test_terms_callback_rejects_non_private_or_foreign_chat и test_buy_callback_rejects_non_private_or_foreign_chat.

Это закрывает исходный G189 статический пробел в текущем source snapshot. Тесты не запускались, поэтому runtime-прохождение не подтверждено.

## 6. Остаточные выводы

1. G457 group-chat finding — withdrawn / false positive. Не считать активной уязвимостью.
2. AI reconciliation lifecycle fence gap — remains open. Все четыре storage entrypoints из G457 по-прежнему используют обычный get_db() и не используют fence-first UoW. Нужна отдельная реализация и race tests, но текущий аудит не разрешает её.
3. Callback G189 — source guard present, tests authored, execution unverified.
4. Operational queue views — bounded and metadata-minimized. Их данные не являются согласованным финансовым snapshot; не использовать как источник окончательной сверки.
5. Production deployment parity — unverified. Статический анализ ветки не доказывает, что production запущен на этом HEAD.

## 7. Non-actions

Не менялись source, tests, SQL, schema или runtime behavior. Не запускались pytest, compile или GitHub Actions. Не вызывались Telegram/AI provider APIs. Не открывались production DB/Neon. Не менялись main, тарифы, лимиты, payment settings, merge или deployment. Исправлен только текст документа G457; добавлен этот аудит G458.
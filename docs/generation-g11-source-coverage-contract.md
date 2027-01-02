# G11 — machine-readable source coverage contract

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21

## Создано

- `docs/generation-function-table-manifest.json` — реестр module-level функций в `storage.py` и `commercial_storage.py`, классификация контуров и прямые SQL table references.
- `tools/generation_manifest.py` — pure AST validator. Читает Python-файлы и JSON; не импортирует приложение, не открывает БД и не меняет файлы.
- `tests/test_generation_manifest.py` — синтетические проверки точного покрытия функций, новой/устаревшей функции, отсутствующей классификации, некорректного списка таблиц и отсутствующего исходника.

## Запуск после разрешённого окна

Из корня репозитория:

```bash
python tools/generation_manifest.py
pytest -q tests/test_generation_manifest.py
```

Ожидаемый CLI статус при совпадении исходников и manifest: `STRUCTURALLY VALID (2 modules, 119 functions)`.

## Что проверяет validator

1. Все module-level `def` и `async def` в двух storage-модулях перечислены в manifest.
2. Нет устаревших записей о переименованных/удалённых функциях.
3. Каждая запись имеет допустимую классификацию: PRODUCT, CONSENT_EVIDENCE, PAYMENT, OPERATIONAL или MIXED.
4. Поле tables — корректный список непустых уникальных строк.

## Ограничения

- Это структурная проверка покрытия, не доказательство корректности SQL references, полного transitive call graph, отсутствия динамического SQL или generation fencing.
- Вложенные методы классов, тестовые модули, handlers/workers и динамически выбранные callbacks не входят в этот первый manifest.
- Классификация MIXED требует ручной проверки; глобальный AI spend остаётся service-level, персональная quota должна быть generation-scoped.
- Новый storage module или изменение SQL-таблиц требует расширения manifest и review.
- Тесты/Actions не запускались. Не выполнялись DB/DDL, миграции, production, Infrlo, Neon или платёжные операции.

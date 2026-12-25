# G6 — карта интеграции Generation Foundation с продуктом

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Статус: статическая интеграционная карта; runtime-код, DDL, миграции и окружения не изменялись. Тесты и GitHub Actions не запускались.

## 1. Назначение и доказательная база

G6 связывает уже подготовленные модели, repository/coordinator contracts, SQLite/PostgreSQL adapter designs и operation journal с реальными пользовательскими сценариями продукта. Документ определяет порядок внедрения и критерии полноты, но не означает, что generation fence уже работает.

Сверенные исходники на этой ветке:

| Файл | Blob SHA |
|---|---|
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |
| `commercial_storage.py` | `b0a823cebfc5ed294a3828258175a1f857768c2e` |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `commercial.py` | `09f496b1bf98b6ab05451ef1773a2513f8d98253` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |

База аудита: `generation-callsite-implementation-map.md`, `generation-callsite-fence-audit.md`, `generation-sql-query-fence-audit.md`, `generation-transaction-concurrency-audit.md`, `generation-ddl-source-map.md`, `generation-migration-matrix.md`. Это source-level доказательства, не live DB schema proof.

## 2. Сквозной обязательный контракт

Каждый update, callback, команда, FSM-сценарий и job, работающий с персональными продуктовыми данными, получает один immutable `UserDataContext` на входной границе. Тот же контекст передаётся через handler → service → storage → transaction. Внутренние методы не вызывают поздний `get_active_context(user_id)`.

Обязательные поля контекста: `user_id`, `generation_id`, `generation_no`, `consent_version`, `captured_at`. До чтения/записи проверяются точное совпадение владельца и поколения, `state == active`, версия согласия и generation fence внутри той же транзакции, которая выполняет операцию.

Запрещено:
- выбирать поколение повторно только по `user_id` посреди сценария;
- переносить старый FSM/job/reminder/AI request в новое поколение;
- считать UUID сущности доказательством владения;
- использовать отсутствие записи generation как разрешение на legacy fallback;
- автоматически наследовать privacy consent, AI consent, terms acceptance, лимиты, настройки, планы или историю;
- выполнять сетевой вызов Telegram/AI/ledger внутри DB-транзакции или под generation row lock.

## 3. Пакеты интеграции и реальные callsites

### G6A — профиль, диагностика и финансовые snapshots

**Исходники:** `storage.py`: `get_user`, `_save_user_record`, `save_user`, `complete_diagnostic`, `save_progress`, `get_progress`, `delete_progress`, `delete_user`; `bot.py`: `persist_progress`, `start_diag`, все `p_*` handlers, `process_number`, duplicate-message guard, `cmd_last_result`, `cmd_financial_history`; `commercial_storage.py`: `finalize_diagnostic`, `record_financial_snapshot`, `get_financial_snapshots`.

**Граница контекста:** один ctx создаётся при начале диагностического сценария и записывается в FSM envelope. Каждый шаг сверяет envelope с active generation до обработки и сохранения. Завершение использует тот же ctx для единой транзакции profile + progress delete + snapshot + tasks + reminders + revision/link.

**Схема:** текущие PK `user_answers(user_id)` и `diagnostic_progress(user_id)` не позволяют хранить историю поколений. Требуются generation-aware keys; snapshots и plan links получают generation ownership. Все joins и trim/delete predicates должны включать generation.

**Критерии:** старый FSM после close/re-consent отклонён; повтор финального update идемпотентен в исходном generation; duplicate message guard не смешивает поколения; `/last_result` и история читают только активное поколение; ошибка fence откатывает всю финализацию.

### G6B — планы, задачи, история и перенос задач

**Исходники:** `commercial_storage.py`: `add_plan_tasks`, `list_tasks`, `complete_task`, `_rebalance_overdue_tasks_in_transaction`, `rebalance_overdue_tasks`, `reschedule_task`, `get_repeatedly_rescheduled_tasks`, `get_task_schedule_history`, `get_plan_adherence`, `task_progress`, `get_plan_calendar`, `get_plan_history`, `get_archived_open_tasks`, `carry_forward_archived_task`; handlers в `commercial.py`: `show_plan`, `show_plan_calendar`, `show_plan_history`, `show_archived_plan_tasks`, `carry_archived_task`, `show_task_schedule_history`, `mark_task_done`, `reschedule_plan_task`, `show_progress`.

**Граница контекста:** один ctx на команду/handler. Он передаётся в каждый storage method и используется во всех read/write predicates, подзапросах и joins.

**Схема/ownership:** `action_tasks`, `action_plan_revisions`, `plan_diagnostic_links`, `task_schedule_events`, `task_reminders` должны ссылаться на одно поколение. `task_id` и `plan_id` сами по себе не авторизуют доступ. Событие расписания принадлежит тому же generation, что и task.

**Особая операция carry-forward:** перенос из архива — не изменение source row и не автоматическое наследование. Source остаётся в исходном поколении. Создание новой задачи допустимо только в active generation и только после отдельного продуктового решения о переносе минимально необходимого текста/срока. При отсутствии такого решения перенос через границу поколений запрещён.

**Критерии:** task lookup/update всегда содержит user + generation; архивная история не просачивается в новое поколение; reschedule/complete защищены optimistic concurrency; автоматическая перебалансировка не перемещает задачи через generation boundary и сохраняет текущие locked-date barriers.

### G6C — напоминания, календарь и фоновые jobs

**Исходники:** `commercial_storage.py`: `get_reminder_settings`, setters и `_upsert_reminder_settings`, `set_reminders`, `get_due_reminders`, `is_reminder_due`, `advance_reminder`, `get_due_task_reminders`, `is_task_reminder_due`, `advance_task_reminder`; `commercial.py`: `reminders`, `reminder_worker`; `main.py`: `run_workers`, startup.

**Граница контекста:** настройки принадлежат конкретному generation. Due queue возвращает immutable envelope: user_id, generation_id, generation_no, reminder/task ID, due_at, idempotency key и claim token/version. Worker не делает lookup нового active generation по одному user_id.

**Внешний send:** до claim проверяется точный active generation; durable send intent/lease создаётся до Telegram HTTP; после HTTP результат записывается в тот же generation. Если результат неизвестен, состояние становится unknown/reconciliation, а не слепой повтор. Close должен иметь заранее утверждённую политику уже claimed отправок; обычный SELECT/check непосредственно перед send не устраняет race между проверкой и HTTP.

**Критерии:** старый due item не отправляется после close; после re-consent не меняет расписание нового поколения; неизвестный Telegram результат не приводит к дублирующей отправке; timezone/DST и интервалы 24/48/72/168 часов сохраняют существующую семантику.

### G6D — расходы, долги и накопления

**Исходники:** `commercial_storage.py`: `save_expense_breakdown`, `get_expense_breakdown`, `cleanup_expired_expense_breakdowns`, `delete_expense_breakdown`; `commercial.py`: expense handlers `start_expense_analysis` / `collect_expense_category` / `finish_expense_analysis` / view/delete/cancel; debt wizard `start_debt_plan` и `collect_debt_*` / `finish_debt_plan`; savings wizard `start_savings_plan` и `collect_savings_*` / `finish_savings_plan`.

**Граница контекста:** ctx захватывается при старте мастера и сохраняется в FSM data. Каждый ввод, завершение, просмотр и удаление повторно проверяют именно этот ctx, подписку и актуальное согласие. FSM draft не сохраняет только user_id как замену контексту.

**Схема/retention:** `expense_breakdowns` сейчас keyed by user_id; запись должна стать generation-scoped. TTL cleanup остаётся системной операцией, но удаляет только записи по собственной retention policy и не обходит generation close journal. Debt/savings drafts сейчас временные в MemoryStorage; после рестарта теряются. Если позже появится durable draft storage, оно также должно иметь generation ownership и retention.

**Критерии:** stale wizard после close/re-consent отклонён; expense view/delete не обращается к другому поколению; завершённый отчёт сохраняет действующий срок хранения; долги/накопления не начинают записываться в новое поколение при продолжении старого FSM; действующие денежные расчёты и ограничения не меняются.

### G6E — AI consent, запросы, квоты и provider boundary

**Исходники:** `commercial_storage.py`: `set_ai_consent`, `has_ai_consent`, `revoke_ai_consent`, `can_spend_ai_budget`, `record_ai_cost`, `begin_ai_request`, `_finish_ai_request`, `settle_ai_request_by_id`, `fail_ai_request_by_id`, reconciliation/reservation/settlement helpers; `commercial.py`: `ai_consent`, `ai_revoke`, `ask_ai`.

**Граница контекста:** AI consent отдельный от privacy consent и привязан к поколению. Один immutable ctx и request ID проходят от preflight до provider, settlement и delivery.

**Проверки:** перед provider — exact active ctx + privacy consent + AI consent + paid entitlement + quota/budget; после provider — повторная проверка исходного ctx; settlement только в исходном generation; перед отправкой ответа — ещё один fence. Если generation закрыто во время provider call, результат не доставляется в новое поколение.

**Квоты:** персональная квота `ai_usage` должна быть generation-scoped. Глобальный service spend/cost ceiling — отдельный cumulative ledger и никогда не обнуляется при revoke/delete/re-consent. `request_id` не заменяет проверку generation ownership. Provider timeout/unknown сохраняет reservation для reconciliation; не выполнять blind retry.

**Критерии:** старый provider result не изменяет новую квоту и не отправляется; reconciliation привязана к exact request + generation; global spend не сбрасывается; никакой AI вызов не выполняется при недоступном consent/generation store.

### G6F — privacy consent, revoke/delete и платёжная граница

**Исходники:** `bot.py`: `cmd_start`, `cmd_privacy`, accept/revoke/delete handlers; `commercial_storage.py`: `accept_privacy_consent`, `has_privacy_consent`, `revoke_privacy_consent`, `accept_terms`, `has_accepted_terms`, `delete_account_data`; payment methods и handlers в `commercial_storage.py`/`commercial.py`.

**Consent lifecycle:** публичный `/start` не создаёт generation. Только явное согласие создаёт новое поколение после фиксации evidence. Consent evidence должна быть append-only; существующие user_id-keyed таблицы — текущие проекции, а не доказательная история. Privacy, AI consent и terms — отдельные цели, версии и политики хранения. Никакого implied consent и автоматического наследования.

**Close/delete saga:** durable intent и переход в closing сериализуются с product writers. После close product data изолируется/удаляется только в границах точного generation и только после подтверждённого внешнего ledger receipt согласно утверждённой политике. Backup restore требует replay deletion ledger до старта handlers/workers. Пока независимый ledger provider, регион, key custody/rotation и replay не утверждены и не проверены, destructive generation close нельзя включать.

**Payment boundary:** платежи, Telegram charge IDs, payment inbox, subscription chains, refunds и бухгалтерские evidence не удаляются механически как product data. Не считать entitlement согласием. Не менять точные charge-ID checks, per-user payment locks, idempotency и reconciliation. Checkout origin-generation и поведение pending checkout при revoke/delete требуют отдельного решения. Нельзя автоматически очищать payment_intents или recovery confirmations без retention/checkout policy.

**Критерии:** revoke/delete идемпотентны; неизвестный ledger/Telegram/DB outcome оставляет операцию в reconciliation/needs_review; повторное согласие создаёт новый UUID; платежный аудит сохранён по утверждённой policy; restore replay проверен до запуска workers.

### G6G — startup, schema readiness, recovery и backup/restore

**Исходники:** `main.py`: `main`, `run_workers`; `commercial_storage.py`: `init_commercial_db`, payment/AI/cleanup workers; generation repository/coordinator/journal contracts.

**Порядок запуска целевой версии:**
1. Проверить конфигурацию backend и известную schema version без автоматического изменения схемы.
2. Выполнить read-only schema readiness и совместимость adapters.
3. Проверить unresolved operation journal и generation states.
4. Выполнить обязательный deletion-ledger replay/verification.
5. Разрешить recovery/reconciliation по утверждённым процедурам.
6. Только после успешных обязательных gates запускать Telegram polling и фоновые workers.

Любой неизвестный schema version, missing ledger receipt, unresolved destructive operation или ошибка replay блокирует запуск product handlers/workers (fail closed). Никаких скрытых DDL в обычном startup.

**Критерии:** повторный startup после каждого crash window сходится идемпотентно; restore не воскрешает удалённые данные; workers не стартуют до replay; backup/restore реально испытаны на разрешённой тестовой копии.

## 4. Порядок зависимостей

| Порядок | Пакет | Зависит от | Выходной критерий |
|---|---|---|---|
| 1 | G6A diagnostic/profile | G0 models, G1 repository, G2/G3 adapters | один ctx от FSM до атомарной финализации |
| 2 | G6B plans/tasks | G6A + ownership schema | все joins, child rows и history generation-scoped |
| 3 | G6C reminders | G6A/G6B + G5 journal/leases | generation-bound queue и safe external send protocol |
| 4 | G6D paid financial wizards | G0–G3 + consent projection | FSM context fencing для expenses/debt/savings |
| 5 | G6E AI | G0–G5 + separate consent | provider/settlement/delivery fencing и quota split |
| 6 | G6F consent/payment boundary | G4/G5 + approved ledger/legal/payment policies | close/re-consent безопасны и проверяемы |
| 7 | G6G startup/recovery | все предыдущие пакеты | replay/readiness gates до polling/workers |

Пакеты можно готовить параллельно на уровне спецификаций и независимых тест-контрактов. Внедрение schema/handler integration должно следовать зависимостям; нельзя включать частичный fence, который оставляет незащищённый альтернативный callsite.

## 5. Общие тестовые инварианты

Для каждого backend (SQLite и PostgreSQL) требуются:
- полный function-to-table coverage для CRUD, JOIN, subquery, UPSERT, bulk delete, TTL cleanup и dynamic SQL;
- запрет чтения/записи закрытого и чужого generation;
- stale FSM/callback/job rejection после re-consent;
- rollback при любом mismatch/rowcount conflict;
- конкурентные close-vs-write, close-vs-reminder claim, close-vs-AI provider/settlement, payment-vs-close interleavings;
- идемпотентный повтор каждого operation/step ID и conflict при изменённом fingerprint;
- восстановление после crash между каждым внешним side effect и локальным settlement;
- одинаковая бизнес-семантика SQLite/PostgreSQL;
- legacy backfill counts, ownership/orphan checks, checksum и quarantine tests;
- backup restore + deletion replay до запуска workers.

Набор не ограничивается перечисленными тестами: при обнаружении новых callsites карта и матрица должны расширяться.

## 6. Решения, которые нельзя подменять кодом

До destructive activation требуются отдельные утверждения владельца и/или профильная проверка:
1. независимый deletion-ledger provider, регион, SLA и failure domain;
2. HMAC/integrity key custody, backup, rotation и recovery;
3. consent evidence: состав, версии, отзыв, retention и legal review;
4. retention бухгалтерских/payment records и поведение pending checkout;
5. in-flight Telegram reminder semantics и unknown outcome policy;
6. in-flight AI data/cost policy и provider reconciliation;
7. legacy data mapping/quarantine и разрешённые источники;
8. реальный SQLite/PostgreSQL schema parity и restore proof.

Этот документ не выбирает провайдера, не утверждает юридическую политику и не разрешает production activation.

## 7. Что не выполнялось

- Не менялись runtime Python-файлы, DDL, миграции, БД, Infrlo, Neon или production.
- Не создавались внешние сервисы и не подключались платные компоненты.
- Не запускались pytest, runtime tests или GitHub Actions.
- Не менялись PR state/base/merge workflow и не выполнялся deploy.

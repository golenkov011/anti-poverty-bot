# Generation Foundation — протокол backfill legacy-данных

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: проектный протокол; DDL, миграции и runtime-код не применялись.

## 1. Назначение

Документ задаёт безопасную процедуру присвоения generation_id существующим пользовательским product rows при переходе от модели user_id к изоляции данных по поколениям согласия.

Главный риск: механически назначить всем строкам одного пользователя одно активное поколение, хотя часть строк могла быть создана до отзыва согласия, после повторного согласия, во время незавершённого удаления или при неоднозначной истории. Ошибочное назначение способно вернуть удалённые данные либо связать новые данные со старым закрытым поколением.

Backfill не должен мигрировать старую Infrlo SQLite базу: ранее согласовано не переносить её данные. Протокол применим только к конкретному явно утверждённому источнику данных и отдельному тестовому контуру.

## 2. Жёсткие инварианты

1. Ни одна строка не получает generation mapping только потому, что у неё есть user_id.
2. Наличие текущей записи privacy consent не доказывает, что все исторические строки были созданы в период этого согласия.
3. Отсутствие записи consent не доказывает, что строку можно удалить или отнести к новому поколению.
4. Legacy ambiguous rows не становятся доступны продуктовым handlers, AI или workers.
5. Нельзя создавать generation по команде /start; новое поколение открывается только после актуального явного consent flow.
6. Payment/operational records не включаются в product backfill автоматически.
7. Backfill должен быть детерминированным, повторяемым, аудируемым и иметь dry-run режим.
8. Ошибка, неизвестный статус, конфликт или потеря evidence означает quarantine/No-Go, а не эвристическое решение.
9. До завершения backfill и всех проверок mandatory generation fence не включается.
10. Никакие production данные не меняются без отдельного согласования.

## 3. Классификация источников и строк

Каждая таблица и строка относится к одной из категорий:

- PRODUCT — продуктовые пользовательские данные, требующие generation scope: профиль, диагностический прогресс, финансовые snapshots, планы, задачи, revisions, links, напоминания, expense breakdowns, AI requests/usage/consents и иные таблицы, определённые финальным inventory.
- CONSENT EVIDENCE — история явного privacy/AI/terms consent и withdrawal. Не является продуктовым контентом и имеет отдельные правила хранения и доступа.
- PAYMENT — invoices, payment journal, refunds, subscriptions, subscription chains, recovery confirmations и иные платёжные доказательства. Отдельный bounded context.
- OPERATIONAL — operation intents, event inbox, reconciliation, audit и технические журналы. Отдельные retention и access rules.
- UNKNOWN — таблица/строка, назначение или связь которой не доказана. Backfill блокируется до классификации.

Таблица не может считаться PRODUCT только по названию. Перед миграцией утверждается точный allowlist таблиц и колонок с указанием владельца данных, ключа строки, связи с пользователем, чувствительности и retention.

## 4. Evidence hierarchy для назначения поколения

Сильное доказательство должно указывать на конкретное поколение, а не просто на пользователя.

1. Explicit generation reference — строка уже имеет валидный generation UUID, который существует в реестре и соответствует владельцу/состоянию.
2. Durable operation/consent evidence — проверяемые consent event и generation opening event с временной/операционной связью, достаточной для точного сопоставления строки.
3. Immutable event linkage — строка связана с уникальным диагностическим/операционным событием, которое само достоверно связано с конкретным поколением.
4. Legacy timestamp correlation — время создания может использоваться только если оно достоверно, timezone однозначна, известны границы consent lifecycle и нет конфликтующих событий. Само по себе время не является достаточным evidence.
5. Current consent projection — текущая строка privacy_acceptances без истории grant/revoke не позволяет восстановить исторические поколения.

Нельзя использовать для автоматического назначения: текущий user_id как единственный ключ; текущее наличие или отсутствие consent; максимальный ID строки; порядок строк без гарантии монотонности; приблизительные timestamps; Telegram username/display name; наличие активной подписки; дату последнего входа или последнего сообщения.

## 5. Решения по неоднозначным данным

Каждая legacy row получает один из результатов:

- MAPPED — точное generation mapping подтверждено.
- QUARANTINED_AMBIGUOUS — есть несколько допустимых поколений или evidence недостаточно.
- QUARANTINED_ORPHAN — отсутствует валидный пользователь/родительская запись.
- QUARANTINED_CONFLICT — данные противоречат consent/operation history или другим связям.
- EXCLUDED_NON_PRODUCT — таблица относится к payment/operational/consent evidence и не мигрируется этим протоколом.
- REVIEWED_DISPOSITION — решение принято уполномоченным лицом по зафиксированному evidence; ручное решение не переписывает исходные события.

Quarantine не означает автоматическое физическое удаление. Для каждого класса требуется отдельно утвердить lawful retention/disposal policy. Quarantined rows не доступны обычному приложению.

## 6. Предлагаемый migration ledger

Отдельный локальный журнал миграции должен фиксировать migration_run_id, версию протокола и build/commit, источник/идентификатор базы без credentials, таблицу и стабильный primary key строки, классификацию таблицы, исходный user_id в закрытом локальном контуре, proposed generation_id/generation_no, evidence type и ссылку на локальный evidence record, решение и reason code, hash входного набора, время, оператора/автоматический job и итог проверки.

Журнал должен быть append-only либо иметь неизменяемую историю изменений статуса. Повторный запуск с тем же migration_run_id и тем же входным digest идемпотентен; другой digest при том же ID — conflict.

Не логировать financial answers, AI prompts, полные Telegram identifiers или secrets в общие CI/application logs. Требования к локальному аудиту и retention должны быть утверждены отдельно.

## 7. Фазы backfill

### Phase 0 — Source freeze and inventory
- Зафиксировать точный источник и backup/snapshot ID.
- Снять schema inventory: tables, columns, PK/FK, indexes, triggers, row counts.
- Зафиксировать build/commit, который соответствует схеме.
- Повторно проверить все SQL call sites и таблицы по актуальным source SHAs.
- Сверить таблицы с generation-callsite-inventory.md и generation-migration-matrix.md.
- Любая неизвестная таблица/колонка блокирует переход к следующей фазе.

### Phase 1 — Read-only profiling
Для каждой PRODUCT таблицы получить общее количество строк, distinct users, null/invalid user references, дубликаты ключей и нарушения FK, минимальные/максимальные timestamps и качество timezone, доли строк с достаточным/недостаточным/конфликтным evidence, orphan counts и cross-user linkage anomalies. Отчёт агрегированный; не выводить содержимое финансовых ответов/AI prompts в общий отчёт.

### Phase 2 — Candidate mapping
- Построить кандидаты generation mapping без изменения исходных таблиц.
- Применить только утверждённую evidence hierarchy.
- Сохранить reason code и происхождение evidence для каждой строки.
- Все строки без точного mapping отправить в quarantine.
- Не создавать active generation автоматически из текущего consent projection.

### Phase 3 — Independent validation
- Повторно вычислить mapping независимым запросом/проходом.
- Проверить детерминизм: одинаковый input digest даёт одинаковые решения.
- Сверить агрегаты по таблицам, поколениям и quarantine.
- Проверить, что ни одна строка не назначена двум поколениям.
- Проверить, что закрытые поколения не имеют доступных product rows.
- Сверить события revoke/delete с deletion ledger до выбранного checkpoint.
- Если ledger/key недоступен, backfill может оставаться dry-run; enforcement запрещён.

### Phase 4 — Expand schema
Только в отдельном тестовом контуре добавить nullable generation_id к утверждённым PRODUCT таблицам, создать generation registry и migration journal, добавить индексы без разрушения текущих ключей, сохранить совместимость старого кода только если dual-read/dual-write доказан безопасным. Не включать NOT NULL/новые уникальные constraints до backfill validation.

DDL должен быть адаптирован отдельно под SQLite и PostgreSQL. Не предполагать одинаковое поведение UPSERT, locking, partial indexes, foreign keys или transactional DDL без тестов.

### Phase 5 — Apply mappings
- Применять небольшими batch транзакциями.
- Каждая запись обновляется по точному PK и проверяет исходное значение/version.
- Сохранять mapping decision и row count.
- На conflict откатывать текущий batch и переводить run в review; не продолжать с частичным непонятным состоянием.
- Повторное применение той же mapping должно быть no-op.
- Не выполнять внешние сетевые вызовы внутри DB транзакций.

### Phase 6 — Enforce and contract
Только после всех Go gates включить обязательный generation predicate в product storage API, запретить legacy API без UserDataContext, добавить NOT NULL и generation-aware unique/FK constraints, проверить workers, AI, FSM, callbacks, reminders и payment boundary, удалить legacy fallback только после доказанного отсутствия вызовов, провести полный SQLite/PostgreSQL parity, concurrency и restore/replay tests.

## 8. SQLite и PostgreSQL особенности

| Область | SQLite | PostgreSQL |
|---|---|---|
| Backfill locking | короткие транзакции с write-lock protocol; учитывать BEGIN IMMEDIATE | короткие транзакции, row locks и корректный isolation |
| UUID | canonical TEXT | UUID type предпочтительно |
| Batch update | PK-scoped UPDATE и rowcount check | PK-scoped UPDATE и RETURNING/rowcount check |
| Concurrent writers | ограниченная модель writer concurrency; не полагаться на process-local lock между экземплярами | межпроцессные locks и unique constraints |
| Migration atomicity | проверять поведение каждой DDL операции на поддерживаемой версии | транзакционность зависит от конкретного DDL |
| Idempotency | unique keys + conflict-safe insert | unique constraints + ON CONFLICT |
| Integrity | foreign_key_check, integrity_check на копии/по процедуре | FK/index validation и integrity checks |

Конкретная реализация зависит от текущих версий и схемы; таблица не заменяет тесты.

## 9. Backfill для consent lifecycle

Текущие consent projections не являются полноценной историей. До миграции не реконструировать старые grants/revokes по одной текущей строке; не трактовать отсутствие строки как доказательство отсутствия прежнего согласия; не переносить AI consent в новое поколение; не считать terms acceptance заменой privacy consent; не активировать старый generation автоматически после повторного consent; неоднозначные старые consent states помещать в quarantine/review; для нового generation требовать новый актуальный явный grant и актуальную policy version.

Отдельно утвердить, какие consent evidence могут храниться для подтверждения законности обработки и в каком минимальном составе.

## 10. Payment и operational boundary

Не присваивать generation_id автоматически payments/payment events/refunds, subscriptions и telegram_subscription_chains, payment intents и recovery confirmations, admin reconciliation/audit, operation journal и внешние ledger receipts.

Для каждой такой таблицы отдельный владелец должен утвердить, нужны ли origin_generation_id, связь с операцией или иной контекст. Нельзя добавлять generation FK только ради унификации: платежная история может сохраняться после закрытия product generation по отдельной правовой/договорной политике.

## 11. Go / No-Go

No-Go, если не зафиксирован конкретный source snapshot; нет полного inventory таблиц и call sites; неизвестны row counts/PK/FK/индексы; хотя бы одна PRODUCT row не имеет точного mapping и не помещена в контролируемый quarantine; неоднозначное consent history ошибочно превращено в active consent; закрытое поколение имеет доступные product rows; есть product query/worker без generation fence; старый FSM/callback может писать в новое поколение; payment records ошибочно используются как consent evidence; нет внешнего ledger checkpoint/replay acceptance; SQLite/PostgreSQL parity, concurrency или restore tests не пройдены; не утверждены retention и ручные dispositions.

Go — только после документированного подтверждения всех критериев, проверки отчётов и отдельного разрешения владельца на конкретный тестовый/production этап.

## 12. Приёмочные сценарии

1. Пустая база: mapping не создаёт ложные поколения.
2. Один пользователь, одно подтверждённое поколение: все допустимые product rows получают его ID.
3. Пользователь с revoke/delete event: строки старого поколения не становятся active.
4. Пользователь с повторным consent: новые строки относятся только к новому generation.
5. Legacy consent projection без event history: строки/согласие quarantine, нет auto-activation.
6. Timestamp без timezone: не используется как единственное evidence.
7. Два поколения с пересекающимися timestamps: mapping conflict, quarantine.
8. Orphan row: quarantine, не назначается по соседней строке.
9. Повторный запуск с тем же digest: no-op.
10. Повторный запуск с другим digest и тем же run ID: conflict.
11. Crash между batches: повтор продолжает без дубликатов.
12. Конкурентный backfill: fencing/locking предотвращает перезапись.
13. Изменение строки после profiling: optimistic check выявляет conflict.
14. Payment row: исключена из product mapping.
15. AI consent: не наследуется новым generation.
16. Закрытое поколение после restore: replay закрывает доступ до READY.
17. Неизвестная таблица: Go gate блокирует enforcement.
18. SQLite и PostgreSQL дают одинаковые классификации и итоговые агрегаты.

## 13. Что остаётся неизвестным

Статический анализ исходников не устанавливает фактические данные в базах. Не подтверждены точные row counts и актуальные схемы всех баз, реальные исторические consent/revoke события, наличие старых generation markers, timestamp quality в каждой таблице, полный runtime data lineage для всех legacy rows, согласованная quarantine/retention policy, внешний ledger provider и доступность ключей. Эти значения нельзя выдумывать или выводить из исходников.

## 14. Текущий статус и ограничения

Этот документ — протокол, не выполненная миграция. Исходные данные не изменялись, DDL не запускался, backfill не выполнялся, quarantine не создавался. Runtime tests и GitHub Actions не запускались. Production, Infrlo, Neon production и secrets не затронуты. Перенос старой Infrlo SQLite базы не выполняется.

Следующий этап после утверждения протокола: сделать read-only schema/data profiling на специально разрешённом тестовом источнике, затем реализовать dry-run mapping и только после его проверки — тестовый expand/backfill.
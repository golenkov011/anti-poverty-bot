# G72 — последовательность работ после решений владельца

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: план исполнения; не является разрешением на реализацию или эксплуатационные действия.

## 1. Назначение

G72 превращает G71 (решения D-01–D-10 и G34) в зависимый план выполнения. Документ нужен, чтобы после явного решения владельца не тратить время на повторное проектирование и не запускать работу в неправильном порядке.

Ни один пункт D-01–D-10 и G34 не считается одобренным. Все существующие ограничения на тесты, Actions, БД, Neon, Infrlo, provider/Telegram, production, deploy и PR workflow сохраняются.

## 2. Принцип запуска

1. Сначала фиксируется решение владельца с точным ID и редакцией.
2. Для каждого разрешённого действия отдельно проверяется его граница: код, тесты, конкретная тестовая БД, миграция, внешний сервис или production — это разные разрешения.
3. До подключения реальных адаптеров завершается чистая доменная модель и контракты.
4. До любой миграции формируется read-only профиль, проверяются ключи/связи/дубликаты и quarantine dispositions.
5. Никакой unknown side effect не повторяется автоматически.
6. Нельзя запускать worker до завершения restore replay и lifecycle recovery gates.

## 3. Последовательность критического пути

| Этап | Входные решения | Работы после разрешения | Обязательный выходной артефакт | Блокирует |
|---|---|---|---|---|
| P0 — нормативное согласование | G34 целиком; при замечаниях — новая редакция G34 | Уточнить state machine, procedure registry, retry/skip semantics, legacy APPLIED и notification worker boundary | Утверждённая версия G34 + decision record | Все generation lifecycle адаптеры и закрытие поколений |
| P1 — ключи и deletion ledger | D-01, D-02; D-09 для restore contract | Провайдерный контракт, key-provider contract, receipt verification, stable event identity, recovery runbook | Provider/key decision record, contract tests spec, restore/replay spec | Delete/revoke cleanup и restore safety |
| P2 — consent evidence | D-03 + D-02 + G34 | Immutable grant/revoke event model, policy version references, access/retention matrix, generation-bound consent fence | Consent schema/API contract + retention/access policy | AI, revoke and generation data access |
| P3 — legacy disposition | D-07 + G34 + approved key semantics | Source-to-generation mapping rules, quarantine taxonomy, aggregate dry-run design; then only separately authorized source profiling | Mapping manifest, quarantine report format, no-guess proof | Product data backfill and cutover |
| P4 — adapter foundation | G34 + relevant P1/P2 decisions; code work separately authorized | SQLite and PostgreSQL adapters using injected connection factories, lifecycle mutex, exact CAS/rowcount, recovery journal | Adapter parity contract and implementation | All live generation-bound product callers |
| P5 — product integration | P3 + P4; D-08 for runtime DB tests | Propagate immutable UserDataContext through diagnostics, profile, plans, tasks, expenses, reminder settings and queries; preserve payment boundary | Caller coverage report, integration test evidence | Full product generation isolation |
| P6 — reminder side effects | D-06 + D-03 + G34; D-10 for commercial operation | Durable occurrence identity, queue lease/fencing, delivery authorization, UNKNOWN reconciliation, pre-send consent/generation fence | Reminder worker contract, race/unknown-send test evidence | Commercial reminders |
| P7 — AI accounting and lifecycle | D-05 + D-02 + D-03 + D-09 + D-10; G34; D-08 for runtime tests | Global spend ledger, per-generation quota, external operation correlation, provider UNKNOWN reconciliation, final delivery fence | AI lifecycle implementation + provider reconciliation evidence | Paid AI /ask |
| P8 — payment integrity | D-04 + D-09 + D-10; G34 and D-01 where deletion-ledger boundary applies | Payment evidence retention, checkout unknown handling, entitlement source, exact chain recovery and cancellation rules | Payment lifecycle contract + audit evidence | Real paid subscriptions and account deletion payment action |
| P9 — migration rehearsal | D-07 + D-02 + D-08 + D-09; exact separate migration permission | Disposable source copy/profile, backup/restore rehearsal, expand/backfill/shadow/switch/rollback rehearsal | Reproducible migration evidence pack and owner Go/No-Go | Any production data migration |
| P10 — release/legal gate | D-10 plus all applicable technical decisions and evidence | Legal/tax/consumer review, terms/privacy/refund approval, security and operational review, full regression | Release checklist with evidence and explicit Go/No-Go | Public commercial launch |

## 4. Что допускается параллелить

После нормативного согласования G34, независимые проектные потоки могут идти параллельно при наличии своих решений:
- P1 deletion ledger/key custody contract;
- P2 consent evidence contract;
- P6 reminder contract design after D-06;
- P7 AI accounting contract design after D-05;
- P8 payment retention/entitlement contract design after D-04.

Но интеграция этих потоков в общий runtime зависит от P4 lifecycle/adapters и соответствующих fences. Параллельное проектирование не означает параллельное изменение одной схемы или выполнение DB-операций.

## 5. Что нельзя делать раньше зависимостей

- Нельзя создавать generation-aware adapters с draft G34 registry до утверждения G34.
- Нельзя выполнять backfill до D-07 и доказуемого key contract.
- Нельзя считать старое согласие действующим без доказательства и D-03.
- Нельзя удалять product data до подтверждённого deletion ledger receipt.
- Нельзя запускать reminder worker без occurrence identity, delivery fencing и D-06.
- Нельзя отправлять AI-запрос без согласия, generation context, бюджета и reconciliation identity; результат нельзя доставлять без финальной проверки.
- Нельзя включать платежи до D-04/D-10 и доказательства entitlement/reconciliation.
- Нельзя запускать workers после restore до tombstone replay и postcondition verification.
- Нельзя трактовать D-08 как разрешение на production; тестовая БД должна быть названа и отдельно разрешена.
- Нельзя выполнять миграцию только потому, что техническая спецификация готова.

## 6. Обязательные evidence gates на каждом этапе

Для каждого разрешённого этапа вести:
1. точный decision ID, формулировку и дату разрешения;
2. конкретный repo/branch/file или provider/project/region/branch/database identity;
3. перечень разрешённых и запрещённых операций;
4. source SHA, migration/checksum identity и версию контракта;
5. тестовые сценарии и фактические результаты (не планируемые);
6. row-count/postcondition evidence без вывода секретов и финансовых персональных данных;
7. recovery/rollback/UNKNOWN reconciliation evidence;
8. отдельный Go/No-Go владельца перед переходом к следующему опасному уровню.

## 7. Критерии готовности к коммерческому запуску

Запуск возможен только когда все применимые пункты имеют доказательства, а не только документы:
- все продуктовые записи и чтения изолированы по generation;
- отзыв согласия и удаление сериализованы с in-flight writes, AI и reminders;
- deletion ledger и restore replay доказаны;
- платежи, entitlement, возвраты и recurring chains согласованы;
- AI provider cost, UNKNOWN exposure и delivery reconciliation работают;
- напоминания не дублируются и не отправляются после отзыва;
- SQLite/PostgreSQL parity и миграции проверены в разрешённой disposable среде;
- все обязательные тесты фактически пройдены;
- юридическая/налоговая/потребительская модель проверена;
- backup/restore и операционные runbooks готовы;
- владелец дал явный release Go.

Документация, интерфейсы или наличие тестов в исходниках не являются доказательством выполнения этих критериев.

## 8. Текущий статус

- G34: OPEN.
- D-01–D-10: OPEN.
- G71: пакет решений подготовлен и readback-проверен; не является approval.
- G72: план последовательности подготовлен; не является разрешением.
- Код, БД, миграции, runtime, тесты, GitHub Actions, provider/Telegram, production и deploy этим документом не изменялись.

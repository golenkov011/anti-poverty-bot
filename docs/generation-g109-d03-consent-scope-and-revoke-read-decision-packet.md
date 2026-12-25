# G109 — D-03 decision packet: consent scope и revoke/read semantics для /financial_history

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** OWNER DECISION PACKET / RECOMMENDATION ONLY / NO IMPLEMENTATION  
**Основа:** G54, G98–G108; текущие DDL и storage functions из commercial_storage.py; generation_models.py.

## 1. Решение, которое требуется от владельца

Нужно утвердить, как связаны:
1. primary privacy consent пользователя;
2. generation-scoped финансовые данные;
3. запрос чтения истории;
4. отзыв согласия и уже начатая отправка Telegram-ответа.

Решение нужно для закрытия D-03 и для первого vertical slice G107/G108. До решения нельзя безопасно объявить /financial_history перенесённым на generation-aware storage.

G109 не меняет код, схему, данные или поведение бота. Ни один вариант ниже не считается выбранным без явного ответа владельца.

## 2. Что подтверждено текущим исходным кодом

### 2.1 Текущая физическая схема

В `commercial_storage.py` DDL задаёт:

- `financial_snapshots`: `snapshot_id` PK, `user_id`, `recorded_at`, финансовые показатели; поля `generation_id` нет.
- `privacy_acceptances`: `user_id` PK, `accepted_at`, `version`; отдельного event ID, event history или `generation_id` нет.

Следовательно, текущая схема отражает user-scoped consent и user-scoped snapshots. Это факт о текущем DDL, а не утверждение, что такое решение уже одобрено для будущей generation architecture.

### 2.2 Текущие операции

- `accept_privacy_consent(user_id, version)` делает UPSERT одной строки на user_id; повторное принятие заменяет accepted_at/version.
- `has_privacy_consent(user_id, version)` возвращает bool по точному user_id + version.
- `revoke_privacy_consent(user_id)` в одной локальной транзакции удаляет privacy_acceptances и связанный финансовый/product/AI набор данных; payment ledger и subscription records описаны отдельно.
- `cmd_financial_history` вызывает consent bool, затем отдельно читает snapshots. Между этими действиями нет общего transaction scope.
- `financial_snapshots` сейчас не содержит generation_id; историческим строкам нельзя присвоить generation по эвристике.
- `UserDataContext` содержит user_id, generation_id, generation_no, consent_version и captured_at; текущий DTO не содержит отдельного consent evidence event ID.

### 2.3 Важное различие

Consent subject и data owner не обязаны быть одной и той же сущностью:
- consent может быть account/user-scoped;
- финансовые записи могут быть generation-scoped;
- операция чтения должна одновременно подтвердить право пользователя на обработку и принадлежность данных конкретной активной generation.

Это разделение позволяет не превращать каждое новое поколение данных в новое юридическое согласие, если владелец и юридическая модель выбирают account-scoped consent.

## 3. Рассматриваемые варианты

### Вариант A — user/account-scoped consent

**Модель:** согласие даётся субъектом-пользователем на конкретную версию политики. Оно действует для пользователя до отзыва или замены policy version. Generation остаётся отдельной границей хранения данных.

Плюсы:
- соответствует текущему ключу `privacy_acceptances.user_id`;
- не требует повторного нажатия согласия при каждом новом generation;
- проще объяснить пользователю;
- единая точка отзыва для всех generation данного пользователя.

Минусы/риски:
- нужно явно гарантировать, что generation context не считается сам по себе доказательством consent;
- revoke должен блокировать все новые read/write операции по всем generation;
- при смене policy version требуется новое явное принятие;
- необходимо решить хранение/удаление consent evidence при удалении финансовых данных.

### Вариант B — generation-scoped consent

**Модель:** каждое поколение данных имеет собственное consent evidence; открытие нового поколения требует отдельного согласия.

Плюсы:
- согласие непосредственно связано с конкретным data lifecycle;
- проще определить, к какой generation относится разрешённая обработка;
- закрытие generation может ограничить consent scope.

Минусы/риски:
- повторный consent при каждом новом поколении увеличивает трение и может ухудшить UX;
- нужно отдельно определить, что происходит со старыми открытыми/закрытыми generation;
- revoke текущей generation неочевидно распространяется на остальные;
- существующая схема не хранит generation_id в consent row, поэтому потребуется миграция и политика для legacy evidence.

### Вариант C — user-scoped consent evidence + generation-scoped operation authorization

**Модель:** само consent evidence остаётся user/account-scoped, но каждый use case получает одноразовый/короткоживущий authorization context, привязанный к конкретному ACTIVE generation и policy version. Согласие не переносит данные между поколениями; generation не заменяет consent.

Плюсы:
- сохраняет понятный user-level consent scope;
- каждое чтение проверяет точную generation;
- позволяет синхронизировать read authorization и lifecycle revoke/close через общий lifecycle fence;
- не требует повторного consent только из-за технической смены generation.

Минусы/риски:
- требует C1 consent evidence projection и lifecycle coordinator;
- нужен точный порядок блокировки и проверки;
- Telegram send нельзя сделать атомарным с локальной DB транзакцией.

## 4. Рекомендация для рассмотрения

**Рекомендуемый вариант — C: user-scoped consent evidence + generation-scoped operation authorization.**

Причины:
1. Текущий продукт и DDL используют единый consent на пользователя и версию privacy notice.
2. Generation нужна для владения/изоляции финансовых данных и lifecycle, а не обязательно как новый юридический субъект согласия.
3. Это избегает повторного согласия только из-за технической смены generation.
4. Это позволяет требовать ACTIVE generation и current consent при каждом финансовом use case.
5. Это отделяет отзыв согласия от закрытия конкретной generation: revoke применяется к пользователю целиком, а закрытие generation — к конкретной data partition.

Это архитектурная рекомендация, не юридическое заключение. Финальный scope должен соответствовать реальному privacy notice, целям обработки и применимому законодательству. Если юридический документ прямо связывает согласие с отдельным периодом/generation, вариант B или иной вариант может быть обязательным.

## 5. Предлагаемые точные semantics для /financial_history

Если владелец выбирает вариант C, предлагается следующая семантика.

### 5.1 Read authorization

1. Захватить один immutable `UserDataContext` для ACTIVE generation.
2. Проверить current user-scoped consent evidence и точную policy version.
3. Проверить, что generation остаётся ACTIVE и принадлежит тому же user_id.
4. Прочитать только snapshots с exact `user_id + generation_id`.
5. Использовать один read-only composed transaction для consent projection + generation state + product snapshots, чтобы чтение имело единый локальный snapshot.
6. При отсутствии consent, неизвестной версии, неактивной generation, DB/readiness failure или несоответствии owner — fail closed; не fallback на legacy `user_id`-only getter.

### 5.2 Revoke/read race

Предлагается использовать lifecycle fence / serialization point:

- Read authorization transaction получает lifecycle fence, проверяет consent + generation, читает snapshots и создаёт короткоживущий delivery authorization.
- Revoke transaction получает тот же lifecycle fence, переводит consent projection в revoked и запускает утверждённую deletion workflow.
- Если revoke завершил свою локальную транзакцию раньше read authorization, чтение должно отказать.
- Если read authorization завершилась первой, запрос уже авторизован и может быть in-flight.

### 5.3 Граница Telegram delivery

DB transaction нельзя удерживать во время Telegram network call. Поэтому абсолютная гарантия «сообщение никогда не придёт после времени отзыва» технически не обеспечивается: Telegram send может завершиться после локального revoke, если authorization был получен до revoke.

Реалистичная и проверяемая гарантия:
- после точки фиксации revoke не выдаются новые delivery authorizations;
- уже выданная короткоживущая authorization может завершиться как in-flight действие;
- приложение не повторяет send автоматически при неопределённом результате;
- если владелец требует строгую гарантию отсутствия любой доставки после revoke, нужно признать, что внешний Telegram API не даёт атомарного commit/rollback с нашей БД; такой SLA обещать нельзя.

Delivery authorization должна иметь bounded TTL, exact user/generation/context identity, policy version, operation ID и одноразовый consumption. Точные поля — отдельный implementation contract после решения G34/D-03.

## 6. Legacy rows и migration policy

Текущая таблица `financial_snapshots` не содержит `generation_id`. Это главный блокер для переноса истории.

Нельзя:
- назначать все старые snapshots текущей generation без доказательства;
- выбирать generation по последнему timestamp;
- переносить данные пользователя в новое поколение только потому, что user_id совпадает;
- скрывать неопределённость под fallback к старому query.

Возможные owner-approved решения:
1. **Archive legacy history:** старые snapshots остаются в отдельной legacy/archive области и не выдаются из нового generation-scoped history, пока нет проверяемой связи.
2. **Proven mapping:** перенести строки только при наличии доказуемого mapping из immutable diagnostic completion evidence в конкретную generation.
3. **Explicit clean start:** старые строки не мигрировать в новое хранилище, а пользователю показать пустую новую историю; это требует продуктового решения, прозрачного уведомления и отдельного решения по retention/deletion.

Ни один вариант не выбран. Отсутствие старых данных в Neon не означает, что SQLite production пустая; этот документ не предлагает читать или мигрировать production.

Consent evidence retention:
- будущая append-only evidence модель конфликтует с текущим поведением, которое удаляет `privacy_acceptances` при revoke;
- требуется отдельное решение о минимальном доказательстве отзыва/согласия, сроке хранения и удалении персональных данных;
- не следует сохранять лишние идентификаторы/содержимое после удаления без правового основания;
- решение должно согласовать privacy notice, deletion ledger и G34 close saga.

## 7. Минимальный decision record

Для закрытия D-03 владельцу нужно утвердить:

| Пункт | Рекомендуемое значение | Что будет заблокировано без решения |
|---|---|---|
| Consent subject | user/account | ConsentEvidenceRepository и projection |
| Generation binding | authorization context bound to ACTIVE generation; consent evidence not keyed by generation | context capture and Product read |
| Policy version | exact current version required; old version does not authorize new processing | read authorization |
| Read transaction | consent + generation + snapshots in one read-only composed transaction | /financial_history adapter |
| Revoke ordering | shared lifecycle fence; revoke blocks all new authorizations after commit | revoke/read race tests |
| In-flight Telegram send | may complete if authorized before revoke; no new send authorization after revoke | truthful delivery SLA |
| Legacy snapshots | owner must choose one of §6 options | generation backfill/migration |
| Evidence retention | separate legal/owner decision; no silent retention or deletion assumption | immutable consent event implementation |

## 8. Required acceptance criteria after approval

1. Explicit consent only; absence is never consent.
2. Current policy version exact match.
3. New generation does not silently inherit access to old generation data.
4. User-scoped consent, if chosen, applies only as approved to the user and not as an ownership key for product rows.
5. Product read filters exact generation identity.
6. Revoke and read authorization serialize on the same lifecycle fence.
7. No new delivery authorization after revoke commit.
8. Already authorized in-flight Telegram send behavior matches the approved wording; no false promise of atomic external delivery.
9. Legacy snapshots follow the explicitly selected migration/archive/clean-start policy.
10. SQLite/PostgreSQL contract tests prove identical results, locks, row ownership, rollback and race outcomes.
11. All relevant G54 rows are mapped and reviewed; G12-003/G12-004 remain open until tests and exact evidence exist.
12. No production data migration or deployment without separate explicit approval.

## 9. Exact scope of the owner decision

D-03 decision for /financial_history is not blanket approval for:
- creating/changing source modules or Protocols;
- changing production SQLite/Neon schema or data;
- changing consent/privacy notice text;
- account deletion/revoke implementation;
- enabling production Postgres or changing Infrlo;
- running tests/Actions before the allowed window;
- merging/retargeting/closing PRs or deploying.

After D-03 is explicitly decided, a separate source-change approval is still required under the current project permissions.

## 10. Next step

После решения владельца подготовить G110 implementation-ready change list:
- exact module/API delta;
- schema migration plan and legacy snapshot handling;
- transaction purpose/capabilities;
- adapter constructors and context capture;
- caller integration plan for G12-003/G12-004;
- SQLite/PostgreSQL test IDs and fixtures.

**Итог:** D-03 decision packet prepared; recommended model C; owner decision NOT RECEIVED; source changes NOT AUTHORIZED; production/test DB untouched; tests/Actions/runtime NOT RUN.

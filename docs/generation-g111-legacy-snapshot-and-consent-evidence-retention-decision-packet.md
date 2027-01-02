# G111 — decision packet: legacy snapshots и retention consent evidence

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** OWNER DECISION PACKET / RECOMMENDATION ONLY / NO IMPLEMENTATION  
**Предпосылка:** D-03 model C утверждена владельцем; G110 записал точные границы этого решения.

## 1. Два решения, необходимые до schema implementation

D-03 определил, что consent user/account-scoped, а финансовые данные generation-scoped. Но текущая физическая схема ещё не позволяет безопасно перенести существующие snapshots в generation model, а также не определяет, какое минимальное доказательство согласия/отзыва сохраняется после revoke и удаления данных.

Нужно выбрать:

**A. Legacy financial snapshots:** что делать со старыми строками `financial_snapshots`, у которых нет `generation_id`.

**B. Consent evidence retention:** что сохранять как доказательство принятия/отзыва, когда пользователь отзывает согласие или удаляет аккаунт.

G111 — только пакет решений. Никаких изменений кода, схемы, production данных или retention settings не выполняется.

## 2. Подтверждённые факты текущей схемы

В проверенном `commercial_storage.py`:
- `financial_snapshots` имеет `snapshot_id` PK, `user_id`, `recorded_at`, финансовые показатели; `generation_id` отсутствует.
- `privacy_acceptances` имеет одну строку на `user_id`: `accepted_at`, `version`; отдельного event ID/history нет.
- `accept_privacy_consent` делает UPSERT и заменяет дату/версию текущей строки.
- `has_privacy_consent` возвращает bool по user + policy version.
- `revoke_privacy_consent` удаляет `privacy_acceptances` и связанный набор пользовательских финансовых/product данных в одной локальной транзакции.
- D-03 model C требует user-scoped consent evidence и generation-scoped operation authorization.
- G110 уже зафиксировал, что старые snapshot rows нельзя относить к новой generation по одному user_id или timestamp.

Эти факты описывают код и схему, но не определяют юридически допустимый retention period.

## 3. Решение A — legacy financial snapshots

### Вариант A1 — proven mapping

Перенести legacy snapshot в generation-scoped storage только если для каждой строки существует проверяемая связь с конкретной generation через immutable diagnostic completion evidence.

Плюсы:
- сохраняется история пользователя;
- не теряется связь с фактическим завершённым диагностическим циклом.

Риски:
- может не существовать достаточного evidence для всех строк;
- эвристический mapping по дате/user_id создаст ложную принадлежность;
- массовый mapping усложняет миграцию и требует точного rollback.

Правило: строка без доказательства остаётся unmapped; нельзя назначать её текущей generation.

### Вариант A2 — quarantine/archive legacy

Оставить legacy rows в отдельной изолированной legacy области без доступа из нового generation-scoped read API. Не выдавать их в /financial_history и не присоединять к новой generation. После утверждения retention schedule — удалить/анонимизировать в установленном порядке.

Плюсы:
- не теряется исходная запись немедленно;
- не возникает ложной generation attribution;
- новый API может быть строго generation-scoped;
- миграция новых snapshots не зависит от исторических данных.

Риски:
- старая история временно не отображается пользователю;
- legacy rows остаются персональными данными, пока не удалены/надлежащим образом обезличены;
- требуется ограничить доступ, срок и процедуру окончательного удаления.

### Вариант A3 — clean start

Не переносить legacy rows в новую систему; новая generation history начинается с первого snapshot, созданного после запуска нового пути. Старые строки удаляются или остаются до удаления по отдельно утверждённому retention schedule.

Плюсы:
- минимальная сложность и поверхность ошибок;
- чистая generation ownership с первого дня;
- не требуется строить migration mapping.

Риски:
- пользователь теряет непрерывность истории в новом интерфейсе;
- нельзя удалять старые данные без отдельного retention/legal решения;
- необходимо прозрачное UX сообщение о начале новой истории.

### Рекомендация A

**Рекомендуется A2 — quarantine/archive legacy без отображения в новой истории, затем контролируемое удаление по отдельно утверждённому retention schedule.**

Это наиболее безопасный переходный режим: он не выдумывает generation ownership и не уничтожает данные автоматически. Архив должен быть недоступен обычному application API, ограничен по доступу и иметь дату/условие удаления. Это не означает бессрочное хранение.

Если пользовательский продукт требует немедленно показывать пустую новую историю без временного архива, A3 может быть выбран как UX-поведение, но техническое удаление legacy rows всё равно требует утверждённого retention basis. A1 допустим только для строк с полноценным доказательством mapping.

## 4. Решение B — consent evidence retention

### Вариант B1 — сохранять только текущую projection

Хранить одну строку accepted/revoked current state на user, перезаписывая её при каждом действии.

Плюсы:
- минимальная схема;
- простой текущий lookup.

Минусы:
- нет надёжной истории событий;
- сложно доказать порядок accept/revoke;
- теряется исходный timestamp/version при повторном принятии;
- слабая основа для dispute/replay и race-condition analysis.

### Вариант B2 — append-only минимальные evidence events

Сохранять последовательность минимальных событий принятия и отзыва:
- стабильный event ID;
- subject reference;
- event kind (accepted/revoked);
- точную policy version/key для acceptance;
- event timestamp;
- минимальный source/action descriptor, если это нужно для доказательства;
- sequence/order key для разрешения конкурирующих событий.

Текущая effective-state projection вычисляется из последнего валидного события. События не содержат финансовых ответов, текстов Telegram, диагнозов, сообщений или содержимого пользовательских документов.

Плюсы:
- можно проверить порядок accept/revoke;
- помогает расследовать race и доказать, что новые операции блокируются после revoke;
- не теряется прежняя версия согласия при повторном принятии.

Риски:
- event identity + subject reference + timestamp могут оставаться персональными данными;
- append-only не означает «никогда не удалять»;
- требуется законное основание, минимизация, retention period и процесс удаления/анонимизации;
- ошибки event order могут повлиять на effective state, поэтому нужна строгая транзакционная сериализация.

### Вариант B3 — evidence events с отдельным минимальным deletion receipt

Сохранять минимальные accept/revoke events по B2, а при account deletion удалять или обезличивать subject-linked evidence согласно утверждённому сроку; если нужно сохранить только факт выполнения удаления, хранить отдельный минимальный deletion receipt с минимально возможной связью, без финансового содержимого и без возможности восстановить пользовательские данные.

Плюсы:
- разделяет доказательство согласия и доказательство завершения deletion workflow;
- позволяет уменьшить остаточные данные после удаления;
- не делает всю историю согласий бессрочной.

Риски:
- deletion receipt может всё ещё быть персональными данными, если содержит стабильный идентификатор;
- точный срок и состав должны быть определены по применимым правовым требованиям;
- нельзя обещать полное удаление из всех внешних систем, которые приложение не контролирует.

### Рекомендация B

**Рекомендуется B3: минимальные append-only consent events в течение утверждённого срока + отдельный минимальный deletion receipt; после истечения срока — удаление или необратимая анонимизация.**

Не хранить содержимое финансовых данных в consent evidence. Не использовать Telegram ID как единственный долгосрочный event subject без отдельного обоснования. Не устанавливать бессрочное хранение «на всякий случай».

Важное ограничение: G111 не задаёт конкретный срок retention. Его нельзя выбрать произвольно в техническом документе. Нужна проверка применимых требований и утверждение владельца/юридической модели до реализации.

## 5. Как варианты взаимодействуют

| Комбинация | Поведение истории | Поведение consent/revoke | Оценка |
|---|---|---|---|
| A1 + B1 | история сохраняется только при доказуемом mapping | current state only | слабая auditability |
| A1 + B3 | доказанные legacy rows доступны в соответствующей generation | минимальные события + deletion receipt | хорошая точность, но mapping может быть неполным |
| A2 + B3 | legacy history скрыта/изолирована; новая история generation-scoped | можно проверять порядок событий и revoke | **рекомендуемый безопасный переход** |
| A3 + B3 | новая история начинается с нуля | минимальные события + deletion receipt | проще, но UX разрыв |
| A2 + B1 | legacy изолирована | слабая доказуемость revoke/read ordering | не рекомендуется |
| A3 + B1 | новая история с нуля | current state only | минимальная схема, но слабый аудит |

Рекомендуемая комбинация — **A2 + B3**.

## 6. Требования к физической схеме после решения

### 6.1 Financial snapshots

Новая generation-scoped таблица/версия должна содержать:
- `snapshot_id` stable primary key;
- `user_id`;
- `generation_id` non-null;
- `recorded_at` в согласованном timestamp format;
- суммы в integer kopecks;
- ratio/reserve в точном decimal representation;
- risk level с validation;
- FK/unique/index constraints для exact owner scope.

Новый read query обязан фильтровать одновременно по `user_id` и `generation_id`, с deterministic ordering `recorded_at DESC, snapshot_id DESC` (или иной согласованный tie-breaker).

Legacy table/archive не должен быть доступен через обычный ProductRepository. Любой legacy export должен иметь отдельную authorization и аудит.

### 6.2 Consent evidence

Предлагаемые сущности:
- append-only `consent_events` с event identity, subject reference, event kind, policy version, timestamp и sequence/order metadata;
- текущая `consent_state` projection либо вычисляемый latest valid event;
- отдельный минимальный `deletion_receipt` для закрытия deletion workflow, если retention policy допускает его хранение.

Это концептуальные entities, не финальный DDL. Не создавать их до утверждения retention/legal rules и G34 lifecycle integration.

## 7. Acceptance criteria для будущей реализации

### Legacy snapshot
1. Ни одна unmapped legacy row не получает generation_id по эвристике.
2. Legacy data не возвращается из generation-scoped `/financial_history`.
3. Archive access закрыт обычному bot runtime.
4. Каждая перенесённая row имеет auditable mapping evidence.
5. Clean-start/empty history UX явно объясняет пользователю начало новой истории, если выбран A3.
6. Retention expiry приводит к подтверждённому удалению/анонимизации по утверждённой policy.

### Consent evidence
1. Accepted event содержит точную policy version.
2. Revoked event имеет однозначный порядок относительно accept/read authorization.
3. Concurrent accept/revoke serializes по одному subject fence.
4. После revoke commit новые operation/delivery authorizations невозможны.
5. In-flight Telegram send, authorized before revoke, может завершиться; это явно отражено в UX/legal wording.
6. Evidence не содержит финансовых ответов или содержимого переписки.
7. Subject references минимизированы и имеют утверждённый retention.
8. Account deletion исполняет утверждённую политику удаления/анонимизации evidence и оставляет только разрешённый минимальный receipt.
9. SQLite/PostgreSQL parity подтверждает одинаковый event ordering, effective state и revoke race semantics.

## 8. Что не разрешено этим пакетом

Ни A2/B3, ни их рекомендация не считаются выбранными до ответа владельца. Также не разрешено:
- менять исходники, DDL, миграции или production data;
- читать/переносить старую Infrlo SQLite или production SQLite;
- создавать archive table/bucket;
- выбирать срок хранения без legal/owner decision;
- менять privacy notice или пользовательские согласия;
- менять Neon/Infrlo settings;
- запускать tests/compile/Actions до разрешённого окна;
- выполнять deployment, restart, merge или PR workflow changes.

D-03 model C остаётся утверждённым. G34, retention duration и deletion saga details остаются отдельными owner gates.

## 9. Требуемый ответ владельца

Нужно утвердить две рекомендации или выбрать альтернативы:

- **A2** — legacy snapshots изолировать и не показывать в новой generation history; далее удалить/анонимизировать по отдельно утверждённому сроку.
- **B3** — минимальные append-only consent events на утверждённый срок + отдельный минимальный deletion receipt, без бессрочного хранения и без финансового содержимого.

Конкретный retention period сейчас не предлагается и должен быть подтверждён отдельно после проверки применимых требований.

## 10. Следующий этап

После решения владельца подготовить G112:
- уточнённую schema/migration matrix для выбранных A/B;
- exact entity fields and constraints;
- retention/deletion interaction matrix;
- G34 dependencies;
- rollout/rollback plan без production действий.

До отдельного source-change approval код не менять.

**Итог:** D-03 model C approved; G111 decision packet prepared; recommended A2+B3; owner decisions for legacy snapshots and evidence retention pending; source/schema/production changes NOT AUTHORIZED; tests/DB/Actions/runtime NOT RUN.

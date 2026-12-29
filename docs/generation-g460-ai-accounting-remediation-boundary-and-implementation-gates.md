# G460 — AI accounting remediation boundary: approved policy versus open implementation gates

Дата: 29.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: документационное уточнение; не является разрешением на реализацию.

## 1. Цель и важное уточнение

G459 обнаружил, что privacy revoke/account close могут удалить AI request и usage reservation, пока provider call уже выполняется. При дальнейшей работе необходимо учитывать ранее принятые решения, а не повторно запрашивать уже данное согласие.

**O203-03 уже утверждён владельцем и зафиксирован в G204.** Политика такова:
- до durable invocation marker отзыв согласия запрещает dispatch; освобождение резерва допустимо только при доказательстве, что вызов не начался;
- после marker операция считается потенциально billable; минимальные доказательства сохраняются, операция завершается учётом или сверкой;
- право отправить пользователю ответ проверяется отдельно и может быть отозвано.

G206 и G214 уже описывают соответствующие capability и транзакционные границы. Не требуется новое owner-решение по самому принципу evidence-only completion.

## 2. Что фактически реализовано сейчас

Текущий /ask:
1. резервирует AI-запрос под USER_DATA UoW и Authorization Fence;
2. отдельно проверяет dispatch authorization под тем же Fence;
3. оставляет ai_requests в reserved во время вызова провайдера;
4. после успеха выполняет settlement;
5. перед Telegram delivery заново проверяет согласие и Fence.

authorize_ai_dispatch() проверяет разрешение, но не сохраняет durable INVOCATION_STARTED, точную lease/fencing identity и provider operation identity до сетевого вызова. Следовательно, текущая проверка Fence ещё не является устойчивой границей начала provider invocation.

Full privacy revoke и account-close cleanup удаляют ai_requests, ai_usage и связанные reconciliation rows. Это может уничтожить request-linked evidence для вызова, который уже прошёл dispatch authorization, но ещё не вернул результат.

AI-only revoke отличается: оно удаляет AI consent, но не удаляет request/usage evidence; текущая post-provider проверка может запретить отправку ответа.

## 3. Минимальная целевая архитектура без второго журнала

Использовать уже утверждённую единую архитектуру ExternalOperation для идентичности внешнего provider invocation, durable claim, UNKNOWN и reconciliation. Не создавать параллельный AI-only external-operation journal.

Разделить только три логические обязанности:

1. **User quota** — пользовательское право/счётчик по политике O203-06; удаляется или обезличивается согласно утверждённым правилам.
2. **Project provider accounting** — глобальный календарно-месячный бюджет и request ceiling, не зависящие от удаляемых user rows. G42 описывает минимальный bucket и append-only accounting events.
3. **External invocation evidence** — канонический ExternalOperation, связанный с AI request через opaque operation reference. Он фиксирует pre-invocation, invocation-started, settled, confirmed-no-charge или UNKNOWN/review.

Глобальный ledger не должен содержать user_id, Telegram ID, prompt, answer, диагностические показатели, стабильный псевдоним пользователя, платёжные идентификаторы или сырой provider payload. Любая сохраняемая связь с user-owned данными требует отдельного purpose-bound доступа и D-05/O-113 legal review.

Если существующая модель ExternalOperation не выражает нужное состояние, расширять следует каноническую capability, а не создавать второй журнал.

## 4. Транзакционный протокол

### T1 — reserve
- Fence первым.
- Проверить lifecycle, privacy/AI consent, paid entitlement и действующую quota policy.
- Атомарно зарезервировать user allowance и project monthly budget.
- Создать opaque AI request identity и точную ссылку на подготовленный ExternalOperation.
- Commit до сетевого вызова.

### T2 — invocation marker
- Fence первым; перепроверить captured authorization version.
- Проверить точную operation identity и ожидаемое состояние.
- Записать канонический ExternalOperation RUNNING/invocation-started и минимальные provider/model/pricing metadata.
- Commit. Только после него разрешён provider call.
- Если revoke/close выиграл до commit, не вызывать provider. Освобождать резерв только при доказанном not-started.

### N — provider call
- Вызов вне DB transaction и locks.
- Не повторять автоматически после timeout/crash/ambiguous acceptance.

### T3 — evidence-only completion
- Purpose-bound capability только для точной уже начатой операции.
- Подтвердить usage/no-charge авторитетным evidence, если оно доступно.
- Атомарно добавить accounting event, обновить project bucket и состояние ExternalOperation.
- UNKNOWN/NEEDS_REVIEW сохраняет консервативную экспозицию; истечение lease не доказывает отсутствие списания.
- Capability не может создать новый запрос, вызвать provider, восстановить consent/entitlement или отправить ответ.

### T4 — answer delivery
- Заново проверить текущий Fence, privacy consent и AI consent.
- При revoke/close подавить доставку, не удаляя provider accounting.
- Ошибка Telegram не должна инициировать второй provider call.

### T5 — privacy revoke/account close
- Fence first; блокировать новые reservations и invocation markers.
- Не удалять request-linked evidence, пока начатая операция не settled или минимальная evidence не передана accounting owner.
- Удалять пользовательский финансовый профиль и product data по отдельной политике; учёт provider cost не является основанием сохранять эти данные.
- G34 cleanup не завершается, пока обязательный AI accounting handoff не разрешён.

## 5. Инварианты глобального бюджета

- Глобальный бюджет остаётся календарно-месячным, пока владелец явно не изменит эту operational policy.
- User quota period отделён от global budget period; поведение текущей UTC calendar-month квоты не менять в рамках storage split.
- Reservation, settlement и confirmed release применяются ровно один раз.
- UNKNOWN остаётся в консервативной экспозиции; timeout, TTL, restart и deletion не освобождают её.
- Удаление user profile/quota не уменьшает global actual spend, reserved exposure или global request ceiling usage.
- Bucket projection сверяется с append-only accounting events; mismatch блокирует новые reservations.
- Денежная арифметика — целые minor units; pricing/model route/version фиксируются на момент операции.

## 6. Что действительно остаётся открытым

| Решение/условие | Статус |
|---|---|
| O203-03: поведение in-flight AI после marker | Утверждено в G204; требуется реализация и доказательства |
| O203-06: квота пользователя | Открыто: consumption при confirmed failure, quota period anchor, delivery failure policy |
| D-05 / O-113 | Открыто: законная цель, минимальные поля/linkage, роли доступа, срок хранения и deletion/anonymization |
| Provider usage evidence | Открыто: точный provider event identity, pricing и доказательство no-charge |
| G42 physical ledger | Логический дизайн существует; physical schema и migration не утверждены |
| SQLite/PostgreSQL UoW | Нужны конкретная реализация, same-connection atomicity, rollback и independent-connection parity |
| Answer delivery | Нужны durable delivery occurrence, protected payload/reference и политика неопределённой отправки |

## 7. Последовательность реализации и gates

1. Закрыть D-05/O-113 по цели, минимальным полям, linkage, доступу и retention. Не сохранять prompt, answer или финансовый профиль как обходной путь.
2. Завершить resource wait-for graph и единый lock order для Fence, ExternalOperation, AI request и global budget bucket.
3. Реализовать T1/T2/T3 на канонической ExternalOperation границе и project-owned accounting.
4. Реализовать lifecycle handoff для privacy revoke и G34 close.
5. Реализовать delivery независимо от provider cost и user quota.
6. Добавить TDD сценарии: revoke before marker, marker before revoke, provider success after revoke, timeout/UNKNOWN, close handoff, duplicate settlement, deletion-independent global totals, duplicate delivery и PostgreSQL two-connection parity.
7. Выполнить тесты только после повторной проверки доступности Actions quota и тестовой среды.
8. Отдельные approvals остаются обязательными для source/tests, DDL/migration, live DB, provider/Telegram settings, merge и deployment.

## 8. Ponytail-проверка сложности

- Не создавать второй generic journal, второй user lock, вторую consent system или второй answer store.
- Переиспользовать Authorization Fence, canonical ExternalOperation и существующий AI request identity.
- Добавлять только project-owned accounting bucket/events, необходимые для независимости global spend от user rows.
- Provider I/O держать вне транзакций; распределённый transaction framework не вводить без доказанной необходимости.
- Не смешивать legal retention, provider truth и delivery policy в одном универсальном status enum.

## 9. Доказательства и ограничения

Сверены G204, G206, G208–G214 и G42, а также текущие пути в commercial.py, commercial_storage.py, sqlite_user_data_capabilities.py, transaction_uow.py и AI consent tests.

G459 source baseline: commercial.py 378d4abce44ebacb934621e87eede11be000097a; commercial_storage.py c54f0f7b7cc9a7c509678ff845f08cb102aa1abf; sqlite_user_data_capabilities.py 4ab47c1ffdb3b70d88c1a43fc26f3c3f369aefe4; transaction_uow.py 3a3e417fcc79e1b6a903679839a2e17c51df3426.

Документ не изменяет source/tests/SQL/schema/migration. Не запускались compile, tests, Actions, provider/Telegram, DB/Neon, production, merge или deployment. Не делается правовой вывод и не устанавливается срок хранения.

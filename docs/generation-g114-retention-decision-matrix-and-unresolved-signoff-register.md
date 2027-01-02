# G114 — retention decision matrix and unresolved sign-off register

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** DECISION MATRIX / NOT A FINAL RETENTION POLICY / LEGAL REVIEW AND OWNER SIGN-OFF REQUIRED  
**Основание:** G111 approved A2+B3; G112 schema/migration matrix; G113 legal-review worksheet; D-03 model C.

## 1. Назначение

G114 сводит решения A2/B3 и вопросы G113 в единую матрицу для последующего утверждения. Он показывает:
- что уже утверждено владельцем;
- какие данные и технические сущности предполагаются;
- какие цели и поля ещё требуют обоснования;
- какие triggers, сроки и способы удаления должны быть подтверждены;
- какие блокировки не позволяют переходить к DDL/source implementation.

**G114 не устанавливает retention policy.** Пока нет письменной правовой проверки фактической модели оператора и инфраструктуры, сроки, основания, исключения и обязательные периоды хранения остаются неопределёнными. Никаких значений «по умолчанию» или временных сроков не вводится.

## 2. Решения, которые уже закрыты

| Решение | Содержание | Статус |
|---|---|---|
| A2 | Legacy snapshots без доказуемой generation связи изолируются; новый `/financial_history` их не читает | APPROVED 2026-12-23 |
| B3 | Минимальные append-only consent events + отдельный минимальный deletion receipt | APPROVED 2026-12-23 |
| D-03 model C | Consent evidence user/account-scoped; операция разрешается только в точном ACTIVE generation context; revoke/read используют общий lifecycle fence | APPROVED earlier |

Эти решения не дают разрешения на создание таблиц, изменение исходников, перенос данных или включение нового runtime пути.

## 3. Consolidated data retention matrix

### 3.1 R1 — legacy financial snapshots / A2 archive

| Параметр | Текущее решение |
|---|---|
| Содержимое | Старые financial snapshot rows без generation_id |
| Назначение архива | Изоляция переходных исторических записей; точная допустимая цель хранения требует legal review |
| Доступ пользовательского runtime | Запрещён |
| Доступ нового ProductRepository | Запрещён |
| Доступ /financial_history | Запрещён |
| Generation mapping | Запрещён без immutable доказательства для конкретной строки; A2 по умолчанию не выполняет mapping |
| Идентификаторы | Минимизировать; наличие user_id/связи с субъектом означает, что archive может содержать персональные данные |
| Trigger | NOT DECIDED |
| Duration | NOT DECIDED — LEGAL REVIEW REQUIRED |
| Deletion method | delete или irreversible anonymization после утверждения основания и метода |
| Backup treatment | NOT DECIDED; согласовать с provider capabilities и backup rotation |
| Gate | Legal basis + purpose + retention trigger/duration + owner approval + production DB approval |

**Обязательное поведение до решения о сроке:** archive не создаётся в production в рамках этого документа. Нельзя считать, что A2 разрешает бессрочное хранение. Нельзя выполнять purge по произвольному календарному сроку.

### 3.2 R2 — consent accepted/revoked events / B3

| Параметр | Текущее решение |
|---|---|
| Содержимое | event_id, минимальный subject_ref, event_kind, policy version (для accepted), timestamp, sequence, ограниченные source/action codes |
| Назначение | Доказуемость факта и порядка согласия/отзыва и соблюдения revoke fence |
| События | accepted / revoked; свободный текст запрещён |
| Финансовое содержимое | Запрещено |
| Telegram message text / chat content | Запрещено |
| Subject linkage | Минимизировать; псевдонимизация не гарантирует анонимность |
| Trigger | NOT DECIDED |
| Duration | NOT DECIDED — LEGAL REVIEW REQUIRED |
| Deletion method | delete или irreversible anonymization; детали зависят от правовой оценки |
| Backup treatment | NOT DECIDED |
| Gate | Legal basis + exact necessity per field + retention decision + key/link lifecycle + owner approval |

Append-only применяется только в течение утверждённого срока. Оно не означает запрет удаления после срока или бессрочное хранение.

### 3.3 R3 — current consent projection

| Параметр | Текущее решение |
|---|---|
| Роль | Производная проекция последнего валидного consent event |
| Источник истины | Допустимые retained events; не отдельная независимая запись доказательства |
| Поля | effective status, last event sequence/reference, policy version, update timestamp |
| Trigger/duration | Согласовать с событиями, от которых зависит projection |
| Удаление | Удалять/обезличивать вместе с соответствующей subject-linked evidence, если нет отдельного обоснования |
| Gate | R2 policy + consistency/rebuild contract + owner approval |

Проекция не может возвращать consent=true при отсутствии валидного события, несовпадении policy version или неактивной generation.

### 3.4 R4 — minimal deletion receipt

| Параметр | Текущее решение |
|---|---|
| Содержимое | receipt_id, completed_at, procedure key/version, outcome/scope codes; subject_ref по умолчанию отсутствует |
| Назначение | Минимальное подтверждение результата удаления, только если его необходимость подтверждена |
| Отдельность | Не является consent event и не заменяет G34 deletion ledger receipt |
| Subject link | Не сохранять долгосрочно без отдельного основания |
| Trigger | NOT DECIDED |
| Duration | NOT DECIDED — LEGAL REVIEW REQUIRED |
| Deletion method | delete/anonymize/unlink по утверждённой policy |
| Gate | Legal necessity + минимальный состав + возможность unlink + G34 procedure decision + owner approval |

Владелец ещё не решил, нужен ли receipt в долгосрочном виде или достаточно временного operational receipt. B3 утверждает сам принцип минимального receipt как вариант, подлежащий точной правовой и продуктовой конкретизации.

### 3.5 R5 — deletion workflow operational records

| Параметр | Текущее решение |
|---|---|
| Содержимое | operation/step IDs, procedure version, status, checkpoints, bounded error/review codes |
| Назначение | Recovery, idempotency, проверка postconditions |
| Идентификация | Может быть связана с user/generation через ключи |
| Trigger/duration | NOT DECIDED |
| Deletion | По согласованному lifecycle и retention rules |
| Gate | G34 approval + field necessity + legal review + owner approval |

Нельзя смешивать operational recovery record с consent evidence или deletion receipt. Их разные цели и сроки должны оцениваться отдельно.

### 3.6 R6 — backups and provider-managed copies

| Параметр | Текущее решение |
|---|---|
| Состав | DB backups, snapshots, object storage copies, provider-managed copies |
| Назначение | Disaster recovery / continuity |
| Идентификация | Могут содержать все категории исходных данных |
| Trigger/duration | Определяются фактическими provider settings и legal review; сейчас неизвестны |
| Удаление | Требует согласования rotation, expiry, restore process и deletion markers |
| Gate | Фактический provider inventory + договоры/settings + legal review + owner approval |

Удаление из основной БД не следует автоматически описывать как мгновенное удаление из всех резервных копий.

## 4. Trigger selection matrix

Ниже — допустимые кандидаты для обсуждения, а не утверждённые значения.

| Категория | Кандидат trigger | Решение | Обязательное обоснование |
|---|---|---|---|
| R1 archive | archive_created_at / иной правовой trigger | PENDING | цель хранения legacy данных и применимое основание |
| R2 accepted event | occurred_at / иной trigger | PENDING | необходимость доказательства acceptance и предел такой необходимости |
| R2 revoked event | revoked event occurred_at / иной trigger | PENDING | период, в течение которого нужно подтверждать отзыв и блокировку |
| R3 projection | связанный trigger R2 | PENDING | почему projection не удаляется вместе с event |
| R4 receipt | completed_at / иной trigger | PENDING | необходимость доказательства после завершения удаления |
| R5 operational records | operation completed_at / terminal state | PENDING | recovery/audit necessity и предел хранения |
| R6 backups | backup creation/rotation lifecycle | PENDING | реальные сроки провайдера и поведение restore |

Для каждой строки владелец должен утвердить один trigger либо раздельные triggers для разных полей. Trigger нельзя подменять датой создания таблицы или релиза без обоснования.

## 5. Duration and exception register

| ID | Вопрос | Требуемое подтверждение | Статус |
|---|---|---|---|
| T-01 | Срок R1 archive | Legal conclusion + owner approval | OPEN |
| T-02 | Срок R2 accepted events | Legal conclusion + owner approval | OPEN |
| T-03 | Срок R2 revoked events | Legal conclusion + owner approval | OPEN |
| T-04 | Срок R3 projection | Derived from approved R2 rule or separate basis | OPEN |
| T-05 | Срок R4 deletion receipt | Necessity, subject unlink and legal conclusion | OPEN |
| T-06 | Срок R5 operational records | G34 procedure model + legal/operational review | OPEN |
| T-07 | Срок R6 backups | Provider configuration and legal review | OPEN |
| T-08 | Обязательные исключения / legal hold | Exact scope, authorization, expiry and audit | OPEN |
| T-09 | Начало отсчёта | Per-category trigger | OPEN |
| T-10 | Повторное восстановление backup | Reapply deletion markers/tombstones if approved | OPEN |

Ни один T-ID не может быть закрыт простым выбором технически удобного числа.

## 6. Deletion behavior matrix

| Сценарий | R1 archive | R2 events | R3 projection | R4 receipt | R5 operational records | R6 backups |
|---|---|---|---|---|---|---|
| User revokes consent | Не читать; retention decision отдельно | Append revoked event, если event store реализован и основание подтверждено | Effective state → revoked атомарно | Не создавать автоматически | Revoke/lifecycle operation по утверждённой процедуре | Следовать approved provider/backup policy |
| Privacy revoke workflow | Не включать в обычную generation cleanup без явного scope | Сохранять/удалять по approved policy | Revoked; no new authorizations | Только если workflow и policy предусматривают | G34 procedure required | Restore must not silently resurrect revoked authorization |
| Account deletion | Отдельный archive purge/anonymization path | Удалить/обезличить/link-break по approved policy | Удалить/обезличить вместе с subject link | Оставить только минимальный разрешённый receipt | Сохранить только минимально необходимое recovery evidence на approved duration | Учитывать expiry/rotation и reapply deletion state |
| Retention expiry | Purge/anonymize after verified deadline | Purge/anonymize after verified deadline | Remove/rebuild consistently | Purge/anonymize | Purge according to exact policy | Provider expiry/rotation |
| Legal hold (if applicable) | Только в точном scope и на основании | Только в точном scope | Не сохранять избыточную projection без необходимости | Только в точном scope | Только нужные records | Ограниченный hold process |
| Unknown deletion outcome | Stop purge; review | Do not append false completion | Do not project completed state | No success receipt | needs_review; resume exact operation only with evidence | No assumption that primary deletion is complete |

Legal hold в таблице — условный сценарий для проверки; это не подтверждение, что к проекту применимо такое исключение.

## 7. Minimum field decision template

Каждое поле, планируемое к физической схеме, должно получить отдельную запись:

| Обязательное свойство | Заполняется |
|---|---|
| Category | R1–R6 |
| Entity / field | Exact schema field |
| Purpose | конкретная цель |
| Necessity | почему нельзя достичь цели меньшим объёмом |
| Data classification | direct / pseudonymous / indirect / non-personal (только после проверки) |
| Subject link | exact linkage and key owner |
| Access | runtime/admin/maintenance roles |
| Source and write path | конкретное событие/use case |
| Read path | конкретный caller/repository |
| Trigger | exact event |
| Duration | exact approved value and unit |
| Exceptions | scope and expiry |
| Deletion method | delete/anonymize/unlink |
| Backup behavior | provider rotation and restore |
| Evidence | proof of successful deletion/expiry |
| Legal reviewer | responsible reviewer/date |
| Owner | explicit sign-off/date |

Если поле не имеет ответа по purpose, necessity, access и deletion — оно не включается в final schema contract.

## 8. Owner and legal sign-off register

| ID | Решение | Required evidence | Status |
|---|---|---|---|
| O114-01 | Подтвердить operator roles, jurisdictions and processing locations | Actual operator/provider facts + legal review | OPEN |
| O114-02 | Утвердить purpose/necessity per category | Completed field matrix | OPEN |
| O114-03 | Утвердить R1 archive trigger/duration | Legal conclusion + owner sign-off | OPEN |
| O114-04 | Утвердить R2 accepted/revoked event trigger/duration | Legal conclusion + owner sign-off | OPEN |
| O114-05 | Утвердить R3 projection linkage/expiry | R2 decision + technical consistency design | OPEN |
| O114-06 | Утвердить необходимость и срок R4 receipt | Legal conclusion + minimal-field review | OPEN |
| O114-07 | Утвердить R5 operational record scope/duration | G34 approval + legal/operational review | OPEN |
| O114-08 | Утвердить R6 backup/provider treatment | Provider settings/contracts + legal review | OPEN |
| O114-09 | Утвердить exceptions/legal hold procedure if applicable | Legal basis + access/expiry controls | OPEN |
| O114-10 | Утвердить user-facing privacy wording | Legal review + product UX review | OPEN |
| O114-11 | Утвердить final schema contract | All applicable O114 decisions closed | BLOCKED |
| O114-12 | Разрешить source/DDL implementation | Separate explicit owner approval | NOT GRANTED |
| O114-13 | Разрешить production migration/deployment | Separate explicit owner approval | NOT GRANTED |

## 9. G34 and D-03 dependency map

| Dependency | Current status | What it means for G114 |
|---|---|---|
| D-03 model C | APPROVED | preserve user-scoped consent + generation-scoped authorization |
| G34 aggregate lifecycle vocabulary | OWNER REVIEW PENDING | cannot finalize operation state/transition implementation |
| G34 privacy_revoke.v1 graph | OWNER REVIEW PENDING | cannot finalize revoke saga ordering |
| G34 account_delete.v1 graph | OWNER REVIEW PENDING | cannot finalize exact account deletion steps |
| G34 ledger receipt | design proposal only | separate from B3 minimal deletion receipt |
| G12-003 snapshots caller | OPEN | generation-scoped product history caller not proven closed |
| G12-004 consent caller | OPEN | consent read/authorization caller not proven closed |
| G110 implementation list | documentation only | no source implementation authority |
| G112 A2/B3 schema matrix | documentation only | no DDL authority |
| G113 legal worksheet | pending external legal review | no retention period or legal basis |

## 10. Release gates

The following sequence is mandatory; no later step is implied by approval of an earlier one:

1. Verify actual operator, user, provider and data-location facts.
2. Obtain qualified legal review for R1–R6.
3. Complete O114-01…O114-10 with written evidence and explicit owner decisions.
4. Approve final schema and migration contract.
5. Separately approve source changes.
6. Separately approve DDL and non-production migration strategy.
7. Run tests only within the previously authorized test/Actions window or after separate explicit approval.
8. Obtain separate production DB/data migration approval.
9. Obtain separate deployment/merge approval.
10. Verify postconditions, privacy notice and user-facing behavior before enabling the relevant flows.

A2/B3 approval is not blanket permission for steps 4–9.

## 11. Next work that can proceed without owner gates

- Static source audit against G112/G113 contracts, read-only only.
- Build a traceability matrix mapping every future entity/field to callers and tests.
- Prepare G115 source-level gap register without editing source files.
- Keep legal/retention values explicitly unresolved until qualified review is available.

## 12. Execution record

- G114 consolidates A2/B3 and G113 questions into a decision matrix.
- No retention duration, legal basis, legal exception or provider backup period has been invented or approved.
- No source code, SQL/DDL, database, production data, Neon, Infrlo, Telegram API, tests, compile, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing permission and timing restrictions remain in force.

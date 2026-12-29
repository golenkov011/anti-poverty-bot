# G430 — контракт результата read-only платёжного досье

Дата: 2026-12-29  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Базовый commit: `830ac9561014ff622c10931191aa24de8c0e34a7`

## 1. Назначение

G430 определяет операторский результат будущей команды `/payment_case CHARGE_ID`. Это контракт представления одного точного платёжного случая, а не новый механизм сверки, выдачи доступа или управления подпиской.

Досье должно отвечать на пять вопросов:
1. Какое событие Telegram рассматривается и какие неизменяемые параметры в нём зафиксированы?
2. Какие локальные платёжные записи существуют и совпадают ли они между собой?
3. Есть ли уже подтверждённое право доступа и каков результат существующей проверки?
4. Есть ли связанные операции возврата/отмены автопродления и каков их фактический локальный статус?
5. Какие сведения отсутствуют или противоречат друг другу, поэтому требуется ручная проверка?

Запрещено: создавать или продлевать доступ, изменять inbox/review/payment/intent/subscription/chain, повторно вызывать Telegram, запускать возврат/отмену, закрывать ручную проверку или менять согласие пользователя.

## 2. Верхнеуровневый результат

Предлагаемый immutable DTO:

```python
class PaymentCaseResultStatus(StrEnum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    FENCE_BLOCKED = "fence_blocked"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class PaymentCaseSnapshot:
    status: PaymentCaseResultStatus
    charge_id: str | None
    as_of: datetime
    event: PaymentCaseSection[PaymentEventView]
    review: PaymentCaseSection[PaymentReviewView]
    payment: PaymentCaseSection[PaymentView]
    intent: PaymentCaseSection[PaymentIntentView]
    subscription: PaymentCaseSection[SubscriptionView]
    chain: PaymentCaseSection[SubscriptionChainView]
    entitlement: EntitlementEvidenceView
    external_operations: tuple[ExternalOperationView, ...]
    warnings: tuple[PaymentCaseWarning, ...]
```

Это концептуальный контракт, не готовый код. Реальные типы должны быть проверены на совместимость с текущими соглашениями проекта и Python 3.11.

Для каждой секции:

```python
class PaymentCaseSectionStatus(StrEnum):
    PRESENT = "present"
    MISSING = "missing"
    CONFLICT = "conflict"
    NOT_CHECKED = "not_checked"
    NOT_APPLICABLE = "not_applicable"
```

Секция всегда содержит статус и необязательное значение. Значение разрешено только для PRESENT; CONFLICT может содержать безопасную сводку без выбора одной из конфликтующих записей. MISSING не означает, что внешняя сторона не имеет записи.

### Семантика верхнего статуса

- FOUND: случай найден, даже если некоторые секции MISSING или NOT_CHECKED.
- NOT_FOUND: в одном snapshot не найдено ни event, ни review, ни payment для точного charge ID.
- CONFLICT: источники называют разных владельцев либо найдены противоречивые immutable-поля/неоднозначная цепочка/дубли операций.
- FENCE_BLOCKED: пользовательская Authorization Fence не позволяет продолжить чтение или fence нельзя безопасно проверить.
- UNAVAILABLE: ошибка БД, неподдерживаемый backend, отсутствующая обязательная HMAC key version/key или невозможность получить согласованный snapshot.

CONFLICT и UNAVAILABLE не должны маскироваться как NOT_FOUND.

## 3. Поля операторского досье

### 3.1 Идентификация случая

Показывать:
- полный `charge_id`, поскольку администратор должен сопоставить ровно тот же платёж в Telegram;
- Telegram user ID, необходимый для проверки владельца; только внутри admin-only ответа;
- время snapshot (`as_of`) в UTC и понятном формате;
- тип события: первичный recurring payment / renewal / не определён.

Не показывать:
- invoice payload целиком;
- raw Telegram update или JSON;
- токены, коды подтверждения, контактные данные;
- данные других пользователей или всю финансовую историю владельца.

Если идентификаторы пользователя выводятся в сообщениях или логах вне admin-only досье, они должны быть маскированы. В обычных логах полный charge ID и Telegram user ID не писать.

### 3.2 Telegram event

Разрешённые поля:
- найдено/не найдено;
- статус inbox;
- amount + currency;
- recurring classification;
- expiry, если передан;
- received_at / processed_at;
- безопасный короткий failure category, если он предусмотрен allow-list.

Не показывать полный payload. Если payload нужен для внутренней проверки связи с intent, сравнение выполняется внутри сервиса, наружу возвращается только MATCH / MISMATCH / NOT_CHECKED.

### 3.3 Review record

Разрешённые поля:
- статус ручной проверки;
- created_at / resolved_at;
- совпадает ли immutable snapshot review с Telegram event;
- безопасная категория причины.

Поле `reason` сейчас является текстовым значением, поэтому нельзя без проверки выводить его как доверенный текст. До отдельной классификации допустимо показывать только нейтральное сообщение «указана причина ручной проверки» и признак MATCH/CONFLICT. Не выводить сырой reason, если он не прошёл ограничение длины, удаление управляющих символов и проверку на случайное включение персональных данных/секретов. Не использовать содержимое reason как HTML/Markdown-команды.

### 3.4 Payment и intent

Показывать:
- наличие каждой записи;
- локальный статус payment и intent;
- plan, amount, currency;
- created_at для payment/intent, если доступны;
- совпадение owner/payload/plan/currency/amount.

Полный payload не показывать. Если payment отсутствует, а Telegram event есть, формулировка должна быть: «локальная запись платежа не найдена; требуется сверка», а не «оплаты не было».

### 3.5 Subscription и chain

Показывать только данные цепочки, связанной с этим charge ID:
- найдено ли однозначное соответствие;
- plan, state/status;
- первичный и последний charge ID (можно показывать в пределах этого же платёжного случая);
- expiry;
- локальный auto-renew state;
- provider-chain auto-renew state;
- совпадение payment/chain/subscription identity.

Не показывать все подписки пользователя, историю всех платежей, баланс, доходы, расходы, долги или накопления. Финансовая анкета не относится к сверке платежа.

### 3.6 Проверка существующего entitlement

Отдельное поле:
- VERIFIED;
- NOT_VERIFIED;
- CONFLICT;
- NOT_APPLICABLE;
- NOT_CHECKED.

Использовать существующий `verify_existing_paid_entitlement` на том же соединении и snapshot. Не создавать параллельную реализацию правил.

Важная формулировка:
- VERIFIED означает, что локально уже существующее право доступа согласуется с точной цепочкой доказательств, проверяемой текущим verifier.
- VERIFIED не является основанием создать новое право доступа.
- NOT_VERIFIED означает недостаточность доказательств, а не доказательство отсутствия оплаты у Telegram.
- CONFLICT означает противоречие, которое нельзя исправлять автоматическим выбором одной записи.

Существующий verifier возвращает только общий enum. Не добавлять в G430 предположение, что он уже умеет выдавать точную причину каждого несоответствия. Если для UI нужны reason codes, это отдельное расширение контракта verifier с собственными тестами, не копирование SQL/логики в dossier.

## 4. Представление ExternalOperation

### 4.1 Поля, которые можно показывать

Для каждого точно сопоставленного refund/cancellation operation:
- человекочитаемый тип: «Возврат Telegram Stars» / «Отключение автопродления»;
- provider;
- локальный status;
- attempt_count;
- created_at, updated_at, completed_at;
- последнее подтверждённое действие из allow-list;
- краткое описание основания перехода, если оно однозначно следует из audit action code.

Разрешённые состояния из текущей модели:
- PREPARED — подготовлена, внешнее действие ещё не доказано;
- CLAIMED — заявлена обработчиком, исход внешнего действия ещё не доказан;
- RUNNING — внешний вызов мог начаться; не повторять;
- SUCCEEDED — сервис завершил операцию по своему контракту; основание завершения следует показать отдельно;
- RETRYABLE_FAILURE — локально зафиксирован безопасный для повтора исход; сам dossier не запускает повтор;
- UNKNOWN — внешний результат не установлен;
- NEEDS_REVIEW — требуется ручная сверка;
- CANCELLED — операция локально отменена до внешнего эффекта по контракту переходов.

Не называть UNKNOWN/NEEDS_REVIEW «ошибкой Telegram» или «возврат отклонён». Не называть PREPARED/CLAIMED/RUNNING подтверждённым возвратом.

### 4.2 Основание завершения

Статус SUCCEEDED без контекста недостаточен для операторского объяснения. Разрешено преобразовать известные audit action codes в безопасную подпись:

| Audit action code | Подпись в досье | Интерпретация |
|---|---|---|
| `operation_succeeded` | «Операция завершена по штатному пути» | Локальный сервис подтвердил предусмотренный результат; для refund локальный payment должен быть refunded |
| `operation_effect_verified` | «Внешний эффект подтверждён проверенными данными» | Использовано точное verifier-issued evidence |
| `operation_reconciled` | «Результат подтверждён при сверке» | Операция reconciled с проверенными данными провайдера |
| `operation_target_state_confirmed_cause_unverified` | «Состояние провайдера известно, причина изменения не доказана» | Это NEEDS_REVIEW, а не успешное подтверждение нашей отмены |
| `operation_running_lease_expired_unknown` | «Срок выполнения истёк; результат неизвестен» | Нельзя повторять внешний вызов |
| `operation_needs_review` | «Передана на ручную проверку» | Требуется сверка |

Если последнее audit событие неизвестно, отсутствует или противоречит текущему статусу, показать «основание завершения не установлено». Не придумывать подпись по одному лишь status.

Для refund успешный вывод требует согласованности как минимум:
- operation status SUCCEEDED;
- локальный payment status refunded;
- совпадение exact charge/user/immutable fields;
- допустимое audit trail.

Если operation SUCCEEDED, но payment не refunded, показать CONFLICT/NEEDS_REVIEW, а не «возврат выполнен».

Для cancellation:
- SUCCEEDED плюс локально отключённый auto_renew на chain и subscription может быть показан как «автопродление отключено»;
- событие Telegram со state=canceled без доказанной причинной связи не считается доказательством, что именно наша команда выполнила отмену; соответствующий audit action должен остаться «причина изменения не доказана» и NEEDS_REVIEW.

### 4.3 Что запрещено выводить

Никогда не выводить:
- operation_id или workflow_id;
- fingerprint hash/schema internals;
- external_reference_hash, alias hashes, key versions;
- actor_ref_hash, evidence_ref_hash;
- lease_owner, lease_token, fencing_version;
- raw audit JSON, raw provider payload.

Audit history ограничить последними 6 событиями на операцию, сортировать по `created_at, event_id` в одном направлении. Если событий больше, показать «показаны последние 6» и общее количество, если оно получено безопасным bounded query.

### 4.4 Сопоставление операций

- Refund для subscription chain и cancellation связываются по одному workflow ID, вычисленному от exact initial_charge_id, user_id и закреплённой HMAC key version.
- Unmatched refund имеет отдельный purpose `unmatched-refund` и reference=charge_id; cancellation для него NOT_APPLICABLE.
- Для каждой пары (user_id, workflow_id, operation_type, provider) допустима одна операция. Несколько совпадений — CONFLICT.
- Нет HMAC key/version, chain ambiguous, legacy operation без workflow ID или отсутствует точная связь — NOT_CHECKED/NEEDS_REVIEW. Нельзя писать «операций нет».
- Сырой charge ID не используется как общий join key для cancellation.

## 5. Итоговый блок решения

В конце досье — один итоговый операторский статус, вычисляемый только из фактов:

1. **«Доступ уже подтверждён»** — только если существующий entitlement verifier вернул VERIFIED и локальные источники согласованы. Никаких изменений доступа не производится.
2. **«Ожидает ручной проверки»** — если доказательств недостаточно, результат внешней операции UNKNOWN, есть NEEDS_REVIEW, отсутствует обязательный источник или ключ корреляции.
3. **«Обнаружено противоречие»** — если разные источники расходятся, найдены дубли или статус операции противоречит локальному payment/chain.
4. **«Состояние не удалось безопасно прочитать»** — fence blocked, DB/backend unavailable или ошибка корреляции.
5. **«Случай не найден в локальных записях»** — только если event, review и payment отсутствуют в одном согласованном snapshot.

Ни один итоговый статус не является кнопкой/командой для изменения состояния.

## 6. Формат Telegram-сообщения

Предлагаемый порядок:

1. Заголовок: «ПЛАТЁЖНОЕ ДОСЬЕ · ТОЛЬКО ЧТЕНИЕ».
2. Charge ID и Telegram user ID.
3. Событие Telegram.
4. Review.
5. Локальный payment и intent.
6. Subscription/chain.
7. Проверка существующего entitlement.
8. Refund/cancellation operations с основанием результата.
9. Итог и недостающие доказательства.
10. Время snapshot и предупреждение: «Команда не меняет доступ и статусы, не вызывает Telegram».

Ограничения:
- не превышать Telegram лимит одного сообщения;
- не обрезать молча конец сообщения;
- форматировать в plain text либо строго экранировать все значения, не использовать parse_mode для внешних строк;
- поля каждого раздела имеют жёсткие лимиты длины;
- если итог не помещается, использовать детерминированное разбиение на максимум 2 сообщения с нумерацией «1/2», «2/2»;
- если данные всё равно не помещаются, возвращать безопасное сообщение о превышении объёма, а не терять ключевые предупреждения;
- сортировка, формат времени и подписи должны быть детерминированы.

## 7. Защита персональных данных и бизнес-ограничения

Бизнес-план проекта определяет сбор только необходимых сведений, ограничение доступа к финансовым данным, понятное информирование пользователя и отдельную юридическую проверку требований РФ до публичной коммерческой эксплуатации.

Для dossier это означает:
- команда доступна только exact admin ID, проверка выполняется handler-ом до чтения;
- не включать финансовую анкету пользователя и его AI-диалоги;
- не выводить историю чужих платежей/подписок;
- не отправлять полные charge ID/user ID в общие логи;
- не писать секреты, payload и хеши в ошибки;
- не сохранять dossier как новый долговременный профиль или журнал;
- не отправлять пользователю уведомление о ручной проверке без отдельного согласованного workflow;
- наличие административного доступа не отменяет необходимость законного основания обработки персональных данных, privacy notice и ограничений хранения.

## 8. Ошибки и fail-closed

- Ошибки БД: логировать только exception type и безопасный correlation ID; пользователю — UNAVAILABLE.
- Неожиданный enum/action code: «неизвестное состояние», не маппить на SUCCEEDED.
- Неполная audit history: NOT_CHECKED.
- HMAC key/version не настроены или ключ не удержан: операции не сопоставлены, не считать их отсутствующими.
- Отсутствующая fence: FENCE_BLOCKED/UNAVAILABLE, не читать дальше.
- PostgreSQL без отдельного read-only payment-review adapter: UNAVAILABLE.
- Любая попытка записи должна быть запрещена SQLite `query_only` и контрактом purpose `PAYMENT_REVIEW_READ`.

## 9. Тестовые критерии контракта

1. Каждый верхний статус и секционный статус имеет тест.
2. VERIFIED никогда не вызывает grant/renewal; тест фиксирует отсутствие любых write calls.
3. NOT_VERIFIED не отображается как «платёж не состоялся».
4. UNKNOWN, NEEDS_REVIEW, RUNNING и target-state/cause-unverified никогда не называются успешным возвратом/отменой.
5. Refund SUCCEEDED при payment != refunded -> CONFLICT.
6. Cancellation SUCCEEDED при chain auto_renew != disabled -> CONFLICT/NEEDS_REVIEW.
7. operation_effect_verified / operation_reconciled / operation_succeeded отображаются разными основаниями.
8. Неизвестный action code не становится success.
9. Поля payload, hashes, workflow UUID, lease token, actor/evidence digests не попадают в сериализацию и Telegram formatter.
10. Сырой review reason не выводится без sanitization/allow-list.
11. Нет чужих/соседних платежей пользователя в dossier.
12. Telegram formatter не обрезает итоговые предупреждения; длинные данные детерминированно делятся на максимум два сообщения или возвращают safe-too-large.
13. Admin check выполняется до обращения к service; не-админ не вызывает DB.
14. Все секции читаются в одном snapshot, один connection.
15. SQLite read-only enforcement доказан; PostgreSQL fail-closed.
16. Audit events сортируются `created_at, event_id`; одинаковые timestamp дают стабильный порядок.

## 10. Ponytail-решение

Сохраняем минимальную архитектуру:
- один DTO и один formatter;
- узкая read-only capability, без generic query API;
- текущий verifier для entitlement;
- текущие ExternalOperation audit events для основания перехода;
- никаких новых таблиц, журналов платежей, ручных override, кнопок approve/reject и скрытого автоматического исправления данных.

Не добавлять сложную классификацию каждого возможного failure reason до появления подтверждённой операторской необходимости. Первое безопасное досье должно показывать факты и явные пробелы, а не пытаться заменить расследование.

## 11. Границы и следующий шаг

G430 — контракт представления и безопасности, не реализация.

Следующий этап G431: сопоставить каждый DTO field с конкретным существующим SQL select/row shape и зафиксировать query plan без кода. Затем, когда тестовое исполнение снова доступно, реализовывать строго по TDD: сначала тесты контракта, затем SQLite read-only capability. PostgreSQL остаётся fail-closed до отдельного адаптера и integration tests.

На момент документа:
- код приложения и тесты не изменялись;
- тесты не запускались;
- база/Neon/Telegram/production/CI/PR/merge/deploy не затрагивались;
- DDL и миграции не создавались;
- коммерческие условия и юридическая готовность не считаются утверждёнными.

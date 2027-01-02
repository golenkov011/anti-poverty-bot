# G438 — hybrid recovery evidence and TDD implementation gate

Дата: 29.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Базовый HEAD: `fee652f0a2c6f7ec9fc68c8e46a875d3a6fec88b`  
Режим: source/test audit and test plan; без изменения поведения, тестового кода, схемы или БД.

## 1. Итог

Утверждённая hybrid policy записана в G436 и технически уточнена в G437. Перед реализацией обнаружены два независимых незакрытых вопроса:

1. **Provider receipt discovery:** существующие T1/T2 capability methods не позволяют recovery безопасно найти подходящие Telegram receipts по bot + user + chain. Для first-payment recovery особенно важно не считать любой `needs_review` receipt валидным provider evidence.
2. **Operator attestation audit:** текущий двухшаговый recovery prompt действительно требует ручной проверки Telegram, но таблица `payment_recovery_confirmations` сохраняет только admin_id, user_id, выбранный auto_renew, created_at и status. При успешном recovery строка удаляется. Отдельного долговременного доказательства того, что администратор лично сверил Telegram, в этом пути не найдено.

Следовательно, текущая реализация пока не доказывает всю утверждённую hybrid policy. Новую таблицу заранее добавлять не предлагается; сначала проверить, подходит ли уже существующий audit/evidence mechanism. Не записывать необратимое изменение только ради формального поля.

## 2. Source facts

### 2.1 Recovery confirmation

В `commercial_storage.py` схема `payment_recovery_confirmations` содержит:
- `charge_id`;
- `user_id`;
- `admin_id`;
- `auto_renew`;
- `created_at`;
- `status`.

`claim_payment_recovery_confirmation()` записывает выбранный bool и обновляет `created_at`. Финализаторы first-payment и renewal после успешной операции удаляют confirmation row.

Это подтверждает, кто и какое значение выбрал, но не сохраняет отдельное подтверждение источника выбора (provider receipt vs manual Telegram inspection), ID/корреляцию provider receipt или постоянную запись attestation после завершения recovery.

### 2.2 User-facing admin prompts

В `commercial.py`:
- `/payment_recover` явно просит администратора вручную проверить в Telegram исходный charge ID, пользователя, сумму, срок и фактическое состояние auto-renew;
- `/confirm_payment_recover ... enabled|disabled` требует указать фактическое состояние после проверки;
- аналогичная инструкция есть в `/payment_renewal_recover` и `/confirm_payment_renewal_recover`.

Это хороший human procedure, но сам текст сообщения не является durable audit record. Вторая команда принимает bool, не receipt ID/доказательство сверки.

### 2.3 Provider receipt flow

`subscription_update_service.apply_subscription_update()`:
- берёт Authorization Fence, затем payment scope;
- принимает T2 receipt только в статусе `received`;
- проверяет HMAC digest по точному invoice payload существующей chain;
- требует ровно одну chain candidate;
- использует pending receipts и sequence rules;
- при нуле или нескольких совпадениях переводит receipt в `needs_review`;
- blocked Fence не позволяет применить `active`, но допускает узкий `canceled`.

`SQLiteSubscriptionUpdateApplicationCapability` имеет:
- get by exact bot identity + update ID + user;
- list chain candidates;
- list только `received` pending updates;
- mark review;
- apply update.

Готового метода «найти receipts по user/chain/payload digest» нет. Отдельный список conflict fingerprints также не представлен через узкий application capability.

### 2.4 First-payment nuance

Для first-payment recovery chain может ещё не существовать. T2 matcher требует уже существующую подтверждённую active chain. Поэтому T2 попытка обработки receipt до создания chain может перевести его в `needs_review` по причине отсутствия chain match.

Безопасное правило:
- `received` exact receipt может быть кандидатом только после точного bot/user/HMAC/payload validation и отсутствия identity conflict;
- `needs_review` receipt нельзя автоматически считать ни положительным provider evidence, ни «отсутствием receipt» для ручного fallback;
- `needs_review` означает остановку на manual review, пока причина и identity не проверены отдельным контролируемым способом;
- `processed` receipt требует точной chain binding и проверки T2 sequence semantics; для first-payment его обычно не ожидаем, пока chain отсутствовала.

Не следует переинтерпретировать free-text `failure_reason` как надёжный машинный код причины.

### 2.5 Renewal nuance

Renewal имеет существующую chain. Потенциально допустимый provider evidence должен быть связан с точными:
- bot identity;
- user ID;
- initial charge ID chain;
- HMAC digest invoice payload;
- sequence/epoch и времени receipt;
- отсутствием conflicting identity или более раннего неразрешённого receipt.

Нельзя просто брать самый поздний `active` receipt по времени или update ID и игнорировать T2 sequence rules. Не следует применять pending receipt к chain прямым UPDATE в обход T2.

## 3. Минимальный TDD test plan

Тесты должны быть добавлены в существующие файлы/fixtures. Новые test frameworks и отдельные тестовые инфраструктуры не нужны.

### A. Provider receipt matching

1. Exact bot + user + HMAC payload + chain match returns provider evidence.
2. Wrong bot identity, wrong user, wrong HMAC digest/key version or wrong chain never match.
3. Unsupported HMAC key version fails closed.
4. Receipt with `needs_review` is never silently treated as missing and never triggers operator fallback.
5. Existing conflicting delivery identity prevents positive provider evidence.
6. Two candidate chains or ambiguous receipt ordering returns manual review.
7. Processed renewal receipt is accepted only with exact chain binding and valid T2 sequence.
8. First-payment receipt with no existing chain is not passed through T2 apply; exact T1 receipt handling remains a separate narrowly-scoped recovery evidence path.
9. Blocked Authorization Fence prevents `active` evidence from enabling auto-renew, regardless of provider evidence.
10. A `canceled` receipt may only perform the already-approved narrow disable path and cannot restore entitlement.

### B. Hybrid precedence

11. Exact provider evidence overrides contradictory admin bool.
12. If no provider receipt exists, explicit admin attestation may be used through the two-step workflow.
13. If receipt exists but is conflicting, stale, unsupported or ambiguous, do not fall back to admin bool; leave manual review.
14. Admin `enabled` without independent provider evidence or explicit attestation is rejected.
15. Confirmation must be bound to exact charge + user + admin + short-lived claim; no cross-charge reuse.
16. The successful recovery leaves a durable minimal audit trace of evidence source and decision, using an already-approved audit mechanism if one exists. If none exists, implementation pauses for owner approval of the smallest durable audit representation.

### C. Authorization Fence and atomicity

17. Prepare under blocked Fence does not create recovery confirmation.
18. Confirmation prepared before revoke/close cannot authorize finalize after blocked Fence commits.
19. First-payment recovery under blocked Fence does not create/restore payment entitlement or activate subscription.
20. Renewal recovery under blocked Fence does not extend expiry or modify chain auto-renew.
21. Blocked recovery leaves payment event/review unresolved and retains payment evidence.
22. Fence lock precedes payment scope lock; both, confirmation, evidence and entitlement mutation share one UoW.
23. Injected DB failure rolls back recovery mutations and evidence status transitions together.
24. Two concurrent recovery finalizers for the same charge produce at most one successful entitlement mutation.

### D. Lifecycle policy gates

25. `PRIVACY_REVOKE`: verify no recovery mutation while fence is blocked.
26. `ACCOUNT_CLOSE`: verify no recovery mutation while fence is blocked.
27. Re-consent behavior must be explicitly specified before implementing any path that clears/reopens a blocked fence. Do not infer that a new consent row or command automatically resets Authorization Fence.

### E. PostgreSQL parity

28. PG first-payment blocked-fence recovery is rejected.
29. PG renewal blocked-fence recovery is rejected.
30. PG concurrent recovery-vs-lifecycle test proves same lock order and final-state invariants.
31. PG adapter remains fail-closed until these tests run successfully.

## 4. TDD execution gate

Repository workflow is manual `workflow_dispatch` and runs `pytest -q`. No local clone/runtime is available in this work session, and GitHub Actions usage was previously exhausted through 31.12.2026. Therefore:

- Tests are not claimed RED or GREEN until executed.
- Do not add a test that is merely assumed to fail.
- Do not implement behavior before the failing tests can be run and observed.
- Recheck actual Actions quota after 01.01.2027; do not assume reset without reading current usage.
- No production DB/Neon, Telegram API, migrations, merge or deployment.

## 5. Remaining owner decisions from G434/G435

Approval of hybrid auto-renew evidence in G436 does **not** answer these separate product/lifecycle policy questions:

1. After `PRIVACY_REVOKE`, may any recovery restore entitlement before explicit re-consent? Recommended fail-closed: no.
2. What exact action constitutes re-consent, and which fence transition/version is allowed to reopen access? No existing automatic reset is assumed.
3. After `ACCOUNT_CLOSE`, is entitlement recovery prohibited permanently for that account identity? Recommended: yes; retain payment evidence and use refund/manual accounting path.
4. If Telegram payment is proven but entitlement restoration is blocked by lifecycle state, should the system create/offer a refund workflow or only manual review? Do not call Telegram from inside recovery transaction.
5. Is a minimal durable operator-attestation record permitted in an existing audit store, or does owner require a new explicit audit capability? Prefer existing store; no new table without a specific gap and approval.

These are not answered by choosing hybrid receipt precedence and must not be silently inferred.

## 6. Ponytail review

- No new evidence framework or table unless an actual existing-store gap is proven.
- Reuse existing HMAC keyring, T1 inbox, T2 sequence policy and recovery confirmation.
- Keep provider read purpose-bound to one user and one recovery candidate.
- Do not build generic receipt search/admin APIs.
- Keep PostgreSQL fail-closed until parity exists.

## 7. Verification record

Reviewed exact source:
- `commercial_storage.py`;
- `commercial.py`;
- `subscription_update_service.py`;
- `sqlite_payment_capabilities.py`;
- `tests/test_commercial_storage.py`;
- `tests/test_subscription_update_service.py`;
- `tests/test_commercial_handlers.py`;
- G434 and G435 contracts.

No tests executed. No application code, test code, schema, DB or runtime configuration changed.

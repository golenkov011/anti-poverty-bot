# G435 — test-gap inventory для G434 recovery / Authorization Fence

Дата: 29.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Базовый HEAD: `ab2a28a337fd54d3cf65624c6b6eb6ed3c4b815d`  
Режим: read-only аудит исходников и тестов; без изменения поведения.

## 1. Итог

Текущая тестовая база уже хорошо покрывает локальные recovery happy-path, проверку платежной цепочки, атомарность одной recovery-транзакции и отдельные lifecycle операции. Но эти наборы пока не соединены в сквозное доказательство G434.

**Критический пробел:** ни first-payment recovery, ни renewal recovery не имеют теста, который проверяет Authorization Fence в той же транзакции, что и recovery mutation, или гонку recovery против `PRIVACY_REVOKE` / `ACCOUNT_CLOSE`.

Текущая реализация `commercial_storage.py` подтверждает этот пробел: prepare, claim и finalize используют legacy `get_db()`; recovery finalizers берут `payment_user_locks`, но не читают и не блокируют `user_authorization_fences`. Тесты, проверяющие порядок `fence -> payment scope`, относятся к отдельным SQLite capabilities и не доказывают, что legacy recovery использует их.

Никакие тесты в этом аудите не запускались. Это сопоставление исходников и существующих test definitions.

## 2. Что уже покрыто

### 2.1 First-payment recovery — SQLite

Файл: `tests/test_commercial_storage.py`

| Существующий тест | Что реально доказывает |
|---|---|
| `test_confirmed_first_payment_recovery_requires_two_steps_and_is_atomic` | Двухшаговое подтверждение; восстановление payment/subscription/chain; inbox processed; повторная операция отклоняется |
| `test_first_payment_recovery_rejects_mismatched_existing_chain_identity` | Подготовка отклоняет несовпадающую chain identity |
| `test_first_payment_recovery_revalidates_chain_after_claim` | Изменение chain после claim обнаруживается финализатором; entitlement не создаётся; событие остаётся needs_review |
| `test_orphaned_first_payment_recovery_creates_missing_ledger_atomically` | Missing payment ledger восстанавливается вместе с intent, entitlement, chain и reconciliation |
| `test_payment_recovery_confirmation_lease_can_be_reclaimed_only_when_stale` | Активный processing lease нельзя перезаписать; stale lease возвращается в pending |
| `test_confirmed_first_payment_recovery_preserves_verified_disabled_auto_renew` | Выбранное disabled состояние сохраняется |
| `test_confirmed_first_payment_recovery_rejects_active_other_subscription` | Recovery не перезаписывает другую активную подписку |
| `test_confirmed_first_payment_recovery_releases_claim_after_safe_failure` | Claim может быть возвращён после безопасной ошибки |

Ограничение: первый happy-path тест выбирает `auto_renew=True` и ожидает `auto_renew=1`; отдельного доказательства пользовательского opt-in в этом тестовом сценарии нет.

### 2.2 Renewal recovery — SQLite

Файл: `tests/test_commercial_storage.py`

| Существующий тест | Что реально доказывает |
|---|---|
| `test_confirmed_renewal_recovery_extends_exact_chain_atomically` | Точная renewal цепочка, продление expiry, обновление review/inbox и одноразовость recovery |
| `test_renewal_recovery_rejects_non_extending_expiry` | Нельзя восстановить renewal с expiry, не продлевающим текущий срок |
| `test_renewal_recovery_rejects_multiple_chains_for_same_payload` | Неоднозначная цепочка отклоняется |

Ограничение: успешный renewal тест использует `auto_renew=False`; нет проверки blocked fence и нет сценария lifecycle race.

### 2.3 PostgreSQL recovery — обычная атомарность

Файл: `tests/test_postgres_integration.py`

Есть тесты:
- `test_postgres_confirmed_first_payment_recovery_is_atomic`;
- `test_postgres_orphaned_first_payment_recovery_creates_missing_ledger`;
- `test_postgres_confirmed_renewal_recovery_is_atomic`.

Они проверяют положительные сценарии восстановления, атомарность и повторный вызов. В просмотренных recovery-тестах нет `PRIVACY_REVOKE`, `ACCOUNT_CLOSE`, конкурентного recovery-vs-lifecycle сценария или доказательства общего порядка блокировок.

### 2.4 Authorization Fence и payment lock — отдельные SQLite capabilities

Файл: `tests/test_sqlite_payment_capabilities.py`

Уже покрыто:
- capability нельзя использовать вне активной транзакции;
- payment scope нельзя блокировать до Authorization Fence;
- fence и payment scope должны относиться к одному user;
- повторный lock того же payment scope допускается;
- SQLite `BEGIN IMMEDIATE` сериализует конкурирующих writers.

Это полезный низкоуровневый контракт, но legacy recovery функции не создают эту capability set и не вызывают `lock_authorization_fence()`. Поэтому переносить результат этих unit tests на recovery нельзя.

### 2.5 Lifecycle — отдельные SQLite UoW tests

Файл: `tests/test_user_data_uow.py`

Уже покрыто:
- отсутствующий fence блокирует lifecycle deletion;
- revoke атомарно блокирует fence и удаляет разрешённые product data;
- payment ledger и ExternalOperation сохраняются;
- ошибка удаления откатывает fence transition;
- account close фиксирует blocked fence до provider cancellation;
- account close требует точную cancellation receipt;
- неизвестная provider chain не приводит к удалению данных;
- legacy user получает blocked fence при revoke/close.

Эти тесты доказывают lifecycle сторону отдельно. Они не запускают recovery в конкурирующем соединении и не проверяют, что recovery уважает уже заблокированный fence.

### 2.6 Cancellation actor и fence

Файл: `tests/test_subscription_cancellation_service.py`

Покрыты допустимые и запрещённые actor/fence комбинации, в частности:
- account-close actor может выполнить узкое действие отключения renewal при `ACCOUNT_CLOSE`;
- обычный пользователь не может использовать account-close fence как обычное разрешение;
- account-close actor не может подменить другой blocked fence reason.

Это не recovery тесты и не доказывает, что recovery не восстановит entitlement.

## 3. Пробелы относительно G434

| G434 invariant / scenario | Состояние тестов | Приоритет |
|---|---|---|
| F1: recovery не коммитит entitlement при `PRIVACY_REVOKE` | Нет recovery-specific теста | P0 |
| F1/F5: first-payment UPSERT не обходит `ACCOUNT_CLOSE` | Нет recovery-specific теста | P0 |
| F1/F6: renewal не меняет expiry/chain при blocked fence | Нет recovery-specific теста | P0 |
| F2: fence check и recovery mutation в одной транзакции | Нет интеграционного теста; legacy path не использует fence capability | P0 |
| F3: lock order fence -> payment -> confirmation | Есть unit contract для capability; нет проверки recovery integration | P0 |
| F4: подготовленная confirmation не является authority после revoke/close | Нет теста prepare-before-revoke / finalize-after-revoke | P0 |
| Prepare при blocked fence не создаёт confirmation | Нет | P0 |
| Claim при blocked fence не выдаёт reusable processing claim | Нет | P1 |
| Finalize повторно проверяет fence после locks | Нет; текущий source fence не читает | P0 |
| Blocked recovery не помечает inbox/review processed/resolved | Нет | P0 |
| Payment evidence остаётся доступным для manual review без entitlement | Нет recovery-vs-fence сценария | P0 |
| Admin-selected auto-renew не заменяет user opt-in | Нет; first-payment positive test сейчас принимает True | P0 |
| Recovery wins lock first, lifecycle commits second | Нет concurrency test | P0 |
| Lifecycle wins lock first, recovery rejected | Нет concurrency test | P0 |
| Two concurrent recoveries / one charge | Есть одноразовые sequential assertions, нет recovery-specific simultaneous test | P1 |
| Failure before commit rolls back all recovery rows | Existing atomic happy-path, but no injected failure at each boundary | P1 |
| PostgreSQL fence-first lock ordering in recovery | Не доказано | P0 before PG enablement |
| PostgreSQL recovery-vs-lifecycle concurrency | Нет | P0 before PG enablement |

## 4. Конкретный минимальный недостающий набор тестов

Не нужно создавать 29 независимых test modules. Минимальный комплект можно добавить в существующие test files и fixtures.

### 4.1 SQLite recovery contract — 8 tests

1. First-payment prepare with `PRIVACY_REVOKE`: returns no candidate; no pending confirmation.
2. First-payment claim after blocked fence: no processing claim.
3. First-payment finalize after confirmation prepared/claimed before revoke: raises controlled blocked result; no payment/intent/subscription/chain mutation; review/inbox remain unresolved.
4. First-payment finalize after `ACCOUNT_CLOSE`: subscription cannot be UPSERTed back to active.
5. Renewal prepare/finalize after `PRIVACY_REVOKE`: expiry and chain unchanged; review/inbox unresolved.
6. Renewal finalize after `ACCOUNT_CLOSE`: expiry/chain unchanged.
7. Payment confirmed but recovery blocked: exact payment evidence remains available for review; no false processed/resolved state.
8. Admin selects `auto_renew=True` without independent user authorization evidence: auto-renew is not enabled.

### 4.2 SQLite concurrency — 4 tests

9. Recovery transaction acquires fence first; lifecycle waits; recovery commits; lifecycle then commits blocked fence. Final state must reflect this order.
10. Lifecycle transaction commits blocked fence first; recovery starts afterward and is rejected.
11. Confirmation prepared before revoke, then claim/finalize attempted after revoke: no entitlement mutation.
12. Two recovery finalizers for the same charge on separate connections: at most one entitlement mutation and one successful confirmation consumption.

Concurrency tests must use independent DB connections and synchronization barriers. Sequential mutation between two function calls is not a concurrency test.

### 4.3 PostgreSQL parity — 4 tests

13. First-payment recovery with blocked `PRIVACY_REVOKE` is rejected.
14. First-payment recovery with `ACCOUNT_CLOSE` is rejected.
15. Renewal recovery with blocked fence is rejected without expiry/chain mutation.
16. Two concurrent transactions prove consistent fence-before-payment lock ordering and correct winner under recovery-vs-lifecycle race.

PostgreSQL tests are a gate before enabling any PostgreSQL recovery implementation. Existing PostgreSQL happy-path tests do not satisfy this gate.

## 5. Existing tests to preserve

Do not remove or weaken:
- existing first-payment and renewal happy-path tests;
- chain mismatch and non-extending expiry rejection tests;
- stale lease and one-shot confirmation tests;
- lifecycle fence atomicity/receipt tests;
- capability lock-order tests;
- PostgreSQL recovery atomicity tests.

G413/G414/G416 legacy cleanup gates remain unchanged. This inventory does not waive their test prerequisites.

## 6. Important correction to the G434 test plan

The 29-item G434 matrix is a behavioral checklist, not a requirement for 29 separate tests. The smallest reliable suite is the 16-test set above, plus reuse of existing unit/contract tests.

Also, the existing `BEGIN IMMEDIATE` test proves SQLite writer serialization only for transactions that actually begin with that mode. It does not prove that the legacy recovery `get_db()` path and lifecycle UoW share the same fence/payment lock protocol. That must be verified by the integrated adapter test after implementation.

## 7. Implementation readiness

**Not ready for recovery implementation yet.** The current code path and test path are not integrated around Authorization Fence.

Before code changes:
1. Owner must decide whether any entitlement recovery is allowed after `PRIVACY_REVOKE` and whether explicit re-consent can reopen that route.
2. Owner must decide how user-authorized auto-renew evidence is represented and verified; admin choice is insufficient.
3. Add the SQLite failing tests first.
4. Implement one narrow recovery UoW that owns fence, payment lock, confirmation and evidence reads in one transaction.
5. Run focused tests, then full suite.
6. Add and run PostgreSQL 17 parity tests before PG runtime enablement.

No implementation approval, DDL, migration, DB/Neon access, Telegram call, CI dispatch, merge or deployment is included in G435.

## 8. Verification record

- Branch HEAD before writing this document: `ab2a28a337fd54d3cf65624c6b6eb6ed3c4b815d`.
- Reviewed source: `commercial_storage.py`, `sqlite_payment_capabilities.py`, `sqlite_user_data_capabilities.py`.
- Reviewed tests: `tests/test_commercial_storage.py`, `tests/test_sqlite_payment_capabilities.py`, `tests/test_user_data_uow.py`, `tests/test_postgres_integration.py`, `tests/test_subscription_cancellation_service.py`.
- No tests executed; no CI run; no DB used.

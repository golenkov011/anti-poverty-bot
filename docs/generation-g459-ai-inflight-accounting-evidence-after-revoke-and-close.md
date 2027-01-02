# G459 — AI in-flight accounting evidence after consent revoke and account close

Дата: 29.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Базовый HEAD: ae11b62f259d7e00e4ad9d64813aef2f509d1282
Статус: read-only source audit; runtime-код и тесты не изменялись.

## 1. Executive conclusion

Последующие работы A4.2, A4.3 и G367 закрыли важную часть прежнего consent race: текущие `/ask` context read, reservation, pre-dispatch authorization и answer-delivery authorization выполняются через USER_DATA UoW с первым lock на Authorization Fence. Но отдельный критичный остаток G200-F01 не закрыт: полное privacy revoke и финализация account close удаляют `ai_requests` и `ai_usage`, даже если provider invocation уже прошёл dispatch authorization и ещё выполняется вне DB transaction.

Поэтому возможен сценарий: dispatch authorization успешно зафиксирован; provider call выполняется; пользователь отзывает privacy consent или завершает account close; lifecycle transaction удаляет reservation и usage; provider возвращает успешный результат; `settle_ai_request_by_id()` не находит исходный request и не может учесть подтверждённую стоимость. Ответ не отправляется, но cost evidence может быть потеряно.

Это source-derived race, а не утверждение о произошедшем инциденте или фактической потере денег.

## 2. Reviewed current source

| File | Blob SHA |
|---|---|
| commercial.py | 378d4abce44ebacb934621e87eede11be000097a |
| commercial_storage.py | c54f0f7b7cc9a7c509678ff845f08cb102aa1abf |
| sqlite_user_data_capabilities.py | 4ab47c1ffdb3b70d88c1a43fc26f3c3f369aefe4 |
| transaction_uow.py | 3a3e417fcc79e1b6a903679839a2e17c51df3426 |
| tests/test_ai_consent_uow.py | ef7d43d40ba03fb889cabcda9d562386b9de60f7 |
| tests/test_user_data_uow.py | efc304c5d24229e25fd7b9951d8ae12e86e34a8f |

Relevant prior contracts: G214, G347, G348, G367, G200, G213, G181 and G198.

## 3. What A4.2/A4.3/G367 already fixed

1. `/ask` loads financial context only inside USER_DATA UoW after current privacy consent, separate AI consent and paid entitlement are checked under the same user's Authorization Fence.
2. AI request reservation checks the current general fence, exact privacy version, AI consent, paid entitlement, quota and budget in the same transaction that writes `ai_requests` and `ai_usage`.
3. Immediately before provider dispatch, `/ask` locks the same Authorization Fence and calls `authorize_ai_dispatch()`. If revoke wins before this authorization transaction, the provider is not called.
4. After provider success, actual usage is settled. Before Telegram delivery, `/ask` again checks current privacy consent, AI consent, general fence and exact settled request. If consent was revoked before this check, answer is withheld.
5. AI-only revoke uses the same USER_DATA UoW and removes the AI-consent row without blocking unrelated non-AI product operations. It does not delete the AI request/usage evidence, so a provider call already authorized/in flight can still be settled; the later delivery check denies the answer.

These are source-level findings. Test functions exist, but no test execution is claimed.

## 4. Remaining critical evidence-loss path

### 4.1 Privacy revoke

`SQLiteUserDataLifecycleCapability._REVOKE_TABLES` includes `ai_usage` and `ai_requests`. `_delete_product_rows()` first deletes reconciliation confirmations linked to the user's AI requests and then deletes every table in the fixed allowlist. The whole operation is performed after locking and transitioning the Authorization Fence in the USER_DATA transaction.

The fence correctly prevents a new dispatch authorization after revoke commits. It cannot recall a provider call whose dispatch authorization committed earlier. If that call is still running, the lifecycle deletion removes the request and its cost reservation before the provider result returns. The normal settlement function then cannot settle against the deleted request.

### 4.2 Account close

`_CLOSE_TABLES` also includes `ai_usage` and `ai_requests`. Account close correctly commits `ACCOUNT_CLOSE` before external subscription cancellation, and final deletion occurs only after the required subscription cancellation receipt. However, the close procedure does not wait for or durably hand off an already-authorized AI provider operation before deleting AI accounting rows.

### 4.3 Missing durable invocation-start state

`authorize_ai_dispatch()` validates current consent, entitlement and that the request is `reserved`; it returns a boolean. It does not persist a transition distinguishing a reservation that has not been sent to the provider from a provider invocation that has started or may have been accepted. The `ai_requests.status='reserved'` state therefore remains the same immediately before and during the provider call.

The fence commit is an authorization ordering point, but it is not a durable invocation-start receipt. After a crash or concurrent revoke, source state cannot prove whether the provider call actually began. The G214 invocation-start / UNKNOWN / NEEDS_REVIEW state model remains unimplemented.

## 5. Project-wide budget accounting is still coupled to deletable user rows

`reserve_ai_request()` and the UoW AI capability calculate global monthly totals by summing `ai_usage` rows. The lifecycle allowlists delete `ai_usage` by user. Therefore privacy revoke/account close can lower the historical aggregate used by the global request/cost ceiling, even though provider cost may already have been incurred.

G214 requires a project-owned period ledger so that deletion of user-owned product rows cannot reduce recorded project spend. No such project-owned aggregate or independent AI operation evidence store was found in the reviewed runtime files. This is a separate accounting integrity gap, not fixed by A4.2/A4.3.

## 6. Administrative reconciliation remains outside the fence

`list_pending_ai_requests`, `prepare_ai_request_reconciliation`, `claim_ai_request_reconciliation` and `reconcile_ai_request` still use ordinary `get_db()` rather than a purpose-bound USER_DATA/reconciliation UoW. The PostgreSQL paths lock request/confirmation/usage rows in the G181/G198-corrected request → confirmation → usage order, but do not first acquire the user's Authorization Fence.

Consequences:
- operator review can race with privacy revoke/account-close deletion instead of serializing on the same per-user fence;
- a reconciliation that wins first can be immediately erased by lifecycle cleanup, while a reconciliation that runs after cleanup finds no request/confirmation;
- no durable accounting handoff exists for an in-flight provider operation after user-owned rows are erased.

Do not solve this by simply blocking all admin accounting after consent revoke: a provider operation already dispatched may still need minimal cost reconciliation. Separate accounting evidence access from user financial profile access and define the legal retention purpose.

## 7. Current tests and exact gaps

`tests/test_ai_consent_uow.py` covers reservation authorization, dispatch denied after revoke, AI-only revoke, delivery denied after AI revoke/privacy revoke, and unsettled delivery denial.

`tests/test_user_data_uow.py` covers privacy revoke/account close deleting product data while retaining payment evidence, fence transitions, and account-close sequencing.

The reviewed test names do not cover:
- a provider invocation authorized and held in flight while privacy revoke commits, followed by provider success and settlement attempt;
- the same interleaving with account close finalization;
- preservation and exact reconciliation of minimal AI cost evidence after user-owned AI rows are erased;
- global project budget totals remaining unchanged after user data deletion;
- admin reconciliation competing with lifecycle revoke/close under one shared fence protocol;
- two-connection PostgreSQL parity for these cases.

Tests are authored but not executed. The PostgreSQL USER_DATA adapter is absent and lifecycle UoW calls fail closed for PostgreSQL; no PostgreSQL runtime behavior is claimed.

## 8. Required next design decisions

Before source changes, define and approve:
1. Minimal AI operation evidence retained after privacy revoke/account close: opaque operation ID, provider/model, pricing version, request period, reserved amount, final token counts/cost or UNKNOWN state, timestamps and idempotency identity. Do not retain question, financial profile, generated answer or raw provider payload by default.
2. Separate project-owned global budget ledger and atomic reservation/settlement/release semantics.
3. Durable invocation-start transition and conservative UNKNOWN/NEEDS_REVIEW handling after the provider boundary.
4. A purpose-bound admin reconciliation capability that can settle retained accounting evidence without exposing deleted user profile/financial data.
5. Exact retention period, access roles, lawful basis and user-facing disclosure for post-revocation financial/accounting evidence. No retention period or legal basis is inferred by this audit.
6. One proven lock order covering user fence, AI operation evidence, reconciliation confirmation and project budget aggregate, with SQLite and PostgreSQL independent-connection race tests.

Do not create a second generic ExternalOperation journal. Reuse the approved architecture boundaries and keep AI provider accounting, user lifecycle and Telegram delivery as separate state dimensions.

## 9. Non-actions

- No source, tests, SQL, schema or migration changed.
- No pytest, compile, lint or GitHub Actions run.
- No AI provider or Telegram API called.
- No Neon/production DB, deployment, merge or payment setting touched.
- No change to `main`.
- No legal conclusion, retention duration or new data-retention authority invented.
# G37 — AI accounting and deletion-boundary static audit

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static source audit and design proposal; no runtime behavior, provider call, DB, migration or test executed.

## 1. Inspected source

Exact integration-branch readback:
- `commercial_storage.py`, blob `b0a823cebfc5ed294a3828258175a1f857768c2e`.
- DDL initialization: `ai_usage`, `ai_requests`, `ai_request_reconciliation_confirmations` (approximately lines 130-150).
- Global budget check: `can_spend_ai_budget` sums `ai_usage.cost_kopecks` by period (approximately 2630-2648).
- `begin_ai_request` checks global request count and budget by summing `ai_usage`, checks per-user request_count, increments per-user `ai_usage`, and inserts `ai_requests` in one transaction (approximately 2660-2722).
- `_finish_ai_request` locks the request, adjusts the per-user `ai_usage` aggregate and settles/releases the request reservation in one transaction (approximately 2725-2782).
- Admin reconciliation uses a two-step confirmation table and locks the request/confirmation before settling (approximately 2840-3018).
- `revoke_privacy_consent` deletes the user's `ai_usage` and `ai_requests` and deletes reconciliation metadata associated with those requests (approximately 3248-3270).
- `delete_account_data` performs equivalent AI usage/request deletion (approximately 3272-3290).

These are static code observations only; no database rows or runtime execution were inspected.

## 2. Caller and handler mapping

Exact integration-branch readback found:
- `commercial.py`: `/ask` checks primary consent, paid subscription and separate AI consent before constructing the request (around lines 3450-3550), then calls `begin_ai_request(user_id, limit, reserve, period)` without a generation_id/context (around lines 3556-3587); provider exception deliberately leaves the reservation pending for manual reconciliation.
- After provider success, the handler settles the request and sends the answer; static inspection found no second consent/generation fence between provider return and answer delivery. This is a separate stale-result/privacy race requirement, not proof of an observed incident.
- `commercial.py`: admin confirmation flow calls `claim_ai_request_reconciliation` and `reconcile_ai_request` (around lines 1685-1690); pending queue is separately exposed.
- `bot.py`: `/revoke_privacy` confirmation calls `revoke_privacy_consent` (around lines 562-563).
- `bot.py`: account deletion calls Telegram subscription cancellation/sync and then `delete_account_data` (around lines 735 onward).
- Static grep of the three main handlers did not find calls to legacy `reserve_ai_request`, `record_ai_cost` or `fail_ai_request_by_id`; their reachability elsewhere in the repository is not yet established and must be checked before refactoring.

This confirms the reservation/provider/settlement path and both destructive privacy paths exist in current source. It does not prove a specific race occurred at runtime.

## 3. Confirmed design coupling

Current `ai_usage` is simultaneously:
1. per-user monthly request quota (`request_count`);
2. per-user token totals (`input_tokens`, `output_tokens`);
3. per-user cost/reservation aggregate (`cost_kopecks`);
4. source for global monthly request ceiling (SUM(request_count));
5. source for global monthly spend ceiling (SUM(cost_kopecks)).

Current `ai_requests` is simultaneously:
- durable per-request reservation/status;
- per-user ownership and period;
- reconciliation identity;
- request-level token and actual cost result.

The global ceiling is therefore derived from rows that privacy revoke/account deletion remove. This is the core coupling G25 classified as MIXED_QUARANTINE.

## 4. Material static risk: deleting a user row can reduce global spend accounting

Observed path:
- global budget uses `SUM(cost_kopecks) FROM ai_usage WHERE period=?`;
- `revoke_privacy_consent` and `delete_account_data` delete `ai_usage WHERE user_id=?`.

Consequence by code structure: deleting a user's row also removes that row's contribution to the aggregate used by the global budget check. Historical provider spend can therefore disappear from the application's global monthly budget calculation after account deletion or privacy revoke. This is a static risk inferred from the query/delete relationship, not a measured runtime incident.

A second consequence is that deleting a user's `ai_requests` removes the local per-request reconciliation record. If a provider call or reservation was still unresolved, the app may lose the request identity needed to reconcile its eventual cost/outcome. Whether this path is reachable in the current handler lifecycle requires an integration audit; G18 already identifies the need for pre-provider/post-provider context fences and in-flight revoke semantics.

Do not fix this by retaining all user-level AI rows indefinitely. Separate the global cost control from user-level quota and define an explicit bounded reconciliation/deletion protocol.

## 5. Target bounded-context separation proposal (not approved schema)

A future design should distinguish at least four concepts:

### A. Global provider budget ledger
- period-level aggregate with global reserved amount, settled actual amount, request count and row_version;
- contains no user_id, generation_id, prompt, output, charge ID or stable user reference;
- updated atomically when reservation is created, settled or released;
- global budget checks read this ledger, never sum user-owned PRODUCT quota rows;
- retention/period close and provider-invoice reconciliation must be decided under D-05/D-10.

### B. User/generation quota
- separate PRODUCT quota keyed by exact user_id + generation_id + period;
- stores request count and only the usage metrics needed for product limits;
- captured immutable UserDataContext is passed through one request; never resolve a new active generation halfway through;
- deletion of this row must not alter global spend totals.

### C. Per-request reconciliation record
- opaque request_id, provider code, safe status, reserved amount, settled amount, token counts, timestamps and opaque external_operation_id correlation;
- no prompt or response body;
- user/generation linkage only while needed and approved; post-deletion correlation/retention requires explicit policy and key custody;
- provider timeout/unknown outcome must remain unresolved until authoritative evidence or owner review; never release reservation or delete its only reconciliation identity merely because the user revoked consent.

### D. Provider side-effect journal
- external operation journal records idempotency/fencing and provider-side-effect lifecycle;
- it is not the accounting ledger and not the per-user quota source;
- AI accounting reservation remains a separate bounded context with atomic cross-reference, not a duplicated source of truth.

This is a conceptual split. Exact tables, transactions, locks and foreign keys require D-05, D-02, D-03 and D-10 decisions plus SQLite/PostgreSQL parity design.

## 6. Required lifecycle for revoke/delete with AI in flight

Before user/generation data is erased:
1. capture one immutable UserDataContext and fence the exact generation against new AI requests;
2. require primary consent, separate AI consent and entitlement at reservation time; carry the exact context and operation/request IDs through the provider call;
3. after provider return, re-check the same captured generation/consent fence before settlement and again before sending any answer; if revoked/closed, suppress delivery and follow the approved billing/reconciliation path;
4. enumerate outstanding request reservations for that generation using a bounded scan;
5. distinguish not-started, provider-call-in-flight, known success, known failure and unknown outcome;
6. safely cancel only requests proven not sent;
7. reconcile known provider outcomes and preserve global accounting;
8. leave unknown provider outcomes in a minimized, protected reconciliation state with no prompt/answer data;
9. only after the required evidence is durable may user quota/product linkage be erased or cryptographically detached under an approved retention policy;
10. replay deletion tombstones after backup restore before any worker resumes.

Do not hold a database transaction open across a provider call. Pre-call, post-call and delivery fences are separate short transactions.

## 7. Required decisions and evidence

- D-05: global budget accounting, per-generation quota, provider reservation semantics, timeout/unknown policy, provider invoice reconciliation and allowed metadata.
- D-02: HMAC/encryption key custody, key version, rotation and destruction for any retained opaque correlation.
- D-03: whether consent evidence or minimal request audit survives revoke and for how long.
- D-09: backup TTL, restore order and deletion replay.
- D-10: lawful basis, operator obligations, accounting and consumer requirements.
- Before implementation: map every caller of `begin_ai_request`, `reserve_ai_request`, `settle_ai_request_by_id`, `fail_ai_request_by_id`, `reconcile_ai_request`, `can_spend_ai_budget`, `record_ai_cost` and both deletion functions; verify whether duplicate/legacy APIs remain reachable.

## 8. Release and implementation gates

- `ai_usage`, `ai_requests`, `ai_request_reconciliation_confirmations` remain MIXED_QUARANTINE; no generation backfill or schema assumption.
- Do not simply remove AI data deletion or retain all per-user rows as a workaround.
- Do not activate AI provider calls or accept new paid AI requests based on this design note.
- Add synthetic tests for global-budget invariance after user quota deletion, atomic reserve/settle/release across global and user ledgers, unknown provider outcomes, deletion racing an in-flight call, and restore replay.
- Prove with isolated SQLite and PostgreSQL independent-connection tests only after the runtime test permission gate and D-08.
- No production/Neon/Infrlo changes, no secrets, no provider calls, no tests/Actions were run for G37.

## 9. Conclusion

G37 confirms why the three AI tables cannot be assigned wholly to PRODUCT or wholly to PAYMENT/OPERATIONAL. Global spend accounting, user quota and per-request reconciliation are currently coupled in user-owned rows. The next safe step is a caller/callsite inventory and a transaction-level split design, while keeping all three existing tables quarantined and preserving current release gates.

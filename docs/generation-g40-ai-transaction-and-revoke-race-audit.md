# G40 — AI transaction ordering and revoke/delete race audit

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: статический анализ SQL и handler sequence; без runtime concurrency tests, DB, provider, DDL, миграций и Actions.

## 1. Exact source readback

- `commercial_storage.py`: `b0a823cebfc5ed294a3828258175a1f857768c2e`.
- `commercial.py`: `09f496b1bf98b6ab05451ef1773a2513f8d98253`.
- `storage.py`: `c09a051b452123071991cea517d53b124185d91b`.
- `tests/test_commercial_storage.py`: `f9cfeb133b3a77c2600144a380d71e53f92339d3`.
- `tests/test_postgres_integration.py`: `a5f09c7499cfe40c19d5d898bd32f70011e9590d`.

## 2. Transaction/lock behavior confirmed in source

### PostgreSQL
- `begin_ai_request` obtains transaction-scoped advisory lock keyed by period string, then reads global aggregates/user quota, upserts `ai_usage`, inserts `ai_requests`, commits.
- `_finish_ai_request` locks exact `ai_requests` row `FOR UPDATE`, updates matching `ai_usage` reserve with rowcount check, updates request status with exact `status='reserved'` predicate, commits.
- `prepare_ai_request_reconciliation` locks request row `FOR UPDATE`, then creates/refreshes confirmation.
- `reconcile_ai_request` locks confirmation, request and usage rows `FOR UPDATE`, updates usage/request/confirmation with rowcount checks, commits.
- `claim_ai_request_reconciliation` uses conditional UPDATE (admin_id, pending state, freshness) and rowcount check.
- `revoke_privacy_consent` and `delete_account_data` run deletes in a transaction, but do not obtain the AI period advisory lock or a shared per-user AI lifecycle lock.

### SQLite
- Reservation, settlement and reconciliation explicitly use `BEGIN IMMEDIATE`, serializing SQLite writers.
- Privacy revoke and account deletion execute within the SQLite connection transaction; SQLite's writer serialization prevents two concurrent writers from committing interleaved writes.
- This SQLite property does not establish equivalent PostgreSQL behavior.

### Connection cleanup
`storage.get_db()` closes connections in `finally`; uncommitted transactions are left to driver rollback/connection close. Early-return paths in reservation/settlement therefore do not explicitly commit partial writes. This is source-level behavior; no fault-injection runtime test was run.

## 3. Material PostgreSQL race: reservation vs privacy revoke/account deletion

There is no shared lock or lifecycle fence between:
- `begin_ai_request` (period advisory lock, then user quota row/request insert);
- `revoke_privacy_consent` / `delete_account_data` (delete confirmation rows, then `ai_usage`, then `ai_requests`).

The advisory lock only serializes reservations for a period. The delete functions do not acquire it. They also do not lock a stable per-user lifecycle row used by the reservation path.

Consequences that must be treated as possible interleavings:
1. A reservation can be created while a revoke/delete transaction is running, or immediately after the delete transaction has removed the user's AI rows.
2. The resulting `ai_usage` / `ai_requests` rows may survive a completed deletion or be removed without coordinating provider-call state, depending on commit ordering.
3. A handler can pass primary/AI consent checks before deletion/revoke, pause, then reserve after the destructive transaction because `begin_ai_request` itself does not verify consent or generation state.
4. A provider call already in flight is outside the DB transaction; deletion/revoke does not know whether it was sent, billed, completed or still pending.

This is a static concurrency hazard inferred from independent transaction/lock scopes, not a claim that a production race has been observed. SQLite writer serialization masks this specific interleaving and is not sufficient proof for PostgreSQL.

## 4. Material PostgreSQL race: AI-only consent revoke vs request start

`/ai_revoke` deletes the `ai_consents` projection. The `/ask` handler checks consent before request reservation, but there is no shared lock/CAS between `has_ai_consent` and `begin_ai_request`. Thus consent can be revoked after the check but before reservation/provider call. A handler that already passed the check can continue.

A handler-only second check is insufficient: revoke may still happen immediately after it. The consent state transition and reservation must serialize under one common lifecycle mechanism, and delivery needs a final fence.

## 5. Existing test coverage does not close this gap

- Existing SQLite tests exercise reserve/settle/reconcile idempotency, exact reserve mismatch and admin confirmation freshness.
- PostgreSQL tests exercise legacy aggregate reservation concurrency and request-ledger settle/fail idempotency.
- PostgreSQL test source does not exercise concurrent reserve vs privacy revoke/delete, concurrent AI-consent revoke vs reserve, or provider-return vs final-delivery fence.
- Existing PostgreSQL privacy-revoke test is sequential: it creates rows, calls revoke, then asserts deletion.
- No tests were executed in G40.

Sequential delete tests do not establish concurrent lifecycle serialization.

## 6. Required common lifecycle protocol (proposal, not approved implementation)

Before any new AI request:
1. Capture one immutable `UserDataContext` and exact consent version/state.
2. Acquire the same durable per-user lifecycle mutex/fence used by AI consent revoke, primary privacy revoke, account deletion and any generation transition.
3. Under that fence, verify exact active generation, primary consent, AI-specific consent, entitlement and request limits; create durable request reservation with exact context identity.
4. Commit before calling provider; never hold DB locks over network calls.

For AI-only revoke / privacy revoke / account deletion:
1. Acquire the same per-user lifecycle fence.
2. Atomically stop new reservations and mark the applicable context closing/revoked.
3. Enumerate outstanding requests by exact user + generation using bounded scans.
4. Mark requests as not-started/cancelled only when evidence proves provider call was not sent; in-flight/unknown calls go to reconciliation.
5. Preserve minimized provider-accounting/reconciliation evidence under approved retention policy; do not retain prompt/answer by default.
6. Apply product-data deletion and durable deletion receipt/tombstone.
7. Release fence only after durable state is coherent.

After provider return:
- Settle global accounting and request ledger against exact operation identity.
- Recheck the exact captured generation and consent fence immediately before delivery.
- If context is closed/revoked, suppress answer delivery and reconcile billing; never silently send a stale financial summary.
- Never blindly retry an unknown provider outcome.

The exact lifecycle state machine, operation journal and deletion ledger must be approved and implemented consistently across all writers/workers; do not add a one-off lock only to `/ask`.

## 7. Required deterministic concurrency tests

Use independent database connections/processes, barriers and controlled transaction pauses:
- PostgreSQL reserve starts first; revoke/delete attempts while reservation holds per-user fence.
- Revoke/delete starts first; reserve waits and then fails without recreating AI rows.
- AI consent revoke races with consent check and reservation; exactly one serial order is observed.
- Provider call is paused after send; revoke/delete closes generation; provider returns; result is settled/reconciled but not delivered.
- Provider failure known-not-sent vs timeout-unknown are distinguished.
- Reconciliation competes with revoke/delete; no lost accounting, duplicate settlement or resurrected user data.
- SQLite and PostgreSQL assert the same externally visible lifecycle outcomes.
- Backup restore replays deletion tombstones before any AI/background worker can run.

## 8. Release gates

- B12/B14 remain open; G34 lifecycle/procedure proposal needs owner review.
- D-02/D-03/D-05/D-08/D-09/D-10 remain applicable.
- No source lock/transaction patch until lifecycle state and deletion semantics are approved; otherwise a local patch may conflict with the generation coordinator.
- No DB, Neon, Infrlo, provider settings, secrets, bot polling, deployment, tests, Actions or PR workflow were changed/run.

## 9. Conclusion

G40 identifies a concrete backend-parity issue: SQLite's writer serialization does not substitute for a shared PostgreSQL per-user lifecycle fence. Current PostgreSQL AI reservation and destructive privacy/delete transactions use different lock domains; consent is checked outside the reservation transaction. A durable shared lifecycle protocol is required before AI-generation integration or deletion-race fixes can be considered safe.

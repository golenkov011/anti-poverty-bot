# G58 — J1/J2 automated test-case catalog (design only)

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: test specification; no tests executed and no runtime test files changed.

## 1. Purpose

This catalog converts G57 failure scenarios into stable acceptance-test IDs. It is intended for future offline/fake tests first, then disposable SQLite and authorized isolated PostgreSQL contract tests. Each case must assert both final persisted state and absence of forbidden partial writes.

No case in this document is marked passed.

## 2. Test catalog

| Test ID | Journey | Scenario / injection point | Expected durable result | SQLite | PostgreSQL |
|---|---|---|---|---|---|
| G58-J1-001 | J1 | Context generation missing | Reject; zero writes | Required | Required |
| G58-J1-002 | J1 | Context generation closed | Reject; zero writes | Required | Required |
| G58-J1-003 | J1 | generation_id/user_id mismatch | Reject; zero writes | Required | Required |
| G58-J1-004 | J1 | consent_version stale | Reject; zero writes | Required | Required |
| G58-J1-005 | J1 | Progress corrupt or wrong step | No profile/snapshot/plan mutation | Required | Required |
| G58-J1-006 | J1 | Inject failure after profile upsert | Entire UoW rolled back | Required | Required |
| G58-J1-007 | J1 | Inject failure after snapshot insert | Entire UoW rolled back | Required | Required |
| G58-J1-008 | J1 | Inject failure after plan revision | Entire UoW rolled back | Required | Required |
| G58-J1-009 | J1 | Inject failure after first task insert | Entire UoW rolled back; no orphan task | Required | Required |
| G58-J1-010 | J1 | Inject failure after reminder insert | Entire UoW rolled back | Required | Required |
| G58-J1-011 | J1 | Inject failure before plan-snapshot link | Entire UoW rolled back | Required | Required |
| G58-J1-012 | J1 | Inject failure before progress delete/commit | Entire UoW rolled back; progress remains | Required | Required |
| G58-J1-013 | J1 | Duplicate finalization, same operation_id | One committed result; retry returns same result | Required | Required |
| G58-J1-014 | J1 | Same payload, different operation_id | Conflict/review; no heuristic duplicate suppression | Required | Required |
| G58-J1-015 | J1 | Two concurrent finalizations | One winner; loser observes committed operation/conflict | Required | Required |
| G58-J1-016 | J1 | Commit succeeds, Telegram response fails | Data committed once; retry only re-delivers after fence | Fake gateway | Fake gateway |
| G58-J1-017 | J1 | Snapshot history with two generations | Only context generation returned | Required | Required |
| G58-J1-018 | J1 | Snapshot trim with concurrent insert | Retention bounded within same generation | Required | Required |
| G58-J1-019 | J1 | Generation closes after read, before send | Final delivery fence blocks response | Fake gateway | Fake gateway |
| G58-J2-001 | J2 | Complete task not in generation | Zero writes; safe not-found | Required | Required |
| G58-J2-002 | J2 | Two concurrent completion commands | One open→done CAS; one safe conflict/no-op | Required | Required |
| G58-J2-003 | J2 | Task update succeeds, reminder disable injected failure | Both changes rolled back | Required | Required |
| G58-J2-004 | J2 | Complete already completed task with same operation_id | Idempotent result; no duplicate event | Required | Required |
| G58-J2-005 | J2 | Reschedule stale expected due_at | CAS conflict; no update | Required | Required |
| G58-J2-006 | J2 | Reschedule task update succeeds, reminder update fails | Entire transaction rolled back | Required | Required |
| G58-J2-007 | J2 | Reminder update succeeds, schedule event insert fails | Entire transaction rolled back | Required | Required |
| G58-J2-008 | J2 | Manual schedule lock races rebalance | Manual lock preserved; no silent overwrite | Required | Required |
| G58-J2-009 | J2 | Complete races reschedule | One valid transition; no mixed due/status state | Required | Required |
| G58-J2-010 | J2 | Carry-forward source belongs to another generation | Reject; zero writes | Required | Required |
| G58-J2-011 | J2 | Duplicate carry-forward, same operation_id | One successor and one reminder | Required | Required |
| G58-J2-012 | J2 | Duplicate carry-forward, different operation_id | Unique supersedes constraint blocks second successor | Required | Required |
| G58-J2-013 | J2 | New task insert succeeds, reminder insert fails | Entire transaction rolled back | Required | Required |
| G58-J2-014 | J2 | Same task_id exists in two generations | Each context sees/mutates only its own row | Required | Required |
| G58-J2-015 | J2 | Schedule history join with same task_id in two generations | Events never cross generations | Required | Required |
| G58-W-001 | Worker | Generation closes after reminder claim, before Telegram send | Send blocked by final fence | Fake gateway | Fake gateway |
| G58-W-002 | Worker | Telegram send timeout/unknown | Mark UNKNOWN; no blind resend | Fake gateway | Fake gateway |
| G58-W-003 | Worker | Telegram accepted send, local commit fails | Reconcile exact occurrence; no duplicate send | Fake gateway | Fake gateway |
| G58-X-001 | Parity | Same contract vector across SQLite/PostgreSQL | Equivalent logical result, CAS and rollback behavior | Required | Required |

## 3. Required assertions per test

Each test must assert:
- exact UserDataContext identity and generation state;
- row counts before/after by table and generation, without leaking raw user data;
- exact PK/unique-key ownership and no cross-generation references;
- transaction rollback or commit outcome;
- operation/event idempotency identity;
- outbox/worker state where applicable;
- safe error classification (conflict, stale context, needs review, unknown);
- no secrets or financial payloads in logs;
- no unexpected external calls.

## 4. Test layering

1. **Pure unit** — context validation, composite-key builder, transition rules, idempotency fingerprint.
2. **Fake UoW contract** — inject failures after each repository operation and assert rollback semantics.
3. **SQLite disposable DB** — real transaction/constraint/rowcount behavior; never use production SQLite path.
4. **PostgreSQL isolated DB** — independent connections, lock ordering, CAS, rollback and concurrency; only after D-08 and explicit test permission.
5. **Handler/worker integration** — Telegram gateway fake; test response-send failure and UNKNOWN reconciliation.
6. **Restore/replay integration** — only after D-01/D-09, separate permission and controlled test data.

## 5. Execution gate

Current status for all cases: NOT RUN.

Before test execution:
- confirm exact branch/commit under test;
- confirm no production DB path or secret is loaded;
- confirm disposable SQLite path is isolated and no-create/read-only safety where appropriate;
- confirm exact Neon test branch/database identity and explicit permission;
- check Actions quota/window; no GitHub Actions before 1 Jan absent separate permission;
- ensure no Telegram/AI live API credentials are used by tests.

## 6. Next step — G59

Prepare a static implementation-readiness gap matrix for P0/J1/J2: map each repository API, DTO, adapter, migration artifact, context fence and test case to existing source files and identify the first code implementation slice that can be built without crossing owner decisions or runtime gates.

## 7. Restrictions retained

No DB connection/read, DDL/DML, migration, tests, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.

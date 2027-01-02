# G267 — Cross-Context Concurrency Test Coverage and Evidence Gap Matrix

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Reviewed commit: 9c8e2adfc2db446fdaa629d073e27a881cf9998a
Type: documentation-only test inventory; tests not executed; no test-authoring permission implied.

## 1. Purpose

G267 maps existing SQLite and PostgreSQL test definitions to the cross-context risks in G266. It distinguishes test existence from test execution and from proof of the required race. No test result is claimed here.

## 2. Exact test baselines

- tests/test_commercial_storage.py — a79620fcdc5f456ae84ecab0b6ab106d29da63e7 (123 test functions)
- tests/test_postgres_integration.py — a5f09c7499cfe40c19d5d898bd32f70011e9590d (70 test functions)
- tests/test_external_operation.py — 784d09b03b867edf279b0161b9b7ea3c1dbfc646 (12 test functions)
- tests/test_external_operation_repository.py — 50a1ec19e472f7fc0a9327bf288eacac85d192f2 (14 test functions)
- tests/test_external_operation_coordinator.py — fbc05cb1a34b2a0645575c501f46b1fcbbaef0f2 (11 test functions)
- tests/test_transaction_uow_contracts.py — d74f254eb36638e1c5a0b390f70baa7dc945877e (7 test functions)
- tests/test_readiness_contracts.py — fd2528f6be391a763b190f44b87c25071e82c4f7 (6 test functions)

These are authored test definitions. The inventory does not imply they have all been run at this commit. No new tests were authored for G267.

## 3. Existing coverage by area

| Area | Existing SQLite tests | Existing PostgreSQL tests | What they establish at most |
|---|---|---|---|
| Payment serialization | checkout claim concurrency, payment intent idempotency, exact chain cancellation/recovery | parallel invoice/checkout, refund finalization idempotency, payment recovery and exact chain matching | Selected payment-local races and atomicity; not close-fence integration |
| AI reservation/accounting | global quota/budget reservation, request ledger settlement/failure, manual reconciliation | monthly reservation serialization, request ledger idempotency, settlement consistency | Selected AI-local accounting behavior; not revoke/delete vs in-flight settlement race |
| Privacy revoke/account delete | rollback on failure, account deletion atomicity, retained payment audit | revoke rollback, account deletion retained audit | Single-operation atomicity; not concurrent payment/AI/worker interleavings |
| Diagnostic/plan | finalization atomic/idempotent, progress validation, plan rebuild/history | finalization atomic/idempotent, plan history, carry-forward | Local product transaction behavior; not fence-vs-close race |
| Task/reminder | reschedule/completion, reminder follow schedule, backfill/erasure, carry-forward uniqueness at single test level | task reminder lifecycle, reminder enable/due/recheck/advance/disable | Local task/reminder semantics; not worker-vs-task mutation race |
| Timezone/interval | IANA timezone, DST gap, interval persistence | timezone and interval persistence | Selected calendar/scheduling rules; not delivery authorization |
| ExternalOperation model | model invariants, HMAC, fencing, typed evidence | No concrete SQL adapter integration represented by these model tests | Pure model contract only |
| ExternalOperation repository/coordinator | fake repository/coordinator, lease, audit, proof handling | No persistent adapter/two-session evidence | Fake contract behavior only |
| Transaction UoW/readiness | Protocol validation and capability surface | No concrete shared TransactionManager adapter proof | Type/capability contract only |

## 4. High-priority missing concurrency evidence

### G267-H01 — AI settlement/reconciliation vs privacy revoke/account delete
No reviewed test runs both transactions in separate PostgreSQL sessions and forces the competing row-lock order. Required assertions: no deadlock, no lost billable evidence, no negative/double usage, deterministic close outcome, full rollback on injected failure.

### G267-H02 — Payment activation/recovery vs account close
Existing payment tests prove payment-local serialization; account-delete tests prove single-operation cleanup. No test proves close and payment event share UserAuthorizationFence plus payment_user_locks and that a delayed payment cannot silently restore entitlement after the close fence wins.

### G267-H03 — AI revoke vs provider invocation marker and answer delivery
No concrete runtime fence/marker exists to test. Future tests must distinguish revoke-before-marker (provider not called) from marker-before-revoke (operation evidence retained, answer suppressed as policy requires).

### G267-H04 — Reminder worker vs revoke/opt-out/task completion/reschedule
No direct async reminder_worker race harness was found in the reviewed test files. Required tests must pause at final authorization, interleave the competing mutation, and prove no unauthorized send after the fence wins.

### G267-H05 — Two reminder workers vs same occurrence
No durable occurrence claim adapter or two-session duplicate-send test exists. Required test: exactly one canonical claim wins; lease fencing prevents stale worker finalization.

### G267-H06 — Ambiguous Telegram outcome and process crash
No durable reminder ExternalOperation recovery test exists. Required test: RUNNING followed by timeout/crash becomes UNKNOWN; restart reconciles authoritative evidence and never blindly resends.

### G267-H07 — Stale schedule advancement vs reschedule
Existing tests check sequential reschedule/completion. No test forces an old worker to advance after a newer schedule revision and proves conditional CAS rejects the stale write.

### G267-H08 — Carry-forward two-session race and orphan reminder
The source partial unique index and sequential carry-forward behavior are covered, but no reviewed two-session PostgreSQL test proves one successor wins and the losing transaction leaves no task_reminders orphan.

### G267-H09 — Shared UserAuthorizationFence/G34/ExternalOperation UoW
Current tests validate pure protocols and fakes. No concrete persistent adapter, rollback, crash-recovery or cross-context composition test exists in the reviewed suite.

## 5. Required test layers after implementation approval

1. Pure model tests: already present for ExternalOperation contracts; extend only after exact API scope is approved.
2. SQLite adapter tests: transaction rollback, unique conflicts, close/consent races and process-recovery semantics.
3. PostgreSQL two-session tests: row locks, advisory lock order, CAS, uniqueness, deadlock timeout and rollback.
4. Async handler/worker harness: Telegram gateway fake with pause points before and after invocation marker; test send result, timeout and process restart.
5. Cross-context end-to-end isolated test: fence → G34 step → domain transaction → ExternalOperation → post-commit provider fake → reconciliation.
6. Production-readiness evidence: no real provider call required for deterministic tests; separate owner approval for any live Telegram/provider action.

## 6. Execution and permission status

- The test definitions listed above are not equivalent to executed or passing tests.
- The 64-pass result recorded earlier applies only to the seven isolated P0 in-memory contract test files at that earlier baseline; it does not cover the cross-context tests listed here.
- The G181 focused PostgreSQL lock-order tests were authored but not executed under the recorded permission boundary.
- No G267 tests were added or run.
- GitHub Actions remains unavailable under the recorded quota restriction until the reset date unless separately authorized.

## 7. Release gate implications

The existing tests provide useful domain-local regression coverage. They do not close the critical concurrency gates in G266. The release cannot be considered technically ready for real payments or production reminders until the missing persistent-adapter, PostgreSQL two-session, async worker, ambiguous-outcome and close/revoke race evidence is implemented and passed, with all required legal and owner gates closed.

## 8. Non-actions and permission boundary

G267 is documentation-only:
- no source or test files changed or authored;
- no tests or compile executed;
- no AST validator or manifest regeneration;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API calls;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.

G34-O1..O5, D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10, O-113-01..10, R241-D01..D07 and detailed O203-06 remain open. No new implementation permission is created by this document.

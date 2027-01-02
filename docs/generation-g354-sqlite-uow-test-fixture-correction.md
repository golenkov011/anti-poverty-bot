# Generation G354 — SQLite UoW test-session fixture correction

Date: 2026-12-28

## Finding

The SQLite transaction session owns and closes the connection supplied by its connection factory. Several newly authored in-memory UoW tests returned the same `:memory:` connection from every factory invocation. That fixture contradicted the production session contract: after the first UoW, the session closed the shared connection, while the test continued to query it or open another UoW.

Because the tests have not yet been executed, this was identified by static review, not by a reported test failure. The affected tests must not be described as passing.

## Correction

The affected test fixtures now use a named shared-cache in-memory SQLite URI:
- a long-lived anchor connection owns the database lifetime;
- every transaction factory call opens a fresh SQLite connection to the same URI;
- each UoW session can close its private connection without destroying the anchor or invalidating later assertions.

Updated files:
- `tests/test_user_data_uow.py` (including direct session-route tests);
- `tests/test_ai_consent_uow.py`;
- `tests/test_paid_followup_uow.py`;
- `tests/test_paid_followup_mutations.py`;
- `tests/test_diagnostic_progress_uow.py`;
- `tests/test_paid_task_carry_forward_uow.py`;
- `tests/test_premium_plan_settlement_capability.py` already uses a shared in-memory URI and a fresh connection per UoW.

## Commits

- Diagnostic progress fixture: `aace4412de6a5d41405b6599a75376591443a4f7`, correction `6439fbdfad1aafe9d2506b0963bfd5de822a4b7f`
- Carry-forward fixture: `bd216b173960106245690bd6a45d8ce44ae2cbf1`, correction `d339730654f9e3ea7441678c9b216e9008ff4406`
- Task mutation fixture: `f61796ee8c6756bf05e0e89d4583aaf8193b7a5f`, correction `7d819df20a894f76f969079a5aeab317c299b028`
- Progress snapshot fixture: `f70446d0cf5284fc6b286a0065ca2a4dd2895da7`, correction `c38b1d4ddc0997e0491d7e5338c68ec3dd7e17ca`
- AI consent fixture: `5d4f93211542b3c0200a9a142dcdaff43e1d6979`, correction `070a6efc54ceae27749517e3a366a079be46808c`
- Lifecycle fixture: `2bfc0e6317de5dfd24465f7ebcc225139eb336be`, URI correction `1c5306fe28aad379aa539026bd33d506b510aad5`, direct-session correction `451f957b492c7bf6a5fdea31d803a4583a58210b`

## Verification status

- Static inspection confirms the affected fixtures request fresh connections from their factories.
- No pytest run, build, lint or runtime verification was performed.
- GitHub Actions remain untouched; no production or database changes were made.

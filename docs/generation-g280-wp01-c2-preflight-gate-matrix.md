# G280 — WP01-C2 preflight gate matrix and unresolved architecture dependencies

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only dependency reconciliation; no implementation authorization.

## 1. Purpose

This document translates the existing WP01 plan and approved architecture decisions into an explicit preflight gate matrix for WP01-C2. It does not authorize source edits, test edits/execution, compilation, schema/DDL/migrations, database/Neon operations, Actions, provider/Telegram calls, production changes, deployment, merge or PR workflow changes.

## 2. Current implementation baseline

WP01-A, WP01-B1 and WP01-C1 have been implemented within their separately approved source scopes:
- pure UserAuthorizationFence model and transaction capability contracts;
- backend-neutral transaction manager;
- SQLite transaction-session adapter;
- six additional manager-level tests authored under a separate test-authoring approval.

The latest recorded test module has 28 test functions by static source inspection; one is parameterized over four purposes. The single approved pytest command was attempted once but no tests ran because the execution environment did not contain the repository path. Therefore WP01-C1 is statically reviewed only, not runtime-verified.

G269 remains a useful architecture map, but its source fingerprints and proposed API status predate the completed WP01-A/B1/C1 changes. Do not use its historical file SHAs as current edit preconditions. Re-fetch exact files and reconcile interfaces before any later source work.

## 3. Preflight gate matrix

| Gate | Current status | What is still required | May WP01-C2 proceed? |
|---|---|---|---|
| WP01-A pure contract | Implemented; static readback recorded | Runtime verification remains outstanding | Only for bounded documentation/static analysis |
| WP01-B1 transaction manager | Implemented; static readback recorded | Runtime verification and caller-contract review | Only for bounded documentation/static analysis |
| WP01-C1 SQLite session | Implemented; static readback recorded | Tests must run in a supported isolated environment | No concrete persistence adapter yet |
| G34 lifecycle O1–O5 | Owner decisions remain open | Explicit owner approval of lifecycle vocabulary/transitions, safe retries, immutable procedure graphs, separate notification worker, and legacy APPLIED quarantine | No lifecycle schema/adapter or lifecycle lock composition |
| D-01/D-02/D-08/D-09 | Open | Data location, retention/privacy, schema versioning/migration and recovery/backup decisions | No persistent schema/migration decision |
| O-113 legal/retention | Open | Retention and deletion obligations for operational/payment/audit evidence | No final retention-dependent schema |
| O203-06 quota semantics | Unresolved | Exact counting/period/reservation/refund semantics | No AI accounting integration that assumes semantics |
| O246-01..05 | Architecture approved | Concrete implementation must preserve fence-first atomic marker, one canonical provider-effect lease, occurrence identity/revision separation, no network in transaction | Does not by itself authorize code or schema |
| Global lock order | Not proven | Complete wait-for graph reconciliation across fence, G34, payment locks, AI quota/accounting, product/task, reminder occurrence and ExternalOperation; deterministic two-session evidence later | No cross-domain repository wiring |
| PostgreSQL/Neon parity | Not verified | Isolated test schema/branch and approved two-session concurrency tests | No claim of Postgres readiness |
| Runtime composition | Legacy storage paths still exist in the recorded map | Exact caller-by-caller adapter/wiring plan and explicit permission | No runtime replacement |
| Test execution environment | Missing local checkout in the attempted runner; Actions quota restriction remains | Supported isolated runner plus fresh exact command approval | No retry under the spent single-command approval |

## 4. Owner decisions that remain necessary

G34 O1–O5 are not approved. The previous “Продолжай” instruction did not approve those owner decisions. Their subjects remain:
1. canonical lifecycle state vocabulary and allowed transitions;
2. step-level retries only when supported by safe evidence;
3. immutable, versioned procedure graphs;
4. separate notification worker ownership;
5. quarantine of ambiguous legacy APPLIED operations.

These decisions are architectural/lifecycle gates. They must not be silently inferred from O246 or from the WP01 transaction-manager implementation.

D-01/D-02/D-08/D-09 and O-113 legal/retention questions remain open. No schema or migration may assume answers to those questions. O203-06 quota semantics also remain unresolved and must not be guessed.

## 5. Required lock-order proof before cross-domain wiring

The intended direction is consistent with the approved fence-first architecture, but it is not yet a proven total order. A future proof must explicitly include:
- UserAuthorizationFence row and version;
- G34 lifecycle row/step state when close/revoke participates;
- payment_user_locks and payment/intent/subscription/chain rows;
- AI request/period serialization, quota and budget accounting;
- product/task/plan and reminder schedule/occurrence state;
- ExternalOperation row, lease/fencing and audit/outbox writes.

For every pair of resources, identify whether both can be held by one transaction, their acquisition order, all reverse-order call paths, and whether a worker/callback can cross contexts. Any cycle must be removed before implementation. The proof must not be replaced by a proposed list order alone.

The provider invocation marker and the exact authorization-fence snapshot must be committed atomically. Telegram/provider network I/O must occur only after that transaction closes. After the provider call, finalization must re-check the exact lease/fencing version and relevant authorization state. A timeout or lost response remains an unknown outcome and must not trigger blind retry.

## 6. WP01-C2 scope recommendation

Do not start a concrete repository adapter or schema work yet. The safe next package is a documentation-only interface reconciliation:
- re-fetch current transaction_uow.py, transaction_manager.py, sqlite_transaction_session.py, user_authorization_fence.py and relevant domain Protocols from the current branch;
- compare actual capability composition with O246 and the G269 target API;
- produce an exact call-site/capability matrix for payment, AI, product/task, reminder and lifecycle use cases;
- identify any capability escalation, missing fence check, nested-UoW risk or legacy auto-commit call;
- keep all unresolved G34, retention, quota and lock-order items visibly blocked.

Any source edit, test authoring, test execution, compile, schema, migration, Neon operation or runtime wiring must receive its own exact approval.

## 7. Release-readiness statement

WP01-C1 is not runtime-verified. PostgreSQL/Neon concurrency is not verified. No complete global lock order has been proven. G34 lifecycle decisions, quota semantics and legal/retention requirements remain open. Therefore no claim of payment, reminder, AI, account-close or production readiness follows from WP01-A/B1/C1.

## 8. Non-actions

This document does not modify source or tests and does not execute commands, tests, compilation, Actions, database operations, migrations, provider/Telegram calls, environment changes, production restart/deployment, merge or PR workflow changes.

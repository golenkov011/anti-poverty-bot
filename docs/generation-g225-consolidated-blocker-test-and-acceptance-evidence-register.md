# G225 — Consolidated blocker, test and acceptance evidence register

**Status:** documentation-only evidence consolidation  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Release target:** 2027-01-02  
**Purpose:** one authoritative navigation point for what is implemented, what has been tested, what is only specified, and what still blocks commercial release.

## 1. Evidence classification

The register uses these meanings:
- **IMPLEMENTED / STATICALLY INSPECTED** — source exists and was read back; no runtime claim.
- **TEST-AUTHORED** — test code exists; no pass claim until execution evidence is recorded.
- **TEST-PASSED** — exact named test command was executed in an isolated environment and result recorded.
- **DOCUMENTED** — architecture, acceptance cases or work package described; implementation is not implied.
- **OPEN / BLOCKED** — mandatory evidence or owner decision absent.
- **RELEASE-VERIFIED** — all relevant acceptance, operational and legal gates passed with explicit owner release approval.

A Git commit or file readback proves only that the artifact exists at that revision. It does not prove runtime behavior.

## 2. Verified positive evidence

| Area | Evidence | What it establishes | What it does not establish |
|---|---|---|---|
| ExternalOperation P0 pure contracts | Seven isolated test files; 64 passed, 0 failed, 2026-12-23 | Pure models, in-memory repository/coordinator/UoW/readiness contracts passed that exact local run | SQL adapters, DB constraints, cross-process concurrency, PostgreSQL, provider calls, production |
| ExternalOperation P0 source | Five approved source files were fetched/read back and statically inspected | Contract implementation is present in the working branch | Concrete persistence, runtime wiring, compile or tests beyond the seven-file run |
| Payment event finalizer | Static source review G135; test coverage register G136 | Evidence-bearing finalizer and focused test code were reviewed | Runtime payment correctness; PostgreSQL/concurrency/rollback/commit-loss behavior |
| Invoice uncertain outcome | G145 source patch statically present | TelegramBadRequest treated as definitive rejection; other exceptions remain pending/uncertain | Provider timeout recovery tested end-to-end |
| AI PostgreSQL lock order | G181 source change and regression test statically reviewed; G197/G198 follow-up | Source lock order is request → confirmation → usage | Regression test execution, real PostgreSQL concurrency or absence of all deadlocks |
| Current source fingerprint | G223 fetched current source hashes and reviewed pure AST validator | Drift is precisely identified; validator limitations documented | Current caller manifest validity; validator has not run |
| Release critical path | G224 created and read back | Dependencies and owner gates consolidated | Product release readiness |

## 3. Test and runtime evidence ledger

| Test/evidence set | Current status | Exact limitation / next proof |
|---|---|---|
| Seven P0 ExternalOperation contract files | **64 PASSED / 0 FAILED** | In-memory isolated run only; preserve exact run record in the evidence ledger |
| G181 PostgreSQL lock-order regression test in `tests/test_commercial_storage.py` | TEST-AUTHORED, **NOT RUN** | Run only after separate permission; fake SQL recorder is not a two-session DB proof |
| Payment finalization focused tests (G135/G136) | TEST-AUTHORED / **NOT VERIFIED AS PASSED** | Verify exact current test file and run authorized isolated SQLite suite |
| Payment finalizer concurrency, independent connections | OPEN | Two-connection race test; prove one inbox transition and no duplicate entitlement |
| Payment finalizer transaction/commit failure | OPEN | Inject pre-commit, commit and connection-loss failures; reconcile uncertain outcome |
| PostgreSQL payment lock/transaction parity | OPEN | Named disposable test branch, independent sessions, row locks and rollback proof |
| SQLite/PostgreSQL ExternalOperation adapter tests | NOT STARTED | Concrete adapters/schema/TransactionManager do not yet exist in runtime |
| G129 migration/failure-injection cases | DOCUMENTED ONLY | No DB inventory, backup/restore, migration or migration tests executed |
| Cross-context deadlock/concurrency matrix G202/G217 | DOCUMENTED ONLY | Global wait graph not proven; no two-session PostgreSQL evidence |
| Current callsite AST validator G223 | **NOT RUN** | Clean exact-commit source snapshot and explicit permission for pure validator execution |
| Full system tests / compile / GitHub Actions | NOT VERIFIED / NOT RUN under current restrictions | Separate scoped approval; Actions quota expected to reset 2027-01-01 but must be checked, not assumed |
| Production smoke/payment tests | NOT RUN | Only after all prior gates and separate production approval |

## 4. P0 release blockers

### P0-A — Persistence and transaction boundary
- P0 ExternalOperation currently has pure contracts and in-memory evidence.
- G156/G158/G202 show that concrete SQLite/PostgreSQL adapters, schema/constraints and a shared TransactionManager are not wired into the runtime.
- Existing `get_db()` and high-level storage functions own their own connection/commit behavior; they cannot be nested casually inside a composed UoW.
- Required: approved schema/migration, one connection per UoW, one commit/rollback owner, exact lock order, read-only readiness surface, SQLite/Postgres parity.

### P0-B — Payment and external side effects
- Payment inbox, activation, finalization, cancellation and refund paths exist, but the generic ExternalOperation persistence/recovery mechanism is not integrated.
- G133/G137/G139/G144/G147/G159 identify evidence, alternate-finalizer, refund-saga, uncertain invoice and cancellation recovery gaps.
- Required: exact Telegram transaction/refund/recurring-chain semantics; trusted provider-history verifier; proof issuer for not-started operations; durable operation persistence; atomic local evidence finalization; failure-injection and concurrency proof.
- No live paid acceptance until the exact payment lifecycle is verified end-to-end.

### P0-C — Shared user authorization and lifecycle close
- G200/G202/G213/G215 identify races among revoke, account deletion, AI in-flight work, payment activation and reminder delivery.
- No shared durable UserAuthorizationFence or complete G34 lifecycle runtime is wired.
- Required: exact lock order, durable close/revoke linearization, payment mutex coordination, preservation of minimum unresolved billable evidence, no cleanup before deletion-ledger receipt.

### P0-D — AI cost, quota, consent and answer delivery
- Current quota is reserved at request start and uses UTC calendar-month `ai_usage.period`; failed settlement does not decrement `request_count`.
- Detailed O203-06 quota semantics remain unselected; do not silently change existing behavior.
- Exact numeric financial values are sent to the AI provider while consent wording describes anonymized indicators.
- No durable provider invocation marker or answer-delivery receipt; AI revoke does not fence an in-flight response.
- Required: owner decision on quota unit/period; consent/payload alignment; provider outcome evidence; separate global budget ledger; durable invocation/reconciliation/delivery lifecycle.

### P0-E — Reminder send safety
- Current worker checks state, calls Telegram and advances schedule; an exception can still advance schedule.
- No durable per-occurrence lease, fencing, receipt or UNKNOWN reconciliation.
- Required: occurrence identity, authorization at send boundary, durable attempt/receipt, no blind resend after ambiguous send.

### P0-F — Legal/operator and retention
- D-10 and O-113-01..10 remain open; D-01/D-02/D-09 are also required for deletion ledger, key custody and restore/replay.
- D-04 payment evidence and D-05/D-06 AI/reminder policies remain open.
- No final privacy notice, retention schedule or legal conclusion is approved in the current evidence.
- Required: qualified legal/tax review and explicit owner decisions. Do not invent retention durations or treat draft notices as final.

## 5. Owner decision register

| Decision | State |
|---|---|
| G148 Option A: one generic ExternalOperation mechanism | APPROVED as architecture only |
| O150-01..08 | APPROVED as architecture only |
| O203-01..06 | APPROVED at the design/architecture level; detailed O203-06 quota semantics remain unresolved |
| D-03 Model C | APPROVED as evidence model direction only; policy text, legal basis, retention and implementation remain open |
| A2 and B3 | APPROVED as design direction only; no migration/source permission |
| G34-O1..O5 | OPEN |
| D-01, D-02, D-04, D-05, D-06, D-08, D-09, D-10 | OPEN |
| O-113-01..10 | OPEN; qualified legal review required |
| Detailed O203-06 quota unit/period and edge-case rules | OPEN |
| Test DB identity/role/allowed operations (D-08) | OPEN |
| New source/test/schema/migration/DB/Actions/production permissions | Must be separately and exactly approved |

Previously spent narrow source/test permissions do not renew themselves. Broad «Продолжай» authorizes safe documentation/static analysis within existing boundaries only.

## 6. Required acceptance sequence

1. **Inventory:** exact-commit caller manifest validation; refresh G54/G132 only from actual AST results.
2. **Decision freeze:** close the owner/legal/provider decisions that affect schema, retention, quota, payment and lifecycle semantics.
3. **Foundation:** implement approved shared transaction/fence and concrete persistence adapters; no runtime wiring by Protocol substitution alone.
4. **Payment:** integrate ExternalOperation and prove checkout, first payment, renewal, cancellation, refund, recovery, duplicate and ambiguous outcomes.
5. **AI:** prove reservation → invocation marker → provider outcome → settlement → delivery, including revoke, timeout, deletion and global budget.
6. **Reminders:** prove authorization, lease, send outcome, UNKNOWN and recovery.
7. **Product/lifecycle:** prove immutable context, stale-writer rejection, G34 close and deletion receipt ordering.
8. **Database acceptance:** SQLite/PostgreSQL parity, two-session races, rollback/commit-loss injection, migration rehearsal and restore/replay.
9. **Release acceptance:** security/privacy review, operator/support/monitoring/rollback, smoke tests and explicit production approval.

A failed mandatory gate returns to its work package; it is not waived to meet the date.

## 7. Immediate next actions

Within current permissions:
- Continue G226 with a payment-only source-to-acceptance ledger, using exact current source references and separating implemented code from static evidence.
- Continue G227 with a single dependency graph for P0 implementation and verification.
- Keep the AST validator explicitly marked NOT RUN until the user separately authorizes that execution.
- Prepare the smallest exact approval packet needed for the next implementation slice; do not bundle unrelated source/schema/test permissions.

## 8. Release decision

**Current status: NOT READY FOR COMMERCIAL PRODUCTION.**

The project has real implemented features and a limited successful in-memory contract-test run. It does not yet have evidence for complete payment, AI, reminder, privacy-close, concrete persistence, PostgreSQL concurrency, legal/operator or production readiness.

No source, test, schema, migration, database/Neon, provider API, Telegram API, compile, GitHub Actions, production, deployment, merge or PR workflow was changed or executed for G225.

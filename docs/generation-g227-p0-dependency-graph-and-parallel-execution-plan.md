# G227 — P0 dependency graph and parallel execution plan

**Status:** documentation-only dependency synthesis  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Release target:** 2027-01-02  
**Inputs:** G156, G158–G159, G168–G175, G178–G180, G197–G224, G225–G226.

## 1. Purpose and rule

This graph separates prerequisites from tasks that can proceed in parallel. It is not implementation authorization and does not prove that the date is achievable. The existing permission boundary remains unchanged: documentation/static analysis may continue; source, tests, schema, migration, DB, compile, Actions, provider/Telegram, production and deployment require exact separate authorization.

## 2. Dependency graph

```mermaid
flowchart TD
    A["G223: current caller manifest / AST proof"] --> B["Refresh G54 + G132 from actual AST results"]
    C["Owner/legal/provider decisions: G34, D-01/02/04/05/06/08/09/10, O-113"] --> D["Schema, retention and lifecycle decision freeze"]
    E["O203-06 quota semantics + AI payload/consent alignment"] --> F["AI accounting and consent implementation contract"]
    G["D-08 disposable PostgreSQL test target"] --> H["DB integration/concurrency test readiness"]
    D --> I["Shared authorization fence + TransactionManager + concrete adapters"]
    F --> I
    I --> J["AI lifecycle vertical"]
    I --> K["Payment + G34 ExternalOperation vertical"]
    I --> L["Reminder occurrence lifecycle vertical"]
    I --> M["Product/task generation-aware persistence vertical"]
    B --> N["Current caller-to-work-package acceptance mapping"]
    J --> O["Cross-context SQLite/PostgreSQL + failure injection"]
    K --> O
    L --> O
    M --> O
    H --> O
    N --> O
    O --> P["Security/privacy/operator/rollback acceptance"]
    P --> Q["Explicit production release approval"]
```

## 3. Critical path nodes

| Node | Dependency | Completion evidence | Why it blocks downstream work |
|---|---|---|---|
| A — current caller baseline | Exact branch snapshot | Validator output + source SHA comparison | Stale caller IDs cannot safely guide a source patch |
| C/D — owner/legal freeze | Owner + qualified legal/provider review | Explicit decisions, not assumptions | Determines evidence, retention, refund, deletion and provider semantics |
| E/F — AI policy freeze | Owner decision on quota; consent/payload decision | Exact quota unit/period and data disclosure contract | Prevents changing billing/consent behavior by guess |
| G/H — test target | Named disposable Neon/PostgreSQL test branch, role and permitted operations | Verified host/branch/role safeguards | No database tests may run against an ambiguous or production target |
| I — shared foundation | A/B/C/D/E/F/G prerequisites as applicable | Concrete TransactionManager, adapters, proven lock order and acceptance | Vertical integrations cannot safely compose independent legacy commits |
| J–M — verticals | Shared foundation and exact vertical approvals | Source readback + focused tests + failure handling | Each feature must have durable state, authorization and recovery |
| O — system acceptance | All verticals + D-08 | SQLite/Postgres parity, independent-session races, fault injection | Static design and in-memory fakes are insufficient |
| P/Q — release | O + legal/operator gates | Security, privacy, monitoring, recovery, support and explicit release approval | No production payment acceptance before evidence is complete |

## 4. Work that can proceed in parallel after its own prerequisites

These streams can be developed concurrently only after their inputs and scopes are approved:

1. **Payment evidence stream:** trusted Telegram history verifier, cancellation/refund state mapping, exact charge/chain semantics. It must not create a second payment journal; it uses the approved generic ExternalOperation direction.
2. **AI policy stream:** quota and cost accounting semantics, provider pricing/usage evidence, consent wording and minimal data payload.
3. **Reminder policy stream:** occurrence identity, delivery outcome classification, UNKNOWN and retry rules.
4. **Legal/operator stream:** privacy notice, processor/hosting regions, retention, refunds, tax/operator model and support process.
5. **Test preparation stream:** isolated fixtures, deterministic failure hooks, PostgreSQL two-session scenarios, acceptance commands. Test execution remains separately gated.
6. **Caller traceability stream:** exact current-source AST validation and regeneration of stale manifests; no manual caller count patching.

The following are not independent and must not be parallelized in a way that violates ordering:
- schema/migration before retention and key-custody decisions;
- payment runtime integration before exact Telegram evidence semantics and the composed transaction boundary;
- cleanup before deletion-ledger receipt and unresolved operation handoff;
- final answer delivery before current AI authorization/consent is revalidated;
- reminder retry before prior ambiguous send is reconciled;
- production acceptance before all mandatory integration/failure gates.

## 5. Priority order for implementation windows

### Priority 0 — unblock foundations
- Prove current caller inventory.
- Resolve owner/legal/provider decisions that define persistence and evidence.
- Confirm D-08 test DB target.
- Reconcile P0 ExternalOperation contracts with G34 close handoff and a single documented lock order.
- Approve and implement concrete transaction/adapters only after exact source/schema scope is clear.

### Priority 1 — commercial critical verticals
- Payment: invoice/checkout, first payment, renewal, inbox finalization, cancellation, refund, recovery.
- AI: reserve, invocation marker, provider outcome, settlement, answer delivery, revoke/close.
- Reminders: claim, authorization, send, receipt, UNKNOWN/reconciliation.
- Product/tasks: immutable generation context, stale-writer rejection, close-safe mutations.

### Priority 2 — acceptance and release
- SQLite and PostgreSQL parity.
- Two independent session concurrency tests.
- Failure injection at every external-call/DB-commit boundary.
- Backup/restore and deletion-ledger replay rehearsal.
- Security/privacy/operator/support/monitoring/rollback acceptance.
- Explicit production release approval.

## 6. Date protection and no-shortcut rules

- The target date is not a reason to bypass D-08, legal/retention, payment evidence, provider ambiguity, transaction atomicity, concurrency, or rollback checks.
- No feature is removed or silently deferred to make the schedule look green.
- If a mandatory gate cannot be closed by 2027-01-02, record the exact failed gate and hold commercial launch. Do not relabel an unverified feature as complete.
- The 2027-01-01 GitHub Actions quota reset is an expectation from prior account status, not a confirmed current fact; verify it and obtain permission before running workflows.
- No production deployment or real payment acceptance is included in this plan.

## 7. Immediate next action

Continue with a focused static audit of the G34 close/payment handoff and the remaining cross-context writer gaps. In parallel, prepare one compact owner decision packet listing only the decisions that directly block the next concrete source/schema/test scope. Do not ask the user to re-approve already accepted architecture decisions.

## 8. Current readiness

**Commercial production readiness remains unverified.** G227 is a dependency plan, not a test result, implementation record or release approval.

No source, test, schema, migration, database/Neon, provider API, Telegram API, compile, Actions, production, deployment, merge or PR workflow was changed or executed for G227.

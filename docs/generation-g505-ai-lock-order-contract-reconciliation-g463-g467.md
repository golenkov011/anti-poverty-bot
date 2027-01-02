# G505 — AI lock-order contract reconciliation: G463/G467 and current approval status

Date: 2026-12-31
Repository: `golenkov011/anti-poverty-bot`
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `bf3ca6393198ac71ab7479bd31c07e5c003b903e`
Type: documentation-only source/design reconciliation. No source, tests, SQL/schema/migrations, database, provider, Telegram, Actions, merge or deployment changes.

Related: G42, G201, G203, G204, G208, G215, G293, G294, G463, G467, G496–G504.

## 1. Executive conclusion

The current normative hierarchy is settled at the policy level:
1. UserAuthorizationFence is first for user-scoped authorization/revoke/close/mutation.
2. One domain serialization resource follows the fence.
3. Domain rows follow a stable local order.
4. Provider/Telegram network calls occur only after transaction commit.

G462 already established that the older G42 global-budget-first order is superseded by approved O203-05. G293 later approved the O292-06 AI quota/spend policy principles. Some statements in G463/G467 still describe O203-06 as open; those statements are stale. The numeric quota values, project spend cap, exact budget currency/period, tariff evidence and legal retention remain open.

G463 and G467 are useful candidate designs, but they do not yet define one internally consistent physical lock/mutation sequence. Their lists mix lock acquisition, state mutation and append/projection writes. G463 also contains a local ordering inconsistency between its canonical resource list and its T1/T3 phase steps. G467's phase descriptions do not resolve that inconsistency.

**No final physical AI lock order is declared proven by this reconciliation.** It would be unsafe to select one sequence by copying one document section without mapping actual SQL locks, unique-index conflicts, FK effects, transaction ownership and every competing writer.

## 2. Approval status correction

### 2.1 Approved and normative

G204 records O203-01..05 as approved conditional architecture directions. G293 records approval of O292-01..14, including O292-06 / O203-06.

The approved AI policy includes:
- durable request identity before provider invocation;
- user quota and global project spend cap as independent pre-invocation limits;
- reservation of quota and estimated project cost before provider call in the shared UoW;
- settlement based on provider usage evidence;
- release only with proof invocation never started;
- retain reservation/exposure for ambiguous outcomes;
- fixed policy/pricing version per request;
- deterministic Rq/Ac/U order, which must be proven against all writers.

### 2.2 Still open

G293 §2 leaves exact monthly/request quotas per tier, global spend cap and period, and optional warning threshold unset. G42 leaves internal budget currency and FX policy requiring owner approval. G293/G294 leave provider evidence, legal retention, security and operations evidence open.

G208 recommends consumption at the committed invocation marker and a quota cycle aligned to the subscription entitlement cycle. G293's O292 approval covers the general policy but does not supply numerical tier limits or an explicit numeric configuration. Do not present current Helper=10 / Premium=30 source values as an approved commercial promise.

### 2.3 Stale statements in G463/G467

G463 §1/§7 and G467 §8 still say O203-06 is open at policy level. This must be read as superseded by G293 for the policy principles. It remains open only for missing numerical/commercial parameters and technical proof. No source change is required to correct a documentation status; a future consolidated status register should carry the corrected wording.

## 3. Confirmed hierarchy versus candidate local order

### 3.1 Confirmed hierarchy

Carry forward:
`Fence → one domain serialization resource → stable domain rows → append/audit/projection writes`.

For AI, the global period/provider/model budget serialization resource must be acquired after the user fence. This is the explicit resolution in G462 and the approved O203-05 hierarchy. Do not reintroduce G42's earlier global-budget-first sequence.

### 3.2 Local order that has source support

The existing legacy PostgreSQL paths establish:
- settlement: AI request → usage;
- reconciliation prepare: request → confirmation;
- reconciliation finalization: request → confirmation → usage.

This request-before-confirmation-before-usage order is supported by G181/G196/G198/G203 and is the safest existing local constraint to preserve while replacing legacy functions.

The future multi-request lifecycle path must sort request identities deterministically. G463 proposes `request_id ASC`; retain this as a candidate deterministic rule pending complete SQL/adapter proof.

### 3.3 ExternalOperation relation

G502 establishes that AI cannot use PAYMENT, reminder or generation-scoped OPERATIONAL adapters as shortcuts. A future AI operation adapter must be purpose-specific.

G463 proposes:
`AI request → ExternalOperation → identity aliases`.

G467 also places request before confirmation and ExternalOperation in reconciliation. This is a plausible ownership direction, but no concrete AI adapter exists, so alias uniqueness waits, audit insertion and row-lock behavior have not been proven. Treat request-before-operation as a candidate relation to test, not a runtime guarantee.

## 4. Inconsistencies requiring correction before implementation freeze

| ID | Source location | Conflict / ambiguity | Required resolution |
|---|---|---|---|
| C1 | G463 §3 list vs G463 T1 | Canonical list places request → confirmation → ExternalOperation → aliases → user quota → accounting events → bucket → audit. T1 step list creates operation/aliases/audit, then event/bucket, then updates user quota. | Separate lock acquisition from write/mutation order; define exact SQL lock points and unique-index waits for every table. |
| C2 | G463 canonical list vs G463 T3 | Canonical list places ExternalOperation before quota/events/bucket; T3 writes event/bucket/quota before operation transition/audit. | State which rows are locked earlier and which are only mutated later. Define whether audit insert is in the same transaction and its uniqueness constraints. |
| C3 | G467 T1 vs G463 canonical list | G467 describes quota reservation before request/ExternalOperation creation; G463 list places quota projection after operation/aliases. | Prove whether quota projection is a lock, CAS update, insert or aggregate. Select one acquisition order; keep mutation order separately documented. |
| C4 | G463/G467 T3 vs G463 list | G467 writes accounting event, bucket and quota then transitions ExternalOperation; G463 list places operation before quota/accounting writes. | Define lock-before-write behavior and prove no reverse edge from accounting replay, lifecycle or reconciliation. |
| C5 | G463 §3 global resource key | Describes provider/model/period, omitting G42's `currency_basis` dimension. G496 flagged the mismatch. | Canonical key must preserve all approved budget dimensions, currently proposed as `(period, provider_code, model_route, currency_basis)`, or explicitly document why a dimension is removed. |
| C6 | G463/G467 status wording | Says O203-06 remains open, while G293 later approves O292-06 policy principles. | Update future status documents: policy approved; numerical limits, exact period values and technical proof remain open. |
| C7 | G463 global resource vs bucket projection | One period advisory lock or bucket-row lock is proposed early; bucket projection is updated late. The two alternatives have different physical lock behavior. | Select exactly one serialization implementation and document whether the bucket row lock is acquired early and merely written late, or whether an advisory lock protects a later bucket-row update. |
| C8 | G463 T3 user quota after evidence | Evidence-only completion after revoke/close may have no surviving user quota row under current deletion policy. | Define whether quota completion is allowed/required after revoke/close and which minimum quota record/linkage is legally retained. Do not recreate user data or infer a new quota charge. |

## 5. Separate the three orders

Future contracts must not use one list to mean three different things.

### A. Lock acquisition order

The ordered acquisition of physical resources that can block:
- fence row/CAS;
- one global period serialization resource;
- request row(s);
- confirmation row(s), if needed;
- ExternalOperation row(s);
- identity alias uniqueness resources;
- quota row(s);
- accounting event uniqueness resources;
- bucket projection row/version;
- audit/outbox uniqueness resources.

This order must be complete for every path and must have no reverse edge.

### B. Mutation/write order

The sequence in which already-locked resources are inserted or updated:
- request/operation preparation;
- quota reservation;
- immutable accounting event append;
- bucket projection CAS/update;
- ExternalOperation state/audit transition.

Write order can differ from lock acquisition order only if all required locks/uniqueness resources are already safely acquired or the DB's implicit locks are included in the graph. The contract must explicitly identify that fact.

### C. Commit and external-effect boundaries

- T1 reserve and T2 invocation marker must each commit atomically within their approved UoW boundaries.
- Provider call occurs only after T2 commit and with no DB locks held.
- T3 settlement/evidence completion is a separate transaction.
- T4 Telegram delivery has a separate purpose/receipt and occurs outside DB locks.
- Revoke/close must block new T1/T2/T4 work while allowing only narrowly scoped T3 evidence completion for an exact previously started operation.

## 6. Candidate graph to carry forward (not final physical proof)

The following high-level graph is consistent with the approved hierarchy and current source constraints:

- Dispatch reservation: `Fence → GlobalBudgetPeriod → AIRequest → ExternalOperation → (aliases / quota / accounting resources in a separately proven local order)`.
- Invocation marker: `Fence → AIRequest → ExternalOperation → audit`.
- Evidence settlement: `Fence → GlobalBudgetPeriod → AIRequest → optional Confirmation → ExternalOperation → (quota / accounting event / bucket / audit in a separately proven local order)`.
- Admin reconciliation: `Fence → AIRequest → Confirmation → ExternalOperation → accounting resources`.
- Revoke/close without global balance change: `Fence → sorted AIRequest set → matching Confirmations → user-owned quota/lifecycle rows`.
- Revoke/close changing global reserve/unknown exposure: `Fence → GlobalBudgetPeriod → sorted AIRequest set → ExternalOperation → accounting resources`.

These are candidate dependency sequences only. No concrete AI transaction manager, repository, SQL schema or PostgreSQL adapter currently implements them.

## 7. Required proof matrix before source implementation

| Proof | Required evidence |
|---|---|
| Fence-first | Every dispatch, settlement, reconciliation, revoke and close path uses the same durable fence and version/CAS semantics. |
| Global budget serialization | Exactly one canonical lock resource per full budget key; all reserve/settle/reconcile balance mutations use it after fence. |
| Request/confirmation order | All paths touching both use request → confirmation; lifecycle batches sort request IDs. |
| Request/operation order | Every AI UoW path touching both uses one exact order; no alias/audit-first path. |
| Quota ownership | User quota lock/write semantics are explicit and separate from global project spend. |
| Accounting idempotency | Event unique keys, bucket CAS and replay are atomic; duplicate provider evidence applies once. |
| Lifecycle evidence | Post-marker evidence survives revoke/close only within approved purpose/retention; pre-marker release requires durable not-started proof. |
| SQLite parity | Real transactions, rollback, unique constraints and deterministic concurrency barriers. |
| PostgreSQL parity | Independent connections, row/advisory locks, deadlock detection, lock timeout and failure injection. |
| External network | No provider or Telegram I/O occurs while any transaction/domain lock is held. |

No test has been run for these proof obligations.

## 8. Next engineering action

Before implementation, prepare one source-to-SQL lock manifest with columns:
- capability method and caller;
- transaction purpose and owning TransactionManager;
- exact SQL statement/table/index/constraint;
- lock acquisition or implicit uniqueness/FK wait;
- logical resource identity and lock mode;
- previously held resources;
- commit/rollback boundary;
- competing writer/reverse edge;
- expected test/barrier.

Populate it for reserve, invocation marker, provider settlement, admin prepare/claim/reconcile, revoke, privacy delete, account close, project budget replay and answer delivery. Then run a graph cycle check over the manifest. Do not select a final local order before this inventory is complete.

## 9. Non-actions

No source code, tests, SQL/schema/migrations, database, provider, Telegram, Actions, merge or deployment changes were made. No tests were run. No production or service configuration was touched.

**Conclusion:** the fence-first hierarchy and core request-before-confirmation-before-usage constraint are settled design inputs. The exact AI local lock and write sequence remains a proof obligation, not a safe place for speculative code changes.

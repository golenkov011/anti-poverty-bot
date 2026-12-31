# G496 — AI concurrency wait-for graph and lock-order conflict register

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `5e488df5bd1390a2892ec8cee01dd52a1504669a`
Scope: documentation-only concurrency analysis. This document does not select or approve a final lock order, change source/tests/SQL/schema/migrations, access a database, run tests, call providers, merge or deploy.

Related contracts: G42, G201, G463, G464, G467, G493, G495.

## 1. Executive conclusion

A final AI lock order cannot yet be safely selected from the current documents. The documented sequences mix at least three different concepts:
1. lock acquisition order;
2. row creation/state mutation order;
3. evidence and accounting commit order.

G463 and G467 are not consistent when read as one total order. G42 also defines a complete logical project-budget bucket key that is not represented in the G463 serialization-key description.

The safe result of this audit is therefore a conflict register and a set of wait-for edges that must be resolved from actual source and owner decisions. It is not a proposed implementation order.

## 2. Resources that must be included in the graph

The minimum graph spans these resource families:

| Resource | Purpose | Important constraint |
|---|---|---|
| Authorization Fence | Prevent new authorized work after revoke/close begins | Must be first in the authorization boundary under G201 |
| Consent / entitlement | Confirm the user may request AI | Must be checked under the same authorization version |
| Global project budget serialization resource | Serialize provider/model/period budget reservation and settlement | Key must agree with G42's complete bucket dimensions |
| AI request identity and request row | Idempotent request lifecycle and user quota association | A request row is not a provider invocation proof |
| Reconciliation confirmation | Bind operator confirmation to the exact request and evidence | No implicit provider proof from operator attestation |
| ExternalOperation row | Durable PREPARED/RUNNING/UNKNOWN/terminal state and lease/fencing | Invocation marker must commit before provider I/O |
| ExternalOperation identity aliases | Resolve stable logical and provider evidence identities | HMAC aliases must not leak raw provider IDs |
| User quota reservation/projection | Enforce per-user quota separately from project spend | Exact quota semantics remain owner-gated |
| Project accounting events | Append-only project-owned reservation/settlement/unknown events | Must survive user data deletion; idempotent by operation/event identity |
| Project budget bucket projection | Mutable replayable projection of project events | Must not become a second accounting source |
| ExternalOperation audit/outbox | Durable state-transition and recovery evidence | Same transaction as the state transition it records |
| Provider network | External billable effect | Never held inside a database transaction |
| Telegram delivery | External answer-delivery effect | Separate from provider accounting and current authorization |

This list is a resource inventory, not a proven total lock sequence. Some resources may be serialized by one physical lock or transaction; the graph must document the actual implementation.

## 3. Documented order conflict

### 3.1 G463

G463 §3 presents a candidate local order:
Fence → global AI budget period resource → AI request rows → reconciliation confirmation → ExternalOperation rows → HMAC aliases → user quota rows → append-only project accounting events → project budget bucket projection → ExternalOperation audit/outbox.

However:
- G463's detailed T1 phase list places user quota mutation after the project reservation event and bucket projection.
- G463's detailed T3 phase list and its §3 summary do not consistently order request/operation, quota and project-accounting mutations.
- G463 describes a global serialization key using provider/model/period, while G42's logical bucket key is (period, provider_code, model_route, currency_basis).
- G463 discusses one serialization resource separately from the bucket projection row. This is unambiguous only if the selected serialization primitive is an advisory lock or another distinct resource; it is ambiguous if the bucket row itself is the lock.

### 3.2 G467

G467 T1 describes:
Fence → auth/consent/entitlement → global provider/model/period resource → user quota reserve → stable request identity → ExternalOperation → project reservation event and bucket projection → commit.

G467 T2 describes the invocation-marker transaction and T3 describes evidence settlement. These phase descriptions do not establish that the same order is the lock acquisition order for every resource.

### 3.3 Required resolution

The next contract revision must label each action separately:
- `ACQUIRE`: obtains a lock or serialization right;
- `READ`: reads a row/version under the acquired boundary;
- `INSERT` / `UPDATE`: mutates a row;
- `APPEND`: adds an immutable accounting/audit event;
- `COMMIT`: releases transaction-held locks;
- `NETWORK`: provider or Telegram I/O outside DB transaction.

A single arrow chain must not mix these action types. A row inserted late may still require an earlier lock, and an advisory lock may serialize a bucket without being the bucket row itself.

## 4. Lifecycle and provider interleavings to prove

### Scenario A — revoke wins before invocation marker

1. AI request attempts to enter the authorization boundary.
2. Revoke acquires the Fence and advances lifecycle/version.
3. AI request must fail closed before creating a billable invocation marker.
4. No provider request is sent.
5. Any reservation release must be supported by durable proof that no invocation marker was committed.

Acceptance: after revoke commits, no new AI invocation can pass the same Fence/version boundary.

### Scenario B — invocation marker wins before revoke

1. AI dispatch acquires Fence and validates consent/version.
2. It commits a durable RUNNING invocation marker and required budget exposure.
3. Revoke begins after that commit.
4. Revoke blocks new dispatch but cannot erase the minimum evidence required to resolve the already-started operation.
5. Provider response, timeout or disconnect is reconciled as confirmed, no-effect-confirmed or UNKNOWN.
6. Evidence-only completion may settle the already-authorized operation but cannot restore consent, entitlement or answer delivery.

Acceptance: no committed invocation marker becomes indistinguishable from a never-started reservation after revoke/close.

### Scenario C — provider accepted request, client timed out

1. RUNNING marker is durable before network I/O.
2. Provider may have accepted/billed the request.
3. Client sees timeout with no authoritative usage/no-charge receipt.
4. Operation becomes UNKNOWN; project budget exposure remains reserved/unknown.
5. No blind retry or reservation release occurs.
6. Reconciliation may close the uncertainty only with evidence bound to the exact operation.

Acceptance: timeout is not treated as a no-charge result.

### Scenario D — concurrent duplicate settlement

1. Two workers receive evidence for the same operation.
2. Both attempt evidence completion.
3. Exactly one idempotent accounting settlement event is appended.
4. Bucket projection and operation transition agree with that event.
5. A repeated provider receipt or admin confirmation cannot double-charge the project ledger.

Acceptance: one logical operation produces at most one effective settlement event and one projection effect.

### Scenario E — account close versus evidence completion

1. Account close advances Fence and stops new work.
2. A previously RUNNING operation remains discoverable through purpose-limited operational evidence.
3. Close must not delete the only correlation evidence while provider outcome is unresolved.
4. Evidence completion does not recreate user profile or user quota state.
5. User-facing data deletion follows the approved D-05/O-113 retention policy.

Acceptance: user deletion and project accounting remain separate, with no silent indefinite retention.

### Scenario F — global budget contention across users

1. Two users reserve against the same provider/model/period/currency bucket.
2. Both contend on one canonical serialization resource.
3. The second reservation observes the first committed exposure.
4. Settled + reserved + unknown exposure cannot exceed the configured budget unless an explicitly approved overrun policy says otherwise.
5. User-specific quota changes do not bypass the project-wide bucket.

Acceptance: project budget is not derived solely from deletable per-user ai_usage rows.

## 5. SQLite and PostgreSQL are not interchangeable proofs

SQLite's current USER_DATA session starts a write transaction before capability composition. That physical transaction serialization is not a substitute for documenting the domain resource order.

PostgreSQL requires real adapters and independent-connection tests. A mocked connection or static DDL test cannot prove wait-for behavior, deadlock freedom, serialization or parity.

The test matrix must include:
- two independent PostgreSQL connections contending for the same project bucket;
- revoke/close racing with T1 and T2;
- T3 evidence completion racing with close;
- duplicate settlement from separate workers;
- rollback after every intermediate mutation;
- stale lease/fencing-token completion;
- lock timeout/deadlock retry policy that never reissues a provider call;
- proof that no network I/O occurs while a DB transaction remains open.

SQLite tests should prove the same logical outcomes within its actual transaction semantics, not pretend its locking model is PostgreSQL's.

## 6. Open owner/policy decisions

The following cannot be silently resolved by engineering:
- O203-06: user quota semantics, failed-call treatment, period anchor and delivery-failure policy.
- D-05 / O-113: lawful purpose, retained fields, user-linkage boundary, access roles and retention duration.
- Currency basis: exact currency and conversion evidence for project budget; G42's key includes currency_basis.
- Provider evidence: which provider receipt/usage fields are authoritative, including partial/missing usage and no-charge proof.
- Provider identity: stable pre-call identity, idempotency support and receipt correlation.
- Delivery policy: whether revoked users may receive an already-generated answer and how ambiguous Telegram send outcomes are handled.
- Overrun policy: treatment and alerting when actual provider charge exceeds reservation; do not falsify actual cost by capping it to the reserve.

## 7. Recommended next engineering artifact

Before source edits, prepare a compact resource wait-for graph with:
1. concrete source method for each acquisition;
2. exact table/row/index/advisory-lock identity;
3. lock mode and transaction boundary;
4. every nested call and whether it opens its own connection;
5. all reverse edges from lifecycle, admin reconciliation and recovery;
6. a cycle check and a proof that provider/Telegram network I/O occurs after commit.

Then reconcile G463/G467 and ask for approval of the resulting exact lock contract and implementation/test file scope.

## 8. Non-actions

- No source, test, SQL, schema or migration files changed.
- No tests, compile, CI/Actions or runtime checks executed.
- No database or Neon target accessed.
- No AI provider or Telegram API called.
- No merge, service restart or deployment performed.

Status: concurrency scenarios and documented order conflicts recorded; final lock order remains unresolved and unapproved.

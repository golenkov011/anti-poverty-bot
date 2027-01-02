# G129 — migration acceptance and failure-injection matrix (M2–M5)

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** PROPOSED TEST MATRIX / NOT EXECUTED / NO SOURCE OR SCHEMA CHANGES  
**Основание:** G112/G119/G120/G125/G127/G128; approved D-03 model C and A2/B3.

## 1. Purpose

G129 translates migration safeguards into observable acceptance criteria and failure-injection scenarios. Every case defines:
- precondition and injected failure;
- expected durable state;
- required operator evidence;
- stop/recovery behavior;
- SQLite/PostgreSQL parity expectation.

All tests below are proposals. No test code was added, no database was connected and no test was run.

## 2. Global test harness requirements

A future isolated test harness must provide:
- independent disposable SQLite and PostgreSQL databases with known schema versions;
- deterministic clock and stable migration IDs/checksums;
- seeded synthetic records only (never copied production financial data);
- explicit failure hooks before/after each transaction commit and batch checkpoint;
- crash/restart simulation;
- deterministic source/target row-count and digest calculation;
- operation audit capture with secrets and personal payloads excluded;
- exact test database identity and teardown evidence.

The harness must not use production BOT_TOKEN, production DATABASE_URL, real Telegram API or paid AI provider calls. External operations must be replaced with deterministic fakes. A passing fake test is not evidence that the external provider itself was contacted successfully.

## 3. Preflight acceptance matrix

| ID | Injected condition | Expected result | Required evidence | Stop rule |
|---|---|---|---|---|
| MIG-PRE-01 | owner approval absent | migration runner refuses to start | refusal reason references missing approval | no DB connection/write |
| MIG-PRE-02 | wrong branch/database identity | hard fail before mutation | expected vs actual non-secret target identifier | no migration |
| MIG-PRE-03 | schema version unknown or newer | fail closed | readiness report and version mismatch | no automatic downgrade |
| MIG-PRE-04 | backup absent | fail before mutation | backup precondition failure | no writes |
| MIG-PRE-05 | backup exists but restore rehearsal fails | fail before mutation | restore failure record | no writes |
| MIG-PRE-06 | source inventory incomplete | fail before mutation | unclassified table/row class list | no migration |
| MIG-PRE-07 | G34/D/legal decision pending | fail for dependent migration | exact blocking decision IDs | no dependent schema/data change |
| MIG-PRE-08 | artifact checksum differs | fail before migration | expected/actual checksum | no execution |
| MIG-PRE-09 | concurrent writes not quiesced and no change-capture proof | refuse copy/cutover | active-writer or protocol check evidence | no copy/cutover |
| MIG-PRE-10 | no accountable recovery operator | fail before migration | missing operator authority | no execution |

## 4. M2 — additive schema foundation

| ID | Failure injection | Expected invariant | Recovery evidence |
|---|---|---|---|
| M2-01 | crash before first DDL statement | schema unchanged | before/after schema checksum identical |
| M2-02 | crash after some additive DDL statements | migration marked partial/needs review; no runtime cutover | applied-step ledger and checksum |
| M2-03 | rerun same migration ID/checksum | idempotent no-op or resume from exact checkpoint | same resulting schema version; no duplicate objects |
| M2-04 | same migration ID with different checksum | hard conflict | immutable migration identity conflict |
| M2-05 | duplicate source keys before unique index | migration stops before index/cutover | duplicate key report, no data deletion |
| M2-06 | orphan rows before FK creation | migration stops; rows quarantined for review | exact orphan counts and key references |
| M2-07 | SQLite/PostgreSQL type/constraint mismatch | parity gate fails | normalized schema diff |
| M2-08 | readiness receipt missing/stale | application remains not-ready | readiness report, no silent auto-migrate |
| M2-09 | DDL succeeds but migration ledger commit fails | state becomes UNKNOWN/NEEDS_REVIEW | inspect exact schema and ledger; resume only with operator approval |
| M2-10 | attempt destructive DDL in additive phase | policy violation; runner refuses | blocked statement identifier |

Acceptance: additive DDL is repeatable, schema version/checksum is authoritative, no populated legacy table receives a new mandatory field without approved deterministic backfill or a versioned replacement table.

## 5. M3 — data classification and A2 archive

| ID | Failure injection | Expected invariant | Recovery evidence |
|---|---|---|---|
| M3-01 | legacy snapshot has no generation_id | classify A2-LEGACY | classification record; no inferred generation |
| M3-02 | snapshot generation ownership is ambiguous | quarantine | source key and reason; no backfill |
| M3-03 | duplicate source key | stop archive batch | duplicate report |
| M3-04 | crash before archive batch commit | no partial committed batch or exact checkpoint known | transaction outcome and last source key |
| M3-05 | crash after batch commit before checkpoint update | rerun detects target idempotency key and does not duplicate | source/target reconciliation |
| M3-06 | target count differs from source count | archive incomplete; preserve source | per-batch counts and digest mismatch |
| M3-07 | row digest differs | quarantine affected batch; preserve source | exact source/target key pair and digest |
| M3-08 | archive row appears in normal ProductRepository query | critical acceptance failure | query trace and test assertion |
| M3-09 | generic revoke/delete includes A2 archive | critical acceptance failure | deletion-set diff; no destructive test against live data |
| M3-10 | attempted source deletion before archive proof | runner refuses | missing archive verification evidence |
| M3-11 | purge_due_at absent because retention undecided | no purge eligibility | policy key/status remains pending |
| M3-12 | archive restore rehearsal fails | stop all source disposition | restore evidence and preserved source count |

Acceptance: each source snapshot maps to exactly one archive row; no generation_id is invented; archive is inaccessible through ordinary product reads and generic deletion.

## 6. M4 — B3 consent events and projection

| ID | Failure injection | Expected invariant | Recovery evidence |
|---|---|---|---|
| M4-01 | no explicit acceptance evidence | no accepted event synthesized | fail-closed classification |
| M4-02 | legacy mutable row only | current projection retained; history remains unknown | no fabricated historical sequence |
| M4-03 | wrong policy version | authorization denied | exact policy mismatch record |
| M4-04 | two concurrent events for one subject | unique monotonic subject_sequence | lock/sequence audit |
| M4-05 | crash between event insert and projection update | both commit or neither commit | transaction atomicity proof |
| M4-06 | event committed but projection stale (fault simulation) | readiness false; sensitive operation denied | event/projection reconciliation report |
| M4-07 | revoke commits while read authorization waits | no new read authorization after revoke fence | concurrency trace and final fence version |
| M4-08 | revoke races with Telegram answer delivery | delivery denied if not already authorized before revoke commit; already-authorized in-flight send may complete per D-03 | authorization timestamp/fence and send outcome |
| M4-09 | projection says accepted but event stream says revoked | fail closed | conflicting sequence report |
| M4-10 | event retention expired under approved policy | delete/anonymize according to policy; projection consistent | purge receipt and count/digest |
| M4-11 | event payload contains financial answers or free-form chat | validation rejects payload | schema/allowlist failure |
| M4-12 | legacy fallback returns consent=true after event-store failure | critical failure; fallback prohibited | call-path assertion |

Acceptance: event append and projection update are atomic; effective consent is exact-policy and sequence-based; D-03 fence blocks new authorizations after revoke commit.

## 7. M5 — PAYMENT vertical slice

| ID | Failure injection | Expected invariant | Recovery evidence |
|---|---|---|---|
| M5-01 | duplicate Telegram payment event | one durable event/entitlement effect | exact charge ID idempotency record |
| M5-02 | same user has two distinct subscription chains | chains remain separate | initial charge/chain identity comparison |
| M5-03 | missing or conflicting invoice payload | no entitlement activation | review state and exact mismatch |
| M5-04 | amount/currency mismatch | no entitlement activation | expected/actual amount and currency |
| M5-05 | delayed first payment event after intent expiry | only approved recovery path can process exact verified charge | payment event/recovery evidence |
| M5-06 | cancellation Telegram outcome unknown | operation UNKNOWN; no blind retry | exact charge reconciliation record |
| M5-07 | refund outcome unknown | refund remains pending/UNKNOWN | exact transaction history evidence |
| M5-08 | local DB commit fails after Telegram confirms cancellation | local sync pending; do not report fully synchronized success | Telegram confirmation + local reconciliation state |
| M5-09 | product cleanup attempts to delete payment ledger | critical policy failure | deletion table-set diff |
| M5-10 | payment record receives generation_id through adapter | contract failure | schema/API type assertion |
| M5-11 | payment success followed by product-plan creation | separate PRODUCT operation with fresh UserDataContext | two distinct operation IDs and transaction boundary |
| M5-12 | migration changes charge/chain identity | cutover refused | before/after unique identity set diff |

Acceptance: every payment and chain remains traceable by exact charge/payload/amount/currency; no generation ownership leaks into PAYMENT; unknown external outcomes are reconciled before retry.

## 8. Cross-stage restart and recovery matrix

| ID | Crash point | Required durable state | Permitted recovery |
|---|---|---|---|
| REC-01 | before migration starts | no mutation | restart after preflight |
| REC-02 | during additive DDL | exact partial-step ledger | resume same checksum or isolated restore |
| REC-03 | after A2 batch commit before checkpoint | idempotent target rows | reconcile and advance checkpoint |
| REC-04 | after B3 event/projection transaction | both durable or neither | replay only by stable event ID |
| REC-05 | during payment migration batch | exact PAYMENT identities preserved | resume from stable charge/chain cursor |
| REC-06 | migration ledger outcome uncertain | UNKNOWN/NEEDS_REVIEW | operator verifies schema and data evidence |
| REC-07 | application starts on unsupported schema | not-ready/fail-closed | authorized migration then readiness recheck |
| REC-08 | rollback would destroy already accepted external effects | rollback prohibited | forward recovery with exact evidence |

No recovery procedure may silently switch the live bot between old and new storage paths. Cutover requires an explicit release plan and a tested compatibility window.

## 9. SQLite/PostgreSQL parity requirements

Every contract case affecting data semantics must run against both engines using isolated test databases. Compare:
- nullability, unique keys, foreign keys and delete rules;
- integer kopecks and Decimal ratio representation;
- aware UTC timestamp validation and ordering;
- deterministic row selection and bounded pagination;
- transaction atomicity and rollback behavior;
- concurrent sequence allocation and owner locks;
- migration checksum/version and partial-failure recovery;
- exact count/digest reconciliation;
- idempotent retry behavior.

A test that passes only on SQLite is not sufficient to approve PostgreSQL migration. Differences in isolation level, lock semantics, DDL transaction support and conflict handling must be explicitly tested rather than assumed equivalent.

## 10. Operator authority and user-facing stop behavior

| Internal outcome | Operator action | User-facing behavior |
|---|---|---|
| PREPARED / not started | may cancel before external effect | do not claim migration/operation completed |
| RETRYABLE_FAILURE with proven no-effect | retry same migration step only under approved idempotency rules | explain temporary unavailability if relevant |
| UNKNOWN | freeze dependent cutover; inspect exact evidence | do not claim success or failure |
| NEEDS_REVIEW | restricted operator review; no automatic continuation | do not expose internal identifiers or financial payload |
| SUCCEEDED with all postconditions | advance approved phase | confirm only the exact completed action |

A migration incident must not expose raw financial records, charge IDs, database identifiers, tokens or secrets to ordinary bot users.

## 11. Proposed acceptance gates

- **G129-01** preflight rejects every missing approval, wrong target, missing backup and checksum mismatch.
- **G129-02** additive migration is idempotent and recoverable after partial DDL.
- **G129-03** A2 source/archive counts and digests reconcile exactly.
- **G129-04** A2 data is never generation-mapped heuristically or exposed in normal product reads.
- **G129-05** generic revoke/delete cannot erase A2 archive by accident.
- **G129-06** B3 events are never fabricated from mutable legacy projection.
- **G129-07** B3 event/projection update is atomic and sequence-safe.
- **G129-08** revoke fence denies all new authorizations after commit.
- **G129-09** PAYMENT charge/chain identities remain exact and generation-independent.
- **G129-10** AI mixed rows remain quarantined until D-05/D-02 approval.
- **G129-11** all UNKNOWN migration/external states stop blind retry and require evidence.
- **G129-12** SQLite/PostgreSQL parity and restart/failure tests pass.
- **G129-13** production cutover remains blocked until legal, security, payment and owner approvals plus explicit deployment approval.

These are proposed acceptance gates only. No test was added or executed.

## 12. Open dependencies

| Dependency | Current state |
|---|---|
| G34 lifecycle procedure | OWNER REVIEW PENDING |
| D-01/D-02/D-05/D-07/D-08 | PENDING |
| O-113 retention/legal register | PENDING |
| exact target DDL | NOT APPROVED |
| migration runner/source implementation | NOT APPROVED |
| backup/restore proof | NOT CHECKED |
| isolated test DB permission | NOT GRANTED by this document |
| runtime test gate | existing timing/approval restriction remains |
| production migration/deployment | NOT APPROVED |

## 13. Next documentation-only step

Prepare G130: an integrated release-readiness evidence ledger that ties every implementation work package, G54 caller row, migration phase, acceptance test and owner/legal decision to a single auditable status. Static documentation must remain visibly separate from code implementation, passing tests and production verification.

## 14. Execution record

- G129 derives proposed failure cases from G128 and the approved A2/B3/D-03 architecture scope.
- Test names and expected outcomes are design artifacts, not test results.
- No source code, schema, DB, backup, production data, Neon, Infrlo, Telegram API, external provider, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.

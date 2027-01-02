# G183 — AI Accounting Schema Integrity and Cross-Dialect Contract Review

**Status:** documentation-only static schema review  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-23  
**Source baseline:** `commercial_storage.py`, blob `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a`  
**Scope:** compare AI request/usage/reconciliation DDL with the state transitions in the storage functions. No live schema or database was inspected.

## 1. Executive result

The current AI accounting schema has useful primary-key identity boundaries:
- `ai_usage` is unique per `(user_id, period)`;
- `ai_requests` is unique per `request_id`;
- `ai_request_reconciliation_confirmations` is unique per `request_id`.

The application code performs exact status and rowcount validation before committing usage changes. However, the DDL itself does not enforce several invariants that the code relies on:
1. no foreign key connects a reconciliation confirmation to its AI request;
2. status columns are free-form text without CHECK constraints;
3. monetary/token/count columns lack non-negative CHECK constraints;
4. the schema does not enforce consistency between a terminal request status and its settlement fields;
5. the source initializer creates the confirmation table before the request table, so a future FK migration must deliberately handle creation/upgrade order and legacy rows.

These are schema hardening gaps, not evidence that current data is corrupt. Whether to add constraints, and how to handle existing rows, belongs in the approved migration plan; this document does not authorize DDL.

## 2. Source snapshot

| File | Blob SHA | Scope |
|---|---|---|
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | AI table DDL and state-transition functions |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` | connection and backend abstraction |
| `generation-g161-migration-inventory-dialect-and-recovery-plan.md` | documentation from G161 | broader migration inventory (not live schema evidence) |

## 3. Current DDL

The initializer defines:

### 3.1 `ai_usage`

- `user_id BIGINT NOT NULL`
- `period TEXT NOT NULL`
- `request_count BIGINT NOT NULL`
- `input_tokens BIGINT NOT NULL DEFAULT 0`
- `output_tokens BIGINT NOT NULL DEFAULT 0`
- `cost_kopecks BIGINT NOT NULL DEFAULT 0`
- primary key: `(user_id, period)`

No explicit CHECK constraints enforce non-negative counters/cost.

### 3.2 `ai_request_reconciliation_confirmations`

- `request_id TEXT PRIMARY KEY`
- `admin_id BIGINT NOT NULL`
- `created_at TEXT NOT NULL`
- `status TEXT NOT NULL DEFAULT 'pending'`
- nullable outcome, token counts and actual cost.

No foreign key to `ai_requests`; no status/outcome CHECK; no non-negative checks for numeric fields.

### 3.3 `ai_requests`

- `request_id TEXT PRIMARY KEY`
- `user_id BIGINT NOT NULL`
- `period TEXT NOT NULL`
- `reserve_kopecks BIGINT NOT NULL`
- `status TEXT NOT NULL`
- `created_at TEXT NOT NULL`
- nullable settlement timestamp and actual cost;
- token counts default to zero.

No explicit CHECK constraints for status, reserve, tokens or actual cost. No FK to `ai_usage`, which is reasonable to review separately because the aggregate row may be absent or have a lifecycle distinct from individual request rows.

## 4. Application state contract

The inspected functions use these effective values:

| Table | Application states / transitions |
|---|---|
| `ai_requests.status` | `reserved` → `settled` or `failed` |
| `ai_request_reconciliation_confirmations.status` | `pending` → `processing` → `completed`; stale processing may be reset to pending |
| `ai_request_reconciliation_confirmations.outcome` | `settled` or `failed` when processing |
| `ai_usage` counters | request count, token totals and reserved/actual cost aggregate |

The reconciliation function requires exact admin, status, outcome, token and cost equality. It removes the reservation and adds actual cost atomically, then closes the request and confirmation with conditional updates. Ordinary settlement similarly locks the request, updates the aggregate and then terminalizes the request.

The DDL currently allows values outside these application states if a future code path or operator SQL writes them directly.

## 5. Integrity gaps

| ID | Gap | Severity | Proposed schema/application closure |
|---|---|---|---|
| G183-F01 | Confirmation may exist without a corresponding request because there is no FK. | MEDIUM | Decide whether orphan confirmation is always invalid; if yes, add FK with safe creation/upgrade order and explicit deletion policy |
| G183-F02 | Request and confirmation statuses are unconstrained text. | MEDIUM | Add CHECK constraints or validated enum/domain in migration; ensure SQLite/Postgres semantics match |
| G183-F03 | Reserve, actual cost, token counts and usage counters can be negative at schema level. | HIGH for financial accounting integrity | Add non-negative checks after preflight confirms no invalid legacy rows |
| G183-F04 | Terminal request fields are not constrained as a coherent tuple. | MEDIUM | Define exact settled/failed field invariants and test them before adding compound CHECK constraints |
| G183-F05 | No database-level constraint ties confirmation outcome and status. | MEDIUM | Define legal tuples (pending/null, processing/settled-or-failed, completed/settled-or-failed) and encode if cross-dialect-safe |
| G183-F06 | Initializer order creates confirmation table before request table. | LOW | Reorder fresh schema creation or split migration after explicit versioned migration design |
| G183-F07 | No dedicated index beyond primary keys is declared for AI request status/created_at queue scans. | LOW/MEDIUM | Review operational query plans before adding indexes; do not add speculative indexes without workload evidence |

## 6. Cross-dialect migration cautions

- SQLite and PostgreSQL support CHECK constraints, but expression semantics and migration mechanics must be tested separately.
- SQLite table rebuilds may be required to add or change constraints; this must use the reviewed copy/validate/swap/recovery procedure from G128/G161.
- PostgreSQL can add constraints as NOT VALID and validate after preflight, but exact support and locking impact must be checked against the selected server version and migration strategy.
- Adding a foreign key requires confirming all existing confirmation rows have a matching request and choosing an intentional delete policy. Do not cascade-delete audit/reconciliation evidence without an approved retention decision.
- A foreign key to `ai_usage` is not recommended by this audit: the aggregate row is mutable and its lifecycle should not be conflated with individual request identity.
- No migration should be appended casually to `init_commercial_db()`; G128 already identified that initializer as a mixed DDL/backfill entry point.

## 7. Preflight and acceptance requirements

Before any DDL:
1. inspect the exact schema of both disposable SQLite and PostgreSQL test targets;
2. confirm their branch/DB identities and isolation from production;
3. count orphan confirmation rows;
4. count negative counters, reserves, token values and costs;
5. enumerate every distinct status/outcome value;
6. validate terminal request field combinations;
7. record duplicate/index metadata and query patterns;
8. define backup, migration receipt, checksum and rollback/recovery procedure.

Acceptance:
- AI-SCH-183-01: every confirmation references exactly one request if FK is approved;
- AI-SCH-183-02: no negative amount/token/count survives preflight;
- AI-SCH-183-03: only documented status/outcome values can be persisted;
- AI-SCH-183-04: failed/settled terminal tuples satisfy the approved invariants;
- AI-SCH-183-05: SQLite and PostgreSQL reject the same invalid writes;
- AI-SCH-183-06: migration is idempotent and recoverable;
- AI-SCH-183-07: request settlement, admin reconciliation and deletion/revoke behavior remain consistent;
- AI-SCH-183-08: queue query plans justify any new index.

## 8. Approval boundaries

No DDL or source changes are authorized. Schema changes require separate approval after:
- G34 and O-113 evidence/retention decisions;
- D-08 test database identity and permission decision;
- exact preflight and migration plan;
- D-05 AI lifecycle decision where relevant;
- explicit owner approval for the precise schema and test scope.

Existing G148 Option A, O150-01..08, D-03 model C, A2 and B3 approvals remain unchanged. This review does not imply any new decision.

## 9. Explicit non-actions

Documentation only. No source or tests changed; no compile or tests run; no SQL executed; no live schema inspected; no Neon/database branch accessed; no API called; no production, GitHub Actions, deployment, merge or PR workflow changed.

**Conclusion:** G183 identifies several AI accounting invariants enforced only by application code, not by the current DDL. These constraints should be evaluated during the approved migration design, after a read-only preflight of isolated test schemas; no database change should be attempted before that gate.

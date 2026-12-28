# G387 — dependency-ordered PostgreSQL 17 implementation and approval packet

Дата: 2026-12-28  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `406aa43e46a1640278fb94afc47d307a6b66f376` (G386)  
Тип работы: design-only packet; никаких изменений runtime, SQL, схемы или БД.

## 1. Цель и текущий verdict

G387 сводит уже принятые owner decisions G372–G374, G376 и G377-R3 с реальными blockers G371, G382–G386 в один порядок реализации.

**Verdict: PostgreSQL runtime не готов и backend switch запрещён.** Причины:
- все десять USER_DATA PostgreSQL adapters отсутствуют (G371);
- payment confirmation, payment intent, payment refund, subscription update и subscription cancellation service managers явно SQLite-only (G386);
- обычный startup выполняет DDL и backfill (G382/G386);
- остаются прямые SQL callsites, не проходящие через purpose-bound capabilities (G384/G385);
- exact target database/schema/roles/disposable branch/backup-recovery не выбраны и не одобрены (G378/G381);
- G373 session/factory реализован как отдельный injected seam, но не интегрирован в единый PostgreSQL capability builder и production manager.

G387 не расширяет ранее выданные разрешения.

## 2. Зафиксированные решения и артефакты

| Решение / пакет | Что уже утверждено или реализовано | Чего это НЕ разрешает |
|---|---|---|
| G372 O372A-01..08 | типы, fence invariants, blocked bootstrap candidates, explicit consent grant, FK/index/migration principles | DDL authoring beyond approved slices, target access, execution, adapters, runtime switch |
| G373 | PostgreSQL 17 psycopg transaction session/factory; source-only + fake-driver tests authorized | Neon/DB connection, production manager integration, schema/role changes |
| G374 | source-only DDL for `user_authorization_fences`, static structural tests | SQL execution, seed, target inspection |
| G375 | migration ledger/runner/recovery design | runner implementation or execution |
| G376 | source-only ledger DDL, manifest and exact G374 checksum/key/version; owner confirmation recorded | ledger bootstrap, migration runner, execution |
| G377-R1/R2 | fingerprint contract and exact two-object inventory | target inspection; unresolved schema/role grants |
| G377-R3 | PostgreSQL 17 selected as major version | exact instance, database, schema, role names or disposable target |
| G378/G381 | namespace and role separation/security readiness contracts | actual role creation, grants or catalog inspection |

G374 and G376 artifacts are immutable migration candidates. Do not edit them in place. A change to their bytes requires a new migration artifact/version and a separately reviewed manifest update.

## 3. Dependency graph

```text
Owner target + recovery approval
        |
        v
Exact PG17 disposable target identity
        |
        v
Schema/role namespace and least-privilege model
        |
        v
Migration ledger + runner + readiness/fingerprint/security checks
        |
        v
G373 session/factory integration into one transaction manager
        |
        v
Authorization Fence adapter
        |
        +-----------------------------+
        |                             |
        v                             v
10 USER_DATA capability adapters   Payment capability family
        |                             |
        v                             v
USER_DATA parity tests             Payment inbox/intent/settlement/refund
        |                             |
        +--------------+--------------+
                       |
                       v
Subscription update/cancellation adapters
                       |
                       v
AI usage + reminder/housekeeping callsite migration
                       |
                       v
Startup DDL removal + runtime/readiness separation
                       |
                       v
PostgreSQL 17 integration + failure-injection suite
                       |
                       v
Production security/readiness review
                       |
                       v
Separate production switch/deploy approval
```

Dependency note: payment and USER_DATA may be developed as separate slices after the shared session/fence contract, but neither may be activated until its complete adapter set and integration tests pass. No partial PostgreSQL backend is to be exposed through `STORAGE_BACKEND=postgres`.

## 4. Implementation work packages

### WP-0 — owner target and recovery decision (BLOCKED; owner approval required)

Before any Neon catalog inspection or DB connection, the owner must explicitly approve:
- provider and exact Neon project/branch identifier;
- exact database name;
- exact schema name;
- exact PG17 target major (already decided) and server compatibility;
- role names and intended login/NOLOGIN status;
- disposable target confirmation and proof it contains no production/user data;
- endpoint/TLS identity verification method (do not place credentials in docs or chat);
- snapshot/backup and recovery/cleanup plan;
- who may assume schema owner during migrations;
- whether operator reconciliation and reminder worker will run as separate processes/credentials.

The candidate branch `antibednost-test-2026-12-21` is not approved merely because it exists. No inspection or connection is authorized by G387.

### WP-1 — migration runner and read-only readiness (NEW APPROVAL REQUIRED)

Build only after WP-0 target/namespace decisions.

Required properties:
- immutable migration artifact registry and exact raw-byte SHA-256;
- predecessor/resulting schema version checks;
- migration ledger and DDL receipt committed atomically;
- transaction-scoped advisory lock;
- unknown commit reconciliation without replaying unsafe DDL;
- read-only startup readiness;
- exact structural fingerprint and role-security checks;
- target identity mismatch is fail-closed;
- no auto-seed of legacy consent; version-zero fence remains blocked;
- manual migration invocation only; normal bot startup never executes DDL/backfill.

G374/G376 SQL artifacts may be included only if their bytes match their manifest. The G376 ledger does not cover the full application schema; additional migration inventory is still required.

### WP-2 — integrate G373 PostgreSQL session/factory (NEW APPROVAL REQUIRED)

Use the existing G373 implementation as the foundation, not a second connection abstraction.

Required:
- one psycopg 3 connection per UoW;
- one transaction lifecycle and one connection across all capabilities in the composed UoW;
- correct READ ONLY vs READ WRITE mode;
- capability construction constrained by transaction purpose;
- fence-first lock ordering and PostgreSQL `SELECT ... FOR UPDATE`;
- commit-unknown semantics, no blind commit retry;
- rollback/close exactly once and sanitized driver errors;
- injected test connection factory; no environment-based implicit switch.

The current five service-local `_manager()` factories are SQLite-only. Replace their manager selection only after the PostgreSQL manager and adapters are complete. Preserve SQLite behavior and explicit fail-closed selection.

### WP-3 — Authorization Fence adapter (first PostgreSQL capability slice)

Implement the PostgreSQL adapter for G374 `user_authorization_fences`:
- exact version/reason/dispatch_blocked invariants;
- same-user row lock before consent or user-data operations;
- no auto-restore of consent;
- no unverified bootstrap transition;
- all reads/writes through the transaction session;
- affected-row checks and idempotency.

Tests:
- missing row / version zero blocked;
- blocked fence rejects protected operation;
- consent grant/revoke transitions;
- same-user concurrent transaction lock behavior;
- rollback on downstream failure;
- target mismatch and malformed state fail closed.

### WP-4 — USER_DATA PostgreSQL capability adapters (ten capabilities; G371)

Implement all ten adapters identified by G371 against the approved G372 schema mapping. Do not mechanically port SQLite SQL or replace `?` with `%s`.

For every adapter:
- same connection and transaction as Authorization Fence;
- fence-first lock order;
- explicit ownership and user ID predicates;
- affected-row checks;
- exact idempotency and rollback behavior;
- no external provider/Telegram call inside DB transaction;
- purpose-bound capability exposure only.

Acceptance requires parity for:
- privacy consent lifecycle;
- paid follow-up snapshot and mutations;
- AI consent/authorization gate;
- diagnostic progress;
- paid task carry-forward;
- premium plan creation proof;
- reminder settings;
- expense breakdown;
- financial history;
- diagnostic finalization.

The exact ten adapter names/contracts remain those inventoried in G371/G372 and source contracts. No new capability should be invented to bypass the existing contracts.

### WP-5 — payment capability family (separate adapter set)

After shared session/fence:
1. payment inbox event recording/review;
2. payment intent reserve/start/checkout claim/finalize;
3. payment settlement and premium plan activation;
4. ExternalOperation repository and audit/identity aliases;
5. refund reserve/claim/RUNNING/finalize/UNKNOWN/NEEDS_REVIEW;
6. payment authorization fence and per-user lock semantics.

Preserve previously approved invariants:
- no raw Telegram charge IDs in fingerprints;
- HMAC identity aliases and workflow IDs;
- exact positive provider evidence only;
- no entitlement grant from ambiguous or merely received events;
- no fake operation adoption for legacy `refund_pending`;
- provider calls outside DB transactions;
- unknown commit/provider outcome is never blindly retried.

### WP-6 — subscription update and cancellation adapters

Implement:
- durable Telegram subscription update inbox/receipt;
- exact update application under fence;
- subscription cancellation operation lifecycle;
- causal evidence requirement for canceled event;
- stale RUNNING and malformed lease fail-closed;
- no repeated provider action after uncertain outcome.

The canceled update without proof that our own cancellation request caused it remains NEEDS_REVIEW per approved WP-B4.1/F/C decision.

### WP-7 — AI usage and reminder direct-SQL migration

AI:
- replace `_finish_ai_request` direct SQL with one purpose-bound AI usage capability;
- preserve atomic UPDATE of `ai_usage` and `ai_requests`;
- preserve `FOR UPDATE`, reservation exactness, affected-row checks and rollback.

Reminders:
- move direct candidate/recheck/advance SQL into narrow worker capabilities;
- separate user-facing UOW reads from worker housekeeping;
- durable claim/lease remains a separate schema decision; do not add lease columns without approval.

Operator reconciliation:
- isolate payment/AI/subscription review operations from normal user-facing runtime permissions;
- if separate process/credential is chosen, ensure it does not start another Telegram polling consumer.

### WP-8 — remove DDL from ordinary startup

Only after a working migration/bootstrap and readiness path exists:
- `main.py` startup must not call mutating `init_db()` or `init_commercial_db()`;
- normal startup performs read-only target/schema/manifest/security readiness;
- migration/bootstrap runs as an explicit one-shot operation with separate credential;
- backfills are separately inventoried, bounded, restart-safe and audited;
- no runtime schema ownership or CREATE/ALTER privileges.

### WP-9 — PostgreSQL 17 integration and release gates

Run only against the exact approved disposable PG17 target:
- full migration apply and fingerprint verification;
- role ownership/effective privileges/default grants/PUBLIC ACL checks;
- USER_DATA capability parity;
- payment inbox/intent/settlement/refund and duplicate event tests;
- subscription update/cancellation and late event tests;
- AI reservation/settlement/failure tests;
- transaction rollback and commit-unknown failure injection;
- concurrent same-user and cross-user lock tests;
- reminder worker semantics;
- restart/readiness and schema mismatch tests;
- backup restore and cleanup proof.

Afterward a separate production review must cover data localization/retention, backup, access control, payment enablement, legal documents and operational runbook. Passing disposable integration tests does not authorize production switch or sales.

## 5. Explicitly prohibited shortcuts

- Do not set `STORAGE_BACKEND=postgres` in production or Infrlo before all WP-3..WP-9 gates.
- Do not grant the bot runtime schema owner/DDL rights to keep startup working.
- Do not execute G374/G376 SQL on a guessed Neon branch.
- Do not use the test branch candidate without explicit target approval.
- Do not seed consent or unblocked fence rows from legacy data.
- Do not create a broad generic repository/capability that combines USER_DATA, payment and operator permissions.
- Do not bypass missing PostgreSQL adapters with direct SQL.
- Do not enable payments, merge, open PR or deploy as part of this design packet.
- Do not run GitHub Actions before 2027-01-01 while the Actions quota is exhausted.

## 6. Owner approval gates

| Gate | Decision needed | Current state |
|---|---|---|
| A — exact target | exact Neon project/branch/database/schema | NOT APPROVED |
| B — disposable/recovery | disposable data proof, backup/snapshot, recovery/cleanup | NOT APPROVED |
| C — roles | exact role names, ownership, membership, privileges | NOT APPROVED |
| D — runner | source implementation of migration runner/readiness | NOT APPROVED |
| E — adapters | PostgreSQL Authorization Fence, USER_DATA, payment, subscription, AI adapters | NOT APPROVED |
| F — integration | tests against exact disposable PG17 target | NOT APPROVED |
| G — runtime switch | config/backend activation and deployment | NOT APPROVED |
| H — production | production migration, data movement, grants, sales/payment enablement | NOT APPROVED |

Previously approved G373/G374/G376 source artifacts remain complete within their narrow scopes; this table does not revoke them.

## 7. Immediate next safe slice

Before asking for target approval, a useful source-only step is G388: produce an adapter-by-adapter parity checklist by matching:
- the ten USER_DATA contracts;
- SQLite adapter implementations;
- PostgreSQL schema fields and locks;
- existing test coverage;
- missing test cases.

G388 must remain documentation-only. It can expose exact implementation gaps without touching Neon or generating executable SQL. After G388, the first meaningful owner decision is WP-0 exact target and recovery approval.

## 8. Verification and limitations

- G387 is a planning/design document only.
- No code, tests, SQL, DDL, migrations, grants, database or Neon resources were changed.
- No tests or GitHub Actions were run.
- No exact database/schema/role target was inspected.
- No production configuration, merge, PR or deployment was changed.

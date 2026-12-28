# G397 — PostgreSQL 17 owner target and security decision packet

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G378, G381, G382, G383, G395 and G396
Scope: owner decision packet only; no target selection, credentials, database access, catalog inspection, SQL execution or infrastructure changes.

## 1. Purpose and status

G397 converts the unresolved prerequisites from G378/G381/G382/G383/G396 into explicit owner decisions. It is intended to prevent an accidental move from source-level design into an unapproved database operation.

**Status: DECISION_PACKET_ONLY — NO OWNER DECISIONS RECORDED — NOT AUTHORIZED FOR DATABASE ACCESS OR EXECUTION.**

This packet does not choose Neon, a branch, database, schema, role names or a production target on the owner's behalf. It does not authorize creation of a database, branch, role or credential.

## 2. Why a target decision is required

The source artifacts now describe:
- PostgreSQL major version 17;
- immutable G374 Authorization Fence, G376 migration ledger and G395 ExternalOperation schema artifacts;
- G396 structural fingerprint v2 scope and catalog-golden-value requirements;
- G381 role, membership, ownership, effective-privilege and PUBLIC/default-ACL security requirements.

But a PostgreSQL major version is not a target identity. A safe inspection or integration test still requires an exact provider/instance, database, schema, role set and recovery procedure.

G382 also identified a concrete startup conflict: normal application startup currently invokes `init_db()` and `init_commercial_db()` before Telegram client creation. Those routines can issue CREATE/ALTER/INDEX and compatibility backfill statements. Granting broad DDL or ownership privileges to the bot runtime to make this startup succeed would violate G378/G381's least-privilege boundary. This conflict must be resolved in source architecture before production runtime can use a restricted PostgreSQL role.

G383 is a first-pass inventory, not a complete per-column privilege manifest. No GRANT statements can be derived safely from it alone.

## 3. Owner decisions required

No value below is selected by this document.

### O397-01 — Test target provider and isolation

Choose one:
- A. A separately provisioned disposable PostgreSQL 17 instance/database used only for schema golden capture and integration tests.
- B. An existing isolated test resource, but only after its exact identity, ownership, contents, backup and reset/recovery properties are verified and explicitly approved.
- C. Defer PostgreSQL target work; continue source-only inventory and design.

Recommendation: A is the clearest isolation boundary. B is acceptable only if it can be proven disposable and does not contain production or irreplaceable data. Do not use the production branch/database as a golden-fixture or migration test target.

Owner selection: **UNDECIDED**.

### O397-02 — Exact provider and instance identity

If O397-01 selects A or B, record:
- provider and project/workspace;
- immutable instance/branch identifier (not just a display name);
- PostgreSQL database name;
- PostgreSQL server major/minor;
- region;
- connection endpoint identity, without recording credentials or connection strings in this document;
- whether the resource is dedicated to this project and disposable.

Owner selection: **UNDECIDED**.

### O397-03 — Schema namespace

Choose:
- A. A dedicated, non-public schema with a fixed approved name and transaction-local, explicitly qualified namespace handling;
- B. `public`, only if a separate review proves ownership, search_path, object resolution and provider defaults safe.

Recommendation: A. G378's namespace contract and G382's hard-coded `public` assumptions mean neither option can be treated as already implemented. Selecting a name does not authorize changing application SQL or executing DDL.

Owner selection: **UNDECIDED**.

### O397-04 — Role names and role ownership

Approve exact names for four separate logical identities:
1. NOLOGIN schema/object owner;
2. restricted migration executor;
3. application runtime;
4. out-of-band recovery administrator.

Required separation:
- runtime must not own schema objects or have a transitive membership/SET ROLE path to privileged roles;
- migration executor must not inherit owner privileges; the approved owner membership edge, if used, must satisfy G381's PostgreSQL 17 SET/INHERIT/ADMIN requirements;
- recovery identity must not be present in worker environment variables or routine automation;
- no shared runtime/migration credentials.

Owner selection: **UNDECIDED**.

### O397-05 — Backup, restore and cleanup

Before any disposable target is inspected or changed, approve:
- snapshot/backup method and timestamp;
- evidence that restore is available and who can perform it;
- restore verification procedure;
- disposable-target reset or deletion procedure;
- retention and cleanup responsibility;
- explicit confirmation that no production/user data is present.

Recommendation: do not begin schema bootstrap or migration testing until restore capability is verified, not merely assumed.

Owner selection: **UNDECIDED**.

### O397-06 — Permission to perform read-only catalog inspection

Choose:
- A. Permit only read-only PostgreSQL 17 catalog inspection of the exact approved disposable target, with no DDL/DML, role/grant changes, seed, or migration.
- B. Defer catalog inspection and continue source-only work.

If A is selected, the approval must name the exact target from O397-02 and the permitted inspection identity. A generic approval to "check Neon" is not sufficient.

Owner selection: **UNDECIDED**.

### O397-07 — Scope of the next implementation authorization

These are separate future approvals, not implied by O397:
- G398: source-only completion of runtime SQL/call-site and per-table/per-column privilege inventory;
- G399: read-only structural/security catalog collector and fake-driver tests;
- G400: disposable PostgreSQL 17 golden-fixture capture and integration tests;
- later: migration runner, schema bootstrap, PostgreSQL adapters, production configuration and activation.

Recommendation: continue with G398 source-only work while target decisions remain open. Do not combine source inventory approval with database inspection or execution approval.

Owner selection: **UNDECIDED**.

## 4. Decision dependency order

1. O397-01 selects the isolation approach.
2. O397-02 identifies the exact disposable target.
3. O397-03 selects the namespace procedure and schema name.
4. O397-04 selects role identities and separation.
5. O397-05 proves backup/restore/cleanup.
6. O397-06 separately authorizes read-only inspection, if desired.
7. G398 completes the source-derived permission inventory; the final privilege manifest still requires owner review.
8. G399/G400 can be scoped only after their target and implementation gates are satisfied.

A decision at one step does not imply approval of later steps.

## 5. Non-negotiable safety invariants

- No production database is a disposable test target.
- No target is inferred from a project name, branch label or prior conversation.
- No credentials, connection strings, passwords or secret values are written into Git.
- No automatic startup DDL is granted to the application runtime as a shortcut.
- No broad `ALL PRIVILEGES`, schema-wide future grants or blanket table grants.
- No automatic migration, ledger bootstrap, fence seeding or payment enablement.
- No live data is copied into test fixtures.
- No structural match is reported without the PostgreSQL 17 golden fixture required by G396.
- No security match is reported without the complete target-specific role/membership/ownership/ACL evidence required by G381.
- Structural and security readiness do not alone authorize production activation.

## 6. Relationship to the business plan

The 20 December 2026 business plan sets data preservation and diagnostic correctness ahead of commercialization. It also records that payment infrastructure, legal documentation, pilot demand and operational readiness were not yet confirmed at that date.

G397 supports that sequence: it reduces the risk of unsafe database work but does not increase runtime or payment readiness by itself. PostgreSQL design progress must not be presented as a completed migration, tested production database or permission to accept customer payments.

The project deadline for commercial payment acceptance remains a separate business constraint. This packet does not claim that PostgreSQL migration is a prerequisite that can safely be rushed or bypassed to meet that date.

## 7. Explicit non-actions

This generation performs no:
- Neon or PostgreSQL API call, connection or catalog inspection;
- database, branch, schema or role creation;
- credential creation, retrieval or rotation;
- backup, restore or data copy;
- DDL/DML, migration, ledger bootstrap or fence seed;
- grant, ownership or database setting change;
- runtime code change, PostgreSQL adapter or migration runner implementation;
- test execution or GitHub Actions run;
- production configuration change, payment enablement, merge, PR or deployment.

## 8. Next source-only step

Proceed with G398: complete the repository-source inventory of direct SQL call sites, active and compatibility callers, table/column/action requirements, transaction and locking semantics, and startup initialization dependencies. Produce a proposed least-privilege permission manifest for owner review, without GRANT SQL or database access.


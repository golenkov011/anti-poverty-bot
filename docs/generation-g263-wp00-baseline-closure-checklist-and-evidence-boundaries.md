# G263 — WP-00 Baseline Closure Checklist and Evidence Boundaries

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only execution checklist; no implementation authorization.

## 1. Purpose

G263 turns WP-00 in G262 into a finite evidence checklist. Its goal is to prevent implementation from starting against a stale caller map or an assumed lock order. It does not execute validators, change manifests, edit source/tests, or authorize schema/database work.

## 2. Governing decisions and limits

Preserve the approved architecture:
- O150-01..08 and O203-01..06 remain approved at their recorded scope.
- O246-01..05 are approved: separate per-user UserAuthorizationFence, one generic ExternalOperation per provider effect, one canonical lease/fencing authority, atomic authorization plus RUNNING marker before network I/O, and close/revoke precedence determined by the committed fence/marker order.
- G34-O1..O5 remain OPEN. G262 records them as owner gates; G263 does not infer approval from «Продолжай».
- Detailed O203-06 quota semantics remain OPEN.
- The final global lock order remains NOT PROVEN.

G170's earlier payment-first candidate order is superseded as a normative proposal by O246's fence-first architecture. This does not prove a complete replacement order.

## 3. WP-00 closure checklist

### WP00-01 — Exact branch and source fingerprint
Before any implementation packet is finalized:
- resolve the exact branch HEAD and record its commit SHA;
- fetch each participating source file from that exact branch;
- record blob SHA, file path and reviewed scope;
- invalidate any previous caller/source map whose fingerprint differs;
- keep the reviewed baseline immutable for the resulting packet.

Known current static baseline from G259/G257 includes:
- commercial.py: 7b5fdc0f84917926f5acb73321ba3a35fba60907
- commercial_storage.py: 9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17
- bot.py: e1e035661546697cdfb589c70104fbf21d64ebe9
- main.py: 64856fc238d3542f00304d78e63886ea6d90741c
- storage.py: c09a051b452123071991cea517d53b124185d91b
- ai_assistant.py: 09dde00bc9ecdabc917d8b17958996670fce72e0
- reminder_repository.py: f32e4bdf562262ff705390bd94c5e53ce21717ab
- external_operation_repository.py: 867adee80fe546f68f925e91ed4a977c47937eb0
- external_operation_coordinator.py: faa62ff875b5e3e972dd9346408c81e161e06ba3
- transaction_uow.py: 17bc1a32b33e597d9d50897866a68a82e83bed50
- generation_repository.py: 65d1228e717fc8f022f6c6a636aa6e601a45f9fc
- product_repository.py: e920f15e05565db017fa421f4a31a6594662b4b2

These are the fingerprints recorded in the bounded G259/G257 review, not a guarantee that branch HEAD has not since advanced. Re-fetch before relying on them.

### WP00-02 — AST caller manifest validation
Known facts:
- docs/generation-callsite-manifest.json is a historical manifest with 140 rows / 156 direct calls.
- Its commercial.py fingerprint is stale relative to the reviewed branch baseline.
- tools/generation_callsite_manifest.py is an AST-based validator for direct imported storage calls; it does not prove transaction or lock correctness.
- The validator command documented in G244 is:
  `python tools/generation_callsite_manifest.py --root . --manifest docs/generation-callsite-manifest.json`
- The validator has not been executed against an exact local checkout of this branch.

Required handling:
1. Obtain/establish an exact branch checkout in an approved environment.
2. Run only the read-only validator, if separately authorized/available.
3. If it reports differences, stop and preserve the output.
4. Do not regenerate the manifest, G54 or G132 without separate approval.
5. Do not interpret a clean AST result as proof of dynamic dispatch, transaction ownership, lock order or provider safety.

### WP00-03 — Close bounded caller gaps
The following items remain explicit closure tasks, not proven absences:
- diagnostic snapshot writer record_financial_snapshot: find and classify all runtime callers;
- storage.py complete_diagnostic: bounded route scan found no caller, but repository-wide proof is still required;
- legacy AI quota/accounting APIs: G212 is bounded; perform full-repository caller closure before any deprecation/removal;
- task carry-forward and task-reminder writers: preserve the verified same-transaction insert, then prove two-session uniqueness and no orphan reminder;
- startup initializers/backfills: distinguish startup-only DDL/backfill from request-time writes;
- any dynamic imports, aliases, callbacks or indirect repository dispatch not captured by the direct-call AST validator.

For each item record: exact caller, source fingerprint, owning transaction, rows/tables written, lock resources, authorization-fence requirement, provider boundary (if any), and current test evidence.

### WP00-04 — Resource/wait-for graph
The graph must include, at minimum:
- UserAuthorizationFence row/version;
- G34 lifecycle/generation row and step/ledger rows;
- payment_user_locks and payment/intent/subscription/chain rows;
- AI request, reconciliation confirmation, usage and advisory period lock;
- task/action-plan/reminder parent and occurrence/revision rows;
- ExternalOperation identity aliases, operation row, lease/fence and audit/outbox;
- unique-index conflict resources;
- every transaction begin/commit/rollback boundary;
- provider calls that occur between durable transactions.

The graph must mark every edge as source-confirmed, candidate, or unproven. No final global order may be stated until reverse paths and two-session PostgreSQL behavior are checked.

## 4. Evidence already established vs not established

Established by bounded static review:
- Current runtime has legacy storage functions that own their own transactions; they cannot be nested inside a composed UoW without refactoring to connection-accepting operations.
- Several domain-local transactions are already atomic and should be preserved during migration.
- Account deletion, AI revoke/dispatch, payment provider effects and reminder delivery have cross-context gaps described in G258-G261.
- No concrete shared UserAuthorizationFence/operational UoW runtime implementation was found in the reviewed source surface.

Not established:
- repository-wide caller completeness;
- validator result on exact branch checkout;
- live database schema/index state;
- PostgreSQL lock/wait behavior or SQLite/PostgreSQL parity for the proposed composition;
- concrete adapter correctness, crash recovery or provider reconciliation;
- production topology and single-worker guarantees.

## 5. Stop conditions

Stop before implementation if any of the following occurs:
- source fingerprint changes after the packet baseline is frozen;
- caller maps disagree with AST validator output;
- a writer has no identified transaction owner or lock resource;
- a reverse lock path appears;
- a provider effect lacks a stable ExternalOperation identity or durable RUNNING marker;
- the proposed UoW would call a legacy helper that opens or commits its own connection;
- owner/legal/schema decisions required by the work package remain open.

A stop is a safety result, not a failed task. Record the evidence and prepare a narrow decision/permission packet instead of guessing.

## 6. Next safe sequence

1. Re-fetch exact branch HEAD and participating source fingerprints.
2. Complete the bounded caller-gap register above using read-only inspection.
3. Prepare the validator execution request/run conditions without executing it under the current permission boundary.
4. Produce a consolidated resource graph with proven/unproven edges.
5. Only then prepare exact source, test-authoring, test-execution, schema and isolated-DB permission packets as separate requests.

## 7. Permission boundary and non-actions

G263 is documentation-only:
- no source or test files changed or authored;
- no validator, compile or tests executed;
- no manifest/G54/G132 regeneration;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API calls;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.

G34-O1..O5, D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10, O-113-01..10, R241-D01..D07 and detailed O203-06 remain open. No new implementation permission is created by this document.

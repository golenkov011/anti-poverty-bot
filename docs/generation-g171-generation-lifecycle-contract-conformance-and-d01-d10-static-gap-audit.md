# G171 — generation lifecycle contract conformance and D-01–D-10 static gap audit

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: read-only static audit; documentation only; no implementation authorized.

## 1. Scope and source snapshot

Inspected exact files on the working branch:
- `generation_models.py` — blob SHA `d81ae490e2e7f8b9386bd45042cf7b33520f96e4`
- `generation_repository.py` — blob SHA `65d1228e717fc8f022f6c6a636aa6e601a45f9fc`
- `legacy_generation_migration.py` — blob SHA `2fbf1973650972139602431ffaf0f45203da4277`
- `docs/generation-g34-lifecycle-state-machine-and-procedure-registry.md`
- `docs/generation-g71-owner-decision-packet-d01-d10.md`
- G168 and G169 crosswalk/audit documents.

This is source and contract comparison only. No tests, compile, DB, migration, Telegram, GitHub Actions, production, deployment, merge or PR workflow action was performed.

## 2. Executive result

The current generation source is a useful pure-domain foundation, but it is not a conforming implementation of the G34 lifecycle proposal and must not be treated as one.

Present:
- generation identity/context and state value types;
- a limited generation state transition validator;
- deterministic fingerprint helper;
- immutable generation and operation record DTOs;
- repository/UoW Protocols with CAS method signatures;
- conservative pure legacy row classification.

Missing:
- canonical G34 aggregate state/procedure vocabulary;
- immutable versioned procedure definitions and step dependency graph;
- persisted operation step, audit and lifecycle notification record contracts;
- step transition/skip validation and next-ready-step selection;
- explicit lifecycle close-fence and deletion-ledger receipt contract;
- concrete SQLite/PostgreSQL adapters and transaction manager;
- lifecycle worker/application orchestration;
- G34 integration with ExternalOperation for the account-delete Telegram step.

Therefore G34 remains a proposal and the existing /revoke_privacy and /delete_me handlers remain legacy direct flows, as established by G169.

## 3. Exact source-to-G34 conformance gaps

### G171-F01 — lifecycle status vocabulary is not frozen against G34 (HIGH)

Current `generation_models.py` defines:
- GenerationState: OPENING, ACTIVE, CLOSING, CLOSED, REPLAY_REQUIRED.
- GenerationOperationStatus: PREPARED, CLOSING, LEDGER_PENDING, APPLIED, COMPLETED, NEEDS_REVIEW.

G34 proposes a coordinator aggregate vocabulary:
- requested, closing, external_pending, ledger_pending, cleanup_pending, needs_review, completed, failed_terminal;
- no-ledger shortcut forbidden for privacy_revoke/account_delete v1;
- no aggregate failed_retryable; safe retry belongs to exact step state.

The source enum is not the G34 vocabulary. It omits several phases, includes APPLIED without an approved migration/meaning, and has no explicit terminal failed_terminal. Do not silently map statuses or extend enums before G34-O1/O2 and the exact D dependencies are approved.

### G171-F02 — no versioned procedure/step domain (HIGH)

Current source has no:
- GenerationProcedureDefinition;
- GenerationStepDefinition;
- immutable procedure registry keyed by procedure_id + procedure_version;
- GenerationOperationStepRecord;
- step status enum and transition validator;
- allowed skip-reason registry;
- dependency graph or bounded next-ready-step calculation.

G34 requires immutable privacy_revoke.v1 and account_delete.v1 graphs. Recovery must use the exact procedure_version stored on the operation, never the latest registry by default.

### G171-F03 — operation record is materially incomplete for G34 (HIGH)

Current GenerationOperationRecord fields:
- operation_id, user_id, generation_id, operation, status, fingerprint, created_at, updated_at, completed_at.

G34/G31/G32 require additional contract elements, including procedure identity/version, aggregate row_version/CAS, current-step projection, exact close reason/authorization context, and linkage to step records. Some fields may belong in separate records rather than this DTO; the current source does not settle that composition.

The current record also has no row_version, while GenerationRecord does. A concurrent operation status transition therefore has no explicit operation-level expected-version field in the DTO contract.

### G171-F04 — audit and lifecycle notification contracts absent (HIGH)

GenerationRepository UoW has no methods/types for:
- append-only lifecycle audit event in the same transaction as aggregate/step transition;
- generation_notification_outbox insert/claim/lease/fence/complete;
- atomic finalization of CLOSED + COMPLETED + notification intent;
- bounded notification reconciliation state.

G34 explicitly makes notification delivery separate from lifecycle completion and forbids notification retry from rerunning cancellation, ledger append or cleanup.

### G171-F05 — ledger receipt is represented only as an exception, not an evidence contract (HIGH)

GenerationLedgerUnavailable exists, but the inspected source has no typed:
- deterministic deletion event identity;
- external ledger append result;
- exact receipt subject/generation/sequence/integrity verifier evidence;
- ledger sequence/checkpoint;
- receipt-to-operation binding.

G34 requires append_deletion_event followed by verify_ledger_receipt before cleanup. For privacy_revoke.v1 and account_delete.v1, cleanup cannot proceed through a no-ledger shortcut.

### G171-F06 — repository Protocol is incomplete and has no adapter (HIGH)

Current GenerationUnitOfWork includes generation and operation basics, but no step/audit/ledger/notification/cleanup methods. GenerationRepository is only a Protocol. No concrete SQLite or PostgreSQL implementation was found in the inspected root source inventory.

The Protocol describes commit on clean context-manager exit and rollback on exception, but no concrete implementation currently demonstrates these semantics or cross-context lock ordering.

### G171-F07 — fingerprint helper does not enforce a field allowlist (MEDIUM)

build_operation_fingerprint accepts any caller-supplied scalar string/int/bool/None mapping. Its docstring warns callers not to include financial answers, prompts, charge IDs or tokens, but the helper itself does not enforce an operation-specific allowlist or reject sensitive-looking key names.

This is not proof that a current caller leaks such values; no such caller was identified in this audit. It is a contract weakness: before persistent lifecycle fingerprints are used, define strict per-operation parameter allowlists and version the canonical encoding. Keep this separate from the already-approved PAYMENT fingerprint rules.

### G171-F08 — legacy APPLIED disposition needs an explicit quarantine bridge (MEDIUM)

legacy_generation_migration.py conservatively classifies PAYMENT and OPERATIONAL rows as KEEP_SEPARATE, consent evidence as KEEP_SEPARATE, mixed rows as QUARANTINE, and only maps approved product rows with explicit verified evidence.

This is directionally consistent with A2 and G34's proposed ambiguous APPLIED quarantine rule. However, the classifier handles legacy row categories, not generation operation records/statuses. It does not implement a dedicated APPLIED-operation quarantine/review record, preserve the original status provenance, or prove that no ambiguous APPLIED record is resumed.

Do not infer that the pure row classifier closes G34-O5.

### G171-F09 — no explicit lifecycle-to-ExternalOperation reference contract (HIGH)

Current GenerationOperationRecord has no typed reference to a payment ExternalOperation for account_delete.v1 step 4. G170 proposes that the lifecycle step stores an opaque operation reference while ExternalOperation remains PAYMENT domain and generation_id=NULL.

That relationship cannot be represented safely until the missing step DTO/repository contract is designed and approved. Do not place generation_id into the PAYMENT envelope or fingerprint to solve correlation.

## 4. D-01–D-10 exact owner dependency map

G71 records all D-01..D-10 as OPEN. D-03 model C is approved separately in the project register; that approval does not close the other D decisions or G34.

| Decision | Owner decision subject | Lifecycle/payment dependency | Current status |
|---|---|---|---|
| D-01 | Provider, region and independent failure domain for deletion ledger | Blocks external ledger adapter choice, durable receipt and restore replay | OPEN |
| D-02 | HMAC/integrity key storage, rotation and recovery | Blocks production HMAC alias/receipt integrity key lifecycle and historical verification | OPEN |
| D-03 | Consent evidence lifecycle | Model C approved: user-scoped consent evidence + generation-scoped operation authorization; retention/text/legal policy still open | MODEL APPROVED; implementation/retention open |
| D-04 | Payment evidence, unknown checkout/refund/recurring charge and entitlement source | Direct blocker for account_delete subscription step and payment retention/entitlement policy | OPEN |
| D-05 | AI in-flight cost, timeout and revoke | Blocks AI lifecycle integration; not a direct prerequisite for first payment adapter slice | OPEN |
| D-06 | Reminder send timeout and revoke during send | Blocks commercial reminder lifecycle; not a direct prerequisite for payment adapter slice | OPEN |
| D-07 | Legacy mapping or quarantine | A2 direction approved; only explicit verified mapping may map; dry-run/backfill remains separately gated | A2 DIRECTION APPROVED; implementation open |
| D-08 | Test DB identity and permissions | Blocks DB/schema/runtime tests until exact disposable target and operation list are separately approved | OPEN |
| D-09 | Backup/restore owner and deletion-ledger replay | Blocks safe restore runbook, tombstone replay and worker restart ordering | OPEN |
| D-10 | Legal/tax/consumer/operator model | Blocks commercial launch, retention policy, user notices and production payment claims | OPEN |

G71's formal payment/account-deletion dependency list names G34, D-01, D-04, D-09 and D-10. D-02 is an additional technical dependency for versioned HMAC aliases and integrity evidence. D-08 is an execution gate for database tests, not an architectural decision that should be used to postpone documentation work.

## 5. G34-O1..O5 remain separate mandatory approvals

1. O1: canonical aggregate state vocabulary; no-ledger transition forbidden for privacy_revoke/account_delete v1.
2. O2: no aggregate failed_retryable; retry is exact step-level retryable_failure + retry_after with safe evidence.
3. O3: approve exact immutable privacy_revoke.v1 and account_delete.v1 step graphs, dependencies and skip reason codes.
4. O4: decide whether lifecycle notification worker is inside lifecycle implementation or a separate operational worker with its own recovery SLO.
5. O5: ambiguous legacy APPLIED defaults to quarantine/review, never guessed mapping.

These are not approved by D-03 model C, A2/B3, O150-01..08 or G148 Option A.

## 6. Required next documentation work

Safe work that can continue without owner approval:
- produce a source-to-procedure matrix for each G34 step against the current handler/storage callsites;
- specify the missing pure DTOs and validators as a design delta, without changing Python source;
- map exact D-01..D-10 and O-113 evidence required for each schema field;
- define a candidate G34 operation-step ↔ ExternalOperation correlation interface consistent with G170;
- prepare a compact owner response sheet for G34-O1..O5 and only still-open D decisions.

Not authorized:
- changing generation_models.py or generation_repository.py;
- creating lifecycle tables/migrations;
- implementing ledger provider/adapter;
- adding or changing handlers/workers;
- authoring or running tests;
- compile, Actions, DB/Neon, Telegram, production, deployment, merge or PR workflow operations.

## 7. Current readiness

- Pure generation model: present, partial foundation.
- Generation repository: Protocol only, incomplete for G34.
- Concrete adapters: not found in inspected root source inventory.
- Procedure/step registry: not implemented.
- Lifecycle audit/outbox: not implemented in inspected source.
- Deletion ledger receipt integration: not implemented in inspected handlers.
- G34-O1..O5: pending.
- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10: pending; D-03 model C and A2 direction only are approved.
- O-113-01..10: pending.
- Production/payment readiness: NOT ESTABLISHED.

No source, test, schema, DB, Telegram, compile, Actions, production, deployment, merge or PR workflow changes were made.

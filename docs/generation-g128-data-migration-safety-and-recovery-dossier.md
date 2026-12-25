# G128 — data-migration safety and recovery dossier (M2–M5)

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC MIGRATION DESIGN / NO DATABASE ACCESS / NO DDL / NO MIGRATION  
**Целевой срок:** 2027-01-02  
**Основание:** G112/G113/G119/G120/G125/G127; approved D-03 model C and A2/B3.

## 1. Purpose and non-negotiable boundaries

G128 defines safety controls for the future additive schema foundation, legacy data classification, adapter cutover and payment vertical slice. It covers:
- migration preconditions and environment separation;
- source-to-target classification and exact ownership rules;
- row-count and integrity evidence;
- transaction, checkpoint and recovery behavior;
- protection of A2 legacy snapshots, B3 consent evidence and PAYMENT records;
- rollback versus forward-recovery decisions.

This is a design document only. No live database was inspected, no backup was created or verified, no SQL was executed, and no data was copied, updated or deleted.

The approved decisions remain limited:
- D-03 model C: generation-scoped operation authorization under a shared lifecycle fence.
- A2: isolate legacy financial snapshots without generation_id; no heuristic generation assignment.
- B3: minimal consent events and separate minimal deletion receipt; no approved retention duration.

These decisions do not authorize DDL, database inspection, backup, migration, production/test writes or code changes.

## 2. Source facts that affect migration safety

### 2.1 Existing commercial initializer

The reviewed commercial_storage.py snapshot (blob SHA b0a823cebfc5ed294a3828258175a1f857768c2e) defines the commercial tables inside init_commercial_db and runs additive ALTER TABLE/backfill operations during initialization. It also:
- creates a task_reminders backfill from open action_tasks;
- conditionally adds columns to payment_intents, subscriptions, payments, AI usage, reminder and task tables;
- backfills action_tasks.plan_id using user_id and created_at;
- backfills subscriptions.last_payment_charge_id from the latest paid payment;
- commits at the end of the initializer.

**Migration consequence:** future generation/lifecycle/consent migrations must not be casually appended to the normal bot startup initializer. A migration with classification, archive or destructive implications needs a separately controlled migration runner, explicit migration ID, preflight, checkpointing and recorded evidence. Startup must fail closed if a required schema version is absent; it must not silently perform an unreviewed archive/backfill.

### 2.2 Existing ownership and deletion behavior

G119 identifies 26 existing table names in the reviewed source inventory:
- 9 PAYMENT tables;
- 8 PRODUCT tables;
- 3 CONSENT_EVIDENCE tables;
- 3 MIXED AI tables;
- user_answers, diagnostic_progress and migration-only user_answers_v2.

The current revoke loop dynamically deletes 16 user-scoped tables and the account-delete loop dynamically deletes 17. Both include financial_snapshots. The account-delete function retains the payment ledger and marks subscriptions cancelled/auto-renew disabled. The current revoke function also deletes payment_intents and payment_recovery_confirmations but does not delete the payment ledger.

These are source-level facts, not verified live database contents. Before any migration, the dynamic table sets must be compared against the exact deployed schema and an approved deletion/retention policy.

### 2.3 Existing legacy key constraints

The reviewed DDL has user_id-only ownership for current PRODUCT and consent projection tables; financial_snapshots has no generation_id. G119 reports no FK/REFERENCES declarations in the reviewed source DDL. This must not be extrapolated to a live database without explicit inspection permission.

## 3. Migration environment and preflight gate

No migration begins until every item is evidenced for the exact target environment.

| Preflight ID | Required evidence | Stop condition |
|---|---|---|
| PRE-01 | explicit owner approval for the exact environment and migration ID | environment ambiguous or approval absent |
| PRE-02 | exact database identity/branch and schema version verified by authorized operator | target cannot be proven |
| PRE-03 | current source schema and row counts captured read-only under approval | inventory incomplete |
| PRE-04 | backup completed and restore tested in an isolated environment | backup/restore not proven |
| PRE-05 | source and target DDL reviewed for SQLite/PostgreSQL parity | type/constraint semantics differ |
| PRE-06 | table ownership, dynamic delete sets and FK dependencies frozen | any table unclassified |
| PRE-07 | G34/D-01/D-02/D-05/D-07/D-08 and relevant legal retention decisions closed | required decision pending |
| PRE-08 | migration ID, checksum, expected row counts and recovery plan approved | artifact not immutable/reviewed |
| PRE-09 | worker/polling/write activity quiescence or a proven online migration protocol | concurrent writes can invalidate snapshot |
| PRE-10 | rollback/forward-recovery operator and stop authority named | no accountable operator |

**No assumption:** the existence of a provider's automatic backup feature is not proof of a restorable backup. The existence of a test branch is not proof that its contents match production. Never put a database URL, password or token in migration logs or evidence documents.

## 4. Data classification rules

Every source row must receive one explicit disposition before any copy or transformation.

| Class | Source | Allowed target disposition | Prohibited action |
|---|---|---|---|
| A2-LEGACY | financial_snapshots row with no proven generation_id | restricted archive preserving source identity and values, subject to approved retention | assign generation by user_id, timestamp, latest row or current generation |
| PRODUCT-LEGACY | user profile, diagnostic progress, plan/task/reminder/report rows keyed only by user_id | preserve as legacy/quarantined until D-08 specifies deterministic mapping or user starts a new generation | silently backfill generation_id from user_id |
| CONSENT-LEGACY | mutable privacy_acceptances / ai_consents / terms_acceptances rows | preserve current projection until an approved evidence migration defines a provable event source | invent historical accepted/revoked events or timestamps |
| PAYMENT | payment intents, payments, Telegram events, chains, subscriptions and reviews | retain exact PaymentContext identity and payment audit relationships | attach generation_id; merge chains by user_id alone; delete ledger as product cleanup |
| AI-MIXED | ai_usage, ai_requests, ai_request_reconciliation_confirmations | quarantine pending D-05/D-02 split; preserve referential traceability | infer global spend, per-user quota or request lifecycle from ambiguous fields without approved mapping |
| OPERATIONAL | lifecycle/operation/notification records | explicit operation domain, ID, procedure version, lease/fence and evidence | reclassify as product or payment by convenience |

A row with ambiguous or contradictory evidence remains quarantined. “Unknown” is a valid disposition; guessing is not.

## 5. A2 archive integrity protocol

### 5.1 Required pre-copy evidence

For a future approved archive migration:
1. freeze the exact source table definition and migration artifact checksum;
2. capture approved read-only source count and stable source key range;
3. classify rows strictly by absence of generation_id (or another approved explicit criterion);
4. record a deterministic per-row source fingerprint over the approved field set;
5. record aggregate count and a deterministic aggregate digest;
6. record the archive target schema version and access-control policy.

The digest is integrity evidence, not anonymization. Hashing personal data does not make it anonymous.

### 5.2 Copy and verification

- Copy in bounded, restartable batches with a stable ordering by snapshot_id.
- Every target row stores a source reference and archive reason missing_generation_evidence.
- Preserve original financial values and recorded_at without heuristic conversion.
- Do not expose archive through normal ProductRepository, /financial_history, /last_result or generic export.
- Compare source and target row counts and per-row fingerprints; every source row must map to exactly one archive row.
- Re-run verification after restart from the last committed checkpoint.
- Do not delete the source rows in the same step as archive copy.

### 5.3 Post-copy disposition

Only after a separate destructive approval and a successful restore/reconciliation rehearsal may a later migration remove duplicate source rows. Retention period, purge_due_at and legal basis must come from the completed O-113 legal/owner register. Until then, archive and source copies remain subject to restricted access and an approved retention decision; indefinite retention is not implied.

## 6. B3 consent evidence migration safety

The current mutable projection cannot reconstruct a complete historical event stream. Therefore:
- do not synthesize accept/revoke sequences from the current privacy_acceptances row;
- do not infer missing timestamps or earlier policy versions;
- do not treat the absence of an event as proof of consent or revocation;
- only create a new accepted event when there is a current, explicit, attributable acceptance with exact policy version and approved event source;
- serialize subject_sequence allocation under the same lifecycle fence used by D-03;
- update the projection atomically with event append;
- verify event/projection parity before making the event stream authoritative;
- on any mismatch, fail closed and require review.

Retention and deletion of event records and deletion receipts must follow O-113; append-only is bounded by the approved retention policy, not indefinite.

## 7. PAYMENT data protection during migrations

The payment ledger is not product data and is not owned by a generation. The following identity fields must remain exact and traceable according to the existing payment contracts:
- Telegram charge ID;
- invoice payload;
- user_id;
- amount and currency;
- initial subscription charge / chain identity;
- last payment charge and renewal event identity;
- refund/cancellation/reconciliation evidence.

Migration safeguards:
1. do not change payment row ownership to generation_id;
2. do not combine multiple subscription chains merely because they share user_id;
3. preserve original charge IDs used for Telegram recurring cancellation separately from the last payment charge ID;
4. preserve payment ledger rows during product revoke/delete migration;
5. payment intents and recovery confirmations have distinct lifecycle rules and must not be bulk-deleted without approved payment policy;
6. any payment table/key transformation must be separately reviewed against existing exact-charge reconciliation logic;
7. after migration, compare counts and unique charge/chain sets, then reconcile every unresolved payment event and refund/cancellation state;
8. no Telegram API call is part of schema migration or reconciliation rehearsal.

Payment data retention and lawful basis remain subject to D-02/O-113/legal review.

## 8. MIXED AI records quarantine

Until D-05/D-02 is approved:
- keep ai_usage, ai_requests and ai_request_reconciliation_confirmations out of product backfill and generic deletion changes;
- preserve request IDs and reconciliation references exactly;
- do not merge provider spend with per-user quota;
- do not infer actual cost from reserved cost or token estimates;
- do not move prompt/answer content into generic audit or operation journals;
- keep unresolved AI requests in review state rather than treating missing data as zero cost or failed/no-effect;
- do not enable AI provider execution as a side effect of schema migration.

After the split is approved, migrate each logical stream independently with separate counts, checksums and reconciliation criteria.

## 9. M2–M5 migration stages and gates

### M2 — additive schema foundation

**Allowed design target:** new generation, lifecycle, operation, consent-event, receipt and readiness structures.

**Required before execution:** G34 and D decisions; approved DDL; exact SQLite/PostgreSQL type/constraint mapping; migration runner approval; backup/restore proof.

**Safety rules:**
- additive only; no existing table/row deletion;
- no new required NOT NULL column on a populated legacy table without a deterministic approved backfill or a parallel versioned table;
- unique indexes and FK constraints must be introduced only after duplicate/orphan preflight;
- migration checksum and schema version recorded in the same controlled process;
- application runtime remains on the old path until readiness and adapter parity are proven.

**Failure:** if DDL partially applies, record exact applied steps and stop. Resume only from a reviewed idempotent checkpoint or restore the verified backup in the isolated recovery procedure. Do not run a blind down migration.

### M3 — data classification and A2 quarantine

**Required before execution:** A2 archive contract, legal retention policy, production/test DB approval, source/target count strategy, archive restore rehearsal.

**Safety rules:**
- no generation inference;
- copy and verify before source deletion;
- per-row source reference and fingerprint;
- archive not visible to user-facing product queries;
- no generic revoke/delete loop may include archive unless an explicit retention-driven purge procedure authorizes it.

**Failure:** preserve source rows; quarantine partial target batch; resume by source key/checkpoint only after count/digest reconciliation. Never “repair” mismatches by assigning a generation.

### M4 — B3 consent event/projection cutover and caller migration

**Required before execution:** G34/D-03 implementation packet, B3 event DDL, legal retention policy, exact policy version inventory, current-consent source proof, rollback/fail-closed behavior.

**Safety rules:**
- do not fabricate historical events;
- new accepts require explicit consent;
- sequence and projection update atomically;
- exact policy version and subject are validated;
- revoke/read and revoke/delivery use the same lifecycle fence;
- legacy projection remains until parity is proven; rollback must not resurrect revoked consent.

**Failure:** block new sensitive operations; retain event/projection evidence; reconcile exact subject sequence. Never fall back to user_id-only consent as authorization for a generation-bound operation.

### M5 — payment vertical slice

**Required before execution:** payment-specific source/DDL approval, D-02 and retention/legal decisions, isolated test environment approval, exact payment identity migration map.

**Safety rules:**
- no generation_id in payment ownership;
- no chain merge by user_id;
- exact charge/payload/amount/currency and chain matching;
- unresolved event/refund/cancellation remains pending or UNKNOWN;
- no blind retry and no external Telegram API during migration;
- retain ledger and verify exact charge/chain set after migration.

**Failure:** stop payment cutover, keep the old verified payment path, reconcile from exact Telegram transaction evidence only under a separately authorized operator procedure. Do not create a second active payment path or grant entitlement from ambiguous rows.

## 10. Transaction, checkpoint and recovery model

Every migration step must define:
- immutable migration_id and artifact checksum;
- schema version before/after;
- target environment identity (non-secret identifier);
- precondition query/result digest;
- bounded batch size and deterministic cursor;
- source count, target count, rejected/quarantined count;
- per-row or per-batch integrity digest;
- checkpoint and last committed source key;
- operation start/finish time in UTC;
- outcome: SUCCEEDED, RETRYABLE_FAILURE, UNKNOWN or NEEDS_REVIEW;
- operator identity/approval reference;
- postcondition and restore/recovery reference.

Do not put raw user records or secrets into migration logs. Aggregate evidence should be minimized; access-controlled evidence may contain only the identifiers necessary to reconcile a migration.

A migration step that can partially commit must be restartable by stable source key and idempotent target key. For cross-database movement, do not claim atomicity across SQLite and PostgreSQL; use an explicit copy/verify/cutover protocol with a documented write freeze or proven change-capture strategy.

### Rollback versus forward recovery

| Failure point | Default response | Forbidden shortcut |
|---|---|---|
| preflight fails | stop before writes | continue with assumed backup/schema |
| additive DDL partially applies | inspect approved migration ledger; resume idempotently or restore isolated backup | blind down migration |
| A2 archive count/digest mismatch | preserve source, quarantine target batch, investigate | delete source or infer generation |
| B3 event/projection mismatch | fail closed, stop sensitive reads/writes, reconcile sequence | fallback to legacy consent=true |
| PAYMENT key/count mismatch | stop payment cutover, preserve old path, reconcile exact charge set | merge chains or grant access from user_id |
| worker/runtime sees unsupported schema | fail closed and keep old verified path disabled only by approved release procedure | auto-migrate production at startup |
| external side effect outcome unknown | reconcile exact operation evidence | repeat provider/Telegram call blindly |

Rollback is safe only while no irreversible external side effect or destructive data disposition has occurred. After external effects or retention-driven deletion, forward recovery may be the only valid route. Every migration package must explicitly identify the rollback boundary.

## 11. Verification evidence required before declaring a migration complete

- schema checksum/version matches the approved artifact;
- source and target row counts reconcile for each class;
- every copied row has exactly one source mapping and target identity;
- all quarantined rows are accounted for;
- no A2 row is returned by normal product queries;
- no B3 event sequence gap or projection mismatch remains;
- no PAYMENT charge ID, chain or refund state is lost or duplicated;
- all unresolved AI records remain visible in their approved review queue;
- foreign-key/unique constraints and indexes match approved DDL;
- SQLite/PostgreSQL parity tests pass on isolated databases;
- migration restart, partial failure and restore/forward-recovery rehearsal passes;
- owner/legal/security sign-off is recorded;
- production cutover and deployment have separate explicit approval.

## 12. Open gates

| Gate | State |
|---|---|
| D-03 model C | APPROVED as architecture only |
| A2 | APPROVED as quarantine/no heuristic mapping principle |
| B3 | APPROVED as minimal event/receipt principle |
| G34 lifecycle semantics | OWNER REVIEW PENDING |
| D-01/D-02/D-05/D-07/D-08 | PENDING as recorded |
| O-113-01..10 retention/legal register | PENDING |
| target DDL and migration runner | NOT APPROVED / NOT IMPLEMENTED |
| backup/restore evidence | NOT CHECKED |
| live schema and row counts | NOT INSPECTED |
| SQLite/PostgreSQL adapters | NOT VERIFIED |
| migration tests | NOT RUN |
| production migration | NOT APPROVED |

## 13. Next documentation-only step

Prepare G129: a migration-specific acceptance and failure-injection matrix that maps each PRE/M2–M5 failure point to observable evidence, exact stop behavior, operator recovery authority and required SQLite/PostgreSQL parity test. Keep all tests proposed only; do not run them.

## 14. Execution record

- G128 is based on the verified static source and prior schema/retention decision documents.
- The current commercial initializer's additive migrations/backfills are explicitly accounted for in the safety design.
- No live database, backup, production/test data, Neon, Infrlo, Telegram API or external provider was accessed.
- No source code, DDL, schema, migration, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.

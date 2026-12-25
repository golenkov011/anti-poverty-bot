# G116 — consent, archive and deletion field/caller/acceptance traceability

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** DOCUMENTATION ONLY / PROPOSED ACCEPTANCE IDS / NO SOURCE OR TEST CHANGES  
**Основание:** G112 A2/B3, G113/G114 retention gates, G115 read-only source gap register, D-03 model C.

## 1. Purpose

G116 связывает будущие сущности и поля с конкретными caller paths, проверками и acceptance evidence. Цель — не допустить создания схемы, которая не закрывает реальные callsites, либо тестов, не проверяющих ключевые privacy/generation invariants.

Все TEST IDs в этом документе — **предлагаемые идентификаторы будущих тестов**, а не существующие или уже выполненные тесты. Никаких исходников, DDL, миграций или тестов не создавалось и не запускалось.

## 2. Source snapshot

Текущая read-only база аудита:

| Файл | Blob SHA | Использованные участки |
|---|---|---|
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | consent checks, revoke handler, /financial_history, account deletion, diagnostic comparison |
| `commercial_storage.py` | `b0a823cebfc5ed294a3828258175a1f857768c2e` | privacy_acceptances DDL, financial_snapshots DDL, snapshot helpers, consent/revoke/delete |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | ProductOwnerKey, FinancialSnapshot, ProductUnitOfWork, ProductRepository |
| `generation_models.py` | `d81ae490e2e7f8b9386bd45042cf7b33520f96e4` | UserDataContext |
| `application_ports.py` | `71f7b9778026059951da403cd41958d29ade0150` | currently Clock and OperationalReadModel |
| `readiness_contracts.py` | `bd89c4912c9fbad657c28d7c75c32f3a10ee1b5d` | schema readiness contracts |

Re-fetch current files and compare SHAs before any future implementation.

## 3. Entity-to-field-to-caller matrix

### E-116-01 — ConsentEvent (B3)

| Field | Required invariant | Producer / caller | Reader / consumer | Proposed acceptance |
|---|---|---|---|---|
| event_id | stable unique ID; duplicate same payload idempotent; conflicting payload review | explicit privacy acceptance handler (current callsite to be revalidated) | consent event repository / audit reader | CE-01, CE-02 |
| subject_ref | minimum subject link; not assumed anonymous; key lifecycle defined | consent application service | composed authorization read; deletion workflow | CE-03, CE-15 |
| event_kind | allowlist accepted/revoked only | accept and revoke application use cases | effective consent resolver | CE-04, CE-05 |
| policy_key/version | exact current version required for accepted event | explicit acceptance use case | authorization service and /financial_history composed read | CE-06, CE-07 |
| occurred_at | aware UTC timestamp; source clock policy defined | injected clock | deterministic event ordering/retention | CE-08 |
| subject_sequence | monotonically increasing per subject; unique under shared fence | consent event repository/UoW | latest-effective-state projection | CE-09, CE-10 |
| source_kind | small allowlist; no free text | bot interaction/application service | restricted audit | CE-11 |
| action_context | optional bounded code only | bot/application service | audit/review only | CE-11 |
| schema_version | explicit version; old event interpretation stable | event serializer | event reader/migration | CE-12 |

**Current callsites:** `bot.py` acceptance/revoke handlers; `commercial_storage.py` `accept_privacy_consent`, `has_privacy_consent`, `revoke_privacy_consent`. Current storage is mutable current-state row; these are migration targets, not already compliant producers.

### E-116-02 — ConsentState projection

| Field | Required invariant | Producer | Consumer | Proposed acceptance |
|---|---|---|---|---|
| subject_ref | same canonical subject key as event stream | event transaction | consent authorization | CP-01 |
| effective_status | derived only from latest valid event; absent/invalid fails closed | event append transaction/rebuild | diagnostic entry, /last_result, /financial_history, paid financial use cases | CP-02, CP-03 |
| last_event_id | points to retained valid event | event transaction | consistency checker | CP-04 |
| last_sequence | exact sequence, no gaps accepted silently | event transaction | projection rebuild and read | CP-05 |
| policy_version | exact accepted version | accepted event | authorization | CP-06 |
| updated_at | aware UTC and not earlier than event time | event transaction | freshness/readiness | CP-07 |

Projection is a cache/read model, not an independent authorization source. It must not grant access if event stream validation, policy version, or generation check fails.

### E-116-03 — Generation-scoped FinancialSnapshot

| Field | Required invariant | Producer / caller | Reader / consumer | Proposed acceptance |
|---|---|---|---|---|
| snapshot_id | stable unique PK | diagnostic finalization UoW | ProductRepository | FS-01 |
| user_id | exact owner; never alone sufficient | captured UserDataContext | ProductOwnerKey | FS-02 |
| generation_id | non-null exact generation | captured UserDataContext | list_snapshots/read API | FS-02, FS-03 |
| recorded_at | aware UTC; deterministic ordering | injected clock | history display and retention | FS-04 |
| income_kopecks | integer kopecks, domain bounds | diagnostic finalization | history DTO | FS-05 |
| balance_kopecks | integer kopecks, signed value allowed | diagnostic finalization | history DTO | FS-05 |
| debt_ratio | finite Decimal or null; agreed scale | diagnostic result | history DTO | FS-06 |
| reserve_months | finite Decimal or null; agreed scale | diagnostic result | history DTO | FS-06 |
| risk_level | bounded enum/allowlist | diagnostic result | history DTO | FS-07 |
| provenance_ref | optional immutable diagnostic operation reference | finalization coordinator | audit/reconciliation | FS-08 |

**Current callsites:** `bot.py` /financial_history at lines 635–641 and post-diagnostic comparison at lines 1111 onward call legacy `get_financial_snapshots(user_id)`. `commercial_storage.py` `record_financial_snapshot` and `get_financial_snapshots` are user_id-only. The target producer must be the context-bound diagnostic finalization UoW, not the legacy helper.

### E-116-04 — LegacySnapshotArchive (A2)

| Field | Required invariant | Producer / migration | Consumer | Proposed acceptance |
|---|---|---|---|---|
| source_snapshot_id | exact original row identity | approved archive migration | reconciliation only | LA-01 |
| source_user_link | retain only if legally necessary; restricted | approved migration | privileged maintenance only | LA-02 |
| source_recorded_at | preserve original value/meaning | approved migration | privileged audit only | LA-03 |
| source_payload | preserve exact source values only if approved; never expose to runtime | approved migration | privileged maintenance only | LA-04 |
| archived_at | actual migration timestamp | migration process | retention controller | LA-05 |
| archive_reason | fixed code missing_generation_evidence | migration process | audit | LA-06 |
| retention_policy_key | exact approved policy/version; no default | policy registry | purge eligibility | LA-07 |
| purge_due_at | only computed from approved trigger/duration | retention service | purge worker | LA-08 |
| integrity_digest | optional and justified; digest is not anonymization | migration verifier | reconciliation | LA-09 |

**Current legacy source:** `commercial_storage.py` `financial_snapshots` DDL and `get_financial_snapshots`; archive has not been created. Ordinary bot runtime must have no archive repository capability.

### E-116-05 — MinimalDeletionReceipt (B3)

| Field | Required invariant | Producer | Consumer | Proposed acceptance |
|---|---|---|---|---|
| receipt_id | random unique identifier | verified deletion workflow | limited audit | DR-01 |
| completed_at | only set when all mandatory postconditions verified | lifecycle coordinator | audit/UX if allowed | DR-02 |
| procedure_key/version | exact immutable procedure | G34-approved procedure registry | recovery/audit | DR-03 |
| outcome_code | bounded allowlist; no false success on partial/unknown | deletion coordinator | audit/readiness | DR-04 |
| scope_code | bounded categories actually verified | postcondition verifier | audit | DR-05 |
| evidence_digest | optional only if necessity and non-reversibility reviewed | verifier | limited audit | DR-06 |
| subject_ref | absent by default; if temporarily needed, unlink per approved policy | lifecycle coordinator | deletion workflow only | DR-07 |

This receipt is not the G34 deletion ledger receipt. The two artifacts have distinct purposes and must not be conflated.

### E-116-06 — Lifecycle operation records (G34 dependency)

| Data | Required invariant | Producer | Consumer | Proposed acceptance |
|---|---|---|---|---|
| operation_id | stable idempotency identity | lifecycle coordinator | recovery worker | LC-01 |
| generation/user scope | exact generation fence | close preparation UoW | cleanup batches | LC-02 |
| procedure_key/version | immutable version per operation | registry | recovery handler | LC-03 |
| aggregate status | only allowed state transitions via CAS | coordinator | operator/readiness | LC-04 |
| step_id/status | one bounded step outcome; unknown external result not blindly retried | step runner | recovery | LC-05 |
| lease/fencing | owner + token + monotonic fencing version | claim repository | worker | LC-06 |
| checkpoint | atomic with bounded cleanup batch | cleanup UoW | recovery | LC-07 |
| ledger receipt reference | exact external ledger evidence | ledger verifier | lifecycle finalization | LC-08 |

G34 is not approved yet. These rows are target traceability only.

## 4. Caller migration matrix

| Current caller | Current source behavior | Target API | Required invariant | Proposed acceptance |
|---|---|---|---|---|
| `bot.py` diagnostic start/answer | calls `has_privacy_consent(user_id)` at several entry points | consent authorization service + exact generation context | fail closed on missing consent or generation | CA-01, CA-02 |
| `bot.py` `cmd_last_result` | consent bool then user profile/task reads | composed read transaction for current generation | no cross-generation result leakage | CA-03 |
| `bot.py` `cmd_financial_history` | consent check then user_id-only snapshot query | composed consent + generation + ProductRepository read | same transaction/fence, no legacy fallback | CA-04, CA-05 |
| `bot.py` diagnostic comparison | user_id-only snapshot query after finalization | current generation Product UoW list_snapshots | no old-generation comparison | CA-06 |
| `bot.py` `confirm_privacy_revoke` | direct call to `revoke_privacy_consent(user_id)` | versioned lifecycle close use case | revoke fence + event append + verified cleanup | CA-07 |
| `bot.py` account deletion | Telegram cancellation/sync then direct `delete_account_data(user_id)` | account_delete.v1 coordinator | exact external reconciliation + bounded generation cleanup | CA-08 |
| legacy admin/support history tools (if any) | not established by this source audit | explicit privileged archive capability only if approved | ordinary runtime cannot access archive | CA-09 |

Every caller listed above must be re-fetched and re-mapped before implementation; this table is not proof that all callsites in the repository have been found.

## 5. Proposed acceptance catalog

All IDs below are proposed future tests. They have not been added or run.

### Consent event and projection
- **CE-01** event ID unique.
- **CE-02** same ID/same payload is idempotent; same ID/different payload fails closed.
- **CE-03** subject reference is minimized and does not contain raw Telegram ID unless separately approved.
- **CE-04** only accepted/revoked event kinds are allowed.
- **CE-05** revoke event is append-only and cannot be overwritten by later stale writer.
- **CE-06** accepted event requires exact policy version.
- **CE-07** old policy version cannot authorize current processing.
- **CE-08** naive timestamp rejected; stored timestamp normalized to agreed UTC representation.
- **CE-09** per-subject sequence is unique and monotonic under concurrent accept/revoke.
- **CE-10** sequence collision/gap blocks effective-state authorization.
- **CE-11** source/action values are allowlisted; free-form text is rejected.
- **CE-12** schema version compatibility is explicit and deterministic.
- **CE-13** event retention expiry deletes or irreversibly anonymizes only when approved deadline is reached.
- **CE-14** event stream cannot be retained indefinitely by an accidental default.
- **CE-15** subject unlink/key destruction makes retained evidence non-linkable only if verified under the approved threat model.

### Consent projection
- **CP-01** projection updates atomically with event append.
- **CP-02** no valid event means no consent.
- **CP-03** revoked is not overridden by stale projection.
- **CP-04** projection references an existing retained event or has a defined post-expiry state.
- **CP-05** projection rebuild reproduces exact effective state and sequence.
- **CP-06** projection policy version must equal latest accepted version.
- **CP-07** projection timestamp is consistent with source event and injected clock.

### Financial snapshots
- **FS-01** snapshot ID uniqueness.
- **FS-02** snapshot owner is exact user_id + generation_id.
- **FS-03** cross-generation read/write is rejected.
- **FS-04** aware UTC timestamp and deterministic ordering by recorded_at then snapshot_id.
- **FS-05** money stored as integer kopecks with signed balance semantics.
- **FS-06** Decimal metrics preserve agreed scale and reject NaN/Infinity.
- **FS-07** risk level is constrained to approved domain values.
- **FS-08** diagnostic provenance points to exact committed finalization operation.

### Legacy archive
- **LA-01** every archived row maps exactly to one source row.
- **LA-02** archive identity fields follow approved minimization and access policy.
- **LA-03** original timestamp/value preservation is exact.
- **LA-04** ordinary runtime cannot read archive rows.
- **LA-05** archived_at is migration time, not copied source time.
- **LA-06** archive reason is allowlisted.
- **LA-07** no purge without approved policy key/version.
- **LA-08** purge eligibility uses approved trigger/duration only.
- **LA-09** count/digest mismatch blocks migration completion and source deletion.
- **LA-10** no heuristic generation_id assignment.
- **LA-11** empty new history never falls back to archive.
- **LA-12** archive purge/anonymization is idempotent and produces verified postconditions.

### Deletion receipt and lifecycle
- **DR-01** receipt ID uniqueness.
- **DR-02** no receipt with completed outcome before all mandatory postconditions pass.
- **DR-03** receipt binds exact immutable procedure version.
- **DR-04** partial/unknown outcome cannot be marked success.
- **DR-05** scope codes match actually verified deletion categories.
- **DR-06** optional digest has reviewed necessity and cannot reconstruct deleted payload.
- **DR-07** subject link absent or removed within approved period.
- **LC-01** operation ID is idempotent.
- **LC-02** operation and cleanup batches are fenced to exact generation.
- **LC-03** in-flight operation resumes with original procedure version.
- **LC-04** aggregate transitions use CAS and allowed transition graph.
- **LC-05** unknown external side effect is reconciled, never blindly retried.
- **LC-06** stale lease owner cannot commit after fencing version changes.
- **LC-07** cleanup checkpoint and batch commit atomically.
- **LC-08** lifecycle finalization requires exact ledger receipt and all postconditions.

### Caller integration
- **CA-01** diagnostic collection stops when consent cannot be verified.
- **CA-02** diagnostic collection requires exact ACTIVE generation context.
- **CA-03** /last_result cannot read a closed or different generation.
- **CA-04** /financial_history uses one composed read transaction.
- **CA-05** /financial_history returns only exact generation snapshots.
- **CA-06** post-diagnostic comparison does not include previous generation or archive rows.
- **CA-07** revoke commit blocks all new operation/delivery authorizations.
- **CA-08** account deletion reconciles exact Telegram subscription outcome before final cleanup and reports only verified outcome.
- **CA-09** archive is inaccessible to normal user/admin runtime except a separately approved privileged capability.

## 6. Cross-database and concurrency coverage

The same contract cases must be run against SQLite and PostgreSQL adapters once both exist:

| Test group | SQLite | PostgreSQL | Race/failure cases |
|---|---|---|---|
| Consent sequence | required | required | simultaneous accept/revoke; duplicate event |
| Projection consistency | required | required | append committed but projection mismatch injection |
| Snapshot ownership | required | required | user/generation mismatch; closed generation |
| Composed read | required | required | revoke commits during history read |
| Archive isolation | required | required | attempted normal runtime archive query |
| Retention expiry | required | required | before/at/after deadline with fixed clock |
| Deletion receipt | required | required | partial cleanup; unknown external result |
| Lifecycle leases | required | required | stale owner/fencing token; lease expiry |
| Backup restore semantics | integration test where provider permits | integration test where provider permits | deletion marker replay after restore |

Test execution remains blocked by existing project restrictions until the authorized window or separate approval. This matrix does not authorize tests.

## 7. Definition of closure

A row or test ID is not closed because:
- a Protocol or DTO exists;
- a document describes the intended behavior;
- a source function has a similar name;
- a local manual check appears to work;
- a test has been written but not run.

Closure requires:
1. exact source SHA and reviewed diff;
2. implementation wired to the real caller;
3. test evidence on supported backends;
4. concurrency/failure evidence where relevant;
5. readiness report and migration receipt where applicable;
6. owner approval for the relevant gate;
7. no bypass through legacy fallback.

## 8. Open gates

| Gate | Status |
|---|---|
| A2/B3 principles | APPROVED |
| D-03 model C | APPROVED |
| G34 lifecycle semantics | OWNER REVIEW PENDING |
| Legal basis / retention triggers / durations | PENDING LEGAL REVIEW |
| Subject reference/key lifecycle | PENDING |
| Final schema/DDL | NOT APPROVED |
| Source implementation | NOT APPROVED for these changes |
| Test/Actions execution | remains restricted by existing timing/approval rules |
| Production data migration | NOT APPROVED |
| Deployment/merge/PR workflow | separate approval required |

## 9. Next documentation-only step

Prepare G117: an implementation sequencing and dependency graph that orders the future source/schema work by critical path, identifies which tasks can proceed independently, and makes explicit where owner/legal/test/production approvals block progress. No code or schema changes are implied.

## 10. Execution record

- G116 maps proposed entities/fields to source callers and proposed acceptance IDs.
- Source callsites and blob SHAs are based on the G115 read-only audit; they must be refreshed before implementation.
- No source code, SQL/DDL, schema, database, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing project restrictions remain in force.

# G115 — consent and legacy archive source gap register

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** READ-ONLY SOURCE AUDIT / FINDINGS OPEN / NO SOURCE CHANGES  
**Основание:** G110, G112 (approved A2/B3), G113, G114, D-03 model C.

## 1. Purpose and scope

G115 сверяет доступные исходники текущей ветки с утверждёнными архитектурными условиями:
- D-03 model C: user/account-scoped consent evidence, generation-scoped authorization, exact policy version, composed read transaction, shared revoke/read lifecycle fence;
- A2: legacy snapshots без доказуемой generation связи изолированы от нового пользовательского history API;
- B3: минимальные accepted/revoked evidence events и отдельный минимальный deletion receipt с ограниченным сроком хранения;
- G34: lifecycle close procedure и deletion workflow остаются отдельным owner decision gate.

Проверялись только GitHub source files в указанной ветке. Это статический анализ содержимого, не запуск программы. Не читались production DB, SQLite data, Neon data, Infrlo data или Telegram API. Не выполнялись compile, tests, Actions или runtime проверки.

## 2. Source snapshot and evidence

Проверенные файлы и blob SHAs:

| Файл | Blob SHA | Область |
|---|---|---|
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | consent checks, revoke handler, /financial_history, account deletion, diagnostic comparison |
| `commercial_storage.py` | `b0a823cebfc5ed294a3828258175a1f857768c2e` | DDL, snapshots, consent persistence, revoke/delete routines |
| `product_repository.py` | `e920f15e05565db017fa421f4a31a6594662b4b2` | generation-bound ProductRepository Protocol and DTOs |
| `generation_models.py` | `d81ae490e2e7f8b9386bd45042cf7b33520f96e4` | UserDataContext and generation domain models |
| `application_ports.py` | `71f7b9778026059951da403cd41958d29ade0150` | Clock and operational read model ports |
| `readiness_contracts.py` | `bd89c4912c9fbad657c28d7c75c32f3a10ee1b5d` | schema readiness contracts |

Source snapshot is specific to the branch/ref above. Findings must be rechecked against fresh blob SHAs before any future patch because source may change.

## 3. Confirmed source findings

### F-115-01 — financial history authorization and read are separate calls

**Severity:** CRITICAL / D-03 caller gap  
**Evidence:**
- `bot.py` handler `cmd_financial_history`, lines 635–641: calls `has_privacy_consent(message.from_user.id)`, then separately calls `get_financial_snapshots(message.from_user.id, limit=12)`.
- `commercial_storage.py` `has_privacy_consent`, lines 3235–3243: user ID + policy version lookup.
- `commercial_storage.py` `get_financial_snapshots`, lines 1880–1888: query is filtered by `user_id` only.

**Gap:** consent check and snapshot read do not share one composed read transaction or one lifecycle fence. A revoke can race between the separate calls. The snapshot query has no generation identity.

**Required target:** one read-only composed transaction validates current consent evidence, exact policy version, exact ACTIVE generation context and snapshots; no legacy user_id-only fallback.

**Audit status:** OPEN; matches G12-003 and G12-004, not closed.

### F-115-02 — current snapshot storage is legacy user-scoped

**Severity:** CRITICAL / A2 migration boundary  
**Evidence:**
- `commercial_storage.py` DDL in `init_commercial_db`, lines 100–103: `financial_snapshots` fields are snapshot_id, user_id, recorded_at and financial metrics; no `generation_id`.
- `record_financial_snapshot`, lines 1852–1877: insert writes user_id and metrics; no generation context.
- `get_financial_snapshots`, lines 1880–1888: select by user_id and sort by recorded_at.

**Gap:** current runtime history is not generation-scoped. It cannot safely be reused as the new ProductRepository history path.

**Required target:** new writes/read API must use immutable UserDataContext and exact ProductOwnerKey(user_id, generation_id). New snapshot generation_id is mandatory; query owner scope includes both user_id and generation_id; deterministic tie-breaker includes snapshot_id.

**A2 handling:** current legacy table must not be surfaced by new API. No heuristic backfill. Quarantine/archive and any production copy require separate schema/data approval and approved retention policy.

### F-115-03 — privacy acceptance is mutable current-state row

**Severity:** HIGH / B3 event model missing  
**Evidence:**
- `commercial_storage.py` DDL in `init_commercial_db`, lines 145–147: `privacy_acceptances(user_id PRIMARY KEY, accepted_at, version)`.
- `accept_privacy_consent`, lines 3222–3233: UPSERT overwrites accepted_at and version for the user.
- `has_privacy_consent`, lines 3235–3243: boolean current-row lookup.

**Gap:** there is no append-only history of acceptance events, no stable event identity, no subject sequence, no separate current projection sourced from events, and no explicit record of each revoke event.

**Required target:** B3 minimal event repository with accepted/revoked allowlist, exact policy version on acceptance, stable event identity, serialized subject sequence and minimal source/action codes. Retention and subject-link strategy remain blocked by legal/owner decisions in G113/G114.

### F-115-04 — revoke deletes consent evidence and product rows directly

**Severity:** CRITICAL / D-03 and B3 lifecycle gap  
**Evidence:**
- `commercial_storage.py` `revoke_privacy_consent`, lines 3245–3270: deletes `privacy_acceptances` and multiple user-linked data tables in one local DB transaction.
- `bot.py` `confirm_privacy_revoke`, lines 545–575: directly calls `revoke_privacy_consent(user_id)`.
- No consent event append or deletion receipt is visible in this call path.

**Gap:** the current revoke path does not implement B3 evidence events, D-03 shared lifecycle fence or G34 versioned close saga. A local transaction does not establish serialization with the new generation-scoped read authorization path.

**Required target:** revoke request must enter an approved lifecycle coordinator, commit the shared generation/lifecycle fence and minimal revoked evidence according to the final retention policy, then execute bounded, generation-scoped cleanup and verify postconditions. Do not copy this target into source until G34 and source/schema approvals are complete.

### F-115-05 — account deletion routine is separate legacy transaction

**Severity:** HIGH / G34 dependency  
**Evidence:**
- `bot.py` account deletion handler, lines 720–745: after exact Telegram subscription cancellation/sync (when required), calls `delete_account_data(user_id)`.
- `commercial_storage.py` `delete_account_data`, lines 3272–3300: deletes a list of user-owned product/consent tables, updates subscription status and retains payment ledger.
- Function is keyed by user_id, not immutable generation context.

**Gap:** current helper is not the G34 account_delete.v1 state machine; it has no persisted operation/step journal, procedure version, lease/checkpoint or B3 deletion receipt. It cannot be treated as the final generation-scoped deletion workflow.

**Required target:** preserve exact Telegram payment cancellation safeguards, but compose account deletion through approved versioned lifecycle procedure, explicit inventory, generation fence, exact external outcome reconciliation, bounded cleanup, payment postconditions and minimal receipt policy.

### F-115-06 — generation-bound product contracts exist but are not the current runtime path

**Severity:** HIGH / implementation gap  
**Evidence:**
- `product_repository.py` module docstring states it is intentionally unused by current bot runtime and contains no SQL/connection/migration.
- `ProductOwnerKey` derives exact user_id + generation_id from immutable `UserDataContext`.
- `ProductUnitOfWork.list_snapshots(limit=12)` describes snapshots for that generation.
- `ProductRepository.unit_of_work(context, write=...)` requires captured context and rejects non-ACTIVE/mismatched generations by contract.
- No concrete adapter was found in the reviewed source set.

**Gap:** Protocol/DTO presence is not runtime enforcement. The existing `bot.py` financial history call site still invokes legacy storage functions.

**Required target:** implement and verify adapters only after source/schema approval; migrate callers and close G12-003/G12-004 with evidence and contract tests.

### F-115-07 — application ports do not yet define consent/archive contracts

**Severity:** MEDIUM / contract gap  
**Evidence:**
- `application_ports.py` exposes Clock and OperationalReadModel only.
- `product_repository.py` defines product UoW but no consent event repository or archive maintenance contract.
- `readiness_contracts.py` defines schema readiness/report contracts but does not itself enforce legal retention, archive isolation or consent event ordering.

**Gap:** there is no reviewed application port in the inspected files for consent event append/read, effective-state projection, deletion receipt, or privileged archive maintenance.

**Required target:** define narrow purpose-bound interfaces only after retention/legal decisions, G34 integration and owner approval. Do not create source modules under this audit.

### F-115-08 — external deletion limits are acknowledged, but evidence lifecycle remains unresolved

**Severity:** HIGH / product disclosure and scope  
**Evidence:**
- `revoke_privacy_consent` docstring says Telegram chat history and provider logs are outside this application's DB and cannot be removed by this function.
- `delete_account_data` intentionally retains payment ledger; account deletion handler handles Telegram subscription cancellation separately.
- G113/G114 require provider/backup copies and retained payment records to be evaluated separately.

**Gap:** local DB deletion is not proof of deletion from Telegram, AI provider logs, infrastructure backups, GitHub logs or payment/provider records. Exact provider controls and legal treatment have not been verified in this source audit.

**Required target:** map each external recipient/provider, actual contractual role, data categories, retention/deletion API, backup lifecycle and user-facing disclosure. Never claim universal deletion based solely on local transaction success.

## 4. Traceability to accepted architecture

| Requirement | Source state | Finding |
|---|---|---|
| D-03 exact ACTIVE generation authorization | legacy handler passes user_id only | F-115-01, F-115-02 |
| D-03 composed consent + generation + snapshots read | separate calls | F-115-01 |
| D-03 shared revoke/read lifecycle fence | no fence in legacy handler path | F-115-04 |
| A2 no legacy snapshots in new history | current runtime still reads legacy table | F-115-01, F-115-02 |
| B3 append-only accepted/revoked events | mutable privacy_acceptances row | F-115-03 |
| B3 minimal deletion receipt | not present in reviewed path | F-115-04, F-115-05 |
| G34 versioned revoke/delete procedure | direct legacy storage calls | F-115-04, F-115-05 |
| Generation-bound product adapter | Protocol only; no runtime use | F-115-06 |
| Legal retention and provider treatment | unresolved | F-115-08 |

## 5. Priority remediation backlog (no implementation authorized)

| Priority | Work item | Dependencies | Approval required |
|---|---|---|---|
| P0 | Finalize legal basis, categories, triggers, retention and provider treatment | G113/G114 legal review | Legal review + owner sign-off |
| P0 | Owner review/approval of G34 lifecycle states and procedures | D-01–D-10 decisions | Explicit owner decision |
| P0 | Finalize consent event/receipt subject-link and retention contract | B3 + G113/G114 | Legal + owner + schema approval |
| P1 | Design composed consent/generation/product read UoW and caller migration | D-03 approved; G34 dependencies | Source/API approval |
| P1 | Design isolated legacy archive and migration verification | A2 approved; retention policy | Schema + production DB approval |
| P1 | Define consent event and deletion receipt repository ports | Legal contract + G34 | Source approval |
| P1 | Migrate /financial_history and close G12-003/G12-004 | adapters + tests | Source approval + test window |
| P2 | Integrate revoke/account deletion saga and provider data inventory | G34 + legal/provider review | Source + schema + production approval |
| P2 | SQLite/PostgreSQL parity and concurrency tests | implementation complete | Test/Actions approval |

## 6. Important distinctions

1. **Existing source behavior is not the approved target.** The current direct user_id paths remain legacy until safely migrated.
2. **Approved A2/B3 are architecture decisions only.** They do not authorize DDL, source code, production data operations or test execution.
3. **D-03 approval is narrow.** It does not approve G34, all D-01–D-10 decisions or final retention durations.
4. **No production data was inspected.** This report says nothing about actual row counts, whether the SQLite DB contains data, or what is stored in provider backups.
5. **No legal conclusion is made.** G113/G114 remain open pending qualified review and owner sign-off.

## 7. Next safe documentation step

Prepare G116: a field-to-caller-to-acceptance traceability matrix for:
- consent events and projection;
- financial snapshot owner scope;
- legacy archive access and purge;
- deletion receipt and G34 lifecycle records;
- external provider/backup deletion boundaries.

G116 should identify exact source callsites and proposed test IDs, but must not edit source or run tests.

## 8. Execution record

- Read-only source review completed for the exact branch and blob SHAs listed in §2.
- Findings recorded; no source files edited.
- No DDL, schema migration, DB reads/writes, production access, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing timing and explicit approval restrictions remain in force.

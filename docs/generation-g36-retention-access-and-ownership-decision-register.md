# G36 — retention, access and table-ownership decision register

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static decision proposal; no legal policy, DDL, migration, DB operation or owner approval.

## 1. Purpose and evidence boundary

G36 decomposes G33 blockers B10-B11 into concrete decisions. It does not choose statutory retention periods, declare legal compliance, approve table ownership, or authorize schema changes.

Static G25 manifest readback:
- 37 logical table entries;
- 20 marked `confirmed`, 3 `review`, 3 `blocked`, 11 `new`;
- `confirmed` means the manifest's proposed classification is internally settled; it is not legal approval, owner approval of the full manifest, or proof of physical schema;
- 3 blocked AI tables: `ai_usage`, `ai_requests`, `ai_request_reconciliation_confirmations`;
- 3 review tables: `user_answers_v2`, `plan_diagnostic_links`, `subscriptions`;
- 11 proposed new foundation/journal tables remain new and require design/owner decisions before DDL.

G28 still lists D-01 through D-10 as open. G36 does not infer a decision from the G25 label or from silence.

## 2. Data classification and proposed access matrix

Roles below are proposed least-privilege roles, not existing database grants.

| Data class / objects | Runtime bot | Background worker | Support operator | Security/admin | Migration operator |
|---|---|---|---|---|---|
| PRODUCT financial profile, answers, snapshots, plans, tasks, expense reports | scoped CRUD for active generation only | exact generation-scoped task/reminder operations | no routine raw-data access | time-bound audited access only when necessary | isolated, read-only source then approved batch writes |
| PAYMENT payments, charge events, intents, subscription chains | minimum checkout/status access | only exact scheduled payment action | masked status/ref only | restricted reconciliation/refund authority | separate payment migration approval |
| CONSENT_EVIDENCE grants/revokes and terms evidence | read current effective consent; append events through dedicated service | read only the consent needed for the action | no routine access to raw evidence | restricted audit access | separate evidence migration approval |
| OPERATIONAL lifecycle/external journals | append/read own operation state | claim only allowed operation/step and append events | safe codes/status only | audited recovery/review actions | no ordinary access |
| MIXED_QUARANTINE AI accounting/request tables | no new writes until split approved | no new writes until split approved | none | read-only investigation under explicit authorization | quarantine; no automatic backfill |
| Secrets, tokens, DSNs, raw prompts and financial answer payloads | never in journals/logs | never in journals/logs | never | secret-management channel only; not copied into audit | never export |

Controls required regardless of role:
- deny by default; separate service identities and database roles;
- no shared superuser credential in runtime configuration;
- no direct support access to raw financial answers or Telegram charge IDs;
- every privileged read/export/recovery action has actor, purpose, scope, timestamp and result code in a separate access audit;
- exports are disabled by default; if specifically authorized, time-limit, minimize, encrypt and record them;
- redact identifiers and provider references in logs; use keyed opaque references where correlation is required;
- production access and schema privileges are not implied by this proposal.

## 3. Retention decision matrix — durations deliberately unresolved

No numeric retention period is selected in G36. Each duration must be approved against purpose, Russian legal requirements applicable to the actual operator/model, accounting/payment obligations, consumer claims, security needs and provider contracts.

| Record class | Proposed lifecycle rule | Required owner decision |
|---|---|---|
| Current PRODUCT data | retain while account/service purpose and valid generation permit; delete/close on approved lifecycle procedure | purpose, maximum inactivity period, deletion completion SLO |
| Completed expense breakdown | retain only for the already specified product period (currently 30 days); deletion must be generation-scoped | confirm expiry job, timezone, backup expiry and user-visible wording |
| Temporary debt/savings FSM drafts | memory-only; clear on cancel/restart/privacy action according to handler contract | confirm operational behavior and whether any recovery is needed (default: do not persist) |
| PAYMENT source records and refund evidence | preserve separately from PRODUCT deletion; retention must be derived from approved legal/accounting/provider obligations | D-04 and D-10; define each payment/event/review/charge-chain class |
| CONSENT_EVIDENCE | append-only grant/revoke/version evidence with minimized identity reference; not silently overwritten by current-consent projection | D-03 and D-02; retention after revoke/delete, key destruction and proof obligations |
| Lifecycle and external operation audit | append-only business/security event metadata; no financial answers, prompts, charge IDs, tokens or evidence bodies | define event-specific TTL, legal hold, archival and purge authority |
| Notification outbox | keep delivery state only as long as needed for retry/reconciliation and audit; delete rendered payload/variables when no longer needed | delivery SLO, unknown-send resolution, template-variable minimization |
| AI request/accounting | separate per-user quota from global spend ledger; raw prompt/output not placed in generic operation journal | D-05; provider billing evidence, request metadata TTL and prompt/output handling |
| Security/access audit | retain privileged-access evidence independently of user product deletion where lawful and necessary | retention, reviewer roles, incident/legal-hold policy |
| Backups and snapshots | bounded retention; deletion tombstones replayed before workers or reads after restore | D-09; backup TTL, restore test, replay cursor and completion proof |
| Quarantine tables/rows | no operational use; encrypted, restricted, time-bounded holding only if a documented purpose exists | explicit disposition: map, retain, delete or continue quarantine; no indefinite default |

A retention policy must specify, per record class: purpose, legal basis/contractual basis as reviewed by counsel, trigger, TTL, purge mechanism, exceptions, backup expiry, evidence of deletion and owner. A single blanket TTL for all journals is not acceptable.

## 4. Audit immutability and deletion boundary

Append-only means ordinary application roles cannot UPDATE/DELETE audit evidence. It does not mean indefinite retention or immunity from lawful erasure obligations.

Proposed separation:
1. Business journals store opaque references and allowlisted codes only.
2. A separately governed key service holds HMAC/encryption key versions and access policy; key custody/rotation/recovery is D-02.
3. Deletion tombstones/ledger are independent of the product database and replayed before any restored worker starts; provider, region and failure-domain choice is D-01/D-09.
4. Consent evidence is a separate bounded context; whether minimal proof survives account deletion and for how long is D-03/D-10, not a technical default.
5. Where deletion requires removal of linkability, the design must specify whether the opaque subject reference is erased, cryptographically destroyed or retained under an approved exception. Do not silently retain a stable user identifier in an “append-only” table.
6. Legal holds, accounting records and payment evidence are explicit exception classes, not blanket exceptions for all user data.

## 5. G25 ownership disposition

### 5.1 Static classification only

The 20 G25 `confirmed` entries may be used as the current static working proposal for callsite/schema review. They are not permission to backfill or create constraints. Before migration, validate every table against actual DDL, foreign keys, indexes, triggers, all read/write paths and generation ownership.

### 5.2 Review rows

| Table | Current proposal | Required evidence before decision |
|---|---|---|
| `user_answers_v2` | PRODUCT review | exact schema, row counts, whether live code reads/writes it, overlap with `user_answers`, deterministic mapping or quarantine |
| `plan_diagnostic_links` | PRODUCT review | both parent schemas, exact composite ownership, orphan/duplicate handling and all callsites |
| `subscriptions` | PAYMENT review | prove payment source-of-truth boundary, entitlement projection reads, all writers, deletion/refund/renewal behavior |

### 5.3 Blocked AI rows

| Table | Blocker | Required split |
|---|---|---|
| `ai_usage` | combines global monthly spend with per-user quota | separate global cost ledger from generation-scoped user quota; specify transaction and reset boundaries |
| `ai_requests` | provider reservation/reconciliation mixed with product context | correlate to external operation ID without copying prompts or financial content; keep provider spend reservation separate |
| `ai_request_reconciliation_confirmations` | links manual review to mixed request semantics | define immutable review evidence, exact operation/request ownership, role restrictions and resolution CAS |

Blocked rows remain quarantined: no generation backfill, no new DDL assumption, no automatic classification.

### 5.4 New rows

All 11 `new` rows are proposed additions, not existing tables and not authorized schema. Their existence, names, constraints and ownership must be approved after D-01..D-05, D-08 and D-09 are resolved as applicable. In particular:
- external deletion ledger provider and failure domain are unresolved;
- immutable consent evidence key custody and retention are unresolved;
- generic external operation notification table remains intent-only under the current DTO/UoW;
- lifecycle notification outbox is distinct and requires its own delivery recovery contract.

## 6. Decision register to close B10-B11

| Decision | Owner input needed | Evidence after decision |
|---|---|---|
| R-01 Audit retention | per-class TTL, archival, legal hold, purge owner | approved retention matrix and purge/restore tests |
| R-02 Audit access | runtime/worker/support/security roles and break-glass rules | grants matrix, access audit and negative permission tests |
| R-03 Recipient/subject references | HMAC vs hash, key version, rotation and destruction | D-02 key design and re-identification threat review |
| R-04 Consent evidence | what minimum evidence survives revoke/delete, TTL and lawful basis | D-03/D-10 approved lifecycle and tests |
| R-05 Payment retention | payment/charge/refund/renewal evidence classes and TTL | D-04/D-10 approved payment retention schedule |
| R-06 AI accounting | global spend vs per-generation quota split, provider metadata TTL | D-05 approved schema boundary |
| R-07 Review tables | disposition of user_answers_v2, plan_diagnostic_links, subscriptions | schema/callsite proof and owner-approved table map |
| R-08 Quarantine | AI tables disposition and quarantine maximum | written map/delete/hold decision, no indefinite silent retention |
| R-09 New foundation tables | approve or revise 11 proposed rows | versioned owner-approved manifest before DDL |
| R-10 Backup/deletion replay | backup TTL, independent tombstone provider, restore order | D-01/D-09 restore and deletion replay evidence |

## 7. Adapter gate updates

Before SQLite/PostgreSQL adapters or DDL are accepted:
- G25 must be superseded by an owner-approved versioned manifest, with every table either approved, explicitly quarantined or explicitly excluded;
- review/blocked rows must have documented dispositions; no unresolved MIXED row can enter a generation backfill;
- each table needs physical PK/FK/unique/index/check map and read/write callsite coverage;
- each journal needs least-privilege roles and retention policy, including backup/restore treatment;
- no raw prompts, financial answers, charge IDs, invoice payloads, access tokens, DSNs or connection strings in generic journals;
- migrations must fail closed if a table's approved ownership or schema fingerprint differs from the manifest.

## 8. Verification and safety

- G25 JSON parsed and counted from the exact integration branch readback: 37 entries (20 confirmed, 3 review, 3 blocked, 11 new).
- G28 and G32 read back; G28 still records D-01..D-10 open.
- G36 is a proposal only. No retention period, legal basis, owner approval or role grant has been asserted.
- No source code, DDL, database, migrations, runtime tests or GitHub Actions executed.
- No production, Neon, Infrlo, secrets, Telegram/payment API, deployment or PR workflow touched.

# G293 — approved O292 decisions and remaining evidence register

Дата: 2026-12-24  
Репозиторий: `golenkov011/anti-poverty-bot`  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `3485d05a840c6ec3e8e26d226236ad1bd00c3d7e` (G292)  
Тип работы: documentation-only; records explicit owner approval; no implementation or test authorization.

## 0. Назначение

G293 фиксирует прямое решение владельца: **все O292-01..O292-14 утверждены в рекомендованных формулировках G292 без изменений**.

Approval source: owner response in project conversation dated 2026-12-24: «Утверждаю все».

Approved decision packet:
- `docs/generation-g292-wp01-owner-decision-packet-lifecycle-ai-reminders-payments-retention.md`
- G292 commit: `3485d05a840c6ec3e8e26d226236ad1bd00c3d7e`
- G292 blob SHA: `dd8635fa101253cbe7051012a91ddb6a1f01fe2c`

G293 is a decision record, not an implementation authorization. All scope boundaries in G292 remain in force.

## 1. Approval register

| G293 ID | Approved decision | Resulting contract |
|---|---|---|
| O292-01 / G34-O1 | Canonical lifecycle state machine | Explicit finite lifecycle states/transitions; lifecycle state remains separate from authorization fence and ExternalOperation state; unknown legacy states fail closed. |
| O292-02 / G34-O2 | Safe retry evidence | Retry only with durable proof no external effect began or provider-confirmed idempotency; ambiguous outcomes remain UNKNOWN/NEEDS_REVIEW. |
| O292-03 / G34-O3 | Immutable versioned procedure graphs | Published graph versions are immutable; instances bind to exact version/revision; migration is explicit and compatibility-checked. |
| O292-04 / G34-O4 | Separate notification worker | Notification dispatch responsibility is separate from lifecycle transitions; dispatch still requires fence-first atomic authorization + ExternalOperation marker; no concurrent old/new dispatcher during cutover. |
| O292-05 / G34-O5 | Legacy APPLIED quarantine | Ambiguous legacy APPLIED records are quarantined/NEEDS_REVIEW; no automatic replay or inferred success; reconcile against authoritative history. |
| O292-06 / O203-06 | AI quota and spend accounting | Durable request identity; reserve quota and estimated project cost before invocation in the shared UoW; settle against usage evidence; release only with proof invocation never started; ambiguous calls retain reservation; user quota and project spend cap are independent pre-invocation limits; policy/pricing version is fixed per request; deterministic Rq/Ac/U order. |
| O292-07 | Reminder lifecycle and D-06/R241 | Disable-if-present does not recreate deleted settings; deletion/revoke is distinct; occurrence identity/revision is durable; fence/consent/entitlement/task+generation/schedule checks and ExternalOperation marker are atomic; marker-vs-close precedence follows O246; timeout is not proof of non-send; explicit IANA timezone; DST gap moves to first valid instant after gap; DST fold chooses first occurrence/earlier offset; UI distinguishes pending/unknown/sent states. |
| O292-08 | Payment close precedence | Account close/revoke and payment lifecycle share fence-first/payment serialization; close winning before payment boundary prevents new entitlement; already confirmed provider payment is ledgered and routed to approved compensation/review; payment winning first is subsequently closed by account-close policy; no bypass of PaymentTransactionCapability/P. |
| O292-09 | Refund semantics | Refund is a distinct ExternalOperation effect from cancellation; workflow correlation may be shared; amount/currency/charge/recipient are immutable evidence; no blind retry after ambiguous outcome; finalize only on matching authoritative provider evidence. |
| O292-10 | Recurring subscription model | Chain identity is separate from each charge identity; each renewal has immutable charge identity; cancellation stops future renewals but does not by itself revoke an already-paid period; paid-through entitlement and cancellation completion require provider contract/evidence. |
| O292-11 | Payment evidence retention principles | Separate mandatory accounting/payment evidence from profile, financial answers, chat and marketing data; category-specific purpose, basis, minimum fields, retention trigger/period and access; no assumed indefinite retention. |
| O292-12 | AI evidence/data minimization | Retain only minimum quota/cost/consent/dispute evidence; no prompt/output/chat retention in billing/audit absent a separately justified basis; UNKNOWN evidence retained only through approved reconciliation/retention window. |
| O292-13 | Identity, key lifecycle, test isolation and backups | Preserve O150 identity/fingerprint; versioned HMAC keys outside DB/logs with rotation/overlap; isolated test DB; backup RPO/RTO, region and retention require evidence-based selection. |
| O292-14 | Deletion, legal hold and consent/audit | Category-based deletion matrix; block future provider effects before deletion; legal hold only on specific verified basis, bounded scope/period and access control; no universal hold exception. |

These approvals incorporate G34 O1..O5 and O203-06 as recommended in G292. They do not reopen or modify earlier approved O150, O203-01..05, O246, O282, G148, A2, B3 or D-03 model C.

## 2. Numerical and evidence gates still open

Approval of policy does not create missing numerical values or prove external/legal facts.

### 2.1 AI commercial parameters — owner input required

Still not set:
- exact monthly AI request quota for each free/paid tier;
- exact global project spend cap and its period (e.g. calendar month);
- whether any warning threshold is required before the cap.

Until those values are explicitly set, AI accounting architecture can be designed, but production invocation policy and commercial limits are not fully configured. Do not invent values from earlier price hypotheses.

### 2.2 Provider evidence — Telegram Stars

Must verify against current authoritative Telegram documentation/provider behavior before adapter implementation:
- refund API request/result shape, amount representation and currency semantics;
- what authoritative refund history/evidence is available and whether it is complete;
- recurring chain identifier semantics versus individual charge identifiers;
- cancellation acknowledgement, renewal events and exact paid-through/expiry behavior;
- idempotency/reconciliation guarantees and what can be concluded after timeout.

No live provider call is authorized by G293. Documentation research may be performed separately; no provider-side mutation.

### 2.3 Legal/retention evidence

Qualified legal review remains required for actual operator status, jurisdiction and applicable obligations:
- legal basis and exact retention period for payment/accounting evidence;
- consent/withdrawal evidence and audit retention;
- AI request metadata and provider billing/dispute evidence;
- deletion scope, subject rights, legal hold basis and expiry;
- data region/localization and backup requirements.

G293 approves data-minimization and category-separation principles, not a legal conclusion or any exact retention period. No indefinite retention is approved.

### 2.4 Security/operations parameters

Still need evidence-backed design choices:
- HMAC key owner, rotation cadence, overlap and emergency revocation;
- backup RPO/RTO and restore rehearsal requirements;
- region choice after legal and recovery requirements are known;
- disposable PostgreSQL test environment matching supported production major version and isolation;
- retention expiry behavior for unresolved UNKNOWN operations, coordinated with provider history availability and legal basis.

No secrets, keys, Neon branches, backups, regions or test DBs may be changed under this approval.

## 3. Impact on G291 stages and WP01-D

G293 closes the **owner-decision portion of S1** for the decisions listed in G292. It does not declare all of S1 complete: numeric AI parameters and remaining owner operational inputs in §2.1/§2.4 still require explicit values.

S2 remains open pending legal and provider evidence. Therefore WP01-D cannot yet be declared closed.

Next documentation-only work may:
1. translate approved policies into a consolidated cross-domain transaction contract;
2. map each approved lifecycle/payment/AI/reminder transition to the already-approved fence-first and ExternalOperation architecture;
3. keep all provider/legal-dependent branches explicitly conditional until evidence is attached;
4. produce a decision-to-invariant traceability table for G290 I-01..I-10;
5. prepare a short owner-input register for the missing numerical values, without inventing defaults.

Before implementation, a fresh source-to-resource manifest and current caller/writer fingerprints are still required. Approved architecture is not evidence that the current legacy runtime complies.

## 4. Invariant closure status

| G290 invariant | Effect of O292 approval | Still required before closure |
|---|---|---|
| I-01 authorization fence | Lifecycle/reminder/payment policy now agrees with fence-first precedence | Complete callsite coverage, persistent adapter/runtime wiring, concurrency proof |
| I-02 one lock owner | P remains solely owned by PaymentTransactionCapability | Remove/prove absence of duplicate acquisition in all selected callers |
| I-03 one physical transaction | Atomic pre-dispatch composition policy accepted | One actual session/UoW across each domain capability; failure/cleanup verification |
| I-04 canonical provider-effect lease | UNKNOWN/quarantine/no-blind-retry policy accepted | ExternalOperation persistence, adapter wiring and provider evidence |
| I-05 deterministic AI order/quota | O203-06 policy and deterministic Rq/Ac/U order accepted | Numeric quotas/cap; schema/ledger design; reconciliation/settlement contention proof |
| I-06 payment close precedence | Close/payment winner policy accepted | Payment deletion callers use common serialization; provider evidence and two-session tests |
| I-07 no reminder resurrection | Disable/delete distinction and occurrence revision policy accepted | Worker/adapter implementation and stale-list tests |
| I-08 task/generation lifecycle | G34 state machine and immutable graph policy accepted | Legacy mapping, CAS/version/session design and concurrency tests |
| I-09 uncertain external result | UNKNOWN and reconciliation policy accepted | Provider-specific evidence and failure-injection tests |
| I-10 privacy/retention | Data-minimization/deletion principles accepted | Qualified legal matrix, exact periods/bases and verified provider-side history |

No invariant is marked technically proven by a policy approval.

## 5. Permission register — unchanged

G293 records owner decisions only. It grants no new permission:
- no source-code changes;
- no test authoring or execution, compile, lint or Actions;
- no SQL/DDL/schema/migrations;
- no DB/Neon operations;
- no Telegram/provider API calls or live billing/refunds;
- no Infrlo/production config, restart or deployment;
- no merge, PR retarget/close or workflow changes.

Each implementation, test authoring/execution, schema, DB, provider, production and rollout action still requires separate exact approval. “Утверждаю все” applies to O292-01..14 decision wording only.

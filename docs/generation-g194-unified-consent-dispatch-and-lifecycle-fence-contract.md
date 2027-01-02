# G194 — Unified Consent, Dispatch Authorization and Lifecycle Fence Contract

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** architecture-only synthesis; documentation change only; owner decisions and separate implementation approval required.

## 1. Purpose

G194 consolidates the authorization and lifecycle boundaries identified in G170, G172, G192 and G193, with the related AI accounting, privacy and deletion findings in G184, G191, G179 and G193.

The goal is to prevent four classes of invalid state:

1. an AI request is dispatched after the relevant consent has been revoked;
2. a stale consent interaction records acceptance of a notice version the user was not shown;
3. privacy/account closure deletes evidence for an external operation that may already have started or incurred cost;
4. one workflow advances or cleans up data while another workflow still owns an unresolved external effect.

G194 defines a candidate shared per-user serialization boundary. It does **not** approve G34, choose outstanding D-01..D-10/O-113 decisions, authorize source/schema/test changes, or establish production readiness.

## 2. Evidence basis and limits

This contract is grounded in the following branch documents and their stated source snapshots:

- G170: candidate G34 ↔ ExternalOperation cross-context transaction contract.
- G172: G34 procedure-step coverage against current source.
- G179: privacy notice to storage/deletion conformance.
- G184: AI accounting schema and revocation cross-review.
- G191: AI provider failure, reservation and answer-delivery audit.
- G192: consent revocation race and AI dispatch authorization gap.
- G193: version-bound privacy consent and stale keyboard audit.

The underlying findings are static source analysis. The race interleavings are possible transaction schedules inferred from source boundaries, not observed live incidents. No concurrency test, provider call, Telegram API call, database inspection or production operation is asserted by this document.

## 3. Separate authorities — one user fence, distinct state machines

A shared per-user fence is a serialization mechanism, not a new aggregate that absorbs every workflow. The following authorities remain separate.

### 3.1 Consent authority

Owns:
- current privacy-notice version and exact content hash;
- current privacy-consent generation/version;
- separate AI-consent state and version;
- version-bound, single-use acceptance challenges;
- revocation state and the authorization generation against which new work is checked.

Consent state answers **whether a new processing action may be authorized**. It does not own provider billing, payment entitlement, deletion completion or external-operation reconciliation.

### 3.2 AI request/accounting authority

Owns:
- AI request identity and purpose-limited input schema;
- quota/cost reservation and settlement;
- durable provider invocation boundary;
- provider outcome, UNKNOWN/reconciliation and minimum accounting evidence;
- answer-delivery state, separately from provider completion.

An AI request must carry the exact consent-generation snapshot that authorized it. Settlement must never recreate or reactivate consent.

### 3.3 ExternalOperation authority

Owns the provider-effect identity, claim/lease/fencing, invocation attempt, trusted provider evidence, UNKNOWN/reconciliation and operation audit for effects integrated through the generic ExternalOperation mechanism.

The already approved PAYMENT identity and envelope invariants remain intact. In particular:
- a PAYMENT operation remains `generation_id = NULL`;
- G34 generation identifiers do not enter PAYMENT canonical identity or fingerprint;
- raw Telegram charge identifiers do not enter generic lifecycle audit;
- payment cancellation/refund remain distinct provider effects, correlated only by the approved opaque workflow reference.

This document does not assume that the current P0 implementation already has a persistent adapter or that AI operations are already supported by the PAYMENT domain. Any AI-domain integration is a separate design and approval item.

### 3.4 G34 lifecycle authority

Owns:
- immutable procedure/version and step graph;
- generation close fence;
- durable operation and step state;
- deletion-ledger event and verified receipt;
- bounded cleanup checkpoints and postconditions;
- final CLOSED/COMPLETED state and notification intent.

G34 owns whether the account/privacy lifecycle may progress. It does not independently dispatch Telegram or AI provider calls.

## 4. Candidate shared per-user serialization boundary

Introduce one logical **UserAuthorizationFence** (name is conceptual, not an approved source API). It serializes consent mutation and authorization of new user-scoped processing.

The fence must be enforceable in both SQLite and PostgreSQL, including multi-process PostgreSQL execution. A process-local asyncio lock or an initial handler-level consent check is not sufficient.

### 4.1 Fence identity and version

Candidate state:
- stable user/account subject key;
- monotonically increasing authorization generation (or equivalent non-reusable version);
- current privacy-consent version and notice hash;
- current AI-consent version/state;
- close/revocation state;
- row version/CAS token for stale-worker rejection.

The exact persisted representation, key management and retention require owner/legal and schema approval. Do not infer a retention period.

### 4.2 Operations that must serialize through the fence

At minimum:
- accept privacy consent;
- consume a version-bound privacy acceptance challenge;
- revoke privacy consent;
- accept AI consent;
- revoke AI consent;
- reserve/authorize a new AI request;
- commit the durable AI provider-dispatch marker;
- prepare a lifecycle close/revoke operation;
- any new user-scoped work whose authorization depends on current consent or an open lifecycle generation.

A request handler may perform preliminary reads for user experience, but preliminary reads are not authorization. The durable decision must be made under the shared fence.

### 4.3 Candidate linearization rules

The durable transaction determines the winner:

- If revocation commits before AI reservation/dispatch authorization, the new reservation/dispatch is rejected.
- If reservation exists but the durable invocation marker has not committed, revocation prevents the provider call from starting; the reservation is safely cancelled/closed according to the approved state machine.
- If the invocation marker commits first, the operation is already in-flight. Revocation blocks subsequent dispatches but must preserve minimum evidence until provider outcome/cost is resolved.
- If privacy revoke commits before AI-consent acceptance, AI-consent acceptance fails; no orphan AI-consent row may be recreated.
- If a stale acceptance challenge is consumed after the notice version/hash changes, acceptance fails and the current notice must be presented again.
- If account close wins the fence, no new user-scoped operation may be authorized against the closing generation.

The transaction boundary and provider invocation boundary must be explicit. No network call occurs while a database transaction or row lock is held.

## 5. Version-bound privacy consent

G193's stale-keyboard issue is resolved conceptually by a challenge, not by changing the button label alone.

A candidate acceptance challenge is bound to:
- clicking Telegram user;
- exact privacy notice version;
- exact notice-content hash;
- expiry;
- single-use challenge identifier/state.

Acceptance must atomically:
1. acquire the user authorization fence;
2. confirm the challenge belongs to the clicking user;
3. confirm it is unexpired and unused;
4. confirm its version/hash still matches the active notice;
5. consume it exactly once;
6. persist consent evidence for that exact version/hash;
7. append the corresponding audit event within the same transaction.

A stale or replayed challenge must not silently accept the current notice. It should cause the current notice to be shown again.

The challenge mechanism must also serialize against privacy revoke. A stale acceptance cannot restore consent after a revoke that committed first.

The exact consent evidence fields, legal notice wording, proof standard and retention period remain subject to D-03/D-10, G34 and O-113 decisions.

## 6. AI request authorization and dispatch protocol

Candidate AI flow:

### Phase A — reserve and authorize

One transaction under UserAuthorizationFence:
1. verify the account/generation is open;
2. verify current privacy consent and separate AI consent;
3. verify active paid entitlement and request eligibility;
4. bind the request to exact consent generation, notice version/hash and AI-consent version;
5. reserve quota/cost using the approved provider/model pricing policy;
6. create the durable AI request record in a state that cannot yet be mistaken for provider invocation;
7. commit.

If any consent/fence check fails, no reservation eligible for dispatch is created.

### Phase B — durable dispatch authorization

Immediately before provider I/O, a second short transaction:
1. reacquire the same user fence;
2. verify the request's consent generation still matches current authorization;
3. verify no revoke/close fence superseded it;
4. record a durable invocation-start marker and fencing/version token;
5. commit.

Only after commit may the provider call begin. If revoke/close wins before this transaction, no provider call occurs.

If the process crashes after the marker commits, outcome is UNKNOWN unless trusted evidence proves the call did not start. Do not blindly retry.

### Phase C — provider result and settlement

After provider I/O, a new transaction:
1. validate exact request identity and invocation fence;
2. record available provider outcome/usage evidence;
3. settle or preserve the reservation according to the verified accounting rules;
4. move uncertain outcomes to UNKNOWN/NEEDS_REVIEW;
5. preserve only the minimum approved accounting evidence;
6. append the operation/audit event;
7. commit.

Settlement must not restore privacy consent or AI consent, and must not reopen a closing generation.

### Phase D — answer delivery

Provider completion and Telegram answer delivery are separate outcomes. G191's delivery gap remains:
- provider success must not be conflated with answer delivered;
- a Telegram send failure must have an explicit delivery/recovery policy;
- retrying answer delivery must not call the AI provider again or double-charge;
- consent revocation/closure must be applied to answer delivery according to an explicit owner/legal policy.

No answer text or financial profile should be retained merely to simplify delivery recovery unless that retention is separately justified and approved.

## 7. Revocation and closure semantics

### 7.1 AI-only revoke

AI revoke:
- acquires the shared user fence;
- prevents new AI reservations and dispatch markers;
- revokes only AI consent;
- does not delete diagnostic data, unrelated product data or paid subscription state;
- preserves minimum evidence for already-started AI calls until their outcome is resolved, subject to approved policy.

### 7.2 Full privacy revoke

Privacy revoke:
- acquires the same fence;
- prevents new consent-dependent processing;
- revokes privacy and AI consent in a serialized result;
- applies the approved data cleanup policy;
- does not implicitly cancel Telegram subscription auto-renew;
- does not erase evidence required to resolve an already-started provider operation.

The exact data categories retained/deleted remain governed by D-03/D-05/D-09/D-10 and O-113. No new retention duration is proposed.

### 7.3 Account deletion

Account deletion is a G34 lifecycle procedure, not a synonym for privacy revoke.

Candidate ordering:
1. acquire the shared user fence and create the durable close intent/fence;
2. stop authorization of new user-scoped work;
3. enumerate already-started external operations and classify each as terminal, in-flight or UNKNOWN;
4. reconcile required payment/provider effects through their owning operation mechanism;
5. append the required deletion-ledger event and verify its exact receipt;
6. only then perform bounded cleanup with durable checkpoints;
7. verify product, consent, AI and payment postconditions;
8. finalize generation CLOSED/COMPLETED and enqueue notification intent.

No cleanup step may run before the required ledger receipt. UNKNOWN external effects block the lifecycle step that depends on them. A lifecycle retry must resume from durable step/operation state and must never re-dispatch an already-started provider effect merely because the lifecycle worker restarted.

The exact procedure graph, step vocabulary, skip rules, ledger semantics and close behavior remain subject to G34-O1..O5 approval.

## 8. Locking and transaction-order constraints

G175/G180 identified existing lock-order and transaction-boundary gaps, including a PostgreSQL AI reconciliation lock inversion. G170's candidate cross-context order has not been proven globally safe.

Therefore G194 does **not** declare a final global lock order.

Before implementation, a single lock-order inventory must cover:
- UserAuthorizationFence;
- lifecycle generation/operation/step rows;
- payment_user_locks and payment/intent/subscription/chain rows;
- ExternalOperation rows, aliases and audit/outbox;
- AI request, reconciliation confirmation and usage rows;
- product/reminder state that can race with close/revoke.

Required rules:
- publish one deterministic global order for every overlapping transaction;
- ensure no path acquires the same resources in reverse order;
- use one connection and one transaction for each atomic local transition;
- do not nest existing high-level storage functions that open/commit their own connections inside a new UoW;
- no Telegram/AI/provider/network I/O inside a transaction;
- use conditional updates/CAS and exact rowcounts for stale-worker rejection;
- test PostgreSQL concurrency and SQLite parity with independent connections/processes.

If a consistent order cannot be established, split the transaction boundary and use durable handoff/outbox state rather than relying on deadlock retries.

## 9. Data minimization and evidence separation

The shared fence must not become a reason to retain excessive personal data.

Keep separate:
- consent proof (notice version/hash, acceptance event and approved evidence);
- AI accounting evidence (request identity, model/provider/tariff identity, reservation/usage/cost evidence);
- provider operation evidence (opaque operation identity, state, trusted result);
- lifecycle deletion evidence (generation, ledger event/receipt, cleanup checkpoint).

Do not copy raw Telegram charge IDs, chat content, exact financial answers or unnecessary profile fields into generic lifecycle audit.

AI provider payload minimization, redaction and the discrepancy between exact financial values and prior anonymization wording remain open from G178/G186. G194 does not select the payload policy. Provider pricing and authoritative usage evidence gaps from G185 also remain open.

## 10. Consolidated acceptance matrix

### Consent and stale interaction
- G194-C01: AI consent cannot be created unless the exact current privacy consent is valid in the same serialized transaction.
- G194-C02: a stale notice challenge cannot accept a newer notice version/hash.
- G194-C03: challenge is user-bound, expiring and single-use.
- G194-C04: concurrent acceptance and revoke produce one deterministic serial order.
- G194-C05: stale workers cannot overwrite a newer authorization generation.

### AI dispatch and accounting
- G194-AI01: privacy revoke before reservation prevents reservation and provider dispatch.
- G194-AI02: AI revoke before dispatch marker prevents provider dispatch.
- G194-AI03: revoke/close after dispatch marker blocks new work but preserves minimum in-flight accounting evidence.
- G194-AI04: provider success after revoke settles/reconciles without restoring consent.
- G194-AI05: provider timeout/crash after invocation marker becomes UNKNOWN; no blind retry.
- G194-AI06: answer delivery retry cannot repeat provider invocation or duplicate cost.
- G194-AI07: revoked/closed state applies to answer delivery under an explicitly approved policy.

### Lifecycle and external operations
- G194-L01: account close fence prevents all new user-scoped authorizations.
- G194-L02: unresolved external operations block dependent lifecycle cleanup/progression.
- G194-L03: deletion cleanup cannot begin before exact ledger receipt verification.
- G194-L04: lifecycle restart resumes from durable step state without repeating provider effects.
- G194-L05: payment ExternalOperation identity remains independent of G34 generation identity.
- G194-L06: privacy revoke does not implicitly cancel paid subscription auto-renew.

### Transactions, concurrency and retention
- G194-T01: one documented global lock order has no reverse acquisition path.
- G194-T02: each atomic transition uses one connection/UoW and exact CAS/rowcount checks.
- G194-T03: no network I/O occurs while a DB transaction/lock is held.
- G194-T04: SQLite and PostgreSQL pass equivalent race, rollback, crash and stale-worker tests.
- G194-T05: retained evidence is field-level purpose-limited and follows approved D-03/D-05/D-09/D-10/O-113 policy.
- G194-T06: logs/audits contain no secrets, raw charge identifiers or unnecessary financial/chat content.

## 11. Unresolved owner decisions and blockers

G194 does not resolve or supersede:
- G34-O1..O5;
- D-01, D-02, D-04, D-05, D-09 and D-10;
- D-03 legal text/evidence/retention details (Model C remains approved as a direction only);
- O-113-01..10;
- Telegram recurring-chain identity and refund amount semantics where authoritative evidence is still required;
- AI provider payload minimization, pricing identity and authoritative usage evidence;
- G191 answer-delivery policy;
- global lock order and concrete SQLite/PostgreSQL adapter design.

Previously approved O150-01..08 and G148 Option A remain approved only within their recorded scope. They do not authorize the G194 consent/lifecycle implementation.

## 12. Implementation boundary and current status

This generation is documentation-only:
- no source or test files changed;
- no schema or migration changed;
- no compile or tests run;
- no database/Neon branch inspected or modified;
- no Telegram or AI provider API called;
- no GitHub Actions run;
- no production, deployment, merge or PR workflow action performed.

The next safe work is a read-only cross-context lock/resource inventory and a precise owner-decision dependency map. Any source, test, schema, migration or runtime work requires separate explicit approval for exact scope.

**Conclusion:** G192 and G193 are not isolated handler defects. They expose a common authorization problem: consent, AI dispatch and lifecycle closure currently lack one durable per-user serialization boundary. G194 defines the candidate contract while keeping consent, AI accounting, ExternalOperation and G34 as separate authorities. The contract is not implemented or runtime-verified; production/payment/AI readiness remains NOT ESTABLISHED.

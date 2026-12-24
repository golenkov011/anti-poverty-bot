# G247 — Reminder Fence Owner Response Sheet

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: concise owner decision sheet derived from G246.

## 1. Scope

This sheet requests architecture decisions only. Approval does not authorize source edits, tests, schema/migrations, database/Neon access, Telegram/provider calls, compile, GitHub Actions, production changes, deployment, merge or PR workflow changes. Those permissions require separate explicit approval.

Previously approved decisions remain unchanged:
- G148 Option A: one generic ExternalOperation mechanism, no separate provider-operation journal for reminders;
- O150-01..08;
- O203-01..06 at the architectural level, with global lock-order proof still open.

## 2. Recommended owner decisions

### O246-01 — Durable home of UserAuthorizationFence

**Recommended decision: APPROVE Option A.**

Use a separate per-user durable fence record with a monotonic authorization version and dispatch-block state. Keep G34 lifecycle state separate; do not duplicate G34's procedure/aggregate state vocabulary inside the fence. The fence is the first serialization point for user-scoped authorizing and mutating work.

Reason: the fence must work across AI, payment, product, reminder and close flows, including paths that cannot safely assume a current product generation row. This avoids turning a G34 generation row into a hidden universal mutex.

### O246-02 — ExternalOperation ownership

**Recommended decision: APPROVE.**

One generic ExternalOperation record owns the Telegram provider effect, claim/fencing, RUNNING invocation marker, terminal outcome and audit evidence. ReminderOccurrence owns schedule identity/revision and references that operation. Do not create a second reminder-only provider-operation journal.

Reason: preserves G148 Option A and prevents two independent provider-effect journals from disagreeing about whether a Telegram send started or completed.

### O246-03 — Lease ownership

**Recommended decision: APPROVE.**

Use one canonical lease/fencing authority for the provider effect. If ReminderQueueRepository keeps a domain claim, it must be the same lease as ExternalOperation or a fixed acquisition order must be proven with no possibility of split ownership.

Reason: two independently expiring leases can create stale ownership and duplicate sends even if each repository is locally correct.

### O246-04 — Authorization and RUNNING atomicity

**Recommended decision: APPROVE.**

In one transaction, check the current fence version, consent, entitlement, opt-in, task state/revision and exact occurrence lease; then write the generic ExternalOperation RUNNING marker and minimal authorization evidence. Commit before calling Telegram. Telegram I/O must remain outside the transaction.

Reason: this is the only clear linearization point that prevents a revoke/close from slipping between authorization and durable invocation intent.

### O246-05 — G34 close precedence

**Recommended decision: APPROVE.**

If the close/revoke fence commits before the dispatch marker, do not send. If the dispatch marker commits first, preserve the potentially in-flight operation and reconcile its outcome; block subsequent occurrences using the newer fence version/close state. Do not auto-retry an ambiguous send.

Reason: deterministic precedence without holding DB locks across Telegram I/O, consistent with G201/G203 and G240.

## 3. Approval boundary

If all five recommendations are approved unchanged, that settles the architecture seam only. It does not choose retention durations, legal bases, physical schema, exact lock order, migration details, test database identity or runtime rollout.

Still open after O246 approval:
- G34-O1..O5;
- D-01/D-02/D-06/D-08/D-09/D-10 where applicable;
- O-113-01..10;
- R241-D01..D07 product/time/operations choices;
- G215/G242 complete lock-order and concurrency proof;
- exact source/test/schema permission packets.

## 4. Owner response format

For each item, owner response may be:
- APPROVE — accept the recommendation unchanged;
- REJECT — do not adopt it;
- AMEND — provide the exact replacement wording;
- DEFER — leave it open and preserve the current implementation boundary.

A single response “Утверждаю все пять решений O246 в рекомендованной формулировке” means all five architecture recommendations above are approved unchanged. It does not grant implementation permission.

## 5. Non-actions

G247 is documentation-only:
- no source or test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.

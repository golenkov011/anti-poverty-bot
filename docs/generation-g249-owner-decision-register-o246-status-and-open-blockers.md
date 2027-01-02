# G249 — Owner Decision Register: O246 Status and Remaining Blockers

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only decision register update.

## 1. Purpose

G249 records the owner's explicit approval of all five O246 decisions and separates those approved architecture choices from unresolved lifecycle, legal, product and implementation gates. It does not reinterpret any earlier approval.

## 2. Approved O246 decisions

Owner response: «Утверждаю все пять решений».

| ID | Status | Approved wording summary | Scope |
|---|---|---|---|
| O246-01 | APPROVED | Separate durable per-user UserAuthorizationFence, monotonic version and dispatch-block state; G34 lifecycle separate | Architecture |
| O246-02 | APPROVED | One generic ExternalOperation owns Telegram provider effect, claim/fencing, RUNNING, terminal result and audit; ReminderOccurrence references it | Architecture |
| O246-03 | APPROVED | One canonical lease/fencing authority per provider effect; no competing independent leases | Architecture |
| O246-04 | APPROVED | Fence/consent/entitlement/opt-in/task/occurrence validation and durable RUNNING marker commit atomically; Telegram call after commit and outside transaction | Architecture |
| O246-05 | APPROVED | Close/revoke before RUNNING prevents send; RUNNING first preserves in-flight evidence and blocks subsequent occurrences; ambiguous result is not blindly retried | Architecture |

Supporting documents:
- G246: reminder authorization-fence / ExternalOperation seam alternatives.
- G247: owner response sheet.
- G248: approved architecture and implementation gate matrix.

## 3. Prior approved decisions preserved

| Decision | Status | Boundary |
|---|---|---|
| G148 Option A | APPROVED | One generic ExternalOperation mechanism; no separate payment-only provider journal. Does not itself approve implementation. |
| O150-01..08 | APPROVED | Generic operation identity, fingerprint, workflow correlation, evidence, lease expiry, transaction capability, audit principles; implementation still requires exact permission. |
| O203-01..06 | APPROVED at architecture level | Cross-context concurrency blueprint; detailed quota semantics under O203-06 remain open; lock order remains conditional/unproven. |
| D-03 Model C | APPROVED | Consent evidence model direction only; notice text, retention and legal details remain open. |
| A2 and B3 | APPROVED | As previously recorded; no additional migration or production permission inferred. |

## 4. Open G34 owner decisions

G34-O1..O5 remain OPEN. The exact wording from the G34 owner decision register remains authoritative; G249 does not replace or silently decide them.

Outstanding topics include:
- canonical lifecycle state vocabulary and transitions;
- step-level retry/recovery semantics;
- immutable procedure graph/versioning;
- notification/outbox worker boundary;
- quarantine behavior for ambiguous legacy APPLIED operations.

O246-05 establishes only the high-level precedence between a committed close/revoke fence and a committed provider invocation marker. It does not settle the full G34 procedure contract.

## 5. Open data, security, legal and operational decisions

| Decision group | Status | Why it remains open |
|---|---|---|
| D-01 | OPEN | Provider/storage region and data-residency decision |
| D-02 | OPEN | HMAC/integrity key custody, versioning and rotation operations |
| D-04 | OPEN | Payment evidence, unknown charge and entitlement handling details |
| D-05 | OPEN | AI in-flight cost/timeout/revoke evidence and retention |
| D-06 | OPEN | Reminder send/revoke/timeout/unknown-outcome policy |
| D-07 | A2 direction APPROVED; remaining mapping detail open | Legacy migration classification/backfill/quarantine |
| D-08 | OPEN | Isolated test DB identity, permissions and safe test procedure |
| D-09 | OPEN | Backup/restore, deletion ledger replay and recovery proof |
| D-10 | OPEN | Legal/tax/consumer/operator model |
| O-113-01..10 | OPEN | Qualified legal review of retention, evidence and related obligations |

No retention duration, legal basis or operator status is invented by this register.

## 6. Open reminder product/operations decisions

The reminder timing/behavior choices in R241 remain OPEN unless separately approved:
- fall-back DST fold: first or second local-time occurrence;
- task due-date display: UTC date or user-local date;
- re-enabling reminders with overdue task occurrences: immediate send, shift or suppress;
- distributed worker topology and whether a database claim is the sole multi-process safety mechanism;
- acceptance of exact elapsed-hour task repeats versus local wall-clock daily reminders.

O246 approval does not decide these user-visible product behaviors.

## 7. Implementation permission register

The following permissions remain NOT GRANTED by O246 approval:

| Work | Permission status |
|---|---|
| Edit source files / add UserAuthorizationFence contracts | NOT GRANTED |
| Edit tests / author new tests | NOT GRANTED |
| Execute tests / compile | NOT GRANTED |
| Add schema, DDL, indexes or migrations | NOT GRANTED |
| Inspect or mutate live DB/Neon | NOT GRANTED |
| Invoke Telegram/provider APIs | NOT GRANTED |
| Run GitHub Actions | NOT GRANTED |
| Change production config, restart or deploy | NOT GRANTED |
| Merge/retarget/close PRs or alter workflow | NOT GRANTED |

Documentation and static analysis remain permitted within existing project boundaries.

## 8. Required decision/implementation sequence

1. Close G34-O1..O5 with explicit owner choices.
2. Close D-06 and relevant O-113 legal/retention blockers.
3. Complete G215/G217/G242 lock/resource proof and reconcile payment-scoped UoW with the new fence-first rule.
4. Freeze exact pure UserAuthorizationFence and ReminderOccurrence revision contract.
5. Obtain separate source approval for exact files and exact functions.
6. Obtain separate schema/DB approval for additive SQLite/PostgreSQL adapters and migration.
7. Obtain separate test-authoring and test-execution permissions, including isolated DB approval.
8. Only after passing acceptance evidence, request runtime worker replacement and production rollout approval.

## 9. Non-actions

G249 is documentation-only:
- no source/test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.

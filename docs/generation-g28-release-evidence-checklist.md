# G28 — Generation Foundation release evidence checklist

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: evidence register; checklist is not a readiness attestation.

## 1. Evidence levels

Every item must be marked with one of:
- DESIGN — contract/specification exists;
- STATIC — source/readback/manifest inspected;
- SYNTHETIC — pure/fake tests exist;
- ISOLATED_DB — tests executed against disposable SQLite or authorized Neon test branch;
- INTEGRATION — full handler/worker/provider flow tested in isolated environment;
- OWNER_APPROVED — explicit decision recorded;
- RELEASE_VERIFIED — evidence reviewed and accepted for release.

A higher level does not follow automatically from a lower one. A source file or test function is not proof that tests passed.

## 2. Gate checklist

| Gate | Required evidence | Current evidence level | Release blocker |
|---|---|---|---|
| Domain state machines | transition tests, invalid-state tests, canonical fingerprint tests | DESIGN + SYNTHETIC files; not executed | Yes until tests pass |
| Generation repository | SQLite/Postgres contract parity, CAS rowcount and lock tests | DESIGN | Yes |
| External operation journal | atomic operation+audit, lease/fencing, unknown reconciliation, outbox atomicity | DESIGN + SYNTHETIC files; not executed | Yes |
| SQLite adapter | no-create schema check, BEGIN IMMEDIATE, rollback, migration fixtures | DESIGN only | Yes |
| PostgreSQL adapter | explicit connection factory, mutex row, row locks, independent connection race tests | DESIGN only | Yes |
| Table ownership | approved table manifest, DDL profile, FK/index/unique map | STATIC provisional G25; validator not run | Yes |
| Legacy mapping | D-07 decision, deterministic row mapping/quarantine dry-run and counts | DESIGN + SYNTHETIC classifier/planner; not executed | Yes |
| Consent evidence | D-03 lifecycle/retention/access decision, immutable evidence ledger and tests | DESIGN | Yes |
| Integrity keys | D-02 custody/rotation/recovery, key-version verification | DESIGN | Yes |
| Deletion ledger | D-01 provider/region/failure domain, D-09 restore replay proof | DESIGN | Yes |
| Product isolation | generation-aware profile/progress/plan/task/expense storage and FSM context propagation | STATIC maps G18/G19; runtime integration absent | Yes |
| AI lifecycle | D-05 policy, provider capability evidence, reservation correlation, timeout/reconciliation tests | STATIC G18; provider integration absent | Yes |
| Reminder lifecycle | D-06 policy, generation-bound occurrence queue, no blind resend, revoke race tests | STATIC G18; worker integration absent | Yes |
| Payment boundary | D-04 retention/checkout decision, exact charge/refund regression and reconciliation | Existing payment code + static audits; generation handoff unimplemented | Yes |
| Backup/restore | D-09 ownership, full restore + deletion replay before workers | DESIGN | Yes |
| Legal/commercial | D-10 legal/tax/consumer review, terms/privacy/refund approval | Owner decision open | Yes |
| Operations | safe logs, monitoring, alerts, support, rollback and backup rehearsal | DESIGN/static docs only | Yes |

## 3. Mandatory owner decisions

D-01 through D-10 remain open:
- D-01 deletion ledger provider, region and independent failure domain;
- D-02 integrity/HMAC key custody, rotation and recovery;
- D-03 consent evidence lifecycle, retention and access;
- D-04 payment retention and pending checkout treatment;
- D-05 AI in-flight data/cost/provider timeout policy;
- D-06 Telegram reminder unknown-send and in-flight revoke policy;
- D-07 legacy mapping versus quarantine;
- D-08 exact isolated test DB identity and permission;
- D-09 backup/restore ownership and deletion replay;
- D-10 legal, tax, consumer and operator/data-controller review.

No decision is inferred from silence or technical convenience.

## 4. Current verified state

- G0–G28 source artifacts are present on the integration branch as readback-verified documents/code to the extent recorded in each stage.
- Pure/synthetic test functions have been added across multiple packages; no test suite has been executed in this work sequence.
- GitHub Actions have not been run.
- SQLite/PostgreSQL adapters, DDL, migrations, live DB profiling, provider integration, worker activation and production deployment have not been performed.
- PR #8 remains open Draft and unmerged; merge topology unchanged.
- Production, Neon, Infrlo, secrets, Telegram/AI APIs, payment settings and deployments remain untouched.

## 5. Go/No-Go rule

Generation Foundation is NO-GO for production activation until all mandatory evidence reaches RELEASE_VERIFIED and every relevant owner decision is OWNER_APPROVED. No test result may be inferred from code presence. No real payment, data migration, destructive deletion or new worker activation may be treated as approved by this checklist.

## 6. Next
G29: prepare the first adapter implementation slice as isolated, dependency-injected SQLite adapter source plus disposable database test design, but do not execute runtime tests or open any real database until the explicit permission gate and D-08 are satisfied.

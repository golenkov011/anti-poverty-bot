# G184 — AI Accounting State, Schema and Revocation Cross-Review

**Status:** documentation-only static audit  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review date:** 2026-12-23  
**Scope:** AI request reservation, settlement, manual reconciliation, physical DDL, privacy revoke/account deletion interactions and existing acceptance evidence. No database was opened; no SQL, compile, tests, provider request or production action was run.

## 1. Executive result

The AI accounting path has a useful application-level state machine and atomic reservation/settlement logic, but the physical schema does not enforce several invariants that the Python functions currently rely on. The most important cross-context issue is that privacy revoke/account deletion removes AI reservations and aggregates even if a provider call may already be in flight. The provider may still process or bill that call, while subsequent local settlement can no longer find its reservation.

The review confirms these release-critical gaps:

1. **G184-F01 — HIGH: revoke/delete can erase an in-flight AI cost reservation.** `revoke_privacy_consent()` and `delete_account_data()` delete AI request/usage rows. The `/ask` flow performs a provider call after creating a reservation; a concurrent revoke/close can remove the request while the provider is processing it. The post-provider settlement then returns false because the request is missing, and the handler withholds the answer, but the provider-side cost may remain. There is no durable close fence or in-flight operation receipt in this path.
2. **G184-F02 — HIGH: AI state invariants are not enforced by DDL.** `ai_requests.status`, terminal-field consistency, positive reservation amount, non-negative usage values, and reconciliation status/outcome coherence have application checks but no database CHECK constraints in the inspected DDL.
3. **G184-F03 — HIGH: reconciliation/request referential integrity is not enforced.** `ai_request_reconciliation_confirmations.request_id` is a primary key but has no FK to `ai_requests`; `ai_requests(user_id,period)` has no FK to the corresponding `ai_usage` aggregate. Current code manually deletes confirmation rows before deleting requests, but the database cannot prevent orphan confirmation rows from other writers or interrupted future migrations.
4. **G184-F04 — HIGH: PostgreSQL lock inversion remains present in the inspected source.** Prepare locks `ai_requests` then upserts the confirmation; reconcile locks the confirmation then `ai_requests` then `ai_usage`. G181 documents the narrow remediation, but the current source snapshot still shows the old order.
5. **G184-F05 — MEDIUM: monthly request-count semantics are implicit.** A request increments `ai_usage.request_count` at reservation time. A confirmed `failed` outcome releases reserved cost and records zero tokens/cost, but does not decrement request_count. Therefore failed provider attempts consume user and global request quota. This may be an intentional abuse-control policy, but it is not stated as a product rule in the inspected code and should be made explicit.
6. **G184-F06 — MEDIUM: manual reconciliation is operator-attested, not machine-verified provider evidence.** The admin command accepts the operator-entered outcome, token counts and cost after instructing the operator to check the provider cabinet. The local code validates shape, admin identity, confirmation ownership and exact values between claim/finalization, but does not itself fetch or persist authoritative provider evidence.
7. **G184-F07 — MEDIUM: reconciliation timestamps are overloaded.** The confirmation table has `created_at` only; it is set at preparation and overwritten when claimed as `processing`. There is no distinct `claimed_at` or `completed_at`, reducing audit clarity and making retention/evidence review harder.

These are source-level findings, not evidence that production data is corrupt or that a provider charge was lost. No live database, provider dashboard or runtime interleaving was inspected.

## 2. Source snapshot

| File | Blob SHA | Inspected surface |
|---|---|---|
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | AI DDL; `begin_ai_request`; `_finish_ai_request`; `prepare_ai_request_reconciliation`; `claim_ai_request_reconciliation`; `reconcile_ai_request`; revoke/delete loops |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | `/ask`; `/ai_revoke`; admin AI review and confirmation commands |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | Provider request, timeout and usage-return behavior |
| `tests/test_postgres_integration.py` | `a5f09c7499cfe40c19d5d898bd32f70011e9590d` | PostgreSQL integration test scaffolding and privacy-revoke coverage |

All refs are from the named branch. This is source inspection only; the schema snapshot is the DDL authored by the application, not a live schema introspection.

## 3. Current AI accounting lifecycle

### 3.1 Reservation

`begin_ai_request(user_id, user_limit, reserve_kopecks, period)`:

1. Rejects non-positive or non-exact-integer reserve values.
2. Reads the configured monthly global request limit and ruble budget.
3. Serializes reservations for a period with a PostgreSQL transaction advisory lock, or SQLite `BEGIN IMMEDIATE`.
4. Reads aggregate request count and reserved/actual cost from `ai_usage`.
5. Enforces global request count, global cost budget and per-user request limit.
6. Increments `ai_usage.request_count` and `cost_kopecks`.
7. Inserts an `ai_requests` row in `reserved` state.
8. Commits once.

The aggregate row and request row are written in one transaction. The function returns no request ID if a configured limit is unavailable or exhausted.

### 3.2 Provider call and settlement

The `/ask` handler checks privacy consent, active subscription, separate AI consent, owner-configured budget/limit, provider configuration, plan quota and completed diagnostic profile. It then builds the profile summary, estimates a maximum reservation and calls `begin_ai_request`.

The provider call is outside the database transaction. If the provider call raises, the handler deliberately leaves the reservation in `reserved` because a timeout may occur after the provider accepted the request. It tells the user not to repeat the request immediately.

On a provider response, `settle_ai_request_by_id` calls `_finish_ai_request(status='settled')`. That function locks the request row, verifies it is still reserved, removes the reserve from the matching `ai_usage` row, adds actual cost/tokens, conditionally changes the request to `settled`, and commits. If local settlement fails, the answer is withheld and the reservation is left for reconciliation.

### 3.3 Manual reconciliation

The admin workflow is two-step:

- `/ai_requests_pending` reads reserved requests.
- `/ai_request_review REQUEST_ID` prepares a short-lived review for a still-reserved request.
- `/confirm_ai_request REQUEST_ID settled INPUT_TOKENS OUTPUT_TOKENS COST_KOPECKS` or `failed` claims the review and applies the exact entered values.

The code checks configured admin identity, review owner, freshness, status, outcome and equality of the claimed values during finalization. A `failed` outcome must contain zero usage/cost. A successful reconciliation updates the aggregate and request in one transaction and marks the confirmation completed.

This protects against duplicate local application, but the provider outcome itself is operator-attested. The database does not contain a provider evidence reference, signed receipt, or immutable audit of what was inspected.

## 4. Physical schema gaps

### 4.1 `ai_usage`

Current columns:
- `user_id`, `period`;
- `request_count`;
- `input_tokens`, `output_tokens`;
- `cost_kopecks`;
- primary key `(user_id, period)`.

The columns are NOT NULL and most counters have defaults, but there are no CHECK constraints preventing negative counters/cost. The application uses conditional updates to avoid subtracting more than the reserve and validates non-negative settlement inputs. Other SQL writers, manual repairs or future adapters are not covered by those Python checks.

Candidate schema invariants for a future approved migration:
- request_count, input_tokens, output_tokens and cost_kopecks are non-negative;
- one period key follows a documented canonical format;
- the aggregate row referenced by an AI request exists for the same user and period.

### 4.2 `ai_requests`

Current columns:
- `request_id` primary key;
- `user_id`, `period`, `reserve_kopecks`;
- `status`, `created_at`, `settled_at`;
- `input_tokens`, `output_tokens`, `actual_cost_kopecks`.

The inspected DDL has no CHECK constraints for:
- positive reserve;
- status restricted to `reserved`, `settled`, `failed`;
- non-negative token/cost fields;
- terminal-state consistency.

Candidate state contract derived from current writers:

| State | settled_at | input_tokens | output_tokens | actual_cost_kopecks |
|---|---|---:|---:|---|
| reserved | NULL | 0 | 0 | NULL |
| settled | NOT NULL | >= 0 | >= 0 | NOT NULL, >= 0 |
| failed | NOT NULL | 0 | 0 | 0 |

This table describes the current code's intended write shape; it is not yet a production-approved DDL contract. Legacy rows must be inventoried and classified before adding constraints.

### 4.3 `ai_request_reconciliation_confirmations`

Current columns:
- `request_id` primary key;
- `admin_id`, `created_at`, `status`;
- nullable `outcome`, token counts and actual cost.

The DDL has no FK to `ai_requests`, no status CHECK and no coherent nullable-field CHECK. Candidate states:
- pending: outcome and usage/cost fields NULL;
- processing: outcome is settled/failed and numeric fields are present/non-negative; failed requires zero values;
- completed: retains the exact processing outcome and values.

The code currently uses `created_at` as both preparation time and claim time. A future schema should separate preparation, claim and completion timestamps if retention/legal review permits it.

### 4.4 Foreign-key ordering and deletion compatibility

The initializer currently creates the reconciliation-confirmation table before `ai_requests`, and creates `ai_usage` before both. Adding FKs is therefore not a simple additive text edit:
- the request table must exist before a confirmation FK can be declared;
- the composite request-to-usage relationship requires a matching unique/primary key;
- revoke/account-delete ordering and cascade policy must be deliberately designed;
- SQLite table-rebuild requirements and PostgreSQL constraint validation must be handled separately;
- existing rows must be checked for orphans before validation.

Do not append these constraints casually to `init_commercial_db()`. G128/G129 already require a dedicated migration, preflight and recovery plan.

## 5. G184-F01 — in-flight provider request versus revoke/delete

The inspected sequence is:

1. `/ask` checks consent and subscription.
2. It creates a durable reservation.
3. It sends the question/profile summary to the provider.
4. While the provider call is pending, `/ai_revoke` deletes the AI consent row.
5. Privacy revoke or account deletion also deletes `ai_usage`, `ai_requests` and the matching reconciliation confirmation.
6. The provider may still complete or bill the request.
7. When the original handler returns, settlement cannot find the deleted request and fails; the answer is withheld.

The single-process sequential dispatcher reduces one class of interleaving, but it does not prove safety across multiple processes, restarts, a separately running worker or future deployment topology. Even without multiple processes, provider timeout/response ambiguity remains.

Required design before implementation:
- a durable close/revoke fence that prevents new provider dispatch;
- an explicit in-flight AI operation state that is not erased before outcome/cost uncertainty is resolved;
- a post-provider authorization check before answer delivery;
- a deterministic policy for provider cost settlement after revoke;
- retention/deletion treatment for minimal operational evidence, approved under D-05, G34 and O-113;
- no answer delivery after a durable close fence, while preserving accurate provider cost accounting.

This must be coordinated with G178-F04/F05, G179 and the G34 lifecycle work. A simple change to deletion order does not solve the provider-side ambiguity.

## 6. G184-F04 — PostgreSQL lock-order inversion still in source

Current `prepare_ai_request_reconciliation` order:
1. `ai_requests FOR UPDATE`;
2. confirmation read/upsert (which may lock the confirmation row).

Current `reconcile_ai_request` order:
1. confirmation `FOR UPDATE`;
2. `ai_requests FOR UPDATE`;
3. `ai_usage FOR UPDATE`.

For the same request and an existing confirmation, the two paths can wait on each other's row locks. This is a static PostgreSQL deadlock risk; no live deadlock was observed.

G181 already specifies the narrow remediation: reconcile should acquire request before confirmation, then usage, matching the prepare path. The current source snapshot still contains the confirmation-first order. G181 is a remediation specification, not evidence of implementation or test passage.

## 7. Request quota semantics requiring owner confirmation

The request counter is incremented when the reservation is created. On a confirmed `failed` outcome, the code:
- removes reserved cost;
- records zero tokens and zero actual cost;
- marks the request failed;
- leaves `request_count` unchanged.

Thus the quota is an attempt quota, not a successful-response quota. This may be preferable for abuse prevention and predictable provider traffic, but the UI/plan description should not imply that failed provider attempts are refunded as quota. Before changing this behavior, decide whether Helper/Premium limits count attempts, successful provider completions, or billable completions. No assumption is made here.

## 8. Required acceptance matrix

### Schema and migration
- AI-SCH-184-01: reject negative aggregate request/token/cost counters.
- AI-SCH-184-02: reject invalid request status and non-positive reserve.
- AI-SCH-184-03: reject inconsistent reserved/settled/failed terminal fields.
- AI-SCH-184-04: reject invalid confirmation status/outcome/nullable-field combinations.
- AI-SCH-184-05: FK prevents orphan confirmation rows.
- AI-SCH-184-06: request-to-usage aggregate integrity is preserved.
- AI-SCH-184-07: SQLite and PostgreSQL migrations validate legacy rows before constraints.
- AI-SCH-184-08: revoke/delete removes user-owned data according to approved cascade/retention policy without violating FK ordering.

### Accounting and concurrency
- AI-ACC-184-01: reservation and request row commit atomically.
- AI-ACC-184-02: settlement and reserve replacement commit atomically once.
- AI-ACC-184-03: confirmed failure releases cost exactly once; request quota follows the approved attempt/success policy.
- AI-ACC-184-04: duplicate settlement/reconciliation cannot decrement reserve twice.
- AI-ACC-184-05: concurrent prepare/reconcile for the same request completes without PostgreSQL deadlock under the approved lock order.
- AI-ACC-184-06: settlement racing reconciliation has one winner and one consistent terminal state.
- AI-ACC-184-07: actual provider cost above reserve is recorded accurately and prevents later reservations from ignoring the excess.
- AI-ACC-184-08: stale pending/processing records remain reviewable and are never automatically released solely by age.

### Revoke and response delivery
- AI-PRIV-184-01: revoke before provider dispatch prevents dispatch.
- AI-PRIV-184-02: revoke during provider call blocks later answer delivery.
- AI-PRIV-184-03: revoke during provider call does not erase the only record needed to account for a potentially billable operation.
- AI-PRIV-184-04: account close and AI settlement follow the same durable close-fence policy.
- AI-PRIV-184-05: provider timeout/unknown outcome remains reviewable; no blind retry or unsupported cost release.
- AI-PRIV-184-06: approved retention/deletion rules are applied to provider operation evidence.

Fakes and SQLite-only tests do not satisfy PostgreSQL lock-order, cross-process close-fence or provider-ambiguity gates.

## 9. Dependency and approval map

- **G181:** PostgreSQL reconciliation lock-order remediation specification; source implementation remains unverified/not present in this snapshot.
- **G178:** exact financial payload versus anonymization wording, redaction limits, post-provider authorization and AI revoke gaps.
- **G179:** privacy notice, processor/hosting and retention mismatch.
- **G183:** current AI schema lacks FK/CHECK constraints and cross-dialect integrity guarantees.
- **G34 / D-05:** durable in-flight AI lifecycle, revoke and answer-delivery authorization.
- **D-01/D-02/D-08/D-09/D-10 and O-113:** provider/region, key/evidence integrity, test database, backup/recovery, legal/tax/operator model and retention decisions.
- **Owner decision:** clarify whether AI quota counts attempts or successful/billable completions.

No prior approval is expanded by this document. It authorizes no source changes, tests, compile, schema/DDL/migrations, database access, provider calls, GitHub Actions, production changes, deployment, merge or PR workflow action.

## 10. Explicit non-actions

Documentation-only static review. No source or test files changed; no tests or compile run; no SQL executed; no database/Neon branch inspected; no provider or Telegram API called; no secrets, logs, backups or provider dashboard inspected; no production, deployment, GitHub Actions, merge or PR workflow changed.

**Conclusion:** the AI accounting logic is meaningfully guarded at the application layer, but schema-level invariants and revoke-versus-in-flight accounting are not closed. These issues must be resolved before the AI feature can be described as fully privacy-safe or production-ready.

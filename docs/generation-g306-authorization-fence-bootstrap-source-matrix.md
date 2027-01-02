# G306 — AuthorizationFence bootstrap source matrix and aggregate-only query plan

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: documentation and pseudocode only.
No SQL was executed and no database was accessed.

## 1. Purpose and boundary

G306 converts the 24-table source inventory from G302/G305 into a table-by-table bootstrap specification for \`user_authorization_fences\`.

It is deliberately a query-plan document, not a migration artifact:
- SQL fragments are illustrative only and must not be copied into a production console;
- no database connection, read, count, query plan, DDL or DML is authorized;
- no user IDs, Telegram IDs, charge IDs or row values are to be displayed;
- the absence of an offline SQLite copy remains a hard stop for actual data validation.

Approved O300-06 semantics remain unchanged:
- a new fence starts at version 0;
- it is blocked;
- reason is NULL;
- missing fence is not authorization;
- fence lock never creates a row;
- only a separately authorized restore transition may unblock it.

## 2. Source baseline

Branch: \`integration/final-diagnostic-polling-postgres-2026-12-21\`
G305 source census: \`73e6b8fc44a91a2a020d041e3edbb8b7a3155c0d\`

Primary schema sources:
- \`storage.py\`: \`c09a051b452123071991cea517d53b124185d91b\`
- \`commercial_storage.py\`: \`9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17\`

No live database schema is available. The following matrix describes source-declared tables and columns only.

## 3. Table-by-table candidate matrix

In every direct source table, the inclusion key is its \`user_id\` column. Only distinct positive integer values enter the candidate set. NULL, zero, negative, malformed or out-of-range values are counted as invalid and block migration acceptance; they are not silently coerced.

| Source table | Counted key | Bootstrap inclusion | Lifecycle/retention note |
|---|---|---|---|
| \`user_answers\` | \`user_id\` | Every distinct positive ID | Deleted by profile/account deletion; may be only core diagnostic evidence |
| \`diagnostic_progress\` | \`user_id\` | Every distinct positive ID | Deleted by profile/account deletion |
| \`payment_intents\` | \`user_id\` | Every distinct positive ID | Pending checkout data; deleted by privacy/account deletion |
| \`payment_user_locks\` | \`user_id\` | Every distinct positive ID | Lock row may survive account deletion; must be included |
| \`payments\` | \`user_id\` | Every distinct positive ID | Payment ledger intentionally retained; critical historical source |
| \`telegram_subscription_chains\` | \`user_id\` | Every distinct positive ID | Historical recurring chain can survive deletion; include |
| \`subscription_cancel_confirmations\` | \`user_id\` | Every distinct positive ID | Do not use \`admin_id\` as owner |
| \`confirmed_payment_reviews\` | \`user_id\` | Every distinct positive ID | Historical review may survive deletion; include |
| \`telegram_payment_events\` | \`user_id\` | Every distinct positive ID | Provider-event history may survive deletion; include |
| \`payment_recovery_confirmations\` | \`user_id\` | Positive IDs only; NULL/invalid are separate blockers | Current DDL is NOT NULL, but legacy ALTER adds nullable column; unresolved rows must not be guessed |
| \`subscriptions\` | \`user_id\` | Every distinct positive ID | Account close updates row to cancelled; retained |
| \`financial_snapshots\` | \`user_id\` | Every distinct positive ID | Usually deleted by privacy/account deletion; include if still present |
| \`action_tasks\` | \`user_id\` | Every distinct positive ID | Deleted by privacy/account deletion |
| \`task_schedule_events\` | \`user_id\` | Every distinct positive ID | Deleted by privacy/account deletion |
| \`action_plan_revisions\` | \`user_id\` | Every distinct positive ID | Deleted by privacy/account deletion |
| \`plan_diagnostic_links\` | \`user_id\` | Every distinct positive ID | Deleted by privacy/account deletion |
| \`user_reminders\` | \`user_id\` | Every distinct positive ID | Deleted by privacy/account deletion |
| \`task_reminders\` | \`user_id\` | Every distinct positive ID | Deleted by privacy/account deletion |
| \`ai_consents\` | \`user_id\` | Every distinct positive ID | Consent may be revoked/deleted; never use consent to auto-unblock |
| \`privacy_acceptances\` | \`user_id\` | Every distinct positive ID | Deleted during privacy/account flows; not proof of dispatch permission |
| \`terms_acceptances\` | \`user_id\` | Every distinct positive ID | Deleted on account close; not proof of dispatch permission |
| \`ai_usage\` | \`user_id\` | Every distinct positive ID | Usage ledger may be deleted on revoke/close |
| \`expense_breakdowns\` | \`user_id\` | Every distinct positive ID | Product data may be deleted; include if present |
| \`ai_requests\` | \`user_id\` | Every distinct positive ID | Request owner source for reconciliation metadata |

### 3.1 Related table with no direct owner key

\`ai_request_reconciliation_confirmations\` contains \`request_id\` and \`admin_id\`, not the owning \`user_id\`.

- It contributes no independent candidate ID.
- Its owner relation is resolved only by joining its \`request_id\` to \`ai_requests.request_id\`.
- \`admin_id\` is an operator identity and must never be inserted as the account's fence owner.
- Report total rows and owner-join coverage as aggregate counts only.

### 3.2 Candidate union rule

Logical pseudocode:

\`\`\`text
candidate_ids =
    DISTINCT positive user_id values
    from each of the 24 direct-user tables

invalid_source_rows =
    aggregate rows with NULL, zero, negative,
    malformed or out-of-supported-range user_id

unresolved_recovery_rows =
    payment_recovery_confirmations rows where user_id is NULL
    or otherwise invalid

Do not infer a missing owner from payload, Telegram history,
admin_id, free text, or a non-unique provider reference.
\`\`\`

For legacy recovery confirmations with NULL \`user_id\`, an owner may be resolved only if the existing source schema contains a provider charge key that has exactly one exact match to the retained payment ledger. Zero or multiple matches are quarantined and counted; no owner is guessed. Do not output the matched identifier.

## 4. Aggregate-only inspection plan

If a future owner separately approves a read-only offline database inspection, the inspector may collect the following for each source table:
- table present/absent;
- schema fingerprint and required column presence;
- total row count;
- count of NULL user IDs;
- count of non-positive IDs;
- count of values outside the supported signed 64-bit positive range;
- distinct positive user-ID count.

Then compute:
- union distinct positive candidate count;
- per-table contribution count;
- number of candidates found only in retained commercial tables;
- number of candidates absent from diagnostic/profile tables;
- NULL/invalid recovery confirmation count;
- exact unique recovery-owner match count;
- unmatched and ambiguous recovery-owner counts;
- AI reconciliation rows and request-owner join coverage.

No row-level output, IDs, financial data, payloads, charge IDs or chat content may be returned.

## 5. Migration algorithm — non-executable pseudocode

\`\`\`text
PRECONDITION:
  separately approved target is an offline, consistent SQLite copy
  target schema fingerprint is reviewed
  backup/integrity evidence exists
  all writers are stopped
  migration artifact and transaction boundary are approved

READ ONLY PREFLIGHT:
  enumerate expected source tables
  classify missing tables and column variants
  collect aggregate counts and schema fingerprints
  compute candidate ID set in memory without logging identifiers
  quarantine invalid IDs and unresolved recovery owners
  if any unexplained source table/column/owner issue:
      stop; no writes

WRITE PHASE (only after separate migration approval):
  begin one reviewed migration transaction
  create five O300 tables and required constraints/indexes
  for each candidate user:
      insert (user_id, version=0, blocked=true, reason=NULL)
      only if no fence row already exists
      never overwrite or unblock existing row
  record migration metadata/checksum
  commit once

READ ONLY POSTCHECK:
  recompute aggregate candidate coverage
  require zero missing candidate fences
  require zero invalid newly created fences
  require zero automatically unblocked fences
  verify foreign keys, integrity and schema fingerprint
  emit aggregate-only receipt

FAILURE:
  leave application not-ready
  do not auto-repair, auto-unblock or delete audit/fence rows
  follow separately reviewed restore/forward-fix procedure
\`\`\`

This pseudocode is not an executable migration and confers no authority to implement or run it.

## 6. Fence bootstrap acceptance criteria

A future migration may be accepted only if all conditions hold:
1. All 24 source tables are present or individually approved as absent for the exact target schema.
2. All source columns and schema variants are identified; nullable legacy recovery owners are accounted for.
3. Every source table scan completes; no partial pagination or silent truncation.
4. Every distinct positive candidate is covered by an existing valid fence or one newly inserted version-zero blocked fence.
5. Existing fence records are never overwritten, downgraded, incremented or unblocked by bootstrap.
6. All invalid IDs and orphan/ambiguous recovery rows are explicitly counted and resolved by owner-approved policy.
7. No \`admin_id\` is treated as an account owner.
8. No new fence is unblocked because of an old consent or acceptance row.
9. Aggregate reconciliation is independently repeated after migration and reports zero missing candidates.
10. No user ID or other sensitive row-level identifier appears in logs, GitHub or the final report.

## 7. Important implementation implications

- The source tables currently have no uniform foreign-key relationship to a fence table. The migration must not casually add cascading deletes to historical payment/audit data.
- The fence table's user_id is the durable safety boundary, not a replacement for consent, entitlement, subscription, generation or task checks.
- A version-zero blocked fence is a bootstrap state, not evidence that the user has explicitly consented.
- If a user appears only in retained payment records, that user's fence still starts blocked.
- A missing fence row must fail closed even after migration readiness reports the schema itself as ready.
- SQLite \`BEGIN IMMEDIATE\` serializes writers but does not prove PostgreSQL locking behavior. PostgreSQL remains a separate adapter and concurrency acceptance gate.
- No cleanup policy for fence rows may be inferred from account deletion; retention/deletion policy remains a separate legal decision.

## 8. Open questions that cannot be answered statically

1. Which of the 24 tables exist in the actual intended SQLite file?
2. Which schema version/column variants exist in that file?
3. How many candidate users and invalid IDs exist?
4. Are any recovery confirmations NULL, orphaned or ambiguous?
5. Does any fence table already exist, and if so, are its rows valid?
6. Is the intended DB file in WAL mode and what is its backup/restore procedure?
7. What migration metadata mechanism is selected and approved?
8. What legal retention, hold and deletion policy applies to fence/audit records?

These remain UNKNOWN. No values are estimated or fabricated.

## 9. Next gates

Since no offline copy is available:
- G304 remains BLOCKED, not rejected or completed.
- Continue static design review only.
- Do not use Infrlo production, Neon production or the live bot DB as a substitute.
- Before any real DB inspection, the owner must identify and separately approve a safe target and exact read-only scope.
- DDL/migration authoring, test authoring/execution, adapter implementation, runtime wiring and deployment each require separate approvals.

## 10. Verification and non-actions

- G306 is a documentation-only artifact.
- No SQL was executed.
- No SQLite/PostgreSQL/Neon/Infrlo/production connection was opened.
- No user IDs, financial answers, charge IDs, payment payloads or chat contents were read or output.
- No source code, tests, DDL or migration files were changed.
- No tests, compile, GitHub Actions, Telegram/provider calls, deployment, merge or PR workflow changes were performed.

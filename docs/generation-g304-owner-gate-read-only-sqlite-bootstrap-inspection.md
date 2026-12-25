# G304 — Owner gate: read-only SQLite schema and AuthorizationFence bootstrap inspection

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: approval requested; no database target has been selected or inspected.

## 1. Why this gate is needed

G301 defines the five-table logical schema and G302 identifies 24 existing direct user-ID source tables in the current code schema. Static source inspection cannot establish:
- which of those tables actually exist in the database file;
- whether the target schema has older column variants;
- whether any legacy recovery confirmation has a NULL/orphan owner;
- how many distinct users are represented only by retained payment/operational records;
- whether any fence table/rows already exist;
- whether the actual SQLite file is consistent and safe to use as a migration target.

No database should be guessed from a filename or environment variable. The Infrlo production database is explicitly excluded from this packet.

## 2. Recommended target

**Recommended target:** a consistent, owner-provided offline copy of the intended SQLite database, made using a SQLite-safe backup mechanism and supplied as a conversation file.

The inspection will not connect to Infrlo, Neon, GitHub-hosted databases, or any running production service. It will not create a new hosted test environment. If an offline copy cannot be supplied, the inspection remains blocked; do not substitute the production database.

A plain file copy taken while SQLite WAL writes are active is not accepted as a reliable backup. The copy must be consistent and include all committed data. If the owner cannot establish that, stop and do not inspect it.

## 3. Exact read-only inspection scope

If separately approved, inspection is limited to the uploaded offline copy and the following operations:

### 3.1 File and schema metadata
- confirm SQLite file can be opened read-only;
- enumerate table and index names from SQLite metadata;
- collect \`PRAGMA table_info\`, \`index_list\`, \`index_info\`, and \`foreign_key_list\` for relevant tables;
- record schema SQL fingerprints for relevant tables/indexes;
- run \`PRAGMA integrity_check\` and \`PRAGMA foreign_key_check\`;
- determine journal/WAL metadata where safely observable.

### 3.2 Aggregate user population only
For each of the 24 direct user-ID tables from G302:
- report whether the table exists;
- report total row count;
- report count of NULL, zero and negative user IDs where the column permits them;
- report distinct positive user-ID count;
- report aggregate union candidate count across tables.

For \`payment_recovery_confirmations\`:
- report NULL user_id count;
- count rows with one exact matching \`payments.charge_id\`;
- count rows with no match or non-unique/ambiguous match;
- never display charge IDs or user IDs.

For \`ai_request_reconciliation_confirmations\`:
- report total rows and aggregate request-owner join coverage through \`ai_requests.request_id\`;
- do not treat \`admin_id\` as the account owner.

### 3.3 Existing fence state
If the fence table exists:
- report total rows;
- counts by version-zero blocked, transitioned blocked and authorized-restored states;
- count invalid state combinations;
- count duplicate/impossible key anomalies if the schema permits them;
- compare the candidate user set with existing fence coverage using aggregate counts only.

If the fence table does not exist, report absent; do not create it.

## 4. Explicit output restrictions

The result may contain only:
- table/index names and column metadata;
- schema fingerprints;
- aggregate counts and consistency status;
- orphan/invalid-row counts;
- high-level pass/block conclusions.

Do not output, log, store in GitHub or include in the report:
- user IDs, Telegram IDs, charge IDs, payment payloads;
- income, expenses, savings, debt amounts or financial answers;
- message/chat contents, bot token, API keys, connection strings or other secrets;
- raw database rows or query result dumps.

The offline copy must not be uploaded to a public repository or committed to GitHub. It is not to be retained beyond the inspection task unless the owner explicitly requests otherwise.

## 5. Actions not included

This gate does not authorize:
- connecting to or reading Infrlo production;
- creating a new Infrlo/Neon service, branch or database;
- writing or executing DDL/migrations;
- inserting version-zero fences;
- changing or repairing existing rows;
- adapter/repository/capability implementation;
- test authoring/execution or compile;
- GitHub Actions, Telegram/provider calls;
- runtime wiring, production, deployment, merge or PR workflow changes.

A later migration/DDL approval is required even if read-only inspection succeeds.

## 6. Approval wording

The owner may approve the exact bounded read-only inspection above by saying:

**“Разрешаю read-only проверку только загруженной офлайн-копии SQLite по G304. Production/Infrlo/Neon не трогать. Только метаданные и агрегаты, без вывода пользовательских данных.”**

Approval is effective only after the owner has supplied the offline copy. It does not authorize any database writes or hosted environment access.

If the owner does not want to provide an offline copy, no action is needed; continue with static documentation only and keep the bootstrap/migration gate open.

## 7. Current status

- Static source inventory: 24 direct user-ID tables identified across \`storage.py\` and \`commercial_storage.py\`.
- Actual target database schema: UNKNOWN.
- Actual user population and row counts: UNKNOWN.
- Orphan/invalid recovery owner counts: UNKNOWN.
- Existing AuthorizationFence table/rows: UNKNOWN.
- Production/Infrlo/Neon: not accessed.
- No SQL, DB reads/writes, tests, compile, Actions, provider/Telegram, deployment or merge were performed.

## 8. Decision

Recommended next step is to approve G304 only if a consistent offline SQLite copy can be safely supplied. If not, stop before database inspection. No production shortcut is acceptable.

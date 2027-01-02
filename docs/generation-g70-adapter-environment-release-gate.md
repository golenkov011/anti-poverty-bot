# G70 — unified adapter release gate and isolated environment proof checklist

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: operational checklist only; no environment was opened, no connection tested, no tests/Actions executed.

## 1. Purpose

G70 consolidates G68/G69 adapter gates into one proof package. It prevents accidental use of production data while generation-aware repositories are still under design.

## 2. Environment separation

| Environment | Intended role | Allowed now | Required proof before use |
|---|---|---|---|
| Infrlo production worker | Current live Telegram bot | No changes/restarts/config updates | Separate owner approval; not a test target |
| Infrlo SQLite users_data.db | Existing live user data | No read/migration/copy | Not used for generation adapter tests |
| Neon production branch | Future production DB | No connection/read/DDL | Separate explicit approval and release plan |
| Neon test branch antibednost-test-2026-12-21 | Candidate isolated PostgreSQL contract DB | No connection/read/DDL before permission window | Confirm exact branch/database/role identity, permissions and no production linkage |
| Local disposable SQLite | Isolated SQLite contract tests | No tests executed now | Temporary path per test run; no default path; no production file |
| GitHub Actions | CI after quota reset | No Actions before 2027-01-01 absent separate permission | Confirm quota restored and workflow uses only isolated test DB |

A branch name alone does not prove isolation. Verify exact project/branch/database identity and the role's permissions before any connection. Never use a production DATABASE_URL in tests.

## 3. Secrets and access rules

- Never print or fetch BOT_TOKEN, DATABASE_URL, API keys or passwords.
- Test process may receive only the exact isolated test secret after explicit permission.
- Production secret names must not be copied into local test config.
- Use role least privilege; test role must not access production branch.
- Do not store connection strings in logs, artifacts, test reports or screenshots.
- Do not send live Telegram messages or call live AI/payment providers from tests.

## 4. Pre-test proof package

Before any test:
1. Owner grants explicit permission for exact test scope.
2. D-08 records exact disposable DB identity and allowed operations.
3. Branch/ref/commit under test is recorded.
4. Production database URLs are absent from test process.
5. Local SQLite uses a fresh temporary path and fails if a production path is supplied.
6. PostgreSQL host/database/branch identity is verified without exposing DSN.
7. Test role grants only required schema access and cannot reach production.
8. No migration runs implicitly on import/startup.
9. Readiness checker is read-only.
10. Fake Telegram gateway is injected; no live bot token.
11. Fake AI/provider/payment gateways are injected.
12. Test logs are scrubbed of secrets, user IDs and financial payloads.
13. Backup/restore test data is synthetic and isolated.

If any item cannot be proven, stop before connection/test execution.

## 5. Execution sequence after authorization

1. Static import/compile checks of pure contract/fake files.
2. Pure unit tests for context/key/fingerprint DTOs.
3. Fake UoW transaction/rollback/idempotency tests.
4. SQLite disposable adapter suite.
5. PostgreSQL isolated adapter suite.
6. Cross-backend contract vectors and concurrency tests.
7. Migration registry/readiness checker tests.
8. Crash injection and restore/replay tests.
9. J1/J2 full journey tests.
10. J3/J4/J5 integration tests with fake external gateways.
11. Payment/AI/consent boundary suites.
12. Full regression and release evidence review.

No step automatically authorizes the next environment or production action.

## 6. Release gate evidence

Adapter release cannot be considered complete until:
- G34 and relevant D decisions are approved;
- both adapters pass all mandatory test cases;
- 22 PK nullability parity risks are resolved under final key design;
- schema manifests match actual test DB catalogs;
- no user_id-only PRODUCT CRUD remains in enabled paths;
- no worker queue loses generation context;
- UNKNOWN external outcomes are reconciled without blind resend;
- deletion replay precedes worker startup after restore;
- payment evidence remains outside product generation cleanup;
- consent/AI evidence and global spend boundaries are verified;
- legal, payment and operator review is complete;
- owner signs final Go/No-Go.

## 7. Schedule risk

The Jan 2, 2027 commercial target remains the objective. Current status is still pre-adapter: concrete SQLite/PostgreSQL adapters, schema registry, generation lifecycle persistence, caller migration and authorized tests are outstanding. Owner decisions G34/D-01–D-10 are not recorded as approved. This makes the date high-risk; no feature scope is removed to mask the risk.

## 8. Next step — G71

Prepare the owner decision packet: exact D-01–D-10 questions with recommended technical defaults, consequences, cost/privacy trade-offs and approval boundary. No owner decision is assumed; no implementation begins on blocked items.

## 9. Restrictions retained

No DB connection/read, DDL/DML, migration, tests execution, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.

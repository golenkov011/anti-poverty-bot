# G404-A — Owner decision record: isolated administrative recovery service

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Parent: 70574365d7c577ecdbb8836908f001b689261766
Scope: record the owner's explicit selection of Option A from G404. Documentation only.

## 1. Decision

**D404-01: ACCEPTED — Option A.**

The project target architecture is a separate administrative recovery service/worker with a dedicated PostgreSQL database identity, distinct from the ordinary Telegram bot runtime identity.

The normal bot process must not possess the recovery worker's database credential. The recovery process must not perform Telegram polling. Database permissions are to be independently constrained to the exact recovery operations approved for it.

## 2. Rationale

The decision selects actual database-credential separation, not merely application-level separation of functions. This is required to make the least-privilege objective in G378/G381 meaningful: a defect or compromise in ordinary user-facing handlers must not automatically confer the recovery role's database permissions.

The separate worker adds deployment, secret-management, monitoring and durable-request lifecycle complexity. These costs are accepted as architectural trade-offs; they do not justify weakening payment, refund, subscription, ExternalOperation or audit invariants.

## 3. Required architecture invariants

1. The ordinary bot runtime has no recovery-role password, connection string or token.
2. The recovery worker uses a distinct database login and a narrowly scoped grant manifest; no role names or grants are selected by this decision.
3. The recovery worker does not poll Telegram and does not receive BOT_TOKEN by default.
4. Operator identity and authorization are verified by the bot before a request is persisted, then the worker independently validates request integrity, state, operation allow-list and target evidence.
5. Every request has a stable identity, immutable request digest, expiry, atomic claim, lease token and monotonically increasing fencing version.
6. External provider calls remain outside database transactions and use the existing approved ExternalOperation/payment/refund/cancellation workflows.
7. Unknown outcomes are never blindly replayed. UNKNOWN and NEEDS_REVIEW remain unresolved until positive evidence supports a safe transition.
8. The request queue is not a second payment ledger. Payment facts remain in existing payment/event/ExternalOperation records.
9. Recovery actions are closed allow-list operations. No arbitrary SQL, table selector, free-form command or caller-provided SQL is accepted.
10. The normal runtime role loses recovery privileges only after active callers, startup DDL/backfills, adapters and runtime access have been reconciled and tested.

## 4. Decisions not made

This approval does NOT select:
- persistence technology or request-store schema;
- exact request states, indexes, retention or cleanup policy;
- Neon project, branch, database, schema, endpoint or role names;
- any PostgreSQL grants, ownership or credentials;
- worker hosting platform, process supervisor, queue transport or internal authentication;
- admin service API or command payload;
- request submission, claim, execution or acknowledgement implementation;
- test target, backup, migration, runtime configuration or deployment.

These remain separate owner decisions and approvals.

## 5. Authority boundary

This decision authorizes architecture documentation and source-derived design only. It does not authorize application code, tests, SQL/DDL, migration artifacts, database inspection, Neon API calls, branch creation, role/grant changes, credentials, worker deployment, production configuration, payment/refund/cancellation execution, PR, merge or release.

## 6. Neon agent setup and access policy

The supplied Neon setup link resolves to the official agent setup documentation. The ChatGPT workspace already exposes Neon integration actions and the installed Neon skills; no duplicate MCP installation is needed for this workflow. This statement concerns the current ChatGPT workspace only and does not assert that a local CLI or a user's phone has been configured.

The official Neon MCP guidance states that the MCP server has broad database-management capabilities and recommends it for development/testing, not production. It documents server-side read-only mode, project-scoped access, limited Postgres roles and secret redaction. Therefore:
- do not connect this agent to production data;
- prefer read-only access for any future approved inspection;
- scope any approved integration to one explicitly approved project;
- use a least-privilege database role and suppress secrets in tool results;
- review and authorize actions, but do not rely solely on UI prompts where programmatic tool calls may bypass per-action confirmation;
- do not make a Neon call for this source-only decision record.

References:
- https://neon.com/docs/ai/agent-setup
- https://neon.com/docs/ai/neon-mcp-server
- https://neon.com/docs/security/security-checklist

## 7. Next dependency

Prepare G405 as a design-only decision packet comparing durable recovery-request persistence options and defining the request/claim/execution state contract. No implementation or database action is implied.

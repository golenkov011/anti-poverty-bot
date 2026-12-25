# G270 — WP-01-A Exact Source Permission Packet: Pure Authorization Fence Contract

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline commit: 9d472de949c6dab00bfa8370379d9bc0eef1751e
Type: owner permission request; no implementation performed.

## 1. Decision requested

Approve or reject one narrow source-only package:

**WP01-A: create the pure Python UserAuthorizationFence model and extend transaction capability Protocols.**

This package does not connect to a database, create schema, implement an adapter, change runtime handlers, call Telegram/provider APIs, run tests or compile code. It establishes a precise type contract for subsequent separately approved work.

Recommended decision: APPROVE WP01-A exactly as specified below.

## 2. Exact files in scope

1. New file: user_authorization_fence.py
2. Existing file: transaction_uow.py

No other file may be edited in WP01-A.

Before editing, fetch both exact current files and verify their blob SHAs against the current branch. If either differs from the baseline or has unexpected dependencies, stop and prepare a revised scope instead of broadening the edit.

## 3. Exact changes permitted

### 3.1 New user_authorization_fence.py

Add only pure, immutable domain contracts and deterministic transition validation. No SQL, database drivers, environment reads, file I/O, network I/O, clocks, random identifiers or global state.

Proposed public types:
- AuthorizationFenceReason enum with only bounded reason codes needed for current flows: PRIVACY_REVOKE, AI_REVOKE, ACCOUNT_CLOSE, AUTHORIZED_RESTORE.
- UserAuthorizationFenceRecord: user_id, authorization_version, dispatch_blocked, reason, updated_at.
- AuthorizationFenceSnapshot: user_id, authorization_version, dispatch_blocked.
- AuthorizationFenceTransition: expected version, reason, target dispatch-block state and caller-supplied timestamp.
- Pure validation/application function that rejects non-positive user IDs, negative versions, stale expected versions, version overflow, invalid reason/state combinations and any version decrement/reset.

Rules:
- Every accepted fence-relevant transition increments version by exactly one.
- No transition can silently create an unblocked fence from a missing record.
- PRIVACY_REVOKE, AI_REVOKE and ACCOUNT_CLOSE block dispatch.
- AUTHORIZED_RESTORE may unblock only through an explicit transition with matching expected version; it does not restore privacy consent, AI consent, subscription entitlement or G34 lifecycle state.
- Consent, entitlement and lifecycle state remain separate.
- No user financial answers, chat content, secrets, provider payload or raw payment identifiers are included.
- The module must not claim persistence or cross-process serialization; it is a pure model only.

If a type or rule cannot be reconciled with current source contracts without inventing policy, stop and report the exact conflict. Do not silently add extra policy.

### 3.2 Extend transaction_uow.py

Add only Protocol-level contracts:
- AuthorizationFenceCapability for lock/read and expected-version transition of one user fence within a caller-owned transaction.
- a minimal authorization-fence snapshot/read method usable by a composed UoW.
- a purpose/capability declaration that prevents READINESS and unrelated use cases from mutating the fence.

Do not add concrete manager classes, database connections, SQL, schema, adapter imports or runtime composition.

Keep existing PaymentComposedUnitOfWork restricted. Do not add product, AI, reminder or G34 capabilities in this package. If exact Protocol composition requires broader changes, stop and return a revised proposal.

## 4. Acceptance criteria for source review

- Only the two listed files are changed.
- user_authorization_fence.py imports no database, Telegram, provider, application-runtime or environment modules.
- All models are immutable and typed consistently with the repository's existing conventions.
- Every transition requires an exact expected version.
- Version increments exactly once; stale transitions fail closed.
- Blocked state is not inferred from missing consent or subscription.
- Restore changes only the fence state; it does not restore any other authorization.
- Protocol methods cannot expose a raw connection or unrestricted user-data mutation.
- Existing Payment and readiness Protocol surfaces remain backward-compatible unless a necessary exact incompatibility is documented and separately approved.
- No source file outside the two-file scope changes.

## 5. Separate approvals — not included in WP01-A

The following are explicitly NOT authorized by approving WP01-A:
- tests/test authoring or test edits;
- local test execution or compile;
- TransactionManager implementation;
- SQLite or PostgreSQL adapter implementation;
- ExternalOperation persistent adapters;
- SQL, DDL, schema or migrations;
- Neon access, including the test branch;
- GitHub Actions;
- edits to commercial_storage.py, storage.py, main.py, bot.py, commercial.py, ai_assistant.py or any other runtime file;
- handler/runtime composition;
- Telegram/provider API calls;
- production configuration, restart or deployment;
- merge, PR retarget/close or workflow changes.

Each requires a separate exact approval.

## 6. Stop conditions

Stop without editing if:
- branch HEAD has moved from the stated baseline and the target files have changed;
- an existing protocol requires broadening the approved file list;
- the source conventions conflict with the proposed immutable model;
- a rule would require deciding unresolved G34, legal retention, quota or provider semantics;
- a schema or database assumption is required to complete the pure contract.

## 7. Owner response

Please approve or reject only this exact package:

**WP01-A — source-only edits to user_authorization_fence.py (new) and transaction_uow.py (Protocol additions), with no tests, compile, adapters, schema, database, runtime or production changes.**

Suggested response: “Утверждаю WP01-A в указанном объёме.”

If approved, implementation will be limited to these two files and verified by readback. No test or compile execution will be performed unless separately approved.

## 8. Current status and non-actions

Status: WAITING_FOR_OWNER_APPROVAL.

No files were changed by G270. No source/test code was edited or authored. No tests, compile, database, Neon, GitHub Actions, Telegram/provider API, production, deployment, merge or PR workflow operation was performed.

This packet does not infer approval from a general “Продолжай”.

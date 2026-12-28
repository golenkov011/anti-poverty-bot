# G401 — Terms acceptance capability contract and caller migration plan

Date: 2026-12-29
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G399-A/C, G400, current source snapshot at 20b6afa6ffbbd42c5973444a42af850f053c99ee
Scope: source-derived interface contract and caller migration plan only. No implementation, tests, DDL, database access or runtime changes.

## 1. Status

**Status: SOURCE_CONTRACT_PROPOSAL — NOT OWNER-APPROVED FOR IMPLEMENTATION.**

G401 defines a narrow USER_DATA capability for the existing terms-acceptance record and maps the two active payment-gating callers plus the explicit user action that writes the record.

This document does not implement the capability, modify the capability set, change the terms text/version, change user-facing behavior, create a new consent model, or authorize database operations. It preserves the full product scope and the existing explicit-acceptance requirement.

## 2. Source facts verified

The current source snapshot establishes the following:

1. `commercial_storage.py::accept_terms(user_id, version)` performs an UPSERT into `terms_acceptances(user_id, accepted_at, version)`. On conflict by `user_id`, it replaces both `accepted_at` and `version`.
2. `commercial_storage.py::has_accepted_terms(user_id, version)` returns true only when the row for that user has the exact requested version.
3. `commercial.py::TERMS_VERSION` is currently the literal `2026-12-21`.
4. The `accept_terms` callback accepts only a callback in the user's own private chat, then calls `accept_terms(query.from_user.id, TERMS_VERSION)`. A storage error is handled fail-closed and the user is not told that acceptance was saved.
5. The `/terms` and `/accept_terms` message handlers display the terms keyboard/text. Merely displaying terms does not write acceptance.
6. `_buy()` checks the exact current terms version before creating a new invoice. If the check fails or raises, it does not create the invoice.
7. `validate_pre_checkout()` independently checks the exact current terms version before claiming the payment intent. Failure or exception results in a rejected pre-checkout query.
8. The `terms_acceptances` table is created by the existing commercial schema initializer with `user_id` as its primary key and non-null `accepted_at` and `version` fields.
9. Account-close deletion includes `terms_acceptances` in the lifecycle capability's closed-account table set. Privacy-revoke deletion does not include it.
10. The current public wrappers use direct `get_db()` SQL; terms acceptance is not currently a member of `UserDataCapabilitySet`.

The inspected active callers are the explicit callback write, the `_buy()` eligibility read, and the pre-checkout read. The current version constant is defined in `commercial.py`; it must remain a single source of truth during migration.

## 3. Correct interpretation of current semantics

### 3.1 Explicit, versioned acceptance

Acceptance is an affirmative user action through the private-chat callback. Displaying, sending, or opening the terms is not acceptance. No payment path may infer acceptance from a prior purchase, privacy consent, AI consent, a subscription, or a displayed terms message.

The acceptance check is version-exact. A record for an older or different version must not satisfy the current version gate.

### 3.2 One current row, not an immutable event history

The current table stores one row per user. Repeated acceptance performs an UPSERT and refreshes `accepted_at`; accepting a newer version replaces the previous version in that row.

Therefore the existing operation is **row-idempotent but not timestamp-idempotent**: a repeated callback does not create a second row, but it does change the stored timestamp. G400's broad wording about preserving “idempotent update semantics” must not be interpreted as preserving the timestamp on repeated acceptance.

G401 recommends preserving this observed behavior in the first capability migration, rather than silently introducing an append-only history or changing timestamp semantics. If the product later needs an immutable acceptance event history, that is a separate data-model/legal decision and requires separate schema approval.

### 3.3 Terms acceptance is not privacy consent

Terms acceptance and privacy acceptance are separate records with separate purposes:
- terms acceptance gates purchase eligibility;
- privacy acceptance authorizes protected personal-data processing;
- AI consent is a further independent gate.

The terms capability must not require current privacy consent, paid entitlement, AI consent, or an open dispatch state merely to read or record the terms version. In particular, privacy revocation currently leaves the terms record intact.

The capability must still serialize with account closure, as described below.

## 4. Proposed backend-neutral contract

Add a narrow protocol in `transaction_uow.py`:

```python
@runtime_checkable
class UserDataTermsAcceptanceCapability(Protocol):
    def accept_terms(
        self, *, user_id: int, version: str, accepted_at: datetime
    ) -> None:
        """Store the latest explicit acceptance for this user and exact version."""
        ...

    def has_accepted_terms(
        self, *, user_id: int, version: str
    ) -> bool:
        """Return true only for this user's exact accepted version."""
        ...
```

Add exactly one field, `terms_acceptance: UserDataTermsAcceptanceCapability`, to `UserDataCapabilitySet`. The capability is exposed only inside the existing `USER_DATA` transaction purpose. It does not expose a raw connection or generic table access.

The public storage wrappers retain their current names and caller-facing signatures:
- `accept_terms(user_id, version)`;
- `has_accepted_terms(user_id, version)`.

They become thin wrappers that validate the input, open one `user_data_unit_of_work()`, acquire the same user's Authorization Fence first, and delegate to `uow.terms_acceptance`. The timestamp is generated once in the wrapper using the existing UTC clock/serialization convention and passed into the capability.

### 4.1 Input and output contract

- `user_id`: exact positive integer; booleans and non-integers are rejected.
- `version`: non-empty string, preserved byte-for-byte at the Python string level; no trimming, case folding, aliasing or fallback to a default version inside the adapter.
- `accepted_at`: timezone-aware datetime supplied by the wrapper; persisted in the existing canonical UTC representation.
- `accept_terms`: returns `None` on committed success; propagates a safe storage/domain error on failure. It must not report success before the UoW commits.
- `has_accepted_terms`: returns a boolean. Unavailable storage is an error, not `False`; callers must continue to fail closed on exceptions.

No implicit version default should be added to the new capability. The application layer supplies the single current `TERMS_VERSION` constant explicitly.

### 4.2 Authorization Fence and account-close behavior

Both methods must acquire the same user's Authorization Fence before touching `terms_acceptances`, within the same USER_DATA transaction. This gives terms writes/reads a deterministic serialization point with account-close deletion.

- If the fence is in `ACCOUNT_CLOSE` state, acceptance must be rejected and the read must return false. A completed account close must not be followed by a newly recreated terms row.
- A fence blocked for privacy revocation or AI revocation does not by itself prohibit terms acceptance or exact-version lookup. Terms acceptance is not privacy consent and must not restore the dispatch fence.
- The terms capability must never mutate Authorization Fence state.
- It must not delete terms acceptance on privacy revocation. Existing account-close lifecycle deletion remains the only deletion path in this scope.

This account-close fence rule is a proposed safety clarification to close a race left by the current direct-SQL implementation. It must be covered by tests before implementation is accepted.

## 5. SQLite and PostgreSQL adapter requirements

### SQLite

The SQLite adapter must:
- use the caller-owned connection and active USER_DATA transaction;
- reject use outside that transaction;
- verify the same-user fence was acquired first;
- use bound parameters for all values;
- preserve the existing one-row-per-user UPSERT and exact-version lookup;
- preserve timestamp refresh on repeated acceptance for this first migration;
- reject acceptance after ACCOUNT_CLOSE without changing the fence;
- avoid any privacy-consent or subscription precondition.

### PostgreSQL

No PostgreSQL USER_DATA adapter currently exists. The future adapter must remain fail-closed until implemented and separately verified.

It must use the same transaction/session that owns the USER_DATA capability set, acquire the same user's fence before reading or writing terms, and use PostgreSQL-native conflict handling. It must preserve the same observable behavior and account-close serialization. No SQL, DDL, grants, or database target is specified or authorized by G401.

## 6. Caller migration plan

### 6.1 Explicit acceptance callback

Current path:
1. Telegram callback `accept_terms`;
2. validate message and own private chat;
3. call `accept_terms(user_id, TERMS_VERSION)`;
4. on storage error, show failure alert and do not claim success;
5. only after storage success, acknowledge the callback and send the confirmation message.

Migration:
- keep the callback filter, private-chat ownership check, current version constant, and user-facing messages;
- replace only the storage wrapper implementation;
- do not mark acceptance when `/terms` or `/accept_terms` merely displays content;
- keep storage failure fail-closed.

### 6.2 Invoice creation eligibility

Current path: `_buy()` checks payment configuration, support/admin prerequisites, subscription state, and exact terms acceptance before invoice creation.

Migration:
- replace `has_accepted_terms(user_id, TERMS_VERSION)` with the typed wrapper;
- keep it independent of the subscription read unless a later approved atomic purchase-eligibility contract combines those checks;
- on any storage failure, do not create an invoice;
- preserve the existing user-facing failure response and unresolved-payment protections.

G401 does not claim that all invoice eligibility checks are atomic. That broader concern remains outside this terms-only increment.

### 6.3 Telegram pre-checkout

Current path: `validate_pre_checkout()` rechecks payment flags, support/admin configuration, exact terms version and XTR currency before claiming the payment intent.

Migration:
- replace the terms read with the typed wrapper;
- retain this independent last-moment check; do not rely only on the earlier `_buy()` check;
- any storage error or unavailable capability must reject pre-checkout;
- do not claim or consume the payment intent if terms acceptance cannot be verified.

### 6.4 Account close and privacy revoke

- Keep `terms_acceptances` in the account-close deletion set.
- Keep it out of the privacy-revoke deletion set.
- Preserve payment and immutable audit evidence boundaries.
- Add a race test proving that account close and terms acceptance serialize on the same user's fence and cannot leave a post-close terms row.

## 7. Required tests before implementation acceptance

1. Valid explicit acceptance stores exact user, version and UTC timestamp.
2. Same-version repeated acceptance keeps one row and refreshes timestamp, matching current UPSERT semantics.
3. A different version replaces the current row; the old version no longer passes.
4. Exact-version lookup returns true only for the matching user and version.
5. Displaying terms does not write acceptance.
6. Wrong-chat or non-private callback does not write acceptance.
7. Storage failure does not send a success acknowledgement.
8. Invalid user ID and invalid version are rejected before SQL.
9. Capability use outside the owning USER_DATA transaction is rejected.
10. Missing/wrong-user fence or fence acquired after terms access is rejected.
11. PRIVACY_REVOKE and AI_REVOKE fences do not silently become terms consent and do not prevent the independent terms record from being checked.
12. ACCOUNT_CLOSE fence rejects new acceptance and makes the terms check false.
13. Account-close deletion removes the terms row in the same lifecycle transaction.
14. Privacy revoke retains the terms row.
15. A concurrent accept-versus-account-close test proves fence serialization and no post-close resurrection.
16. PostgreSQL parity tests cover exact-version lookup, UPSERT timestamp behavior, lock order, rollback and account-close concurrency before PostgreSQL use is enabled.
17. Both invoice creation and pre-checkout remain fail-closed when the terms capability is unavailable or raises.

These are required future tests, not tests executed by G401.

## 8. Implementation sequence after approval

1. Add the backend-neutral protocol and the field in `UserDataCapabilitySet`.
2. Add SQLite capability implementation and wire it into the SQLite USER_DATA builder.
3. Replace the two public direct-SQL wrappers with UoW delegates; keep wrapper names stable.
4. Add focused unit, transaction, callback, purchase and pre-checkout tests.
5. Verify the account-close and privacy-revoke deletion behavior remains unchanged.
6. Update the caller inventory and least-privilege mapping.
7. Implement PostgreSQL parity only under the separate PostgreSQL adapter authorization and target gates; do not enable PostgreSQL merely because the protocol exists.
8. Remove direct SQL only after repository-wide caller reachability confirms no remaining use.

## 9. Risks and explicit boundaries

- The current single-row schema does not retain historical versions or an immutable evidence trail. G401 does not solve that legal/audit question.
- A separate terms version must be published/approved by the product/legal owner before changing `TERMS_VERSION`; this document does not approve the current text or version.
- Terms acceptance alone does not satisfy the commercial launch gates in G369. It does not enable payments.
- The PostgreSQL adapter, full schema migration, runtime role privileges, startup migration extraction, payment flags and production configuration remain separate blockers.
- A successful terms write is not proof that the full legal terms/privacy/refund package is approved.

## 10. Explicit non-actions

No application code changed; no protocol or capability set modified; no tests authored or executed; no DDL or migration changed; no Neon/PostgreSQL connection or catalog inspection; no data read/write or seed; no role/grant/credential changes; no terms text/version change; no payment flag/configuration change; no merge, PR or deployment.

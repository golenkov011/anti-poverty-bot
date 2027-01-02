# G443 — payment recovery adversarial review and residual gates

Date: 2026-12-29  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Reviewed source commit: `a6714cb1df6d270c34e2103fd55556e2c8e4175e`  
Current branch HEAD at this documentation update: `4be94072f20f3852879cf2a087560862cd4e1d59`  
Scope: approved source-only G433/G434 recovery implementation and focused regression coverage.  
Status: source review and tests authored; runtime verification remains pending.

## 1. Review outcome

The recovery write paths use a dedicated SQLite-only `PAYMENT_RECOVERY` unit of work. The caller-owned transaction acquires the Authorization Fence before the payment scope, then re-reads review, inbox, intent, payment, confirmation, subscription and chain evidence before changing entitlement or resolving review records.

The first-payment and renewal paths both re-check recurring consent when an operator selects `enabled`. A confirmed paid period can be restored with auto-renew disabled when recurring-consent proof is absent; the administrator's observation does not become user consent.

The implementation fails closed for a missing or blocked fence and for non-SQLite storage. No PostgreSQL recovery adapter or fence bootstrap was added.

## 2. Additional owner-integrity defect found and fixed

The previous recovery owner lookup used a `UNION ALL` of the review row and the recovery-confirmation row. A stale confirmation could therefore become an alternative source of user ownership. In addition, both prepare paths could overwrite an existing confirmation with a different owner.

The source now:
- treats `confirmed_payment_reviews.user_id` as the sole authoritative owner for a recovery case;
- does not infer a user from a recovery-confirmation row alone;
- rejects an existing confirmation whose owner differs from the review owner, before stale-lease reset or upsert;
- applies the same check to first-payment and renewal preparation.

This preserves the existing confirmation rather than silently reassigning it. A regression test seeds a mismatched owner and asserts that preparation refuses the case and leaves the old confirmation unchanged.

## 3. New regression tests authored

Added to `tests/test_commercial_storage.py`:
1. Renewal recovery cannot enable auto-renew without consent on the original first payment; the exact paid renewal period may still be restored with auto-renew disabled.
2. Renewal recovery is blocked after `PRIVACY_REVOKE`, even when the confirmation was already claimed; expiry, last paid charge, review and inbox state remain unchanged.
3. Renewal recovery is blocked after `ACCOUNT_CLOSE`, even when the confirmation was already claimed; expiry and last paid charge remain unchanged.
4. A deterministic SQLite race where the privacy-revoke transaction writes its blocked fence and holds the transaction while first-payment recovery starts. Recovery waits on SQLite's write boundary, then refuses after the revoke commits.
5. A mismatched existing recovery-confirmation owner is not overwritten by first-payment preparation.
6. A recovery-confirmation row without a corresponding review row cannot supply the owner identity.
7. All six recovery write entry points fail closed on PostgreSQL before opening a database connection. The old PostgreSQL integration tests that asserted successful recovery were removed because no PostgreSQL recovery adapter exists.
8. Recovery-first serialization against privacy revoke is covered with independent SQLite connections: recovery commits first, then revoke commits its blocked fence.
9. Two concurrent recovery claims against one charge consume at most one confirmation.
10. First-payment and renewal preparation both refuse after `PRIVACY_REVOKE`.
11. First-payment and renewal claim both refuse after `ACCOUNT_CLOSE` without changing the pending confirmation.

These tests are source additions only. They have not been executed.

## 4. Static review observations

- The recovery UoW is distinct from general payment, refund and settlement purposes.
- The public storage functions route prepare, claim, release and recovery through that UoW.
- The SQLite capability checks transaction ownership and the fence/payment lock order.
- First-payment and renewal recovery re-read their exact payment evidence before mutation.
- `auto_renew=true` is checked both at claim and final recovery; the latter check prevents a stale claim from serving as consent.
- Review and inbox resolution occur in the same transaction as the entitlement mutation.
- The read-only operator queue remains outside this write UoW and is not covered by this implementation.
- The obsolete PostgreSQL positive-path recovery integration tests were removed; a focused fail-closed test now covers prepare, claim, release, first-payment finalize, renewal prepare and renewal finalize. No PostgreSQL recovery success test should return until a real adapter exists.
- Both lifecycle-wins and recovery-wins SQLite serialization orders now have focused coverage, and a duplicate-claim race asserts one-shot confirmation consumption.
- Prepare after `PRIVACY_REVOKE` and claim after `ACCOUNT_CLOSE` are now covered for both first-payment and renewal recovery. These are authored tests, not executed tests.

Static inspection is not a runtime proof. No passing test result is claimed.

## 5. Remaining release blockers

### P0 — Authorization Fence bootstrap

A missing fence remains blocked. Legacy users without a valid fence cannot use this recovery path until a separately reviewed and approved bootstrap/migration is completed. Test fixtures that create an `authorized_restore` row are test-only and must not be copied into production.

### P0 — PostgreSQL adapter

The recovery path refuses PostgreSQL. Do not enable production recovery on PostgreSQL until a purpose-bound adapter provides equivalent row-locking, fence-first serialization and parity tests.

### P1 — provider-observation provenance

The admin command still asks an operator to inspect Telegram and select `enabled` or `disabled`. The current confirmation row does not durably distinguish an exact provider receipt from a manual observation or retain proof of the observation. The hybrid provider-evidence policy is therefore not complete. This review does not expand into that separate evidence workstream.

### P1 — remaining admin payment write surfaces

The earlier G329 direct-storage bypass in the `/payment_event_review` handler was already corrected: the runtime path now delegates to the fenced admin review service. That correction is separate from this recovery change and its tests have not been re-run here.

This review does not prove that every other admin payment operation follows the same lifecycle policy. The remaining surfaces identified by G433 still require a purpose-by-purpose access and lifecycle review.

### P1 — legal/product approval

The retained recurring-consent evidence purpose, access policy, retention period and final user-facing disclosure wording still require legal/product review before commercial sales.

## 6. Verification and non-actions

- No pytest command, compile, local runtime check or GitHub Actions run was performed.
- GitHub Actions quota was previously exhausted; re-check actual availability after the expected reset rather than assuming it reset.
- No SQLite/PostgreSQL/Neon/Infrlo database was opened or modified.
- No SQL/DDL or migration was executed.
- No Telegram/provider API was called.
- No payment settings, secrets, environment variables or deployment settings were changed.
- No PR was opened, no merge was performed and `main` was not changed.

## 7. Next verification order

1. Re-check the current GitHub Actions quota and exact branch head.
2. Run focused recovery, SQLite capability, UoW and commercial-handler tests on the exact candidate SHA.
3. Run the full suite without weakening assertions.
4. Review any failures and make only evidence-based fixes.
5. Keep PostgreSQL recovery unavailable until adapter parity is separately implemented and verified.
6. Resolve fence bootstrap, provider-evidence provenance, remaining G433 admin-surface policies and legal/product retention gates before payment release.

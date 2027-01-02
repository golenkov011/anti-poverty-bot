# G454 — Safe presentation of payment-review reasons

Date: 2026-12-29

## Scope

Display-only sanitization for `/payment_review` on the integration branch. Persisted review reasons, database schema, payment lifecycle, authorization policy, and external operations are unchanged.

## Implementation

- Added `_payment_review_reason_label()` with a small explicit mapping for known internal diagnostic strings.
- The admin-promotion audit format is mapped to a fixed operator-facing label; HMAC actor/request references are never interpolated into the Telegram response.
- Unknown, legacy, malformed, non-string, empty, and over-500-character values map to `Требуется ручная проверка`.
- The stored `reason` value remains untouched for audit traceability.
- Existing queue authorization and read-only behavior remain unchanged.

## Tests authored

- Updated the `/payment_review` handler test with synthetic actor/request HMAC-like references and assertions that neither digest is present in the response.
- Added parameterized coverage for known categories, unknown legacy text, oversized text, and non-string values.
- The test changes were committed before the implementation change (test-first sequence).

## Verification

- Verified integration branch HEAD and exact source/test blob SHAs after the write.
- `main` remained at `f0f0a7727d1aea4337c2dec10f80556da8eade09`.
- Tests were not executed. No local runner is available, and Actions quota must be rechecked after the expected 2027-01-01 reset.
- No database, Neon, Telegram, payment settings, merge, or deployment operations were performed.

## Limits

This is a presentation safeguard, not a resolution of the broader admin lifecycle-read policy. It does not change which payment review records an authenticated administrator may read.
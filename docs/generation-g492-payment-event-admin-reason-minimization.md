# G492 — payment event admin reason minimization

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Source HEAD before this document: `68c2e0d91a9d1c9dc4cdc1e3c16986c4ae8b6f65`

## Finding

The `/payment_events` read-only administrative queue rendered the persisted `failure_reason` value directly. For the admin review-promotion path, that value contains HMAC-based actor and request references used for audit attribution.

Those references are not raw payment payloads, and they are not credentials. However, displaying them in a general operational queue unnecessarily exposes internal audit identifiers and duplicates the detailed audit text already retained for internal reconciliation.

## Change

The queue now renders the existing bounded operator-facing reason categorizer `_payment_review_reason_label()`, rather than the persisted reason string.

For admin review-promotion records, the displayed text is the fixed label:
`Платёж направлен на ручную проверку`.

The underlying reason remains stored unchanged for the existing audit/review workflow. No schema, retention, authorization, payment settlement, refund, provider, or lifecycle behavior changed.

## Regression test

Updated `test_payment_events_command_is_admin_only_and_read_only` to seed a reason containing synthetic actor/request HMAC references and assert that:
- the fixed operator-facing label is displayed;
- `actor_ref` and `request_ref` are absent;
- the synthetic fingerprint values are absent;
- invoice payload remains absent;
- the command remains read-only and admin-only.

The test was authored but not executed. No test-pass claim is made.

## Verification limits and non-actions

- The source change was committed and the branch file was re-read to verify the sanitized rendering call.
- No local pytest or compile run was performed.
- GitHub Actions was not started.
- No database, Neon, Infrlo, Telegram, AI provider, payment provider, production setting, migration, merge, or deployment was accessed or changed.

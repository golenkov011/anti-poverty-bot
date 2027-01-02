# G486 — O483 renewal recovery requires exact provider chain identity

Date: 2026-12-30
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Scope: source and regression-test hardening only.

## Finding

Static review of the O483 recovery resolver found that an exact HMAC payload receipt with status `received` could be treated as provider evidence for a renewal even when `chain_initial_charge_id` was still NULL.

A matching payload proves the invoice payload, user and bot identity. It does not by itself prove which existing recurring chain the renewal belongs to. O483 requires the renewal receipt to match the exact original chain identity.

## Change

The resolver now accepts a `require_chain_identity` policy flag. The SQLite payment-recovery adapter enables it when the recovery candidate is a renewal (the chain's initial charge differs from the current renewal charge).

When enabled, every matching provider receipt must contain the exact expected `chain_initial_charge_id`. Missing or conflicting identity is ambiguous and blocks both automatic evidence selection and manual fallback.

First-payment recovery retains its separate rule: an initial receipt may be accepted without a pre-existing chain identity because that first payment is what creates the chain.

The same check is used both when the operator claims the recovery confirmation and when the recovery transaction revalidates the evidence before applying entitlement changes.

## Regression coverage authored

- A pending renewal receipt with no chain identity is ambiguous and cannot be used to recover the renewal.
- A pending renewal receipt with the exact original chain identity can be used.
- A processed renewal receipt with another chain identity is ambiguous.
- A first-payment pending receipt does not require a pre-existing chain identity.
- Integration tests cover renewal recovery rejection when chain identity is absent and successful recovery with exact chain identity.

## Verification status

- GitHub branch update and changed-file SHAs were re-fetched and verified.
- Static source review completed for the adapter, resolver, and relevant tests.
- Tests have been authored but not executed. The repository could not be cloned into the isolated runtime because network DNS access is unavailable; GitHub Actions remain unavailable under the existing quota restriction.
- No database, production storage, Infrlo, Neon, Telegram or payment provider was accessed or changed.
- No migration was applied. No merge or deployment was performed.

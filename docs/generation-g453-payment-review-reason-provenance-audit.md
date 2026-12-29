# G453 — Audit of payment-review reason provenance and admin display

Date: 2026-12-29

## Scope

Read-only source audit of the `/payment_review` queue after G452. The audit follows the G451 finding that the provenance of the review `reason` field had to be checked before deciding whether it was safe to display.

No source behavior, tests, database schema, Telegram calls, payment settings, deployment, merge, or production data were changed.

## Verified data path

1. `commercial.py::admin_payment_review` authenticates `ADMIN_TELEGRAM_ID`, calls `list_confirmed_payment_reviews(limit=100)`, and interpolates `item['reason']` directly into the Telegram response.
2. `commercial_storage.py::list_confirmed_payment_reviews` selects the persisted `reason` column from `confirmed_payment_reviews`.
3. The review storage/capability boundary accepts a string reason and stores it with a 500-character limit. It does not enforce a reason-code enum or a display-safe allowlist.
4. The dedicated admin promotion path in `admin_payment_event_review_service.py::_audit_reason` creates a reason beginning `Admin payment event review;` and appends HMAC reference values for the admin actor and the request (chat/message). The values are generated with the payment HMAC keyring and persisted through the payment review capability.
5. The ordinary runtime settlement paths reviewed use fixed diagnostic strings, including:
   - `Authorization fence blocks automatic entitlement activation`;
   - `Telegram payment event or invoice intent did not match`;
   - `Late Telegram event conflicts with an already refunded charge`;
   - `Payment event already requires manual review`.
6. The conflict handler in `commercial.py` passes the fixed string `Telegram reused a charge ID with conflicting immutable event fields`.

The inspected runtime paths do not pass free-form user message text as the review reason. However, the persistence API itself accepts a generic string, so this is not a type-level guarantee for every future caller or pre-existing row.

## Finding

**Required before treating the field as display-safe:** `/payment_review` currently prints a persistence/audit field verbatim. At least one supported reason format contains HMAC correlation references for an admin actor and a Telegram request. These are internal attribution values, not operator-facing diagnostic text.

The risk is unnecessary disclosure and correlation of internal identifiers in the administrator's Telegram conversation. The HMAC values are not raw Telegram charge IDs or payment secrets, but they are still internal references and should not be surfaced by this queue.

## Recommended narrow correction

Keep the persisted audit reason unchanged for traceability. Change only the queue presentation so it emits a safe, bounded human-readable category rather than the raw reason string.

Preferred direction:
- introduce a small explicit mapping from known internal reason forms to operator-facing categories;
- map unknown, legacy, malformed, or oversized values to a generic label such as `Требуется ручная проверка`;
- never echo HMAC digests, key versions, request references, raw payloads, or unrecognized free-form reason text;
- preserve existing stored reason values and review workflow semantics;
- add regression tests proving the admin response does not contain actor/request HMAC references and still identifies the item as requiring review.

A reason-code schema migration is not necessary for this narrow presentation fix. If a durable typed reason taxonomy is later desired, treat it as a separate design/change.

## Authorization boundary

This audit does not define or change the broader admin lifecycle-read policy after `PRIVACY_REVOKE` or `ACCOUNT_CLOSE`. It also does not change which rows an administrator may inspect. Those decisions remain separate owner/legal questions recorded in prior G432/G433/G445 audits.

## Verification limits

This was a source inspection only. No tests were executed, no CI workflow was started, and no runtime Telegram response was observed. The recommendation is not an implementation or release approval.

## Next step

Obtain owner approval for the narrow display-only reason sanitization, then implement it with regression tests on the integration branch. Keep the database schema, persisted audit reason, payment lifecycle, and external operations unchanged.

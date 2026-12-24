# G193 — Version-Bound Explicit Privacy Consent and Stale Keyboard Audit

**Status:** documentation-only static audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-24  
**Scope:** inspect the privacy notice version constant, the message/reply-keyboard consent handler and the consent persistence API. No source/test changes, no compile, no Telegram API or production access.

## 1. Executive result

The privacy acceptance flow requires an explicit user action: the command `/accept_privacy` only displays the notice and a reply keyboard; it does not itself persist consent. This is a useful control.

However, the acceptance handler matches only the static text `"Даю согласие на обработку данных"` and calls `accept_privacy_consent(user_id)` without supplying or verifying the version of the notice that the user actually saw. The storage function defaults to the **current** `PRIVACY_NOTICE_VERSION`, currently `2026-12-23-plan-history-carryover-v6`.

A reply keyboard is not version-bound. If the notice version changes while an older keyboard remains in a user's Telegram chat, pressing the old button can record acceptance of the new version without first displaying that new notice in the current flow. The handler also has no one-time server-side acceptance challenge linking the user's click to the exact notice version sent.

This is a static design gap, not evidence that a user has accepted a notice they did not see. It becomes relevant whenever the notice version changes while old keyboards/messages remain accessible.

## 2. Source snapshot

| File | Blob SHA | Inspected surface |
|---|---|---|
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | `/start`, `/privacy`, `/accept_privacy`, static reply-keyboard text handler |
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | `PRIVACY_NOTICE_VERSION`, `accept_privacy_consent()`, `has_privacy_consent()` |

## 3. Exact current behavior

1. `/start` displays `PRIVACY_NOTICE_TEXT` and a reply keyboard with the text `Даю согласие на обработку данных` when current privacy consent is absent.
2. `/privacy` displays the notice text.
3. `/accept_privacy` displays the notice text and the same static reply-keyboard label. The command itself is explicitly not treated as consent.
4. Any message matching `F.text == "Даю согласие на обработку данных"` calls `accept_privacy_consent(user_id)`.
5. `accept_privacy_consent()` uses the default `PRIVACY_NOTICE_VERSION` and upserts that version for the user.

The current version constant is:
`2026-12-23-plan-history-carryover-v6`.

The button text does not include a version, challenge ID, nonce, or reference to the notice message that was shown. The persistence function cannot tell whether the user clicked a keyboard created for the current or a prior notice version.

## 4. Finding

### G193-F01 — MEDIUM: stale consent keyboard can accept a newer notice version

Possible sequence after a future notice update:
- User receives notice version V1 and its reply keyboard.
- The application changes the current notice and version to V2.
- The old V1 keyboard remains visible/available in Telegram.
- User presses the old button.
- The handler stores the current default version V2, although this interaction was initiated from the V1 keyboard and the current handler did not display V2 immediately before accepting.

The user did make an explicit button press, but the system cannot prove that the press was associated with the exact notice version being accepted. The persisted `accepted_at` and `version` fields alone do not prove which notice content was presented.

This weakens the auditability of versioned consent and can create an inaccurate record if material notice changes are introduced.

## 5. Minimal remediation design (not approved for implementation)

Use a version-bound acceptance interaction:

1. Generate a short-lived, single-use acceptance challenge bound to `user_id`, exact `notice_version`, and the exact notice-content hash.
2. Present an inline callback button or another interaction carrying an opaque challenge ID, not a generic static reply-keyboard phrase.
3. On acceptance, atomically validate that:
   - the challenge belongs to the clicking user;
   - it is unexpired and unused;
   - its version/hash still equals the currently active notice version/hash;
   - the challenge is consumed exactly once.
4. Persist the acceptance version and notice hash in the same transaction as challenge consumption.
5. Reject stale buttons and display the current notice again; do not silently record the current version from an old challenge.
6. Retain the minimum consent evidence for the approved period, subject to G34/O-113 legal and retention decisions. Do not invent a retention duration.

If a reply keyboard is retained, it must still be backed by a server-side challenge that binds the next accepted text to the exact version; static button text alone is insufficient.

## 6. Relationship to other findings

- G109/G111/G113: consent evidence and retention design remain owner/legal decisions.
- G179: current consent rows do not preserve exact notice content/hash or append-only version history.
- G192: consent acceptance/revocation needs serialization; the challenge must be consumed under the same per-user consent fence so a concurrent revoke cannot be overwritten by a stale acceptance.
- D-03 Model C is approved as a direction, but that does not approve the challenge schema, retention period or implementation.
- D-10 and O-113 legal/operator decisions remain open.

## 7. Acceptance matrix

- CONSENT-193-01: an old V1 button cannot record acceptance of V2.
- CONSENT-193-02: acceptance is bound to the exact notice version and content hash presented.
- CONSENT-193-03: a challenge cannot be accepted by another Telegram user.
- CONSENT-193-04: a challenge expires and cannot be reused.
- CONSENT-193-05: current-version acceptance is atomic with challenge consumption.
- CONSENT-193-06: concurrent privacy revoke and consent acceptance have a deterministic serialized result.
- CONSENT-193-07: stale callback/reply-keyboard interactions prompt the user to view the current notice.
- CONSENT-193-08: evidence retention/deletion follows approved D-03/G34/O-113 policy.

## 8. Explicit non-actions

Documentation-only static audit. No source or test files changed; no compile or tests run; no Telegram API or bot session accessed; no database/Neon branch inspected; no GitHub Actions, production, deployment, merge or PR workflow changed.

**Conclusion:** explicit button pressing is present, but acceptance is not bound to the exact notice version shown. A stale reply keyboard can write the newest version without proving the user saw it. This should be corrected before material notice changes or an external pilot; implementation requires separate approval and the outstanding legal/retention decisions.

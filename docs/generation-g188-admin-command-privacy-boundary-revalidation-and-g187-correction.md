# G188 — Admin Command Privacy Boundary Revalidation and G187 Correction

**Status:** documentation-only static revalidation  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-24  
**Scope:** re-open the exact branch snapshots for both Telegram routers, dispatcher registration, AI reconciliation commands and account privacy commands. Correct G187 where its conclusion did not account for router-level filters. No bot session, Telegram API, database, test runner or production service was accessed.

## 1. Executive result

The G187 conclusion that the three AI reconciliation commands can disclose their responses in group chats is **not supported by the current source snapshot**.

Both message routers install a router-wide private-chat filter before their handlers are registered:

- `commercial.py`: `router.message.filter(F.chat.type == "private")`
- `bot.py`: `router.message.filter(F.chat.type == "private")`

The dispatcher includes both routers in `main.py`. The AI reconciliation and payment administration commands are message handlers registered on the commercial router. The privacy-revocation and account-deletion commands are message handlers registered on the bot router. Under aiogram router filter semantics, the parent message observer filters are applied to handlers registered on that router. Therefore group/supergroup messages do not reach those handlers through the current dispatcher registration.

This is a static source-level conclusion. It was not runtime-tested against a live bot.

## 2. G187 correction

G187-F01 stated that `/ai_requests_pending`, `/ai_request_review` and `/confirm_ai_request` did not require a private chat. That statement omitted the router-level filter in `commercial.py` and is withdrawn.

Consequently:
- G187-F01 (HIGH, group-chat disclosure) is **CLOSED AS AN INCORRECT STATIC FINDING** for the inspected source snapshot.
- G187-F02 and G187-F05 must not be interpreted as evidence that these outputs are currently exposed to group participants. Output minimization remains a reasonable defense-in-depth consideration, but the stated group-disclosure rationale is not established.
- G187-F03 remains valid: the operator-entered AI reconciliation result is an attestation, not provider-verified evidence.
- G187-F04 remains valid as a schema/timestamp concern: the review lifecycle uses an overloaded timestamp as previously documented.
- G187's two-step identity/freshness/value checks remain positive controls, subject to the separate PostgreSQL lock-order concern recorded in G181/G184.

No source change is required to remediate the specific group-chat finding because the router-wide private filter already exists in this snapshot.

## 3. Exact source evidence

| File | Blob SHA | Relevant source |
|---|---|---|
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | Lines 118–120 create router and apply private-chat filter; AI/payment admin commands are message handlers on this router |
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` | Lines 41–43 create router and apply private-chat filter; `/revoke_privacy` and `/delete_me` are message handlers on this router |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | Lines 55–57 include both routers in the dispatcher |
| G187 | `5c3ffd6f577ea4dc3cd8485d8f8294ae7e4ac3d1` | Prior AI admin privacy audit; this document corrects its group-chat conclusion |

### 3.1 Commercial router

The source contains:

```python
router = Router()
# Financial profiles, subscription state and AI conversations are private-chat only.
router.message.filter(F.chat.type == "private")
```

The following sensitive operator handlers are registered on this router:
- `/chain_cancel_pending`
- `/cancel_chain`
- `/confirm_cancel_chain`
- `/refund`
- `/ops_status`
- `/ai_requests_pending`
- `/ai_request_review`
- `/confirm_ai_request`
- `/payment_reconcile`
- `/payment_review`
- `/payment_recovery_pending`
- `/payment_recover`
- `/confirm_payment_recover`
- `/payment_events`
- `/payment_event_review`
- `/subscription_chains`
- `/subscription_audit`
- `/payment_renewal_recover`
- `/confirm_payment_renewal_recover`
- `/reconcile_chain_cancel`
- `/payment_event_reconcile`

Each inspected handler also checks `ADMIN_TELEGRAM_ID` against `message.from_user.id`. The private-chat filter is an additional router-level boundary, not a replacement for administrator identity authorization.

### 3.2 Account/privacy router

The source contains:

```python
router = Router()
# Financial answers must never be collected in group chats.
router.message.filter(F.chat.type == "private")
```

The `/revoke_privacy` and `/delete_me` flows are registered on this router and therefore inherit the same private-chat boundary.

### 3.3 Dispatcher wiring

`main.py` includes the bot router and commercial router in the dispatcher. The inspected wiring does not register duplicate copies of these handlers through an unfiltered alternate router.

## 4. What this does and does not establish

Established from source:
- message handlers on both routers have a router-wide private-chat filter;
- the sensitive admin message commands are registered on the filtered commercial router;
- account revoke/delete message handlers are registered on the filtered bot router;
- admin message commands separately verify the configured administrator sender ID.

Not established:
- live runtime behavior under the exact deployed aiogram version and deployed code revision;
- whether a different production deployment is running this exact branch snapshot;
- privacy of Telegram's own message history, platform logs, or operator devices;
- confidentiality of data after an administrator manually copies it elsewhere;
- whether callback-query handlers need additional chat-context guards. This review's corrected conclusion is specifically about message handlers and the listed admin commands.

## 5. Remaining findings and next review targets

1. **AI reconciliation evidence quality — MEDIUM/HIGH:** manual operator-entered usage and cost values remain an attestation unless backed by a verified provider evidence record. Retain G187-F03.
2. **AI reconciliation timestamps — MEDIUM:** prepared, claimed and completed timestamps should be distinct in a future approved schema contract. Retain G187-F04.
3. **Callback-query boundary — OPEN REVIEW:** callback-query observers do not inherit `router.message.filter`; inspect each callback handler independently for chat binding, user binding and whether a group-originated callback could perform or disclose a sensitive action. Do not infer a vulnerability merely from the absence of a message filter.
4. **Deployment correspondence — NOT VERIFIED:** the branch source snapshot is not evidence that production runs this revision.

No owner approval is requested by this document. No code change is recommended for the already-present message-router private filter.

## 6. Acceptance / regression checks for a future approved test scope

- G188-01: group and supergroup messages do not invoke any sensitive message handler on either router.
- G188-02: private messages from a non-admin do not invoke admin operations or disclose queue/request existence.
- G188-03: private messages from the configured administrator can invoke only the intended admin handlers.
- G188-04: router inclusion/order in the dispatcher preserves the private-chat filter.
- G188-05: callback-query handlers are reviewed separately; message filters are not assumed to protect callback updates.
- G188-06: the test target corresponds to the exact deployed or release-candidate source revision before any production assurance is made.

## 7. Explicit non-actions

Documentation-only revalidation. No source or test files changed; no compile or tests run; no Telegram API or bot session accessed; no database/Neon branch inspected; no secrets or user records accessed; no GitHub Actions, production, deployment, merge or PR workflow changed.

**Conclusion:** G187's central group-chat disclosure finding was a false positive caused by overlooking the router-wide private-chat filters. The current source already blocks group messages from reaching the inspected sensitive message handlers. Provider-evidence quality and timestamp design remain separate valid concerns; runtime/deployment correspondence is not verified.

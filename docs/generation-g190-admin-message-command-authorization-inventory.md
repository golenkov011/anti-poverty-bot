# G190 — Administrative Message Command Authorization Inventory

**Status:** documentation-only static inventory  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-24  
**Scope:** enumerate every top-level `admin_*` message handler in the inspected `commercial.py` snapshot and verify the presence of the configured administrator sender check and the router-wide private-chat filter. No runtime, Telegram, database, test or production access.

## 1. Executive result

The inspected `commercial.py` snapshot contains **21 top-level `admin_*` handlers**. A static scan found all 21 contain:
- a read of `ADMIN_TELEGRAM_ID`;
- a check that the configured value is numeric;
- a comparison with `message.from_user.id`;
- the shared commercial-router private-chat filter is present before handler registration.

No missing sender-ID guard was found in this inventory.

This complements G188 and G189:
- G188 corrects the false-positive group-chat finding for message handlers.
- G189 identifies two callback-query handlers that need their own private-chat and chat/user binding; they are not covered by this message-handler inventory.

## 2. Source snapshot

| File | Blob SHA | Inspected surface |
|---|---|---|
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | All top-level `admin_*` definitions and router setup |

## 3. Handler inventory

| # | Handler | Source line | ADMIN_TELEGRAM_ID | Sender comparison | Private router |
|---:|---|---:|---|---|---|
| 1 | `admin_chain_cancel_pending` | 1017 | present | present | present |
| 2 | `admin_prepare_chain_cancellation` | 1056 | present | present | present |
| 3 | `admin_confirm_chain_cancellation` | 1108 | present | present | present |
| 4 | `admin_refund` | 1329 | present | present | present |
| 5 | `admin_ops_status` | 1530 | present | present | present |
| 6 | `admin_ai_requests_pending` | 1597 | present | present | present |
| 7 | `admin_prepare_ai_request_review` | 1638 | present | present | present |
| 8 | `admin_confirm_ai_request_review` | 1675 | present | present | present |
| 9 | `admin_payment_reconcile` | 1750 | present | present | present |
| 10 | `admin_payment_review` | 1801 | present | present | present |
| 11 | `admin_payment_recovery_pending` | 1844 | present | present | present |
| 12 | `admin_prepare_payment_recovery` | 1886 | present | present | present |
| 13 | `admin_confirm_payment_recovery` | 1954 | present | present | present |
| 14 | `admin_payment_events` | 2022 | present | present | present |
| 15 | `admin_payment_event_review` | 2067 | present | present | present |
| 16 | `admin_subscription_chains` | 2126 | present | present | present |
| 17 | `admin_subscription_audit` | 2162 | present | present | present |
| 18 | `admin_prepare_payment_renewal_recovery` | 3714 | present | present | present |
| 19 | `admin_confirm_payment_renewal_recovery` | 3756 | present | present | present |
| 20 | `admin_reconcile_chain_cancellation` | 3813 | present | present | present |
| 21 | `admin_reconcile_payment_event` | 3879 | present | present | present |

## 4. Authorization pattern and interpretation

The inspected handlers use the same fail-closed pattern: read `ADMIN_TELEGRAM_ID`, reject if it is absent or not numeric, then compare the configured numeric ID with the Telegram sender ID. The commercial router separately filters message updates to private chats.

The checks establish sender identity relative to one configured Telegram user ID. They do not establish:
- a multi-admin role system or role hierarchy;
- separate permissions for read-only, refund, cancellation and reconciliation actions;
- secure administrator credential provisioning or rotation;
- production environment correctness;
- protection of callback-query handlers (covered separately by G189).

No evidence was found in this inventory that the admin check is absent. This does not constitute a penetration test or runtime authorization test.

## 5. Residual design observations

1. **Single-admin blast radius:** all 21 commands use the same configured administrator identity. A compromised admin account or misconfigured ID affects every listed operation. This is a risk observation, not a recommendation to add complexity before owner approval.
2. **Permission granularity:** read-only queues and high-impact operations (refund, subscription cancellation/recovery) share the same sender authorization level. A future role matrix could separate these privileges, but it requires an owner decision and explicit scope.
3. **Callback handlers remain separate:** `accept_terms_callback` and `buy_plan_callback` are not administrative message handlers and must not be counted as covered by the 21/21 result. G189 records their missing callback-specific chat binding.
4. **Deployment remains unverified:** the branch source snapshot is not proof that the production bot is running this exact code.

## 6. Acceptance matrix

- ADM-190-01: every listed admin message handler rejects when `ADMIN_TELEGRAM_ID` is missing.
- ADM-190-02: every listed admin message handler rejects malformed/non-numeric configuration.
- ADM-190-03: every listed admin message handler rejects a non-admin sender.
- ADM-190-04: all 21 handlers remain private-chat-only through router registration.
- ADM-190-05: high-impact commands receive separate authorization tests if a role model is approved.
- ADM-190-06: callback-query authorization and destination binding are tested independently from message handlers.
- ADM-190-07: release evidence confirms the deployed revision matches the reviewed source.

## 7. Explicit non-actions

Documentation-only static inventory. No source or test files changed; no compile or tests run; no Telegram API or bot session accessed; no database/Neon branch inspected; no secrets or user records accessed; no GitHub Actions, production, deployment, merge or PR workflow changed.

**Conclusion:** all 21 inspected administrative message handlers contain the configured administrator sender check and inherit the commercial router's private-chat filter. The remaining identified access-boundary gap is limited to the two callback-query handlers described in G189; no source change is authorized by this document.

# G189 — Telegram Callback Query Private-Chat and User-Binding Audit

**Status:** documentation-only static security audit  
**Branch:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Review date:** 2026-12-24  
**Scope:** inspect every `@router.callback_query` handler in `commercial.py`, its downstream purchase flow and the router-level message filters. No Telegram API, bot session, database, test runner or production service was accessed.

## 1. Executive result

The G188 correction remains valid for message handlers: both routers have a router-wide private-chat filter. However, that filter is registered on `router.message` and does **not** apply to callback-query updates.

The inspected commercial router has two callback-query handlers:

1. `accept_terms_callback` accepts the terms version for `query.from_user.id` and sends a confirmation to `query.message`, but does not check that the callback message is in a private chat or that the chat belongs to the clicking user.
2. `buy_plan_callback` checks only that `query.message` is a `Message`, then calls `_buy(query.message, plan, user_id=query.from_user.id)`. It does not check private chat or chat/user binding. `_buy` sends responses and the invoice URL using `message.answer`, so a callback attached to a group message can cause purchase-related information and potentially an invoice URL to be sent into that group.

This is a **conditional exposure path**, not evidence that a group disclosure has occurred. The current `/plans` and `/terms` message commands are private-chat filtered, so they do not create new group keyboards through the inspected handlers. A callback still requires an actual Telegram callback button; the source does not allow an arbitrary user to fabricate a callback query. A stale bot-authored group keyboard from an earlier deployment or another message-creation path could nevertheless remain actionable if it carries the matching callback data.

## 2. Source snapshot

| File | Blob SHA | Inspected surface |
|---|---|---|
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | Router filters, both callback handlers, `_buy` purchase and invoice delivery path |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | Commercial router inclusion |

## 3. Handler-by-handler findings

### G189-F01 — MEDIUM: terms callback lacks private-chat and chat/user binding

The handler checks that `query.message` exists and has an `answer` method. It then persists terms acceptance for `query.from_user.id`. It does not check:
- `query.message.chat.type == "private"`;
- `query.message.chat.id == query.from_user.id`;
- that the callback message belongs to the same private conversation as the clicking user.

Impact if a matching bot-authored keyboard exists in a group: the user can record their terms acceptance by clicking a group message, and the bot posts the confirmation into that group. The current filtered `/terms` and `/accept_terms` message handlers do not create new group messages, but the callback handler itself does not enforce that boundary.

### G189-F02 — HIGH: purchase callback can send invoice/eligibility data to callback chat

The handler verifies only `isinstance(query.message, Message)`, then passes the callback message and the clicking user's ID into `_buy`.

The downstream `_buy` flow:
- reads the clicking user's subscription and terms status;
- may report an existing plan and expiry;
- checks unresolved payments and prior Telegram invoice history;
- reserves a payment intent for the clicking user;
- calls Telegram `create_invoice_link`;
- sends the resulting invoice URL using `message.answer`.

Because `message.answer` targets the chat containing the callback message, a group-originated callback can place purchase status or an invoice URL in that group. The payment intent is associated with `query.from_user.id`, but the destination is not bound to that user. The handler should not rely on the current message-router filter to protect callback updates.

The actual impact depends on a valid bot-authored callback button existing in a non-private chat. No such live message was inspected and no callback was executed.

## 4. Why G188 does not contradict this finding

Aiogram observers are update-type-specific. The current filters are:

- `router.message.filter(F.chat.type == "private")` in `commercial.py`;
- `router.message.filter(F.chat.type == "private")` in `bot.py`.

They protect message handlers only. The callback handlers are registered through `router.callback_query`, so a separate callback-query guard is required. G188 explicitly left callback-query handlers as an open review target; G189 now records the result.

## 5. Minimal remediation design (not approved for implementation)

For both callback handlers, before reading or mutating account state:
1. Require `query.message` to be a normal `Message`.
2. Require `query.message.chat.type == "private"`.
3. Require `query.message.chat.id == query.from_user.id`.
4. Where practical, verify the message sender is the bot and the callback is associated with the expected bot-authored keyboard.
5. On rejection, answer the callback with a generic private-chat instruction and do not call `accept_terms`, `_buy`, storage, or Telegram invoice APIs.

For purchase callbacks, preserve the existing explicit `user_id=query.from_user.id` identity binding and additionally bind the response/invoice destination to the same user's private chat. Do not send an invoice URL to a group.

For terms callbacks, do not persist acceptance unless the user is interacting with the bot in their own private chat. Keep the existing terms version and consent text unchanged unless separately approved.

## 6. Acceptance matrix

- CB-189-01: group and supergroup `accept_terms` callbacks are rejected before storage mutation.
- CB-189-02: a private terms callback is accepted only when `chat.id == from_user.id`.
- CB-189-03: group and supergroup purchase callbacks are rejected before subscription/payment reads, intent creation or Telegram API calls.
- CB-189-04: a private purchase callback is bound to the clicking user's own private chat.
- CB-189-05: invoice URL and purchase eligibility responses can never be sent to a group destination.
- CB-189-06: callback from a private chat for a different user's bot message is rejected.
- CB-189-07: inline-mode callbacks with no normal `Message` remain safely rejected.
- CB-189-08: message-router private filters remain in place and are tested separately from callback-query guards.
- CB-189-09: rejection paths do not change terms, subscription, payment intent or entitlement state.

## 7. Approval boundary and explicit non-actions

This is a static audit and remediation proposal only. No source or test files changed. No compile or tests run. No Telegram API, callback execution, bot session or live chat history accessed. No database/Neon branch inspected. No GitHub Actions, production, deployment, merge or PR workflow changed.

**Conclusion:** the message-handler privacy boundary is present, but callback-query handlers need their own private-chat and chat/user binding. The purchase callback has the higher practical impact because its downstream flow can deliver an invoice URL into the callback message's chat. This document does not authorize source or test changes.

# G229 — Reminder occurrence authorization, send ambiguity and recovery: exact source gap audit

**Status:** read-only static source audit  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Scope:** current reminder worker, reminder storage operations and process topology. No runtime or delivery guarantee is claimed.

## 1. Exact source baseline

| File | Blob SHA |
|---|---|
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |

## 2. Current runtime topology

`main.py::run_workers` starts two independent asyncio tasks:
- Telegram polling with `handle_as_tasks=False`;
- `reminder_worker(bot)`.

The process supervisor waits for either task to finish and cancels the other if one exits. Serializing Telegram updates with `handle_as_tasks=False` does **not** serialize the separate reminder worker against user handlers. Thus a user can disable reminders, revoke consent or delete an account while the worker is between its database checks and Telegram send.

## 3. Current ordinary reminder path

In `commercial.py::reminder_worker`:
1. fetch due user IDs using `get_due_reminders()`;
2. check privacy consent with `has_privacy_consent()`;
3. disable reminders if consent is absent;
4. check subscription with `get_subscription()`;
5. disable reminders if subscription is inactive;
6. re-check due status with `is_reminder_due()`;
7. call Telegram `bot.send_message()`;
8. call `advance_reminder()`.

On any exception inside the send/check block, the handler logs the exception and calls `advance_reminder(user_id)` anyway. This avoids a tight retry loop, but it cannot distinguish:
- Telegram definitively rejected the message;
- Telegram accepted the message but response timed out;
- network failed before the request was sent;
- process crashed after Telegram accepted but before local schedule advancement.

Therefore the current code may skip a reminder after a failed send or advance after an ambiguous send. It has no durable per-occurrence receipt or UNKNOWN state.

## 4. Current task reminder path

For each row from `get_due_task_reminders()`:
1. check privacy consent;
2. check active subscription;
3. re-check `is_task_reminder_due(user_id, task_id)`;
4. set local `delivery_attempted = True`;
5. call Telegram `send_message()`;
6. call `advance_task_reminder()`.

On exception:
- if failure occurs before the send attempt flag is set, the schedule is not advanced and can be retried;
- if an exception occurs after `delivery_attempted = True`, the schedule is advanced by 24h/selected interval to avoid duplicates.

This is a useful duplicate-avoidance heuristic, but a timeout after Telegram accepted the message is not durably distinguishable from a pre-send network failure. The local timestamp is not proof of provider delivery.

## 5. Storage primitives currently present

In `commercial_storage.py`:
- `get_due_reminders()`: reads enabled user reminders due at or before now.
- `is_reminder_due()`: rechecks enabled + due state.
- `advance_reminder()`: moves next_at forward after a delivery attempt.
- `get_due_task_reminders()`: joins task reminder, open task and enabled user reminder.
- `is_task_reminder_due()`: rechecks task/user reminder/task status.
- `advance_task_reminder()`: advances next_at and writes last_sent_at after a send attempt.
- `set_reminders()`: enables/disables user reminder settings.
- `set_reminder_timezone()` / `set_reminder_daily_time()`: update schedule configuration.

These are individual storage operations. There is no durable per-occurrence claim, attempt number, fencing token, provider-call marker, confirmed delivery receipt, UNKNOWN outcome, or reconciliation queue in the inspected runtime path.

## 6. Revoke/disable/close race windows

| Interleaving | Current source behavior | Required invariant |
|---|---|---|
| Worker reads due; user disables reminders; worker sends | Worker has no shared fence with disable operation after its last read | Disable committed before authorization must prevent send |
| Worker checks consent; user revokes privacy; worker sends | Consent check and Telegram send are separate | Revoke winning before send authorization prevents new send |
| Worker checks subscription; subscription expires; worker sends | Entitlement check can become stale before send | Active entitlement must be serialized/revalidated at defined authorization boundary |
| Worker calls Telegram; timeout occurs after provider accepted | Exception path advances schedule; no receipt | UNKNOWN until authoritative evidence; no blind resend |
| Process crashes after Telegram acceptance before advance | Same occurrence may remain due and be resent on restart | Durable occurrence identity/attempt prevents duplicate send |
| Worker advances after ambiguous result | Schedule moves despite unknown delivery | Store UNKNOWN separately; next action requires reconciliation policy |
| Account deletion races with worker | No G34 close fence or shared worker authorization | Close fence blocks new send authorization and waits/reconciles in-flight operation |

## 7. Required target model

Design target only; not an approved source/schema patch:

1. Create a stable reminder occurrence identity from user, reminder kind, target/task and scheduled occurrence.
2. Claim one occurrence under the shared UserAuthorizationFence and a durable lease/fencing token.
3. Re-check privacy consent, active subscription, reminder enabled state, task open state and lifecycle ACTIVE in the same authorization transaction.
4. Commit a durable invocation marker before Telegram send.
5. Call Telegram outside the database transaction.
6. On definitive success, persist provider result and advance the schedule atomically with the occurrence terminal state.
7. On definitive rejection before acceptance, apply the approved retry/backoff policy.
8. On timeout/uncertain result, mark UNKNOWN; do not resend until reconciliation or an explicitly approved safe retry rule.
9. Revoke, disable and account close must serialize with occurrence authorization. A revoke/disable/close committed before the authorization point prevents send; an already authorized in-flight send follows the approved outcome policy.
10. Notifications about lifecycle completion are separate outbox deliveries and cannot rerun the original reminder operation.

The exact global lock order and reminder retention/UNKNOWN policy remain owner/legal decisions. No retention period is invented.

## 8. Acceptance cases

- G229-A01: due user reminder with valid consent/subscription sends once and records exact occurrence.
- G229-A02: disabled reminder before authorization prevents send.
- G229-A03: privacy revoke before authorization prevents send.
- G229-A04: subscription expiry before authorization prevents paid reminder send.
- G229-A05: task completion/reschedule before authorization prevents stale task reminder.
- G229-A06: two workers claim the same occurrence; only one obtains a valid lease.
- G229-A07: stale worker cannot finalize after a newer fencing token is issued.
- G229-A08: Telegram definitive rejection follows explicit retry/backoff policy.
- G229-A09: timeout after possible provider acceptance produces UNKNOWN and no blind resend.
- G229-A10: crash after Telegram acceptance but before local finalization reconciles the same occurrence without duplicate send.
- G229-A11: account close fence prevents new reminder authorization and preserves in-flight evidence.
- G229-A12: delivery receipt and schedule advancement commit atomically.
- G229-A13: SQLite/PostgreSQL parity and independent-session concurrency.
- G229-A14: revoke/disable/close and send authorization obey one proven lock order.
- G229-A15: retention/deletion policy removes or preserves minimal reminder evidence according to approved legal decision.

## 9. Blockers and non-actions

Open dependencies include G34-O1..O5, D-05/D-06/D-08/D-09/D-10, O-113-01..10, shared UserAuthorizationFence, concrete TransactionManager/adapters, global lock-order proof and disposable PostgreSQL test target.

No source, test, schema, migration, DB/Neon, compile, GitHub Actions, Telegram/provider API, production, deployment, merge or PR workflow was changed or executed for G229. No runtime race or duplicate delivery is claimed to have been observed.

**Conclusion:** the current worker performs valuable last-moment checks, but check → send → schedule advancement is not a durable, fenced delivery lifecycle. The next implementation must add occurrence identity, lease/fencing, explicit outcome states and reconciliation without blindly retrying uncertain sends.

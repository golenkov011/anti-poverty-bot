# G145 — Invoice Creation Uncertain Outcome Patch Record

**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Parent:** G144 — invoice creation uncertain outcome static review  
**Status:** source and focused tests authored; static readback verified; runtime tests not run.

## 1. Approved scope

The owner approved the narrow G144 patch:
- classify the invoice-link creation exception in `commercial.py::_buy`;
- add focused cases to `tests/test_payment_event_finalization.py`.

No schema, database, production, Telegram API, Actions, deployment, merge or PR workflow changes were authorized or performed.

## 2. Source change

File: `commercial.py`  
Commit: `1e0d77b80345e4551245b1259d6410cd143eb841`  
Blob: `7b5fdc0f84917926f5acb73321ba3a35fba60907`

The invoice-creation exception branch now distinguishes:

- `aiogram.exceptions.TelegramBadRequest`: explicit Telegram API rejection; the reserved intent is marked failed.
- All other exceptions: outcome is treated as uncertain; the intent remains pending, no second invoice is generated, and the user is told not to request/pay another invoice and to use `/paysupport`.

The classification is deliberately conservative. Timeout, connection reset, server/transport errors, and unknown exceptions do not close the intent. If the storage update after a definitive rejection itself fails, the code logs the storage exception and does not claim the intent was closed.

## 3. Focused test additions

File: `tests/test_payment_event_finalization.py`  
Commit: `8883f56c5b1d12944b4ddea981dac3132d516167`  
Blob: `a670935f786a56bc7c098e277d4386bf9f007d83`

Changes:
- Existing definitive invoice-creation failure test now raises `TelegramBadRequest` and expects the intent to be marked failed.
- Added parameterized uncertain-outcome cases for:
  - `asyncio.TimeoutError`;
  - `ConnectionError` (connection reset);
  - unknown `RuntimeError`.
- Each uncertain case verifies that only one invoice creation attempt occurs, the intent is not marked failed, and the user receives the support warning.

## 4. Static readback

Both changed files were fetched again from the exact working branch after writing.

Verified:
- `commercial.py` imports and checks `TelegramBadRequest`;
- definitive rejection and uncertain-outcome branches are present;
- test file contains the definitive rejection case and all three uncertain exception cases.

This is GitHub readback only. No Python interpreter, pytest, compile, or runtime validation was performed.

## 5. Verification still required

The existing explicit approval for isolated SQLite tests remains applicable, but execution requires an available isolated Python checkout/runtime. The current environment does not provide that runtime. GitHub Actions remains prohibited under the existing quota restriction; production and live Telegram API remain out of scope.

Required before treating this patch as verified:
1. Run the focused SQLite test module in an isolated local/test environment.
2. Resolve and record the actual installed aiogram version in that environment.
3. Confirm `TelegramBadRequest` construction and classification against that resolved version.
4. Review the complete focused test output and any failures.

No test pass, runtime success, or production readiness is claimed.

## 6. Current payment release status

G143 and G145 source changes are present on the integration branch, but the payment path remains **implemented, not runtime-verified**. Real payment acceptance must remain gated on full technical, legal and operational release approval.

# G322 — Current caller-manifest drift after the read-only ExternalOperation queue

**Date:** 2026-12-28  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Branch HEAD at review:** `08e67aca492dd22cb7df2b3f95f3a8c791c274dc`  
**Type:** documentation-only, read-only source comparison.

## 1. Purpose

G257/G223 recorded a stale `commercial.py` fingerprint and left exact AST validation open. Subsequent approved source work added a read-only admin queue for unresolved `ExternalOperation` records. This packet checks whether the existing direct-call manifest covers that new caller and refreshes the exact source fingerprints at the current branch head.

## 2. Current source fingerprints

Fetched directly from the named branch:

| File | Current blob SHA |
|---|---|
| `bot.py` | `18057f282779b09f4dee41a8a7f896c329f1f01d` |
| `commercial.py` | `948ea988934975843c8b161efb2c98e0650be6ab` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |
| `commercial_storage.py` | `209d2aaf2858d81439527bbbad030ef3b50dc667` |
| `docs/generation-callsite-manifest.json` | `964a8dd83d868fbe645a7cd2c35bd2814cb59230` |

The manifest currently records:
- `bot.py`: `e1e035661546697cdfb589c70104fbf21d64ebe9`;
- `commercial.py`: `09f496b1bf98b6ab05451ef1773a2513f8d98253`;
- `main.py`: `64856fc238d3542f00304d78e63886ea6d90741c`.

Therefore, both `bot.py` and `commercial.py` fingerprints are now stale. `main.py` still matches. The manifest contains 140 rows and the sum of their declared counts is 156.

## 3. Concrete new caller missing from the manifest

Current `commercial.py`:
- imports `list_unresolved_external_operations` from `commercial_storage`;
- calls it once from `admin_external_operations_pending`, the admin-only `/ops_external_pending` handler.

Current `commercial_storage.py` defines this API as a bounded read-only query:
- accepts only integer limits from 1 through 100;
- selects only operation ID, domain, operation type, provider, status and timestamps;
- filters `unknown` and `needs_review`;
- orders oldest-updated first with an operation-ID tie-breaker;
- does not return user IDs or provider payloads.

The current manifest has no row for API `list_unresolved_external_operations`. This is a confirmed caller-coverage omission, not merely a hash mismatch.

## 4. Interpretation

1. G257's fingerprint baseline has been superseded by subsequent branch changes.
2. The current manifest is stale for two of its three caller source files.
3. At least one current direct storage caller is absent from the manifest: `commercial.py::admin_external_operations_pending -> commercial_storage.list_unresolved_external_operations`.
4. The manifest's 140-row / 156-call totals must not be presented as current branch totals.
5. This inspection was a bounded source read and exact string/definition check. It was **not** execution of the repository AST validator and does not establish the full set of changed rows.
6. No conclusion is made about other direct-call additions or removals in the changed `bot.py` and `commercial.py` files.

## 5. Additional bounded caller deltas found by spot-check

The changed `commercial.py` contains further current direct storage calls that are absent from the manifest or whose count differs. Spot-checks of the exact source lines confirmed:

| Source caller | API | Current source observation | Manifest |
|---|---|---|---|
| `_ensure_premium_plan_for_payment` | `get_payment_by_charge_id` | 1 call | no row |
| `_ensure_premium_plan_for_payment` | `get_subscription` | 1 call | no row |
| `_ensure_premium_plan_for_payment` | `add_plan_tasks` | 1 call | no row |
| `admin_external_operations_pending` | `list_unresolved_external_operations` | 1 call | no row |
| `admin_payment_event_review` | `get_payment_by_charge_id` | 1 call | no row |
| `admin_payment_event_review` | `get_telegram_payment_event_status` | 1 call | no row |
| `admin_payment_event_review` | `mark_telegram_payment_event_review` | 2 calls | count 1 |

A separate current-source spot-check found that `bot.py::confirm_delete_me` no longer calls `commercial_storage.mark_subscription_cancelled`, while the manifest still records one such call.

These are source-spot-checked deltas, not an AST-validator report. They confirm that the caller rows themselves, not only the SHA metadata, require refresh. This list is not claimed to be exhaustive; `storage.get_user` imported through a single-name import and any other syntax outside the bounded scan require the exact AST run.

## 6. Required next validation

1. Obtain a clean checkout/snapshot of the exact branch HEAD recorded above.
2. Verify all five source blob SHAs in section 2 against that snapshot.
3. With separate approval, run only the existing read-only AST caller-manifest validator using the exact paths described by G244.
4. Capture complete stdout and exit status; compare the manifest's source fingerprints independently because the validator does not enforce them.
5. Regenerate caller rows only from validator output. Do not hand-add the new row or update fingerprints alone before AST validation.
6. Rebuild downstream G54/G132 classifications only from the refreshed manifest and preserve the validator's known direct-call limitations.

## 7. Permission boundary and non-actions

This packet is documentation-only:
- no source, test, manifest or validator file was changed;
- the AST validator, tests, compile and lint were not run;
- no GitHub Actions were run;
- no schema, DDL, migration, database or Neon operation was performed;
- no Telegram/provider API was called;
- no Infrlo, production, restart, deployment, merge or PR workflow operation was performed.

This packet does not grant permission to execute the validator, regenerate manifests, author tests, compile, access a database, or change runtime behavior.

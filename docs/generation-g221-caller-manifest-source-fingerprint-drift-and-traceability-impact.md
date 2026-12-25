# G221 — Caller manifest source-fingerprint drift and traceability impact

**Status:** documentation/static artifact consistency review; validator not executed  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Purpose:** verify whether the existing machine-readable direct-caller manifest and G54/G132 crosswalk still identify the exact runtime source reviewed in G219/G220.

## 1. Evidence fetched

| Artifact | Blob SHA / source SHA |
|---|---|
| `docs/generation-callsite-manifest.json` | `964a8dd83d868fbe645a7cd2c35bd2814cb59230` |
| `docs/generation-g54-caller-context-propagation-matrix.json` | `a3d3d098596e01ec71d072239bd4268b3213db2f` |
| `tools/generation_callsite_manifest.py` | `9fc7505db7830cfe206aa050c2dd8417fef0e320` |
| `docs/generation-g132-exact-payment-caller-traceability-ledger.md` | `bdc954e67de0ed6a160355a48a89c70205f4b993` |
| Current `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| Current `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| Current `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |

All current source hashes above were fetched from the same working branch as G220.

## 2. Manifest contents and fingerprint check

The machine-readable caller manifest declares:
- 3 source modules: `bot.py`, `commercial.py`, `main.py`;
- 140 caller/API rows;
- 156 direct call occurrences;
- by source/module:
  - `bot.py → commercial_storage`: 15 calls;
  - `bot.py → storage`: 4 calls;
  - `commercial.py → commercial_storage`: 133 calls;
  - `commercial.py → storage`: 2 calls;
  - `main.py → commercial_storage`: 1 call;
  - `main.py → storage`: 1 call.

The manifest records source fingerprints:
- `bot.py`: `e1e035661546697cdfb589c70104fbf21d64ebe9` — matches current branch.
- `commercial.py`: `09f496b1bf98b6ab05451ef1773a2513f8d98253` — **does not match** current branch `7b5fdc0f84917926f5acb73321ba3a35fba60907`.
- `main.py`: `64856fc238d3542f00304d78e63886ea6d90741c` — matches current branch.

The G54 propagation matrix repeats the same source fingerprints and points to the exact manifest blob SHA above. Therefore G54 is internally tied to the older `commercial.py` snapshot, not the current runtime source.

## 3. Impact on previous traceability claims

1. The 140/156 totals are verified as contents of the stored manifest, not as counts for current branch source.
2. The 65-row/74-call PAYMENT classification and G132's row-level payment mapping are still valid as historical documentation of the source snapshot used to build G54. They must not be presented as a current, fully verified caller inventory.
3. The 133 commercial_storage calls and 2 storage calls assigned to `commercial.py` are specifically affected by source-fingerprint drift. Their caller names/counts may have changed since the manifest snapshot.
4. The 119 manifest rows are distributed as 19 for `bot.py`, 119 for `commercial.py`, and 2 for `main.py`. The stale `commercial.py` fingerprint therefore affects 119/140 rows and 135/156 direct calls (133 commercial_storage + 2 storage calls).
5. G54 classification places 61 of 65 PAYMENT rows in `commercial.py`; those 61 rows are tied to the stale source snapshot. The remaining PAYMENT rows are 3 in `bot.py` and 1 in `main.py`. Thus the historical 65-row/74-call PAYMENT classification is not current-source-certified, and most of its row-level mapping requires regeneration.
6. The G219/G220 line-level traces are based on current `commercial.py` SHA and therefore provide more current evidence for the specific runtime paths they inspect, but they do not regenerate or validate all 135 manifest occurrences.
5. The manifest's own description and AST tool explicitly limit its scope to direct calls to imported module-level storage functions. It is not a full call graph, does not capture transitive helper calls or arbitrary direct SQL, and does not prove runtime authorization/fencing.

## 4. Validator design review (not executed)

`tools/generation_callsite_manifest.py`:
- parses the source modules with Python AST;
- discovers module-level functions in `storage.py` and `commercial_storage.py`;
- counts direct calls to imported functions by source module, API and enclosing function;
- compares actual rows/counts with the manifest;
- reports unregistered, stale and changed-count callsites.

The validator is designed to detect precisely this class of source drift if run against the exact branch checkout. It does not compare Git blob SHAs itself; its current validation logic compares callsite tuples/counts. The manifest carries SHA metadata, but the shown validator does not verify those hashes. No validator execution is authorized or claimed here.

## 5. Required repair sequence

1. Treat G54 and G132 as historical snapshot artifacts until regenerated from the exact current branch source.
2. Before relying on row IDs for implementation approval, obtain a current checkout/snapshot of `bot.py`, `commercial.py`, `main.py`, `storage.py`, and `commercial_storage.py` and compare the manifest's source hashes.
3. Regenerate the direct-call manifest from the current source, preserving the existing AST tool's scope and explicitly recording source blob hashes.
4. Rebuild G54 classification from the regenerated manifest; do not carry forward old row IDs/counts merely because names look similar.
5. Rebuild G132 payment-only traceability from the refreshed G54 rows and re-map each current callsite to WP-PAY/WP-03 and its relevant acceptance gates.
6. Extend the next static pass beyond direct imported calls: wrappers/helpers, direct SQL, Telegram/provider calls, callback registrations, worker entry points and tests.
7. Only after the refreshed inventory is reconciled should the source-specific lock/writer conflict graph and final global lock-order proof be considered complete.

## 6. Work-package mapping

| Repair | Work package | Why |
|---|---|---|
| Refresh direct caller manifest | WP-00 | exact source/caller evidence prerequisite |
| Reclassify payment callers | WP-03 | payment context and ExternalOperation integration must target current callers |
| Reconcile consent/AI/task/reminder writers | WP-01, WP-02, WP-04, WP-05, WP-06 | prevent omissions at shared authorization and close boundaries |
| Validate adapters/UoW against refreshed callers | WP-07 | concrete transaction composition requires complete current call graph |

## 7. Conclusion

**G54/G132 caller row counts are not current-source-certified.** One of their three declared source fingerprints (`commercial.py`) is stale. G219/G220 remain useful current bounded traces, but they do not close this whole-manifest gap. No claim is made that the actual runtime has 140 rows or 156 calls today.

This is a documentation-only finding. No source, tests, validator execution, compile, Actions, schema, migration, database/Neon, provider API, Telegram API, production, deployment, merge or PR workflow was changed or run. Existing approval boundaries remain unchanged.

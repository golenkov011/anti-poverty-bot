# G223 — Current-source manifest validation contract and exact fingerprint gate

**Status:** read-only artifact/source review; AST validator not executed  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Purpose:** specify the exact safe validation operation required to certify the G54/G132 caller maps against the current source baseline.

## 1. Current exact source baseline

Fetched from the working branch:

| File | Current blob SHA |
|---|---|
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |

The stored caller manifest declares the same `bot.py` and `main.py` hashes, but old `commercial.py` hash `09f496b1bf98b6ab05451ef1773a2513f8d98253`. The two JSON crosswalks G54 and G132 inherit this old source snapshot.

## 2. Validator implementation review

File: `tools/generation_callsite_manifest.py`, blob SHA `9fc7505db7830cfe206aa050c2dd8417fef0e320`.

The validator:
1. parses `storage.py` and `commercial_storage.py` to identify module-level function definitions;
2. parses each caller source listed in `manifest.source_blobs`;
3. records only top-level `ImportFrom` aliases from those two storage modules;
4. counts direct `ast.Call` nodes whose callee is an `ast.Name` matching an imported storage function;
5. compares exact tuple keys `(source,module,api,caller)` and counts against the manifest;
6. reports unregistered, stale and changed-count callsites.

Important limitations visible in its implementation:
- It does not compare the manifest's recorded SHA values to actual file hashes. A stale fingerprint can coexist with a structurally passing callsite comparison.
- It does not inspect arbitrary attribute calls such as `storage.save(...)`, dynamically resolved functions, wrappers' transitive calls, direct SQL, or external provider/Telegram side effects.
- It visits function bodies for caller attribution; it is a direct-call manifest, not a complete Python call graph or a transaction/authorization proof.
- It parses the source but does not import application modules or open a database, so its intended operation is a pure static check.

## 3. G222 lexical triage, interpreted narrowly

A separate text-level comparison of the old and current `commercial.py` found 85 imported names, 123 caller/API pairs and 139 textual call occurrences in both snapshots, with no difference in the observed pairs/counts. This is only a triage signal:
- it is not the AST validator;
- 139 lexical occurrences are not equivalent to the manifest's 135 direct storage calls;
- it does not certify G54 classifications or row IDs.

Accordingly, G54/G132 remain historical until exact AST validation and hash refresh are completed.

## 4. Safe validation sequence

The exact operation to close this gap is:
1. Use a clean snapshot/checkout of the exact branch commit; verify the five source blob SHAs in section 1 before running anything.
2. Run the existing validator read-only with explicit `--root` and `--manifest` paths. Do not invoke tests, compile, Actions, database or external APIs.
3. Preserve its complete stdout/exit code as evidence; do not infer success from a partial output.
4. Independently compare every manifest `source_blobs` entry with the Git blob SHA of that same checkout. The existing validator does not perform this check.
5. If callsite validation passes and only hashes are stale, update the source fingerprint metadata and regenerate/rebind G54's manifest SHA metadata. Do not rewrite caller rows unnecessarily.
6. If the validator reports any stale/unregistered/count-changed row, regenerate the manifest from its AST extraction and rebuild G54 classifications from the refreshed rows.
7. Rebuild G132 payment traceability from refreshed PAYMENT rows only; verify payment-row totals and exact caller/API identities.
8. Keep the validator's known scope limits explicit in all downstream acceptance documents.

## 5. Evidence status and next action

| Item | Status |
|---|---|
| Current five source hashes | FETCHED |
| Historical manifest and G54 JSON | FETCHED |
| Validator source reviewed | FETCHED / STATICALLY REVIEWED |
| Exact validator execution against clean checkout | NOT RUN |
| Current source fingerprint validation | NOT CLOSED |
| Current G54/G132 row-level certification | NOT CLOSED |
| Direct-call inventory beyond the three caller modules | NOT CLOSED |
| Full transitive call graph / direct SQL / side-effect inventory | SEPARATE WORK |

The next useful operation is to obtain a clean exact-commit source snapshot and run only this pure static validator. This packet does not grant permission to execute it; that remains a separate explicit approval under the current execution boundary.

## 6. Non-actions

No source code, tests, validator execution, compile, GitHub Actions, schema, migration, database/Neon, provider API, Telegram API, production, deployment, merge or PR workflow was changed or run. This document does not claim that the current manifest is valid or that payment/runtime readiness is achieved.

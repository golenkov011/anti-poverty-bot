# G222 — Stale commercial.py fingerprint: bounded caller-delta triage

**Status:** documentation/static text-level comparison; not an AST-validator pass  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`

## 1. Question

G221 found that the source blob SHA for `commercial.py` in the historical G54 caller manifest differs from the current branch. This packet checks whether that hash drift corresponds to an obvious change in imported storage caller/API relationships before spending effort rebuilding every row.

## 2. Compared snapshots

- Historical `commercial.py` blob recorded by G54: `09f496b1bf98b6ab05451ef1773a2513f8d98253`.
- Current branch `commercial.py`: `7b5fdc0f84917926f5acb73321ba3a35fba60907`.
- Both files were fetched directly from GitHub; neither was inferred from a local stale copy.

## 3. Bounded lexical comparison

A non-mutating line-level scanner was used to compare imported storage-function names and caller/API occurrences in the two text snapshots. It is intentionally not represented as the repository's Python AST validator.

Observed result:
- 85 imported names were collected by the bounded scanner in each snapshot.
- 123 caller/API pairs were observed in each snapshot.
- 139 textual call occurrences were counted in each snapshot.
- No caller/API pair or textual count differed between the two snapshots.

The scan is deliberately conservative in interpretation. It is not identical to the AST tool: the text scanner can count constructor/helper calls and can miss or misattribute calls when Python syntax, nested scopes, aliases or formatting are complex. Its 139 count does not replace the manifest's 135 AST-derived direct storage-call count.

## 4. Interpretation

1. The SHA mismatch is real and the G54 manifest remains stale as a source-fingerprint artifact.
2. The bounded text comparison found no apparent change in the imported storage caller/API relationships between the old and current `commercial.py` snapshots.
3. Therefore, the mismatch alone is not evidence that 119 caller rows actually changed.
4. It is still not sufficient to certify the 119 rows or the 61 PAYMENT-classified `commercial.py` rows as current. Exact AST validation against the current branch remains required.
5. The 65/74 PAYMENT matrix and G132 remain historical traceability until that exact validation/regeneration is complete.

## 5. Next verification sequence

1. Obtain a reproducible checkout/snapshot of the exact branch commit.
2. Run the existing pure AST manifest validator against that checkout without modifying files.
3. If the validator reports no unregistered/stale/count-changed callsites, update only the manifest's source SHA metadata to the current source hashes, then verify the G54 fingerprint linkage.
4. If it reports differences, regenerate the manifest and G54 classifications from AST output; do not hand-edit row IDs/counts.
5. Rebuild G132 only from the refreshed PAYMENT rows.
6. Extend beyond direct imported calls to direct SQL, helper wrappers, callback registration, Telegram/provider side effects and worker paths.

## 6. Permission and execution boundary

No Python AST validator, tests, compile, source edit, schema/migration, database/Neon, provider API, Telegram API, GitHub Actions, production, deployment, merge or PR workflow was executed or changed in this packet. The lexical comparison is read-only and does not establish runtime correctness. Existing permission boundaries remain unchanged.

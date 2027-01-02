# G244 — Read-Only Callsite Validator Execution Runbook

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only runbook for a future authorized local validation environment.

## 1. Purpose

G244 defines the smallest safe procedure for validating the existing direct-storage-call manifest against an exact checkout of the target branch. It is designed to avoid source edits, manifest regeneration, tests, compilation, Actions, database access and deployment.

The current owner workflow is phone-only. This runbook is not a request for the owner to install tools or perform a manual terminal task on the phone. It is for a future local/authorized development environment with a repository checkout. Until such an environment is available and explicitly authorized, the validator remains unexecuted and the manifest remains unverified against the current commercial.py fingerprint.

## 2. Scope and exact inputs

Repository: golenkov011/anti-poverty-bot  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21

Required files:
- tools/generation_callsite_manifest.py
- docs/generation-callsite-manifest.json
- storage.py
- commercial_storage.py
- bot.py
- commercial.py
- main.py

Known fingerprints at G243 review:

| File | Expected current branch blob SHA |
|---|---|
| tools/generation_callsite_manifest.py | 9fc7505db7830cfe206aa050c2dd8417fef0e320 |
| docs/generation-callsite-manifest.json | 964a8dd83d868fbe645a7cd2c35bd2814cb59230 |
| storage.py | c09a051b452123071991cea517d53b124185d91b |
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17 |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 |
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c |

The manifest currently records an older commercial.py blob SHA 09f496b1bf98b6ab05451ef1773a2513f8d98253. This is the known drift to be measured, not silently repaired.

## 3. Preconditions

Before execution:
1. Use a disposable local checkout or a dedicated read-only worktree; do not use production files or credentials.
2. Check out the exact branch named above and record the commit SHA.
3. Confirm the working tree is clean.
4. Confirm the seven required file fingerprints match the G243 baseline. If any differ, stop and write a new source-baseline note before running the validator.
5. Ensure Python is already available. The validator uses only the Python standard library (ast, argparse, json, collections, pathlib, typing); do not install dependencies.
6. Do not configure BOT_TOKEN, DATABASE_URL, Telegram credentials, Neon credentials or provider API keys. The validator must not import application modules or connect to a database.

## 4. Read-only execution sequence

From the repository root, record:

    git branch --show-current
    git rev-parse HEAD
    git status --short
    git rev-parse HEAD:tools/generation_callsite_manifest.py
    git rev-parse HEAD:docs/generation-callsite-manifest.json
    git rev-parse HEAD:storage.py
    git rev-parse HEAD:commercial_storage.py
    git rev-parse HEAD:bot.py
    git rev-parse HEAD:commercial.py
    git rev-parse HEAD:main.py

Compare each result with the G243 fingerprints. Stop if branch, cleanliness or any expected hash differs.

Then run only:

    python tools/generation_callsite_manifest.py --root . --manifest docs/generation-callsite-manifest.json

The script parses the source files with ast and compares direct imported storage calls with the manifest. It does not import bot code, start the worker, access environment variables, connect to SQLite/PostgreSQL or call Telegram.

Capture stdout, stderr, exit code, branch, commit and fingerprints in a separate validation record. Do not write output into the manifest or source tree.

## 5. Result interpretation

### Exit code 0

Expected message shape:

    GENERATION CALLSITE MANIFEST: STRUCTURALLY VALID (...)

Interpretation: the manifest's direct caller/API tuples and counts match the exact parsed checkout. This does not validate source_blobs hashes, transitive calls, SQL correctness, authorization fences, transaction composition, provider behavior or runtime lock order.

### Exit code 1

Expected message shape:

    GENERATION CALLSITE MANIFEST: INCOMPLETE

Interpretation: one or more missing/stale/changed direct callsite tuples or counts exist. Preserve the complete output. Do not edit the manifest. Classify each delta as:
- new direct callsite;
- removed/renamed caller or API;
- changed direct call count;
- missing source file;
- malformed/duplicate manifest entry;
- Python source parse failure.

A mismatch is evidence for review, not permission to regenerate.

### Exit code 2

Manifest load/read failure. Stop and report the exact error. Do not create or replace the manifest.

## 6. Important validator limitations

The current AST script:
- counts only direct calls whose callee is an ast.Name bound by a top-level ImportFrom from storage or commercial_storage;
- does not count object-method calls, dynamic dispatch, transitive wrappers or indirect runtime calls;
- does not verify source file hashes;
- does not inspect SQL statements, transaction boundaries or locks;
- does not prove UserAuthorizationFence coverage;
- does not prove the reminder worker is a distributed singleton;
- does not prove Telegram delivery or UNKNOWN recovery;
- does not prove SQLite/PostgreSQL parity.

Therefore a structural pass must be followed by the separate G242/G243 source, schema and concurrency proof work. It is not a release gate by itself.

## 7. Stop conditions and prohibited follow-up

Stop without making changes if:
- branch or commit is not the expected target;
- working tree is dirty;
- any baseline fingerprint differs;
- the validator emits errors;
- the script attempts an unexpected side effect;
- the checkout contains unexpected credentials or production configuration.

This runbook does NOT authorize:
- manifest regeneration or editing;
- G54/G132 document regeneration;
- source/test changes;
- compile or test execution;
- GitHub Actions;
- database/Neon inspection or migration;
- Telegram/provider calls;
- production configuration, restart or deployment;
- merge, PR retarget/close or workflow changes.

Any regeneration or remediation requires a separate exact approval after the output has been reviewed.

## 8. Evidence record template

A future validation report should record:

| Field | Value |
|---|---|
| Repository | golenkov011/anti-poverty-bot |
| Branch | integration/final-diagnostic-polling-postgres-2026-12-21 |
| Commit SHA | Not yet executed |
| Working tree clean | Not yet executed |
| Source fingerprints match G243 | Not yet executed |
| Validator command | python tools/generation_callsite_manifest.py --root . --manifest docs/generation-callsite-manifest.json |
| Exit code/stdout/stderr | Not yet executed |
| Manifest modified | Must remain no |
| Source modified | Must remain no |
| DB/Telegram/Actions touched | Must remain no |
| Reviewer conclusion | Pending actual output |

## 9. Current status

G244 is a runbook only. The validator was not run, no local checkout was created, and no files were changed except this documentation file. The G54 manifest remains stale by the known commercial.py source fingerprint and is not certified current-source-valid.

Next safe step: once an authorized local checkout exists, execute this exact read-only validation, preserve the output, and create a delta analysis document before requesting permission for any regeneration.

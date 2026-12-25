# G257 — Current Source Fingerprint and Caller Baseline Refresh

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: read-only branch fingerprint refresh; no validator execution.

## 1. Purpose

G257 refreshes the source fingerprints used by G243/G250/G253 and checks whether those reviewed source files changed since the documented baseline. It also records the current callsite manifest fingerprint and the known stale commercial.py hash.

All files were fetched from the exact target branch. The current source hashes below match the prior documented baseline for these same files; this establishes no source fingerprint drift between those review snapshots, not correctness or runtime behavior.

## 2. Current exact branch fingerprints

| File | Current blob SHA | Bytes/characters returned |
|---|---|---:|
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 | 168509 |
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17 | 179510 |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | 46574 |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c | 2775 |
| storage.py | c09a051b452123071991cea517d53b124185d91b | 20501 |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 | 4913 |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab | 6711 |
| external_operation.py | d7afd92a65e29467398a275a87151cdcceb94f18 | 33668 |
| external_operation_repository.py | 867adee80fe546f68f925e91ed4a977c47937eb0 | 12145 |
| external_operation_coordinator.py | faa62ff875b5e3e972dd9346408c81e161e06ba3 | 21751 |
| transaction_uow.py | 17bc1a32b33e597d9d50897866a68a82e83bed50 | 6560 |
| generation_models.py | d81ae490e2e7f8b9386bd45042cf7b33520f96e4 | 6520 |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc | 7568 |
| product_repository.py | e920f15e05565db017fa421f4a31a6594662b4b2 | 22665 |
| readiness_contracts.py | a52a0c144ca6f36995bcb69e3124796a7786a913 | 7738 |

## 3. Manifest fingerprint and drift

Current manifest: docs/generation-callsite-manifest.json
- current blob SHA: 964a8dd83d868fbe645a7cd2c35bd2814cb59230
- rows: 140
- declared direct calls: 156
- recorded commercial.py source SHA: 09f496b1bf98b6ab05451ef1773a2513f8d98253
- current commercial.py SHA: 7b5fdc0f84917926f5acb73321ba3a35fba60907
- recorded bot.py SHA matches current branch: yes
- recorded main.py SHA matches current branch: yes

Conclusion: the manifest still has the known stale commercial.py fingerprint. G222's bounded text comparison found the same 123 API/caller pairs and 139 textual call occurrences between old/current commercial.py, but that is not AST validation. The AST validator has not been executed against this exact branch checkout.

## 4. What this refresh proves and does not prove

Proves:
- the listed blobs are the current contents returned by GitHub for the named branch at this review point;
- these hashes match the previously documented source baseline;
- no new source fingerprint drift is visible in these listed files since that baseline;
- the manifest remains fingerprint-stale for commercial.py.

Does not prove:
- the branch has no other unreviewed changes outside this file set;
- the manifest caller rows are valid against current source;
- all transitive/dynamic calls are inventoried;
- the global lock order is safe;
- concrete adapters are wired into runtime;
- any tests, compile, DB or provider operation passed.

## 5. Next exact validation

Use G244's read-only local runbook on an exact clean checkout. Before execution, verify branch, commit and all source hashes. Run only the AST validator command specified there. Capture output and stop on any mismatch. Do not edit or regenerate the manifest/G54/G132 without a separate approval.

## 6. Non-actions

G257 is read-only documentation:
- no source or manifest file changed;
- AST validator not executed;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.
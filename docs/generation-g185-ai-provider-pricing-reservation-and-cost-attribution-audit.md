# G185 — AI Provider Pricing, Reservation Ceiling and Cost-Attribution Audit

**Status:** documentation-only static audit  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Review date:** 2026-12-23  
**Scope:** inspect provider configuration, model-price lookup, reservation estimation, response usage extraction, cost settlement and callsites of legacy reservation APIs. No provider API, billing dashboard, database, test runner or production service was accessed.

## 1. Executive result

The AI adapter has several good cost controls: configured models must have a price entry, output is capped at 300 tokens, question text is capped at 800 characters, monetary calculations use `Decimal` and round upward to kopecks, and each paid AI request reserves budget before dispatch.

However, the current “conservative reservation” is a heuristic rather than a proven upper bound, and the cost lookup is keyed primarily by a model-name substring rather than a verified provider + endpoint + exact model + price version tuple.

Findings:

1. **G185-F01 — HIGH: reservation is not proven to be a maximum cost.** `estimate_max_cost_kopecks` estimates input tokens as four tokens per input character and assumes the configured output cap. Character-to-token ratios depend on tokenizer/model/language; the source contains no provider-specific tokenizer or measured worst-case proof. If actual billed cost exceeds the reserve, settlement replaces the reserve with the higher actual cost. The next request will see the higher aggregate, but the current request can already exceed the monthly budget.
2. **G185-F02 — HIGH: price attribution can be detached from the actual provider endpoint.** `openai_compatible` accepts a configured base URL and model, while `_model_prices` selects a price entry from a case-insensitive substring in the model string only. An arbitrary compatible endpoint serving a matching model name can therefore inherit a price that has not been verified for that provider/account/endpoint.
3. **G185-F03 — HIGH: actual billing is inferred from response token counts and a local price table, not a provider charge record.** The adapter does not read an invoice/usage ledger or provider-reported monetary charge. It calculates cost from the configured model price and returned prompt/completion tokens. This may be adequate for a verified fixed-price API contract, but the code alone does not establish that the configured price matches the billed account, discounts, cached-token rules, rounding, or future tariff changes.
4. **G185-F04 — MEDIUM: zero or missing usage silently converts the reservation into the final recorded cost.** If `usage` is absent, or both token counts are zero, `answer_financial_question` returns the reserve as the cost and the caller marks the request settled. This preserves a conservative ledger only if the reserve really is an upper bound; G185-F01 shows that this condition is not established.
5. **G185-F05 — MEDIUM: model-price records have no explicit currency, unit, source, effective date or version.** The numeric tuples are not self-describing in the source. Price changes cannot be tied to the exact tariff version used for an earlier request.
6. **G185-F06 — MEDIUM: a legacy `reserve_ai_request` API remains alongside the durable `begin_ai_request` lifecycle.** It updates aggregate quota/cost without inserting an `ai_requests` row, so any caller using it would create a reservation that cannot appear in the per-request reconciliation queue. No production callsite was found in the inspected `commercial.py`; PostgreSQL integration tests still use it for a legacy reservation concurrency test. Keep it until test/callsite migration is explicitly planned, but fence it from production application paths.
7. **G185-F07 — LOW/MEDIUM: model matching is substring-based and returns the first matching price entry.** This is less strict than exact model identity and could become ambiguous as model IDs/aliases evolve.

No evidence was found that a real provider charge was miscalculated. No provider dashboard or invoice was inspected; the findings concern the guarantees the source code can and cannot make.

## 2. Source snapshot

| File | Blob SHA | Inspected surface |
|---|---|---|
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` | `MODEL_PRICES`, provider config, model matching, cost estimate, usage extraction and API request |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` | `/ask` reservation → provider → settlement sequence |
| `commercial_storage.py` | `60647b6dc62fd9d893e796fe3b53d9947ad2ef2a` | durable `begin_ai_request`, legacy `reserve_ai_request`, settlement |
| `tests/test_postgres_integration.py` | `a5f09c7499cfe40c19d5d898bd32f70011e9590d` | use of legacy and durable reservation APIs |

## 3. Current adapter behavior

### 3.1 Provider selection

The adapter supports:
- `yandex`, with default Yandex Cloud base URL and a project/folder identifier;
- `openai_compatible`, with a configurable base URL;
- a configured model string and API key.

The Yandex path adds a request header disabling provider data logging. The OpenAI-compatible path does not bind the endpoint to a known provider identity or tariff record.

### 3.2 Price lookup

The source has a fixed mapping of model substrings to input/output price values:
- `aliceai-llm-flash`;
- `qwen3.6-35b`;
- `deepseek-v4.1-flash`;
- `yandexgpt-5.1`.

`_model_prices(model)` case-folds the model string and returns the first mapping whose key occurs anywhere in that string. It does not check provider name, endpoint host, account/project, model revision, tariff effective date or exact alias equality.

The tuple values are used as ruble prices per 1,000 input/output tokens by both estimate and actual-cost functions. The source does not carry the price unit/currency/source as structured metadata.

### 3.3 Reservation estimate

`estimate_max_cost_kopecks`:
1. Builds the same system/user message structure used for the provider call.
2. Counts input characters.
3. Multiplies input characters by four as an assumed token upper estimate.
4. Adds the configured 300-token output cap.
5. Applies the selected input/output price.
6. Converts rubles to kopecks and rounds upward.

The question is truncated to 800 characters and provider output is capped at 300 tokens. Those are useful bounded-input controls. The unresolved assumption is that four tokens per character always upper-bounds the provider tokenizer for every supported language/model and message representation. No tokenizer-specific validation or worst-case evidence is present.

### 3.4 Actual cost

After the API response:
- prompt and completion token counts are read from `response.usage`;
- if both are zero or usage is absent, the adapter returns the original reserve as the cost;
- otherwise it calculates cost using the same local price map and rounds upward;
- the response's reported model identity and provider monetary charge are not used.

The caller then replaces the reserved cost with this calculated amount in `ai_usage`. The update is atomic with request settlement, but it does not independently verify the amount against provider billing.

## 4. Budget implications

The durable reservation protects concurrent requests from each other: the monthly budget check includes previously recorded cost plus the new reserve. On settlement, the reserve is replaced with actual calculated cost.

If actual cost exceeds reserve:
- the current request has already been dispatched, so the monthly ceiling can be exceeded by that request;
- the higher amount is stored in the aggregate if settlement succeeds;
- subsequent reservations should be blocked while aggregate cost remains above the configured budget.

This is an accounting safety net for later requests, not a hard guarantee that total provider charges never exceed the configured budget. A true hard cap needs a reserve that is a verified upper bound or a provider-side spending limit with authoritative enforcement.

If usage is missing and the reserve is recorded as cost, the ledger is only conservative if the estimate is truly an upper bound. This has not been established.

## 5. G185-F02 — provider/endpoint identity must participate in price selection

For an OpenAI-compatible endpoint, the configured model string can match one of the known price substrings even if the base URL points to a different provider or account. The same model label does not prove equal billing.

A future price identity should bind, at minimum:
- provider identifier;
- normalized approved endpoint identity;
- exact provider model ID/version;
- currency;
- input/output unit (e.g. per 1,000 tokens);
- tariff source/reference and effective-from date;
- special token classes if billed differently (cached, reasoning, image/audio, batch, etc.);
- price configuration version/hash used for the request.

Unknown provider/endpoint/model combinations should fail closed rather than inherit a price based only on a matching substring. This is a proposed design requirement, not an approved configuration change.

## 6. Legacy reservation API

The source still defines `reserve_ai_request`, which performs aggregate quota/budget reservation but does not insert a per-request `ai_requests` ledger row. The inspected production `/ask` handler uses `begin_ai_request`, not the legacy helper. The PostgreSQL integration test suite still calls `reserve_ai_request` in a concurrency test.

Consequences if the legacy helper is used by a production caller:
- no request ID exists for operator reconciliation;
- no exact per-request settlement record exists;
- reserved cost can remain in the monthly aggregate without a durable request lifecycle;
- aggregate/request parity cannot be reconstructed reliably from the AI request table.

Do not remove the helper without migrating its test coverage and verifying all repository callsites. Prefer to mark it test-only/deprecated or replace its test use with the durable API in a separately approved source/test scope.

## 7. Required decisions and implementation gates

Before changing code:
1. Confirm which provider(s), exact endpoint(s), project/account(s) and model IDs are approved.
2. Verify tariff source, currency, unit, effective date and billing treatment for each exact model.
3. Decide whether `openai_compatible` is allowed in production and, if yes, how endpoints are allowlisted.
4. Decide whether a provider-reported missing usage field means UNKNOWN/NEEDS_REVIEW rather than treating the reserve as final actual cost.
5. Establish a measured upper bound for input tokens or use a provider tokenizer/authoritative preflight estimate; do not label a heuristic a guaranteed maximum.
6. Confirm whether the owner budget is a hard provider spend cap or an application-side reservation target.
7. Migrate/fence legacy `reserve_ai_request` only after all test and runtime callsites are accounted for.

No provider pricing was researched externally in this audit. Price correctness must be confirmed against the current contract/tariff for the selected provider before production AI spend is enabled.

## 8. Acceptance matrix

- AI-COST-185-01: every enabled provider/endpoint/model maps to exactly one versioned price record.
- AI-COST-185-02: unknown endpoint/model/tariff fails closed before reservation.
- AI-COST-185-03: provider usage and actual billing units are interpreted exactly, including missing/partial usage.
- AI-COST-185-04: input reservation bound is proven for the actual tokenizer and supported message lengths, or the feature explicitly treats it as an estimate rather than a maximum.
- AI-COST-185-05: output token cap is enforced and included in reserve calculation.
- AI-COST-185-06: actual cost above reserve is recorded exactly and triggers an operational budget-overrun signal.
- AI-COST-185-07: missing usage does not silently become a settled actual cost unless an approved conservative billing rule supports it.
- AI-COST-185-08: concurrent reservations cannot exceed the configured application-side budget under the approved reservation policy.
- AI-COST-185-09: legacy aggregate-only reservation API has no production caller and its test coverage uses the canonical request ledger.
- AI-COST-185-10: price version used by each request can be recovered for later audit without storing provider secrets or raw user content.

## 9. Explicit non-actions

Documentation-only static review. No source/tests changed; no compile or tests run; no provider request or billing dashboard accessed; no external price research performed; no database/Neon branch inspected; no secrets or provider credentials accessed; no production, Actions, deployment, merge or PR workflow changed.

**Conclusion:** the current adapter limits request size and reserves estimated cost before dispatch, but the reservation is not a proven maximum and the local price table is not bound to a verified endpoint/tariff identity. Those controls must be strengthened before describing the monthly AI budget as a hard spend ceiling.

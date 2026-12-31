# G500 — AI provider usage, tariff provenance and billing-evidence audit

Date: 2026-12-31
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
Baseline HEAD: `e7bb9565582c06d457504944531a2d50d3db1c5d`
Scope: source audit of `ai_assistant.py` provider configuration, price selection, reservation estimate, response usage and returned cost fields. Documentation-only. No source, tests, SQL/schema/migrations, database, provider, Telegram, Actions, merge or deployment changes.

Related contracts: G42, G201, G464, G467, G497, G498, G499.

## 1. Executive conclusion

The current adapter does not receive or persist an authoritative provider invoice/billing record. It computes a local cost estimate from token counters returned in the OpenAI-compatible response, using a local price table selected by substring matching against the configured model identifier.

The value returned as `cost_kopecks` is therefore:
- a local tariff calculation when non-zero token usage is present;
- the full reservation estimate when usage is absent or both token counters are zero.

Neither branch is independently confirmed provider billing. The current naming and downstream settlement can make a calculated amount appear to be actual provider cost even though the provider's billed amount, currency, tariff revision, request ID and final account charge are not captured.

This is a material accounting-provenance gap. It must be resolved in the AI_EVIDENCE contract before project budget settlement is implemented.

## 2. Source-backed current behavior

Source: `ai_assistant.py`.

### 2.1 Provider and route configuration

`_provider_config()` supports:
- `AI_PROVIDER=yandex`, defaulting to Yandex's OpenAI-compatible endpoint unless `AI_BASE_URL` overrides it;
- `AI_PROVIDER=openai_compatible`, accepting an arbitrary configured `AI_BASE_URL`.

The configured `model` string is passed to the SDK request. For Yandex, a default model identifier is synthesized from `AI_PROJECT_ID` when `AI_MODEL` is empty.

The runtime accounting identity is not bound to a verified provider tariff object. The code does not persist the provider code, exact base URL/route, configured model string, provider-reported model string or pricing-table revision alongside the request.

### 2.2 Price selection

`MODEL_PRICES` contains four local price pairs, expressed as rubles per 1,000 input/output tokens:
- `aliceai-llm-flash`: 0.1 / 0.2;
- `qwen3.6-35b`: 0.2 / 0.3;
- `deepseek-v4.1-flash`: 0.3 / 0.5;
- `yandexgpt-5.1`: 0.8 / 0.8.

`_model_prices()` selects the first entry whose key is a substring of the configured model identifier. It does not validate the provider, base URL, account/project, model revision, tariff effective date or currency. Thus an OpenAI-compatible endpoint with a matching model-name substring can inherit a local price even if that endpoint's actual tariff differs.

### 2.3 Reservation estimate

`estimate_max_cost_kopecks()`:
- builds the system and user messages;
- estimates input as four tokens per input character;
- reserves the full output cap of 300 tokens;
- applies the local price pair;
- rounds upward to integer kopecks.

This is a conservative pre-call estimate under the local assumptions. It is not a provider quote or invoice.

### 2.4 Returned usage and amount

After a successful response:
- the adapter reads `response.usage.prompt_tokens` and `completion_tokens`;
- it ignores any provider response ID and does not persist the response model identifier;
- it calculates cost using the configured model's local price pair;
- if usage is absent or both counters are zero, it returns the entire reservation as cost;
- it returns only `answer`, input token count, output token count and a single integer amount.

The route then passes that integer to `settle_ai_request_by_id()` as `actual_cost_kopecks`. The settlement layer does not retain whether the amount came from token usage or from the fallback reservation.

## 3. Evidence classes that must not be conflated

| Evidence class | What the current code has | What it can safely establish |
|---|---|---|
| Reservation estimate | Locally calculated maximum using configured model substring price | Amount reserved under local assumptions |
| Response token usage | `prompt_tokens` and `completion_tokens`, when present | Provider response reported token counts; not final billed amount |
| Locally calculated token cost | Token counts multiplied by local price table | Application estimate under a selected local tariff |
| Fallback reserve | Full estimate used when usage is absent/zero | Conservative exposure estimate; not actual cost |
| Provider billing evidence | No invoice, charge receipt or authoritative billing event captured in this adapter | Nothing currently |

A future schema must preserve provenance and confidence explicitly. It must not store a fallback reserve as `provider_confirmed_cost`, nor label a locally calculated tariff amount as an authoritative provider charge.

## 4. Missing evidence and identity fields

Before a provider call is treated as an AI_EVIDENCE operation, define how to capture and validate, where available:

1. Stable internal operation ID created before network I/O.
2. Provider code and exact route/base URL identity (without credentials or sensitive query parameters).
3. Exact requested model identifier and provider-reported model identifier.
4. Provider response/request ID, with a privacy-safe retention and correlation policy.
5. Input/output token counts, including whether the usage object was absent, incomplete or explicitly zero.
6. Pricing source, tariff revision, effective interval and currency basis.
7. Calculation method and rounding policy.
8. Calculated amount and its provenance: estimate, locally calculated, provider-reported, or independently reconciled.
9. Authoritative billing evidence reference/hash, if the provider exposes such evidence.
10. Timestamp and idempotency key/operation identity used for settlement.

Do not assume every OpenAI-compatible provider exposes the same fields or authoritative billing API. Missing evidence must remain explicitly missing, not be synthesized.

## 5. Required state and budget treatment

The G42 project accounting model should continue to distinguish:
- reserved exposure before dispatch;
- UNKNOWN exposure after a call may have reached the provider but outcome/billing is not established;
- settled amount with stated evidence provenance;
- released reservation only after a sufficiently authoritative no-charge outcome.

For an absent usage object or zero counters:
- keep the request outcome separate from the cost evidence state;
- do not silently convert the reserve into confirmed actual spend;
- preserve the conservative exposure until policy-approved reconciliation;
- do not automatically release it solely because the response did not contain usage.

For a token-based local tariff calculation:
- record the calculation as locally calculated;
- retain the exact provider/route/model/tariff version and currency basis;
- keep a separate provider-confirmed amount nullable.

Actual provider spend must remain truthful even if it exceeds the reserve. A budget ceiling is a reservation/dispatch control, not permission to falsify the amount already incurred.

## 6. Required tests before implementation

No dedicated `test_ai_assistant.py` appears in the current repository tree. The following focused tests should be added before the adapter contract is relied upon:

- Exact provider + route + model + tariff matching; substring collisions must fail closed.
- Arbitrary `openai_compatible` base URL with an unverified tariff must not be treated as priced merely because the model name contains a known substring.
- Response usage present with both token counts positive.
- Response usage present with one token count zero.
- Usage object absent.
- Usage object present but both counters zero.
- Provider-reported model differs from configured model.
- Provider response ID is captured only into an approved safe evidence field, never logs or raw payload storage.
- Local cost calculation is explicitly classified as calculated, not provider-confirmed.
- Provider billing evidence later reconciles idempotently with the same operation.
- Actual cost above reserve is recorded truthfully while overrun policy is applied separately.
- Unknown provider outcome never releases budget exposure.

Use fake SDK responses and no real provider call in tests. Do not include API credentials or raw prompts/answers in evidence fixtures.

## 7. Blockers and non-decisions

This audit does not decide:
- which provider/tariff is commercially approved;
- whether a provider usage response is sufficient evidence for internal settlement;
- how long request IDs or billing evidence may be retained after revoke/close (D-05/O-113);
- the final currency conversion/FX evidence model;
- the exact budget-overrun action;
- the final AI_EVIDENCE schema or lock order.

These remain explicit owner/legal/architecture gates. No production pricing or provider configuration was changed.

## 8. Verification status

This is a source-inspection artifact. The adapter and callsite were inspected; tests were not run and no provider was called. No runtime behavior changed.

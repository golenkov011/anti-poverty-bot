import pytest

from ai_cost_evidence import (
    CostEvidenceKind,
    Tariff,
    TariffKey,
    UsageStatus,
    assess_provider_cost,
    parse_provider_usage,
)


def test_missing_usage_is_not_zero_cost():
    result = assess_provider_cost(
        provider_code="yandex",
        route_id="yandex-cloud-v1",
        requested_model="gpt://folder/aliceai-llm-flash",
        reported_model="gpt://folder/aliceai-llm-flash",
        currency="RUB",
        usage=None,
        tariffs={},
        reservation_minor=25,
    )
    assert result.usage.status is UsageStatus.MISSING
    assert result.cost.kind is CostEvidenceKind.UNKNOWN_AMOUNT
    assert result.cost.amount_minor is None
    assert result.reservation_minor == 25


def test_empty_usage_is_missing_not_explicit_zero():
    parsed = parse_provider_usage({})
    assert parsed.status is UsageStatus.MISSING
    assert parsed.input_tokens is None
    assert parsed.output_tokens is None


def test_partial_usage_is_not_priced():
    parsed = parse_provider_usage({"prompt_tokens": 12})
    assert parsed.status is UsageStatus.PARTIAL
    result = assess_provider_cost(
        provider_code="yandex", route_id="yandex-cloud-v1",
        requested_model="model-a", reported_model="model-a",
        currency="RUB", usage={"prompt_tokens": 12},
        tariffs={}, reservation_minor=9,
    )
    assert result.cost.kind is CostEvidenceKind.UNKNOWN_AMOUNT
    assert result.cost.amount_minor is None


def test_explicit_zero_usage_is_distinct_from_missing_and_not_billing_confirmation():
    parsed = parse_provider_usage({"prompt_tokens": 0, "completion_tokens": 0})
    assert parsed.status is UsageStatus.COMPLETE
    assert parsed.input_tokens == 0
    assert parsed.output_tokens == 0


def test_one_zero_counter_with_other_positive_counter_is_complete():
    parsed = parse_provider_usage({"prompt_tokens": 0, "completion_tokens": 4})
    assert parsed.status is UsageStatus.COMPLETE


def test_negative_token_count_is_conflicting():
    parsed = parse_provider_usage({"prompt_tokens": -1, "completion_tokens": 4})
    assert parsed.status is UsageStatus.CONFLICTING


def test_boolean_token_count_is_conflicting_not_integer_one():
    parsed = parse_provider_usage({"prompt_tokens": True, "completion_tokens": 4})
    assert parsed.status is UsageStatus.CONFLICTING


def test_non_integer_token_count_is_conflicting():
    parsed = parse_provider_usage({"prompt_tokens": "12", "completion_tokens": 4})
    assert parsed.status is UsageStatus.CONFLICTING


def test_non_mapping_usage_is_conflicting():
    assert parse_provider_usage(["not", "a", "mapping"]).status is UsageStatus.CONFLICTING


def test_exact_provider_route_model_and_currency_tariff_is_required():
    key = TariffKey("yandex", "yandex-cloud-v1", "model-a", "RUB")
    tariff = Tariff(input_minor_per_1k=10, output_minor_per_1k=20, version="v1")
    result = assess_provider_cost(
        provider_code="yandex", route_id="yandex-cloud-v1",
        requested_model="model-a", reported_model="model-a",
        currency="RUB",
        usage={"prompt_tokens": 100, "completion_tokens": 50},
        tariffs={key: tariff}, reservation_minor=8,
    )
    assert result.cost.kind is CostEvidenceKind.LOCAL_TARIFF_CALCULATION
    assert result.cost.amount_minor == 2
    assert result.cost.tariff_version == "v1"
    assert result.reservation_minor == 8


def test_arbitrary_compatible_route_cannot_reuse_same_model_tariff():
    key = TariffKey("yandex", "yandex-cloud-v1", "model-a", "RUB")
    tariff = Tariff(10, 20, "v1")
    result = assess_provider_cost(
        provider_code="openai_compatible", route_id="unverified-endpoint",
        requested_model="model-a", reported_model="model-a",
        currency="RUB",
        usage={"prompt_tokens": 100, "completion_tokens": 50},
        tariffs={key: tariff}, reservation_minor=8,
    )
    assert result.cost.kind is CostEvidenceKind.UNKNOWN_AMOUNT
    assert result.cost.amount_minor is None


def test_reported_model_mismatch_blocks_local_pricing():
    key = TariffKey("yandex", "yandex-cloud-v1", "requested-model", "RUB")
    result = assess_provider_cost(
        provider_code="yandex", route_id="yandex-cloud-v1",
        requested_model="requested-model", reported_model="different-model",
        currency="RUB",
        usage={"prompt_tokens": 100, "completion_tokens": 50},
        tariffs={key: Tariff(10, 20, "v1")}, reservation_minor=8,
    )
    assert result.reported_model_matches is False
    assert result.cost.kind is CostEvidenceKind.UNKNOWN_AMOUNT


def test_missing_reported_model_does_not_claim_a_match():
    key = TariffKey("yandex", "yandex-cloud-v1", "model-a", "RUB")
    result = assess_provider_cost(
        provider_code="yandex", route_id="yandex-cloud-v1",
        requested_model="model-a", reported_model=None,
        currency="RUB",
        usage={"prompt_tokens": 100, "completion_tokens": 50},
        tariffs={key: Tariff(10, 20, "v1")}, reservation_minor=8,
    )
    assert result.reported_model_matches is None
    assert result.cost.kind is CostEvidenceKind.LOCAL_TARIFF_CALCULATION


def test_zero_usage_calculation_is_not_provider_billing_confirmation():
    key = TariffKey("yandex", "yandex-cloud-v1", "model-a", "RUB")
    result = assess_provider_cost(
        provider_code="yandex", route_id="yandex-cloud-v1",
        requested_model="model-a", reported_model="model-a",
        currency="RUB",
        usage={"prompt_tokens": 0, "completion_tokens": 0},
        tariffs={key: Tariff(10, 20, "v1")}, reservation_minor=8,
    )
    assert result.cost.kind is CostEvidenceKind.LOCAL_TARIFF_CALCULATION
    assert result.cost.amount_minor == 0
    assert result.reservation_minor == 8


def test_repeated_evaluation_is_deterministic_and_does_not_consume_reservation():
    key = TariffKey("yandex", "yandex-cloud-v1", "model-a", "RUB")
    kwargs = dict(
        provider_code="yandex", route_id="yandex-cloud-v1",
        requested_model="model-a", reported_model="model-a",
        currency="RUB",
        usage={"prompt_tokens": 100, "completion_tokens": 50},
        tariffs={key: Tariff(10, 20, "v1")}, reservation_minor=8,
    )
    first = assess_provider_cost(**kwargs)
    second = assess_provider_cost(**kwargs)
    assert first == second
    assert first.reservation_minor == second.reservation_minor == 8


def test_model_key_mismatch_does_not_find_tariff():
    key = TariffKey("yandex", "yandex-cloud-v1", "model-a", "RUB")
    result = assess_provider_cost(
        provider_code="yandex", route_id="yandex-cloud-v1",
        requested_model="model-b", reported_model="model-b",
        currency="RUB",
        usage={"prompt_tokens": 100, "completion_tokens": 50},
        tariffs={key: Tariff(10, 20, "v1")}, reservation_minor=8,
    )
    assert result.cost.kind is CostEvidenceKind.UNKNOWN_AMOUNT


def test_currency_mismatch_does_not_find_tariff():
    key = TariffKey("yandex", "yandex-cloud-v1", "model-a", "RUB")
    result = assess_provider_cost(
        provider_code="yandex", route_id="yandex-cloud-v1",
        requested_model="model-a", reported_model="model-a",
        currency="USD",
        usage={"prompt_tokens": 100, "completion_tokens": 50},
        tariffs={key: Tariff(10, 20, "v1")}, reservation_minor=8,
    )
    assert result.cost.kind is CostEvidenceKind.UNKNOWN_AMOUNT


def test_cost_rounds_up_once_after_combining_input_and_output():
    key = TariffKey("provider", "route", "model", "RUB")
    result = assess_provider_cost(
        provider_code="provider", route_id="route",
        requested_model="model", reported_model="model",
        currency="RUB",
        usage={"prompt_tokens": 1, "completion_tokens": 1},
        tariffs={key: Tariff(1, 1, "v1")}, reservation_minor=1,
    )
    assert result.cost.amount_minor == 1


def test_tariff_rejects_boolean_rate():
    with pytest.raises(ValueError):
        Tariff(input_minor_per_1k=True, output_minor_per_1k=1, version="v1")


def test_tariff_key_requires_uppercase_currency_code():
    with pytest.raises(ValueError):
        TariffKey("provider", "route", "model", "rub")


def test_assessment_rejects_negative_reservation():
    with pytest.raises(ValueError):
        assess_provider_cost(
            provider_code="provider", route_id="route",
            requested_model="model", reported_model="model",
            currency="RUB", usage=None, tariffs={}, reservation_minor=-1,
        )

from datetime import datetime, timezone

import pytest

from ai_provider_contracts import (
    CostEvidenceClass,
    EvidenceReplayDecision,
    HumanEvidenceKind,
    InvocationMarkerState,
    ProviderCallOutcome,
    ProviderCallResult,
    ProviderCostEvidence,
    ProviderUsageEvidence,
    UsageEvidenceStatus,
    classify_evidence_replay,
)


NOW = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)


def _result(**overrides):
    values = {
        "operation_id": "op_opaque_123",
        "call_outcome": ProviderCallOutcome.RESPONSE_RECEIVED,
        "provider_code": "approved_provider",
        "route_id": "approved_route_v1",
        "requested_model": "exact-model-v1",
        "reported_model": "exact-model-v1",
        "usage": ProviderUsageEvidence(
            UsageEvidenceStatus.COMPLETE, input_tokens=10, output_tokens=20
        ),
        "cost": ProviderCostEvidence(
            CostEvidenceClass.LOCAL_TARIFF_CALCULATION,
            amount_minor=150,
            currency="RUB",
            tariff_version="tariff-v1",
            calculation_version="calc-v1",
        ),
        "human_evidence": HumanEvidenceKind.NONE,
        "reservation_minor": 100,
        "observed_at": NOW,
        "verifier_version": "provider-verifier-v1",
    }
    values.update(overrides)
    return ProviderCallResult(**values)


def test_invocation_not_started_is_a_local_marker_state_not_provider_outcome():
    assert InvocationMarkerState.NOT_STARTED.value == "not_started"
    assert InvocationMarkerState.COMMITTED.value == "committed"
    assert "NOT_STARTED" not in ProviderCallOutcome.__members__


def test_complete_usage_distinguishes_explicit_zero_from_missing():
    explicit_zero = ProviderUsageEvidence(UsageEvidenceStatus.COMPLETE, 0, 0)
    missing = ProviderUsageEvidence(UsageEvidenceStatus.MISSING)
    assert explicit_zero != missing
    assert explicit_zero.input_tokens == 0
    assert missing.input_tokens is None


def test_partial_usage_is_represented_without_fabricating_missing_counter():
    usage = ProviderUsageEvidence(UsageEvidenceStatus.PARTIAL, input_tokens=7)
    assert usage.output_tokens is None


@pytest.mark.parametrize("value", [-1, True, 1.5, "12"])
def test_usage_rejects_negative_boolean_fractional_and_string_counters(value):
    with pytest.raises(ValueError):
        ProviderUsageEvidence(UsageEvidenceStatus.COMPLETE, value, 2)


def test_complete_usage_requires_both_counters():
    with pytest.raises(ValueError, match="both token counters"):
        ProviderUsageEvidence(UsageEvidenceStatus.COMPLETE, input_tokens=3)


def test_partial_usage_requires_exactly_one_counter():
    with pytest.raises(ValueError, match="exactly one"):
        ProviderUsageEvidence(UsageEvidenceStatus.PARTIAL, 3, 4)


def test_local_tariff_calculation_is_not_provider_billing_confirmation():
    result = _result()
    assert result.cost.evidence_class is CostEvidenceClass.LOCAL_TARIFF_CALCULATION
    assert result.cost.amount_minor == 150
    assert result.cost.amount_minor > result.reservation_minor


def test_model_mismatch_cannot_reuse_requested_model_tariff():
    with pytest.raises(ValueError, match="reported model mismatch"):
        _result(reported_model="other-model")


def test_local_tariff_calculation_requires_complete_usage():
    with pytest.raises(ValueError, match="complete usage"):
        _result(usage=ProviderUsageEvidence(UsageEvidenceStatus.PARTIAL, input_tokens=10))


def test_unknown_usage_and_cost_remain_unknown_not_zero():
    result = _result(
        usage=ProviderUsageEvidence(UsageEvidenceStatus.MISSING),
        cost=ProviderCostEvidence(CostEvidenceClass.UNKNOWN_AMOUNT),
        reported_model=None,
    )
    assert result.cost.amount_minor is None
    assert result.cost.evidence_class is CostEvidenceClass.UNKNOWN_AMOUNT


def test_reservation_estimate_is_not_promoted_to_actual_billing():
    result = _result(
        cost=ProviderCostEvidence(
            CostEvidenceClass.RESERVATION_ESTIMATE,
            amount_minor=100,
            currency="RUB",
        ),
        usage=ProviderUsageEvidence(UsageEvidenceStatus.MISSING),
    )
    assert result.cost.evidence_class is CostEvidenceClass.RESERVATION_ESTIMATE


def test_timeout_or_ambiguous_call_cannot_claim_reported_usage_or_cost():
    with pytest.raises(ValueError, match="without a provider response"):
        _result(
            call_outcome=ProviderCallOutcome.OUTCOME_UNKNOWN,
            cost=ProviderCostEvidence(
                CostEvidenceClass.PROVIDER_REPORTED_AMOUNT,
                amount_minor=20,
                currency="RUB",
            ),
            usage=ProviderUsageEvidence(UsageEvidenceStatus.COMPLETE, 1, 1),
        )


def test_confirmed_not_sent_can_only_keep_reservation_or_unknown_exposure():
    result = _result(
        call_outcome=ProviderCallOutcome.NOT_SENT_CONFIRMED,
        usage=ProviderUsageEvidence(UsageEvidenceStatus.MISSING),
        cost=ProviderCostEvidence(
            CostEvidenceClass.RESERVATION_ESTIMATE,
            amount_minor=100,
            currency="RUB",
        ),
    )
    assert result.call_outcome is ProviderCallOutcome.NOT_SENT_CONFIRMED
    with pytest.raises(ValueError):
        _result(
            call_outcome=ProviderCallOutcome.NOT_SENT_CONFIRMED,
            cost=ProviderCostEvidence(
                CostEvidenceClass.PROVIDER_BILLING_CONFIRMED,
                amount_minor=10,
                currency="RUB",
                safe_evidence_reference="safe-ref",
            ),
            human_evidence=HumanEvidenceKind.PROVIDER_VERIFIED,
            usage=ProviderUsageEvidence(UsageEvidenceStatus.MISSING),
        )


def test_provider_billing_confirmation_requires_provider_verified_evidence():
    with pytest.raises(ValueError, match="provider-verified"):
        _result(
            cost=ProviderCostEvidence(
                CostEvidenceClass.PROVIDER_BILLING_CONFIRMED,
                amount_minor=10,
                currency="RUB",
                safe_evidence_reference="safe-ref",
            ),
        )


def test_operator_attestation_never_becomes_provider_verification():
    with pytest.raises(ValueError, match="cannot become"):
        _result(
            cost=ProviderCostEvidence(
                CostEvidenceClass.PROVIDER_BILLING_CONFIRMED,
                amount_minor=10,
                currency="RUB",
                safe_evidence_reference="safe-ref",
            ),
            human_evidence=HumanEvidenceKind.OPERATOR_ATTESTED,
        )
    result = _result(
        cost=ProviderCostEvidence(CostEvidenceClass.UNKNOWN_AMOUNT),
        human_evidence=HumanEvidenceKind.OPERATOR_ATTESTED,
        usage=ProviderUsageEvidence(UsageEvidenceStatus.MISSING),
    )
    assert result.human_evidence is HumanEvidenceKind.OPERATOR_ATTESTED


def test_provider_reported_amount_is_not_automatically_billing_confirmed():
    result = _result(
        cost=ProviderCostEvidence(
            CostEvidenceClass.PROVIDER_REPORTED_AMOUNT,
            amount_minor=42,
            currency="RUB",
        ),
    )
    assert result.cost.evidence_class is CostEvidenceClass.PROVIDER_REPORTED_AMOUNT
    assert result.human_evidence is HumanEvidenceKind.NONE


def test_unknown_cost_cannot_carry_a_fabricated_zero_or_provenance():
    with pytest.raises(ValueError, match="unknown cost"):
        ProviderCostEvidence(
            CostEvidenceClass.UNKNOWN_AMOUNT, amount_minor=0, currency="RUB"
        )


def test_evidence_replay_is_idempotent_for_same_digest():
    assert classify_evidence_replay(
        existing_digest="sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", incoming_digest="sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    ) is EvidenceReplayDecision.DUPLICATE


def test_conflicting_evidence_digest_is_not_silently_overwritten():
    assert classify_evidence_replay(
        existing_digest="sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", incoming_digest="sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    ) is EvidenceReplayDecision.CONFLICT


def test_first_evidence_is_distinguished_from_duplicate():
    assert classify_evidence_replay(
        existing_digest=None, incoming_digest="sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    ) is EvidenceReplayDecision.FIRST_SEEN


def test_missing_reported_model_blocks_local_tariff_calculation():
    with pytest.raises(ValueError, match="exact reported model match"):
        _result(reported_model=None)


def test_evidence_replay_requires_canonical_digest_not_raw_or_arbitrary_text():
    with pytest.raises(ValueError, match="canonical SHA-256"):
        classify_evidence_replay(
            existing_digest=None, incoming_digest="provider-response-id"
        )


def test_existing_evidence_digest_must_also_be_canonical():
    with pytest.raises(ValueError, match="canonical SHA-256"):
        classify_evidence_replay(
            existing_digest="raw-payload", incoming_digest="sha256:"+"a"*64
        )

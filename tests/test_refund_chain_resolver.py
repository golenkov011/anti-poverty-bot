import pytest

from refund_chain_resolver import (
    RefundChainResolutionStatus,
    resolve_refund_chain,
)
from transaction_uow import RefundChainCandidate, RefundPaymentSnapshot


def _snapshot(**changes):
    values = {
        "user_id": 17,
        "charge_id": "renewal-charge",
        "payload": "invoice-payload",
        "plan": "helper",
        "currency": "XTR",
        "amount": 100,
        "status": "refund_pending",
    }
    values.update(changes)
    return RefundPaymentSnapshot(**values)


def _candidate(**changes):
    values = {
        "initial_charge_id": "initial-charge",
        "user_id": 17,
        "invoice_payload": "invoice-payload",
        "plan": "helper",
        "currency": "XTR",
        "amount": 100,
        "last_charge_id": "renewal-charge",
        "auto_renew": "enabled",
        "state": "active",
        "original_payment_matches": True,
    }
    values.update(changes)
    return RefundChainCandidate(**values)


def test_resolves_exactly_one_matching_chain():
    candidate = _candidate()
    result = resolve_refund_chain(snapshot=_snapshot(), candidates=(candidate,))
    assert result.status is RefundChainResolutionStatus.FOUND
    assert result.candidate is candidate


def test_unmatched_payment_never_binds_to_subscription_chain():
    result = resolve_refund_chain(
        snapshot=_snapshot(plan="unmatched"),
        candidates=(_candidate(),),
    )
    assert result.status is RefundChainResolutionStatus.UNMATCHED
    assert result.candidate is None


def test_missing_chain_requires_manual_review():
    result = resolve_refund_chain(snapshot=_snapshot(), candidates=())
    assert result.status is RefundChainResolutionStatus.NOT_FOUND


def test_multiple_candidates_are_ambiguous_even_if_one_looks_exact():
    result = resolve_refund_chain(
        snapshot=_snapshot(),
        candidates=(_candidate(), _candidate(initial_charge_id="another-initial")),
    )
    assert result.status is RefundChainResolutionStatus.AMBIGUOUS


@pytest.mark.parametrize(
    "changes",
    [
        {"plan": "premium"},
        {"currency": "USD"},
        {"amount": 200},
        {"invoice_payload": "other-payload"},
        {"original_payment_matches": False},
    ],
)
def test_immutable_chain_or_original_payment_mismatch_is_a_conflict(changes):
    result = resolve_refund_chain(
        snapshot=_snapshot(), candidates=(_candidate(**changes),)
    )
    assert result.status is RefundChainResolutionStatus.CONFLICT


def test_candidate_collection_must_be_an_immutable_tuple():
    with pytest.raises(TypeError, match="tuple"):
        resolve_refund_chain(snapshot=_snapshot(), candidates=[_candidate()])

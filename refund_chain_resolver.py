"""Pure, fail-closed correlation of a refund payment to a subscription chain."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from transaction_uow import RefundChainCandidate, RefundPaymentSnapshot


class RefundChainResolutionStatus(StrEnum):
    FOUND = "found"
    NOT_FOUND = "not_found"
    AMBIGUOUS = "ambiguous"
    CONFLICT = "conflict"
    UNMATCHED = "unmatched"


@dataclass(frozen=True, slots=True)
class RefundChainResolution:
    status: RefundChainResolutionStatus
    candidate: RefundChainCandidate | None = None


def resolve_refund_chain(
    *,
    snapshot: RefundPaymentSnapshot,
    candidates: tuple[RefundChainCandidate, ...],
) -> RefundChainResolution:
    """Resolve only one chain whose immutable fields and original payment agree."""
    if not isinstance(snapshot, RefundPaymentSnapshot):
        raise TypeError("snapshot must be a RefundPaymentSnapshot")
    if not isinstance(candidates, tuple) or any(
        not isinstance(candidate, RefundChainCandidate) for candidate in candidates
    ):
        raise TypeError("candidates must be a tuple of RefundChainCandidate values")

    if snapshot.plan == "unmatched":
        return RefundChainResolution(RefundChainResolutionStatus.UNMATCHED)
    if not candidates:
        return RefundChainResolution(RefundChainResolutionStatus.NOT_FOUND)
    if len(candidates) != 1:
        return RefundChainResolution(RefundChainResolutionStatus.AMBIGUOUS)

    candidate = candidates[0]
    if (
        not candidate.original_payment_matches
        or candidate.user_id != snapshot.user_id
        or candidate.invoice_payload != snapshot.payload
        or candidate.plan != snapshot.plan
        or candidate.currency != snapshot.currency
        or candidate.amount != snapshot.amount
    ):
        return RefundChainResolution(RefundChainResolutionStatus.CONFLICT)
    return RefundChainResolution(RefundChainResolutionStatus.FOUND, candidate)

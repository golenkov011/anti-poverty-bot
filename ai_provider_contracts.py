"""Typed, pure AI provider outcome and cost-evidence contracts.

This module classifies evidence only. It never settles money, releases quota,
changes operation state, or performs provider/network I/O.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
import re


class InvocationMarkerState(StrEnum):
    NOT_STARTED = "not_started"
    COMMITTED = "committed"


class ProviderCallOutcome(StrEnum):
    NOT_SENT_CONFIRMED = "not_sent_confirmed"
    RESPONSE_RECEIVED = "response_received"
    OUTCOME_UNKNOWN = "outcome_unknown"


class UsageEvidenceStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    MISSING = "missing"
    CONFLICTING = "conflicting"
    NOT_APPLICABLE = "not_applicable"


class CostEvidenceClass(StrEnum):
    RESERVATION_ESTIMATE = "reservation_estimate"
    LOCAL_TARIFF_CALCULATION = "local_tariff_calculation"
    PROVIDER_REPORTED_AMOUNT = "provider_reported_amount"
    PROVIDER_BILLING_CONFIRMED = "provider_billing_confirmed"
    UNKNOWN_AMOUNT = "unknown_amount"


class HumanEvidenceKind(StrEnum):
    NONE = "none"
    PROVIDER_VERIFIED = "provider_verified"
    OPERATOR_ATTESTED = "operator_attested"
    AMBIGUOUS = "ambiguous"


class EvidenceReplayDecision(StrEnum):
    FIRST_SEEN = "first_seen"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"


def _bounded_text(value: object, field: str, limit: int = 128) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{field} must be a bounded non-empty string")


def _minor_amount(value: object, field: str) -> None:
    if type(value) is not int or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")


def _currency(value: object) -> None:
    if (
        not isinstance(value, str) or len(value) != 3 or not value.isascii()
        or not value.isalpha() or value != value.upper()
    ):
        raise ValueError("currency must be a three-letter uppercase code")


@dataclass(frozen=True, slots=True)
class ProviderUsageEvidence:
    status: UsageEvidenceStatus
    input_tokens: int | None = None
    output_tokens: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, UsageEvidenceStatus):
            raise TypeError("usage status must be UsageEvidenceStatus")
        for field, value in (
            ("input_tokens", self.input_tokens),
            ("output_tokens", self.output_tokens),
        ):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"{field} must be a non-negative integer")
        if self.status is UsageEvidenceStatus.COMPLETE:
            if self.input_tokens is None or self.output_tokens is None:
                raise ValueError("complete usage requires both token counters")
        elif self.status is UsageEvidenceStatus.PARTIAL:
            if (self.input_tokens is None) == (self.output_tokens is None):
                raise ValueError("partial usage requires exactly one token counter")
        elif self.input_tokens is not None or self.output_tokens is not None:
            raise ValueError("non-complete usage cannot carry token counters")


@dataclass(frozen=True, slots=True)
class ProviderCostEvidence:
    evidence_class: CostEvidenceClass
    amount_minor: int | None = None
    currency: str | None = None
    tariff_version: str | None = None
    calculation_version: str | None = None
    safe_evidence_reference: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.evidence_class, CostEvidenceClass):
            raise TypeError("cost evidence class must be CostEvidenceClass")
        if self.evidence_class is CostEvidenceClass.UNKNOWN_AMOUNT:
            if any(value is not None for value in (
                self.amount_minor, self.currency, self.tariff_version,
                self.calculation_version, self.safe_evidence_reference,
            )):
                raise ValueError("unknown cost cannot carry an amount or provenance")
            return
        _minor_amount(self.amount_minor, "amount_minor")
        _currency(self.currency)
        if self.evidence_class is CostEvidenceClass.LOCAL_TARIFF_CALCULATION:
            _bounded_text(self.tariff_version, "tariff_version")
            _bounded_text(self.calculation_version, "calculation_version")
        elif self.tariff_version is not None or self.calculation_version is not None:
            raise ValueError("tariff provenance is valid only for a local calculation")
        if self.evidence_class is CostEvidenceClass.PROVIDER_BILLING_CONFIRMED:
            _bounded_text(self.safe_evidence_reference, "safe_evidence_reference")
        elif self.safe_evidence_reference is not None:
            _bounded_text(self.safe_evidence_reference, "safe_evidence_reference")


@dataclass(frozen=True, slots=True)
class ProviderCallResult:
    operation_id: str
    call_outcome: ProviderCallOutcome
    provider_code: str
    route_id: str
    requested_model: str
    reported_model: str | None
    usage: ProviderUsageEvidence
    cost: ProviderCostEvidence
    human_evidence: HumanEvidenceKind
    reservation_minor: int
    observed_at: datetime
    verifier_version: str

    def __post_init__(self) -> None:
        for field in ("operation_id", "provider_code", "route_id", "requested_model", "verifier_version"):
            _bounded_text(getattr(self, field), field)
        if self.reported_model is not None:
            _bounded_text(self.reported_model, "reported_model")
        if not isinstance(self.call_outcome, ProviderCallOutcome):
            raise TypeError("call_outcome must be ProviderCallOutcome")
        if not isinstance(self.usage, ProviderUsageEvidence):
            raise TypeError("usage must be ProviderUsageEvidence")
        if not isinstance(self.cost, ProviderCostEvidence):
            raise TypeError("cost must be ProviderCostEvidence")
        if not isinstance(self.human_evidence, HumanEvidenceKind):
            raise TypeError("human_evidence must be HumanEvidenceKind")
        _minor_amount(self.reservation_minor, "reservation_minor")
        if (
            not isinstance(self.observed_at, datetime)
            or self.observed_at.tzinfo is None
            or self.observed_at.utcoffset() is None
        ):
            raise ValueError("observed_at must be timezone-aware")

        cost_class = self.cost.evidence_class
        if self.call_outcome is not ProviderCallOutcome.RESPONSE_RECEIVED:
            if cost_class not in {
                CostEvidenceClass.RESERVATION_ESTIMATE,
                CostEvidenceClass.UNKNOWN_AMOUNT,
            }:
                raise ValueError("provider cost cannot be confirmed without a provider response")
            if self.usage.status not in {
                UsageEvidenceStatus.MISSING,
                UsageEvidenceStatus.NOT_APPLICABLE,
            }:
                raise ValueError("usage cannot be reported without a provider response")
        if cost_class is CostEvidenceClass.LOCAL_TARIFF_CALCULATION:
            if self.call_outcome is not ProviderCallOutcome.RESPONSE_RECEIVED:
                raise ValueError("local tariff calculation requires a provider response")
            if self.usage.status is not UsageEvidenceStatus.COMPLETE:
                raise ValueError("local tariff calculation requires complete usage")
            if self.reported_model != self.requested_model:
                raise ValueError("reported model mismatch: exact reported model match is required for local tariff calculation")
        if cost_class is CostEvidenceClass.PROVIDER_REPORTED_AMOUNT:
            if self.call_outcome is not ProviderCallOutcome.RESPONSE_RECEIVED:
                raise ValueError("provider-reported amount requires a provider response")
        if (
            cost_class is CostEvidenceClass.PROVIDER_BILLING_CONFIRMED
            and self.human_evidence is HumanEvidenceKind.OPERATOR_ATTESTED
        ):
            raise ValueError("operator attestation cannot become provider billing confirmation")
        if cost_class is CostEvidenceClass.PROVIDER_BILLING_CONFIRMED:
            if self.human_evidence is not HumanEvidenceKind.PROVIDER_VERIFIED:
                raise ValueError("billing confirmation requires provider-verified evidence")


def classify_evidence_replay(
    *, existing_digest: str | None, incoming_digest: str
) -> EvidenceReplayDecision:
    """Compare opaque canonical digests; never accepts or stores raw provider payload."""
    for value, field in (
        (incoming_digest, "incoming_digest"),
        (existing_digest, "existing_digest"),
    ):
        if value is not None and (
            not isinstance(value, str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", value) is None
        ):
            raise ValueError(f"{field} must be a canonical SHA-256 digest")
    if existing_digest is None:
        return EvidenceReplayDecision.FIRST_SEEN
    if existing_digest == incoming_digest:
        return EvidenceReplayDecision.DUPLICATE
    return EvidenceReplayDecision.CONFLICT

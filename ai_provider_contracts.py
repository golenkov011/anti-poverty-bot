from datetime import datetime
from enum import Enum
import hashlib
import re
from typing import Optional


class InvocationMarkerState(str, Enum):
    NOT_STARTED = "not_started"
    COMMITTED = "committed"


class ProviderCallOutcome(str, Enum):
    NOT_SENT_CONFIRMED = "not_sent_confirmed"
    RESPONSE_RECEIVED = "response_received"
    OUTCOME_UNKNOWN = "outcome_unknown"


class UsageEvidenceStatus(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    MISSING = "missing"
    CONFLICTING = "conflicting"
    NOT_APPLICABLE = "not_applicable"


class CostEvidenceClass(str, Enum):
    RESERVATION_ESTIMATE = "reservation_estimate"
    LOCAL_TARIFF_CALCULATION = "local_tariff_calculation"
    PROVIDER_REPORTED_AMOUNT = "provider_reported_amount"
    PROVIDER_BILLING_CONFIRMED = "provider_billing_confirmed"
    UNKNOWN_AMOUNT = "unknown_amount"


class HumanEvidenceKind(str, Enum):
    NONE = "none"
    PROVIDER_VERIFIED = "provider_verified"
    OPERATOR_ATTESTED = "operator_attested"
    AMBIGUOUS = "ambiguous"


class EvidenceReplayDecision(str, Enum):
    FIRST_SEEN = "first_seen"
    DUPLICATE = "duplicate"
    CONFLICT = "conflict"


def _non_negative_int(value, field):
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
        raise ValueError(f"{field} must be a non-negative integer or None")


@dataclass(frozen=True)
class ProviderUsageEvidence:
    status: UsageEvidenceStatus
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None

    def __post_init__(self):
        if not isinstance(self.status, UsageEvidenceStatus):
            raise ValueError("invalid usage evidence status")
        _non_negative_int(self.input_tokens, "input_tokens")
        _non_negative_int(self.output_tokens, "output_tokens")
        if self.status is UsageEvidenceStatus.COMPLETE and (self.input_tokens is None or self.output_tokens is None):
            raise ValueError("complete usage requires both token counters")
        if self.status is UsageEvidenceStatus.PARTIAL and ((self.input_tokens is None) == (self.output_tokens is None)):
            raise ValueError("partial usage requires exactly one token counter")
        if self.status in {UsageEvidenceStatus.MISSING, UsageEvidenceStatus.NOT_APPLICABLE} and (self.input_tokens is not None or self.output_tokens is not None):
            raise ValueError("missing or not-applicable usage cannot carry token counters")


@dataclass(frozen=True)
class ProviderCostEvidence:
    evidence_class: CostEvidenceClass
    amount_minor: Optional[int] = None
    currency: Optional[str] = None
    tariff_version: Optional[str] = None
    calculation_version: Optional[str] = None
    safe_evidence_reference: Optional[str] = None

    def __post_init__(self):
        if not isinstance(self.evidence_class, CostEvidenceClass):
            raise ValueError("invalid cost evidence class")
        _non_negative_int(self.amount_minor, "amount_minor")
        if self.evidence_class is CostEvidenceClass.UNKNOWN_AMOUNT and any(v is not None for v in (self.amount_minor, self.currency, self.tariff_version, self.calculation_version, self.safe_evidence_reference)):
            raise ValueError("unknown cost cannot carry amount or provenance")
        if self.amount_minor is not None and (not isinstance(self.currency, str) or not self.currency):
            raise ValueError("known cost amount requires currency")
        if self.evidence_class is CostEvidenceClass.LOCAL_TARIFF_CALCULATION and (not self.tariff_version or not self.calculation_version):
            raise ValueError("local tariff calculation requires tariff and calculation versions")
        if self.evidence_class is CostEvidenceClass.PROVIDER_BILLING_CONFIRMED and not self.safe_evidence_reference:
            raise ValueError("provider billing confirmation requires safe evidence reference")


@dataclass(frozen=True)
class ProviderCallResult:
    operation_id: str
    call_outcome: ProviderCallOutcome
    provider_code: str
    route_id: str
    requested_model: str
    reported_model: Optional[str]
    usage: ProviderUsageEvidence
    cost: ProviderCostEvidence
    human_evidence: HumanEvidenceKind
    reservation_minor: int
    observed_at: datetime
    verifier_version: str

    def __post_init__(self):
        if not all(isinstance(v, str) and v for v in (self.operation_id, self.provider_code, self.route_id, self.requested_model, self.verifier_version)):
            raise ValueError("provider call identity fields must be non-empty strings")
        if self.reported_model is not None and (not isinstance(self.reported_model, str) or not self.reported_model):
            raise ValueError("reported_model must be a non-empty string or None")
        if not isinstance(self.call_outcome, ProviderCallOutcome) or not isinstance(self.human_evidence, HumanEvidenceKind):
            raise ValueError("invalid provider call evidence enum")
        if not isinstance(self.usage, ProviderUsageEvidence) or not isinstance(self.cost, ProviderCostEvidence):
            raise ValueError("invalid provider call evidence objects")
        _non_negative_int(self.reservation_minor, "reservation_minor")
        if not isinstance(self.observed_at, datetime) or self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware")

        cost_class = self.cost.evidence_class
        if self.call_outcome is not ProviderCallOutcome.RESPONSE_RECEIVED:
            if cost_class not in {CostEvidenceClass.RESERVATION_ESTIMATE, CostEvidenceClass.UNKNOWN_AMOUNT}:
                raise ValueError("provider cost cannot be confirmed without a provider response")
            if self.usage.status not in {UsageEvidenceStatus.MISSING, UsageEvidenceStatus.NOT_APPLICABLE}:
                raise ValueError("usage cannot be reported without a provider response")
        if cost_class is CostEvidenceClass.LOCAL_TARIFF_CALCULATION:
            if self.call_outcome is not ProviderCallOutcome.RESPONSE_RECEIVED:
                raise ValueError("local tariff calculation requires a provider response")
            if self.usage.status is not UsageEvidenceStatus.COMPLETE:
                raise ValueError("local tariff calculation requires complete usage")
            if self.reported_model != self.requested_model:
                raise ValueError("reported model mismatch: exact reported model match is required for local tariff calculation")
        if cost_class is CostEvidenceClass.PROVIDER_REPORTED_AMOUNT and self.call_outcome is not ProviderCallOutcome.RESPONSE_RECEIVED:
            raise ValueError("provider-reported amount requires a provider response")
        if cost_class is CostEvidenceClass.PROVIDER_BILLING_CONFIRMED and self.human_evidence is HumanEvidenceKind.OPERATOR_ATTESTED:
            raise ValueError("operator attestation cannot become provider billing confirmation")
        if cost_class is CostEvidenceClass.PROVIDER_BILLING_CONFIRMED and self.human_evidence is not HumanEvidenceKind.PROVIDER_VERIFIED:
            raise ValueError("billing confirmation requires provider-verified evidence")


def classify_evidence_replay(existing_digest, incoming_digest):
    pattern = re.compile(r"^sha256:[0-9a-f]{64}$")
    if incoming_digest is None or not isinstance(incoming_digest, str) or not pattern.fullmatch(incoming_digest):
        raise ValueError("incoming evidence digest must be canonical SHA-256")
    if existing_digest is None:
        return EvidenceReplayDecision.FIRST_SEEN
    if not isinstance(existing_digest, str) or not pattern.fullmatch(existing_digest):
        raise ValueError("existing evidence digest must be canonical SHA-256")
    return EvidenceReplayDecision.DUPLICATE if existing_digest == incoming_digest else EvidenceReplayDecision.CONFLICT

"""Pure classification of AI usage and locally calculated cost evidence.

This module deliberately does not settle provider charges or release reservations.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from collections.abc import Mapping
from typing import Optional


class UsageStatus(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    MISSING = "missing"
    CONFLICTING = "conflicting"


class CostEvidenceKind(str, Enum):
    LOCAL_TARIFF_CALCULATION = "local_tariff_calculation"
    UNKNOWN_AMOUNT = "unknown_amount"


@dataclass(frozen=True)
class ProviderUsage:
    status: UsageStatus
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None


@dataclass(frozen=True)
class TariffKey:
    provider_code: str
    route_id: str
    requested_model: str
    currency: str

    def __post_init__(self) -> None:
        for field_name in ("provider_code", "route_id", "requested_model"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
        if (
            not isinstance(self.currency, str)
            or len(self.currency) != 3
            or not self.currency.isascii()
            or not self.currency.isalpha()
            or self.currency != self.currency.upper()
        ):
            raise ValueError("currency must be a three-letter uppercase code")


@dataclass(frozen=True)
class Tariff:
    input_minor_per_1k: int
    output_minor_per_1k: int
    version: str

    def __post_init__(self) -> None:
        for field_name in ("input_minor_per_1k", "output_minor_per_1k"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{field_name} must be a non-negative integer")
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("version must be a non-empty string")


@dataclass(frozen=True)
class CostEvidence:
    kind: CostEvidenceKind
    amount_minor: Optional[int] = None
    currency: Optional[str] = None
    tariff_version: Optional[str] = None


@dataclass(frozen=True)
class ProviderCostAssessment:
    usage: ProviderUsage
    reported_model_matches: Optional[bool]
    cost: CostEvidence
    reservation_minor: int


def _valid_token_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def parse_provider_usage(usage: object) -> ProviderUsage:
    """Classify normalized prompt/completion counters without coercing values."""
    if usage is None:
        return ProviderUsage(UsageStatus.MISSING)
    if not isinstance(usage, Mapping):
        return ProviderUsage(UsageStatus.CONFLICTING)

    has_input = "prompt_tokens" in usage
    has_output = "completion_tokens" in usage
    if not has_input and not has_output:
        return ProviderUsage(UsageStatus.MISSING)

    input_tokens = usage.get("prompt_tokens")
    output_tokens = usage.get("completion_tokens")

    if has_input and not _valid_token_count(input_tokens):
        return ProviderUsage(UsageStatus.CONFLICTING)
    if has_output and not _valid_token_count(output_tokens):
        return ProviderUsage(UsageStatus.CONFLICTING)
    if not has_input or not has_output:
        return ProviderUsage(UsageStatus.PARTIAL)

    return ProviderUsage(
        UsageStatus.COMPLETE,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _calculate_local_amount_minor(
    usage: ProviderUsage, tariff: Tariff
) -> int:
    if usage.status is not UsageStatus.COMPLETE:
        raise ValueError("complete usage is required for a tariff calculation")
    numerator = (
        usage.input_tokens * tariff.input_minor_per_1k
        + usage.output_tokens * tariff.output_minor_per_1k
    )
    return (numerator + 999) // 1000


def assess_provider_cost(
    *,
    provider_code: str,
    route_id: str,
    requested_model: str,
    reported_model: Optional[str],
    currency: str,
    usage: object,
    tariffs: Mapping[TariffKey, Tariff],
    reservation_minor: int,
) -> ProviderCostAssessment:
    """Return local evidence classification; never confirm billing or settle reserve."""
    if (
        isinstance(reservation_minor, bool)
        or not isinstance(reservation_minor, int)
        or reservation_minor < 0
    ):
        raise ValueError("reservation_minor must be a non-negative integer")

    key = TariffKey(provider_code, route_id, requested_model, currency)
    parsed_usage = parse_provider_usage(usage)
    model_matches = (
        None if reported_model is None else reported_model == requested_model
    )
    unknown = CostEvidence(CostEvidenceKind.UNKNOWN_AMOUNT)

    if model_matches is False or parsed_usage.status is not UsageStatus.COMPLETE:
        return ProviderCostAssessment(
            parsed_usage, model_matches, unknown, reservation_minor
        )

    tariff = tariffs.get(key)
    if tariff is None:
        return ProviderCostAssessment(
            parsed_usage, model_matches, unknown, reservation_minor
        )

    amount_minor = _calculate_local_amount_minor(parsed_usage, tariff)
    return ProviderCostAssessment(
        usage=parsed_usage,
        reported_model_matches=model_matches,
        cost=CostEvidence(
            kind=CostEvidenceKind.LOCAL_TARIFF_CALCULATION,
            amount_minor=amount_minor,
            currency=currency,
            tariff_version=tariff.version,
        ),
        reservation_minor=reservation_minor,
    )

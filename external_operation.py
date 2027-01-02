"""Pure domain model for durable external side-effect operations.

This module has no network, database, Telegram, provider, or filesystem effects.
Unknown outcomes are terminal for automatic retry and require reconciliation.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from generation_models import (
    GenerationConflict,
    GenerationContextMismatch,
    GenerationOperationFingerprint,
    UserDataContext,
)


class ExternalOperationDomain(StrEnum):
    PRODUCT = "product"
    PAYMENT = "payment"
    OPERATIONAL = "operational"
    AI = "ai"


REMINDER_SEND_OPERATION_TYPE = "telegram_reminder_send"


class ExternalOperationStatus(StrEnum):
    PREPARED = "prepared"
    CLAIMED = "claimed"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    RETRYABLE_FAILURE = "retryable_failure"
    UNKNOWN = "unknown"
    NEEDS_REVIEW = "needs_review"
    CANCELLED = "cancelled"


class ExternalOperationError(Exception):
    """Base class for external-operation domain errors."""


class ExternalOperationLeaseError(ExternalOperationError):
    """A lease is missing, expired, or stale."""


class ExternalOperationUnknown(ExternalOperationError):
    """An uncertain external outcome cannot be retried automatically."""


_ALLOWED = {
    ExternalOperationStatus.PREPARED: frozenset({
        ExternalOperationStatus.CLAIMED,
        ExternalOperationStatus.NEEDS_REVIEW,
        ExternalOperationStatus.CANCELLED,
    }),
    ExternalOperationStatus.CLAIMED: frozenset({
        ExternalOperationStatus.RUNNING,
    }),
    ExternalOperationStatus.RUNNING: frozenset({
        ExternalOperationStatus.SUCCEEDED,
        ExternalOperationStatus.RETRYABLE_FAILURE,
        ExternalOperationStatus.UNKNOWN,
        ExternalOperationStatus.NEEDS_REVIEW,
    }),
    ExternalOperationStatus.RETRYABLE_FAILURE: frozenset({
        ExternalOperationStatus.CLAIMED,
        ExternalOperationStatus.CANCELLED,
    }),
    ExternalOperationStatus.UNKNOWN: frozenset({
        ExternalOperationStatus.SUCCEEDED,
        ExternalOperationStatus.RETRYABLE_FAILURE,
        ExternalOperationStatus.NEEDS_REVIEW,
    }),
    ExternalOperationStatus.NEEDS_REVIEW: frozenset({
        ExternalOperationStatus.SUCCEEDED,
        ExternalOperationStatus.RETRYABLE_FAILURE,
    }),
    ExternalOperationStatus.SUCCEEDED: frozenset(),
    ExternalOperationStatus.CANCELLED: frozenset(),
}


def _aware(value: datetime, field: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")


def _positive_id(value: int | None, field: str) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{field} must be a positive integer")



class ExternalOperationIdentityConflict(ExternalOperationError):
    """The same provider-effect identity was presented with different semantics."""


class ExternalOperationEvidenceError(ExternalOperationError):
    """Reconciliation evidence was not issued by the trusted verifier boundary."""


_REFERENCE_ALGORITHM_VERSION = "hmac-sha256-v1"


def _validate_digest(value: str, field_name: str) -> None:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise ValueError(f"{field_name} must be lowercase 64-character hex")



@dataclass(frozen=True, slots=True)
class ExternalReferenceDigest:
    """Versioned HMAC alias; contains no raw provider reference or key material."""

    value: str
    algorithm_version: str
    key_version: str

    def __post_init__(self) -> None:
        _validate_digest(self.value, "external reference digest")
        if self.algorithm_version != _REFERENCE_ALGORITHM_VERSION:
            raise ValueError("unsupported external reference digest algorithm version")
        if (
            not isinstance(self.key_version, str)
            or not self.key_version.strip()
            or self.key_version != self.key_version.strip()
            or len(self.key_version) > 80
        ):
            raise ValueError("key_version must be canonical and bounded")


def build_external_reference_digest(
    *,
    key: bytes,
    key_version: str,
    provider: str,
    reference_kind: str,
    provider_reference: str,
) -> ExternalReferenceDigest:
    """Create a typed HMAC-SHA-256 alias; never persist or log key/reference values."""
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("HMAC key must contain at least 32 bytes")
    if not isinstance(key_version, str) or not key_version.strip() or len(key_version) > 80:
        raise ValueError("key_version must be non-empty and bounded")
    if not isinstance(provider, str) or not provider.strip() or provider != provider.strip() or len(provider) > 80:
        raise ValueError("provider must be canonical, non-empty and bounded")
    if not isinstance(reference_kind, str) or not reference_kind.strip() or reference_kind != reference_kind.strip() or len(reference_kind) > 64:
        raise ValueError("reference_kind must be canonical, non-empty and bounded")
    if not isinstance(provider_reference, str) or not provider_reference or len(provider_reference) > 512:
        raise ValueError("provider_reference must be non-empty and bounded")
    canonical = {
        "algorithm_version": _REFERENCE_ALGORITHM_VERSION,
        "provider": provider,
        "reference_kind": reference_kind,
        "provider_reference": provider_reference,
    }
    encoded = json.dumps(
        canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    digest = hmac.new(key, encoded, hashlib.sha256).hexdigest()
    return ExternalReferenceDigest(
        value=digest,
        algorithm_version=_REFERENCE_ALGORITHM_VERSION,
        key_version=key_version,
    )


@dataclass(frozen=True, slots=True)
class ExternalOperationIdentity:
    """One versioned, non-secret HMAC alias for a logical external operation."""

    domain: ExternalOperationDomain
    user_id: int
    provider: str
    operation_type: str
    external_reference_hash: str
    reference_algorithm_version: str
    reference_key_version: str

    def __post_init__(self) -> None:
        if not isinstance(self.domain, ExternalOperationDomain):
            raise TypeError("domain must be an ExternalOperationDomain")
        _positive_id(self.user_id, "user_id")
        for value, field_name, maximum in (
            (self.provider, "provider", 80),
            (self.operation_type, "operation_type", 100),
            (self.reference_algorithm_version, "reference_algorithm_version", 40),
            (self.reference_key_version, "reference_key_version", 80),
        ):
            if (
                not isinstance(value, str)
                or not value.strip()
                or value != value.strip()
                or len(value) > maximum
            ):
                raise ValueError(f"{field_name} must be canonical and at most {maximum} chars")
        if self.reference_algorithm_version != _REFERENCE_ALGORITHM_VERSION:
            raise ValueError("unsupported external reference digest algorithm version")
        _validate_digest(self.external_reference_hash, "external_reference_hash")


_PAYMENT_FINGERPRINT_SAFE_FIELDS = frozenset({
    "plan_code",
    "operation_variant",
    "subscription_period_days",
    "currency_code",
    "amount_units",
})


@dataclass(frozen=True, slots=True)
class PaymentFingerprintSchema:
    """Trusted-code allowlist for one payment operation fingerprint version."""

    operation_type: str
    version: int
    allowed_fields: frozenset[str]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.operation_type, str)
            or not self.operation_type.strip()
            or self.operation_type != self.operation_type.strip()
            or len(self.operation_type) > 100
        ):
            raise ValueError("operation_type must be canonical, non-empty and bounded")
        if type(self.version) is not int or self.version < 1:
            raise ValueError("fingerprint schema version must be positive")
        if not isinstance(self.allowed_fields, frozenset):
            raise TypeError("allowed_fields must be an immutable frozenset")
        if not self.allowed_fields.issubset(_PAYMENT_FINGERPRINT_SAFE_FIELDS):
            raise ValueError("payment fingerprint schema contains a field outside the global safe allowlist")


def build_payment_operation_fingerprint(
    *,
    schema: PaymentFingerprintSchema,
    operation_type: str,
    user_id: int,
    provider: str,
    parameters: Mapping[str, str | int | bool | None] | None = None,
) -> GenerationOperationFingerprint:
    """Build a versioned PAYMENT fingerprint without generation_id.

    The schema must be a static allowlist defined by trusted application code.
    Values are scalar, bounded and never accept provider IDs or user free text.
    """
    if not isinstance(schema, PaymentFingerprintSchema):
        raise TypeError("schema must be a PaymentFingerprintSchema")
    if operation_type != schema.operation_type:
        raise ValueError("operation_type does not match the approved fingerprint schema")
    _positive_id(user_id, "user_id")
    if (
        not isinstance(provider, str)
        or not provider.strip()
        or provider != provider.strip()
        or len(provider) > 80
    ):
        raise ValueError("provider must be canonical, non-empty and bounded")
    if parameters is None:
        parameters = {}
    if not isinstance(parameters, Mapping):
        raise TypeError("parameters must be a mapping")
    safe: dict[str, str | int | bool | None] = {}
    for key, value in parameters.items():
        if not isinstance(key, str) or key not in schema.allowed_fields:
            raise ValueError("payment fingerprint contains a field outside its allowlist")
        expected_type = {
            "plan_code": str,
            "operation_variant": str,
            "subscription_period_days": int,
            "currency_code": str,
            "amount_units": int,
        }[key]
        if value is not None and type(value) is not expected_type:
            raise TypeError(f"{key} has an invalid value type for the approved fingerprint schema")
        if isinstance(value, str):
            if (
                not value
                or len(value) > 64
                or value != value.strip()
                or not value.isascii()
                or not all(char.isalnum() or char in "._-" for char in value)
            ):
                raise ValueError("payment fingerprint strings must be bounded safe identifiers, not free text")
            if key == "currency_code" and (
                len(value) != 3 or not value.isalpha() or value.upper() != value
            ):
                raise ValueError("currency_code must be a three-letter uppercase code")
        if type(value) is int and (value < 0 or value > 1_000_000):
            raise ValueError("payment fingerprint integers must be bounded and non-negative")
        safe[key] = value
    canonical = {
        "canonicalization_version": schema.version,
        "domain": ExternalOperationDomain.PAYMENT.value,
        "operation_type": schema.operation_type,
        "provider": provider.strip(),
        "user_id": user_id,
        "parameters": safe,
    }
    encoded = json.dumps(
        canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return GenerationOperationFingerprint(hashlib.sha256(encoded).hexdigest())


class ExternalOperationEvidenceOutcome(StrEnum):
    EFFECT_CONFIRMED = "effect_confirmed"
    NO_EFFECT_CONFIRMED = "no_effect_confirmed"


_EVIDENCE_ISSUER = object()
_CLAIM_PROOF_ISSUER = object()


@dataclass(frozen=True, slots=True)
class VerifiedExternalOperationEvidence:
    """Verifier-issued result; ordinary callers must not construct this value."""

    operation_id: UUID
    provider: str
    external_reference_hash: str
    outcome: ExternalOperationEvidenceOutcome
    evidence_ref_hash: str
    query_scope_hash: str
    pages_fetched: int
    observed_at: datetime
    query_complete: bool
    _issuer: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._issuer is not _EVIDENCE_ISSUER:
            raise ExternalOperationEvidenceError("evidence was not issued by the trusted verifier")
        if not isinstance(self.operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        if not isinstance(self.provider, str) or not self.provider.strip():
            raise ValueError("provider must be non-empty")
        _validate_digest(self.external_reference_hash, "external_reference_hash")
        _validate_digest(self.evidence_ref_hash, "evidence_ref_hash")
        _validate_digest(self.query_scope_hash, "query_scope_hash")
        if type(self.pages_fetched) is not int or self.pages_fetched < 1:
            raise ValueError("pages_fetched must be a positive integer")
        _aware(self.observed_at, "observed_at")
        if not isinstance(self.outcome, ExternalOperationEvidenceOutcome):
            raise TypeError("outcome must be ExternalOperationEvidenceOutcome")
        if self.query_complete is not True:
            raise ExternalOperationEvidenceError("incomplete provider history cannot resolve UNKNOWN")


def _issue_verified_external_operation_evidence(
    *,
    operation_id: UUID,
    provider: str,
    external_reference_hash: str,
    outcome: ExternalOperationEvidenceOutcome,
    evidence_ref_hash: str,
    query_scope_hash: str,
    pages_fetched: int,
    observed_at: datetime,
    query_complete: bool,
) -> VerifiedExternalOperationEvidence:
    """Internal constructor reserved for the trusted provider-history verifier."""
    return VerifiedExternalOperationEvidence(
        operation_id=operation_id,
        provider=provider,
        external_reference_hash=external_reference_hash,
        outcome=outcome,
        evidence_ref_hash=evidence_ref_hash,
        query_scope_hash=query_scope_hash,
        pages_fetched=pages_fetched,
        observed_at=observed_at,
        query_complete=query_complete,
        _issuer=_EVIDENCE_ISSUER,
    )


@dataclass(frozen=True, slots=True)
class ClaimNotStartedProof:
    """Repository-issued proof that provider invocation never began for this claim."""

    operation_id: UUID
    lease_token: UUID
    fencing_version: int
    proof_ref_hash: str
    issued_at: datetime
    _issuer: object = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._issuer is not _CLAIM_PROOF_ISSUER:
            raise ExternalOperationLeaseError("claim release proof was not issued by the repository")
        if not isinstance(self.operation_id, UUID) or not isinstance(self.lease_token, UUID):
            raise TypeError("claim proof identifiers must be UUIDs")
        if type(self.fencing_version) is not int or self.fencing_version < 1:
            raise ValueError("claim proof fencing_version must be positive")
        _validate_digest(self.proof_ref_hash, "proof_ref_hash")
        _aware(self.issued_at, "issued_at")


def _issue_claim_not_started_proof(
    *, operation_id: UUID, lease_token: UUID, fencing_version: int,
    proof_ref_hash: str, issued_at: datetime,
) -> ClaimNotStartedProof:
    """Internal constructor; adapters issue this only from durable pre-invocation evidence."""
    return ClaimNotStartedProof(
        operation_id=operation_id,
        lease_token=lease_token,
        fencing_version=fencing_version,
        proof_ref_hash=proof_ref_hash,
        issued_at=issued_at,
        _issuer=_CLAIM_PROOF_ISSUER,
    )


@dataclass(frozen=True, slots=True)
class ExternalOperationEnvelope:
    """Immutable, non-secret identity and scope for one logical external action."""

    operation_id: UUID
    domain: ExternalOperationDomain
    operation_type: str
    provider: str
    fingerprint: GenerationOperationFingerprint
    created_at: datetime
    user_id: int | None = None
    generation_id: UUID | None = None
    external_reference_hash: str | None = None
    reference_algorithm_version: str | None = None
    reference_key_version: str | None = None
    fingerprint_schema_version: int = 1
    workflow_id: UUID | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        if not isinstance(self.domain, ExternalOperationDomain):
            raise TypeError("domain must be an ExternalOperationDomain")
        for value, field in (
            (self.operation_type, "operation_type"),
            (self.provider, "provider"),
        ):
            if not isinstance(value, str) or not value.strip() or value != value.strip():
                raise ValueError(f"{field} must be canonical and non-empty")
        if len(self.operation_type) > 100 or len(self.provider) > 80:
            raise ValueError("operation_type/provider exceeds maximum length")
        if not isinstance(self.fingerprint, GenerationOperationFingerprint):
            raise TypeError("fingerprint must be a GenerationOperationFingerprint")
        _aware(self.created_at, "created_at")
        if type(self.fingerprint_schema_version) is not int or self.fingerprint_schema_version < 1:
            raise ValueError("fingerprint_schema_version must be a positive integer")
        if self.workflow_id is not None and not isinstance(self.workflow_id, UUID):
            raise TypeError("workflow_id must be a UUID or None")
        if self.domain in {ExternalOperationDomain.PRODUCT, ExternalOperationDomain.PAYMENT}:
            _positive_id(self.user_id, "user_id")
        elif self.user_id is not None:
            _positive_id(self.user_id, "user_id")
        if self.domain is ExternalOperationDomain.PRODUCT:
            if not isinstance(self.generation_id, UUID):
                raise ValueError("PRODUCT operation requires generation_id")
        elif self.domain is ExternalOperationDomain.PAYMENT:
            if self.generation_id is not None:
                raise ValueError("PAYMENT operation must not be scoped to product generation")
        elif self.domain is ExternalOperationDomain.AI:
            if self.generation_id is not None:
                raise ValueError("AI operation must not be scoped to product generation")
            if any(value is not None for value in (
                self.external_reference_hash,
                self.reference_algorithm_version,
                self.reference_key_version,
            )):
                raise ValueError("AI operation identity must be stored only in versioned aliases")
        elif self.operation_type == REMINDER_SEND_OPERATION_TYPE:
            if self.user_id is None:
                raise ValueError("reminder operation must be user-scoped")
            if self.generation_id is not None:
                raise ValueError("reminder operation must not include generation_id")
            if any(value is not None for value in (
                self.external_reference_hash,
                self.reference_algorithm_version,
                self.reference_key_version,
            )):
                raise ValueError(
                    "reminder operation must not include external reference identity"
                )
        elif (self.user_id is None) != (self.generation_id is None):
            raise ValueError("OPERATIONAL user_id and generation_id must be supplied together")
        if self.external_reference_hash is not None:
            if self.user_id is None:
                raise ValueError("external reference digest requires a user-scoped operation")
            _validate_digest(self.external_reference_hash, "external_reference_hash")
            for value, field_name, maximum in (
                (self.reference_algorithm_version, "reference_algorithm_version", 40),
                (self.reference_key_version, "reference_key_version", 80),
            ):
                if not isinstance(value, str) or not value.strip() or len(value) > maximum:
                    raise ValueError(f"{field_name} is required with an external reference digest")
            if self.reference_algorithm_version != _REFERENCE_ALGORITHM_VERSION:
                raise ValueError("unsupported external reference digest algorithm version")
        elif self.reference_algorithm_version is not None or self.reference_key_version is not None:
            raise ValueError("reference digest version metadata requires external_reference_hash")
        if self.domain is ExternalOperationDomain.PAYMENT and self.external_reference_hash is None:
            raise ValueError("PAYMENT operation requires a versioned external reference digest")

    @property
    def canonical_identity(self) -> ExternalOperationIdentity | None:
        if self.external_reference_hash is None:
            return None
        if self.user_id is None:
            raise ValueError("external operation identity requires user_id")
        return ExternalOperationIdentity(
            domain=self.domain,
            user_id=self.user_id,
            provider=self.provider,
            operation_type=self.operation_type,
            external_reference_hash=self.external_reference_hash,
            reference_algorithm_version=self.reference_algorithm_version,
            reference_key_version=self.reference_key_version,
        )


@dataclass(frozen=True, slots=True)
class ExternalOperationRecord:
    envelope: ExternalOperationEnvelope
    status: ExternalOperationStatus
    attempt_count: int
    fencing_version: int
    created_at: datetime
    updated_at: datetime
    lease_owner: str | None = None
    lease_token: UUID | None = None
    lease_expires_at: datetime | None = None
    completed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.envelope, ExternalOperationEnvelope):
            raise TypeError("envelope must be an ExternalOperationEnvelope")
        if not isinstance(self.status, ExternalOperationStatus):
            raise TypeError("status must be an ExternalOperationStatus")
        if type(self.attempt_count) is not int or self.attempt_count < 0:
            raise ValueError("attempt_count must be a non-negative integer")
        if type(self.fencing_version) is not int or self.fencing_version < 0:
            raise ValueError("fencing_version must be a non-negative integer")
        for field, value in (
            ("created_at", self.created_at),
            ("updated_at", self.updated_at),
        ):
            _aware(value, field)
        if self.lease_expires_at is not None:
            _aware(self.lease_expires_at, "lease_expires_at")
        if self.completed_at is not None:
            _aware(self.completed_at, "completed_at")
        leased = self.status in {
            ExternalOperationStatus.CLAIMED,
            ExternalOperationStatus.RUNNING,
        }
        has_lease_owner = self.lease_owner is not None
        has_lease_token = self.lease_token is not None
        has_lease_expiry = self.lease_expires_at is not None
        # A missing expiry can exist in damaged persisted legacy metadata. Keep
        # owner/token mandatory, but represent the incomplete lease so the owning
        # workflow can quarantine it as NEEDS_REVIEW instead of crashing on read.
        if leased and not (has_lease_owner and has_lease_token):
            raise ValueError("claimed/running records require owner and token")
        if has_lease_owner and (not isinstance(self.lease_owner, str) or not self.lease_owner.strip() or len(self.lease_owner) > 128):
            raise ValueError("lease_owner must be non-empty and at most 128 chars")
        if not leased and (has_lease_owner or has_lease_token or has_lease_expiry):
            raise ValueError("non-leased operation states must clear lease fields")
        if self.status is ExternalOperationStatus.SUCCEEDED and self.completed_at is None:
            raise ValueError("succeeded operation requires completed_at")
        if self.status is not ExternalOperationStatus.SUCCEEDED and self.completed_at is not None:
            raise ValueError("only succeeded operation may set completed_at")


def new_external_operation(envelope: ExternalOperationEnvelope) -> ExternalOperationRecord:
    """Create a prepared record; no persistence or external call occurs."""
    return ExternalOperationRecord(
        envelope=envelope,
        status=ExternalOperationStatus.PREPARED,
        attempt_count=0,
        fencing_version=0,
        created_at=envelope.created_at,
        updated_at=envelope.created_at,
    )


def claim_external_operation(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    lease_token: UUID,
    lease_expires_at: datetime,
    owner_id: str,
) -> ExternalOperationRecord:
    """Claim only prepared/retryable work; UNKNOWN is never automatically reclaimed."""
    _aware(now, "now")
    _aware(lease_expires_at, "lease_expires_at")
    if not isinstance(lease_token, UUID):
        raise TypeError("lease_token must be a UUID")
    if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 128:
        raise ValueError("owner_id must be non-empty and at most 128 chars")
    if lease_expires_at <= now:
        raise ValueError("lease_expires_at must be later than now")
    if record.status is ExternalOperationStatus.UNKNOWN:
        raise ExternalOperationUnknown("unknown outcome requires reconciliation before retry")
    if ExternalOperationStatus.CLAIMED not in _ALLOWED[record.status]:
        raise GenerationConflict(f"cannot claim operation in state {record.status.value}")
    return replace(
        record,
        status=ExternalOperationStatus.CLAIMED,
        attempt_count=record.attempt_count + 1,
        fencing_version=record.fencing_version + 1,
        lease_owner=owner_id,
        lease_token=lease_token,
        lease_expires_at=lease_expires_at,
        updated_at=now,
    )


def _validate_lease(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    lease_token: UUID,
    fencing_version: int,
) -> None:
    _aware(now, "now")
    if (
        record.lease_token != lease_token
        or record.fencing_version != fencing_version
        or record.lease_expires_at is None
        or record.lease_expires_at <= now
    ):
        raise ExternalOperationLeaseError("external operation lease is stale or expired")


def mark_external_operation_running(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    lease_token: UUID,
    fencing_version: int,
) -> ExternalOperationRecord:
    _validate_lease(
        record, now=now, lease_token=lease_token, fencing_version=fencing_version
    )
    if record.status is not ExternalOperationStatus.CLAIMED:
        raise GenerationConflict("only a claimed operation can enter running")
    return replace(record, status=ExternalOperationStatus.RUNNING, updated_at=now)


def finish_external_operation(
    record: ExternalOperationRecord,
    *,
    target: ExternalOperationStatus,
    now: datetime,
    lease_token: UUID,
    fencing_version: int,
) -> ExternalOperationRecord:
    """Record a result under the exact active lease; uncertain outcomes become UNKNOWN."""
    _validate_lease(
        record, now=now, lease_token=lease_token, fencing_version=fencing_version
    )
    if record.status is not ExternalOperationStatus.RUNNING:
        raise GenerationConflict("only RUNNING operations can be finalized after provider invocation")
    if target not in {
        ExternalOperationStatus.SUCCEEDED,
        ExternalOperationStatus.RETRYABLE_FAILURE,
        ExternalOperationStatus.UNKNOWN,
        ExternalOperationStatus.NEEDS_REVIEW,
    }:
        raise ValueError("invalid external operation finish state")
    if target not in _ALLOWED[record.status]:
        raise GenerationConflict(
            f"cannot finish operation from state {record.status.value}"
        )
    return replace(
        record,
        status=target,
        lease_owner=None,
        lease_token=None,
        lease_expires_at=None,
        updated_at=now,
        completed_at=now if target is ExternalOperationStatus.SUCCEEDED else None,
    )


def mark_external_operation_needs_review(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    expected_fencing_version: int,
) -> ExternalOperationRecord:
    """Conservatively quarantine an operation when target state is known but cause is not."""
    _aware(now, "now")
    if type(expected_fencing_version) is not int or expected_fencing_version < 0:
        raise ValueError("expected_fencing_version must be a non-negative integer")
    if record.fencing_version != expected_fencing_version:
        raise ExternalOperationLeaseError("external operation fencing version is stale")
    if record.status is ExternalOperationStatus.NEEDS_REVIEW:
        return record
    if record.status not in {
        ExternalOperationStatus.PREPARED,
        ExternalOperationStatus.RUNNING,
        ExternalOperationStatus.UNKNOWN,
    }:
        raise GenerationConflict(
            "only PREPARED/RUNNING/UNKNOWN operations can be moved to NEEDS_REVIEW"
        )
    if ExternalOperationStatus.NEEDS_REVIEW not in _ALLOWED[record.status]:
        raise GenerationConflict("operation cannot be moved to NEEDS_REVIEW")
    return replace(
        record,
        status=ExternalOperationStatus.NEEDS_REVIEW,
        fencing_version=record.fencing_version + 1,
        lease_owner=None,
        lease_token=None,
        lease_expires_at=None,
        updated_at=now,
        completed_at=None,
    )


def reconcile_external_operation(
    record: ExternalOperationRecord,
    *,
    evidence: VerifiedExternalOperationEvidence,
    now: datetime,
    expected_fencing_version: int,
) -> ExternalOperationRecord:
    """Resolve UNKNOWN only from verifier-issued, complete, exact-identity evidence."""
    _aware(now, "now")
    if not isinstance(evidence, VerifiedExternalOperationEvidence):
        raise ExternalOperationEvidenceError("typed verifier-issued evidence is required")
    if evidence._issuer is not _EVIDENCE_ISSUER or not evidence.query_complete:
        raise ExternalOperationEvidenceError("reconciliation evidence is not trusted and complete")
    if type(expected_fencing_version) is not int or expected_fencing_version < 0:
        raise ValueError("expected_fencing_version must be a non-negative integer")
    if record.fencing_version != expected_fencing_version:
        raise ExternalOperationLeaseError("operation fencing version is stale")
    if record.status not in {
        ExternalOperationStatus.UNKNOWN,
        ExternalOperationStatus.NEEDS_REVIEW,
    }:
        raise GenerationConflict("only unknown/review operations can be reconciled")
    identity = record.envelope.canonical_identity
    if (
        identity is None
        or evidence.operation_id != record.envelope.operation_id
        or evidence.provider != record.envelope.provider
        or evidence.external_reference_hash != identity.external_reference_hash
    ):
        raise ExternalOperationEvidenceError("reconciliation evidence does not match exact operation identity")
    target = (
        ExternalOperationStatus.SUCCEEDED
        if evidence.outcome is ExternalOperationEvidenceOutcome.EFFECT_CONFIRMED
        else ExternalOperationStatus.RETRYABLE_FAILURE
    )
    if target not in _ALLOWED[record.status]:
        raise GenerationConflict("reconciliation transition is not allowed")
    return replace(
        record,
        status=target,
        updated_at=now,
        completed_at=now if target is ExternalOperationStatus.SUCCEEDED else None,
    )


def release_expired_claimed_external_operation(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    proof: ClaimNotStartedProof,
) -> ExternalOperationRecord:
    """Release CLAIMED only with repository proof that provider invocation never began."""
    _aware(now, "now")
    if not isinstance(proof, ClaimNotStartedProof) or proof._issuer is not _CLAIM_PROOF_ISSUER:
        raise ExternalOperationLeaseError("trusted claim-not-started proof is required")
    if record.status is not ExternalOperationStatus.CLAIMED:
        raise GenerationConflict("only CLAIMED operations can be safely released")
    if (
        proof.operation_id != record.envelope.operation_id
        or proof.lease_token != record.lease_token
        or proof.fencing_version != record.fencing_version
    ):
        raise ExternalOperationLeaseError("claim-not-started proof is stale or mismatched")
    if proof.issued_at > now:
        raise ExternalOperationLeaseError("claim-not-started proof cannot be issued in the future")
    if record.lease_expires_at is None or record.lease_expires_at > now:
        raise ExternalOperationLeaseError("CLAIMED lease has not expired")
    return replace(
        record,
        status=ExternalOperationStatus.RETRYABLE_FAILURE,
        fencing_version=record.fencing_version + 1,
        lease_owner=None,
        lease_token=None,
        lease_expires_at=None,
        updated_at=now,
    )


def release_claimed_external_operation_if_not_started(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    proof: ClaimNotStartedProof,
) -> ExternalOperationRecord:
    """Release a CLAIMED lease when durable evidence proves RUNNING never committed."""
    _aware(now, "now")
    if not isinstance(proof, ClaimNotStartedProof) or proof._issuer is not _CLAIM_PROOF_ISSUER:
        raise ExternalOperationLeaseError("trusted claim-not-started proof is required")
    if record.status is not ExternalOperationStatus.CLAIMED:
        raise GenerationConflict("only CLAIMED operations can be released before RUNNING")
    if (
        proof.operation_id != record.envelope.operation_id
        or proof.lease_token != record.lease_token
        or proof.fencing_version != record.fencing_version
    ):
        raise ExternalOperationLeaseError("claim-not-started proof is stale or mismatched")
    if proof.issued_at > now:
        raise ExternalOperationLeaseError("claim-not-started proof cannot be issued in the future")
    return replace(
        record,
        status=ExternalOperationStatus.RETRYABLE_FAILURE,
        fencing_version=record.fencing_version + 1,
        lease_owner=None,
        lease_token=None,
        lease_expires_at=None,
        updated_at=now,
    )


def expire_running_external_operation(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    expected_lease_token: UUID,
    expected_fencing_version: int,
) -> ExternalOperationRecord:
    """Expired RUNNING is UNKNOWN; lease expiry never proves provider effect absent."""
    _aware(now, "now")
    if not isinstance(expected_lease_token, UUID):
        raise TypeError("expected_lease_token must be a UUID")
    if type(expected_fencing_version) is not int or expected_fencing_version < 0:
        raise ValueError("expected_fencing_version must be a non-negative integer")
    if record.status is not ExternalOperationStatus.RUNNING:
        raise GenerationConflict("only RUNNING operations expire to UNKNOWN")
    if (
        record.lease_token != expected_lease_token
        or record.fencing_version != expected_fencing_version
    ):
        raise ExternalOperationLeaseError("external operation lease token or fencing version is stale")
    if record.lease_expires_at is None or record.lease_expires_at > now:
        raise ExternalOperationLeaseError("external operation lease has not expired")
    return replace(
        record,
        status=ExternalOperationStatus.UNKNOWN,
        lease_owner=None,
        lease_token=None,
        lease_expires_at=None,
        updated_at=now,
    )


def expire_external_operation_lease(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    expected_lease_token: UUID,
    expected_fencing_version: int,
) -> ExternalOperationRecord:
    """Compatibility helper restricted to RUNNING; CLAIMED needs durable proof."""
    if record.status is ExternalOperationStatus.CLAIMED:
        raise ExternalOperationLeaseError(
            "expired CLAIMED cannot become UNKNOWN or retryable without repository proof"
        )
    return expire_running_external_operation(
        record,
        now=now,
        expected_lease_token=expected_lease_token,
        expected_fencing_version=expected_fencing_version,
    )


def cancel_unstarted_external_operation(
    record: ExternalOperationRecord, *, now: datetime
) -> ExternalOperationRecord:
    """Cancel prepared or confirmed-retryable work, never in-flight/unknown work."""
    _aware(now, "now")
    if ExternalOperationStatus.CANCELLED not in _ALLOWED[record.status]:
        raise GenerationConflict("operation can no longer be safely cancelled")
    return replace(
        record,
        status=ExternalOperationStatus.CANCELLED,
        updated_at=now,
    )


def validate_product_operation_context(
    envelope: ExternalOperationEnvelope, context: UserDataContext
) -> None:
    """Require the exact immutable generation for every PRODUCT operation."""
    if envelope.domain is not ExternalOperationDomain.PRODUCT:
        raise ValueError("generation context fence applies only to PRODUCT operations")
    if (
        envelope.user_id != context.user_id
        or envelope.generation_id != context.generation_id
    ):
        raise GenerationContextMismatch("external operation belongs to another generation")

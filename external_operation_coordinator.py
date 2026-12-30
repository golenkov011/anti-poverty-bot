"""Application coordinator for durable external operations.

The coordinator owns domain fences and state transitions, but accepts a
caller-owned UoW through *_in methods so payment and operation rows can share
one transaction. It never performs network I/O.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable
from uuid import UUID, uuid4

from external_operation import (
    ClaimNotStartedProof,
    ExternalOperationDomain,
    REMINDER_SEND_OPERATION_TYPE,
    ExternalOperationEvidenceOutcome,
    ExternalOperationEvidenceError,
    ExternalOperationEnvelope,
    ExternalOperationIdentity,
    ExternalOperationRecord,
    ExternalOperationStatus,
    VerifiedExternalOperationEvidence,
    claim_external_operation,
    expire_running_external_operation,
    finish_external_operation,
    mark_external_operation_running,
    mark_external_operation_needs_review,
    new_external_operation,
    reconcile_external_operation,
    release_expired_claimed_external_operation,
    validate_product_operation_context,
)
from external_operation_repository import (
    ExternalOperationAuditEvent,
    ExternalOperationLease,
    ExternalOperationRepository,
    ExternalOperationUnitOfWork,
)
from generation_models import UserDataContext
from transaction_uow import (
    PaymentExternalOperationCapability,
    ReminderExternalOperationCapability,
)


OperationUnitOfWork = (
    ExternalOperationUnitOfWork
    | PaymentExternalOperationCapability
    | ReminderExternalOperationCapability
)


Clock = Callable[[], datetime]
IdFactory = Callable[[], UUID]
LeasePolicy = Callable[[ExternalOperationDomain, str], timedelta]


class ExternalOperationCoordinator:
    """Coordinates persistence, domain locks, leases and append-only audit."""

    def __init__(
        self,
        repository: ExternalOperationRepository,
        *,
        clock: Clock,
        lease_policy: LeasePolicy,
        id_factory: IdFactory = uuid4,
    ) -> None:
        if not callable(lease_policy):
            raise TypeError("lease_policy must be callable and explicitly configured")
        self._repository = repository
        self._clock = clock
        self._id_factory = id_factory
        self._lease_policy = lease_policy

    def _now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return value

    def _audit(
        self,
        *,
        operation_id: UUID,
        domain: ExternalOperationDomain,
        action_code: str,
        prior: ExternalOperationStatus | None,
        resulting: ExternalOperationStatus,
        actor_ref_hash: str | None,
        evidence_ref_hash: str | None = None,
        created_at: datetime,
    ) -> ExternalOperationAuditEvent:
        return ExternalOperationAuditEvent(
            event_id=self._id_factory(),
            operation_id=operation_id,
            domain=domain,
            action_code=action_code,
            prior_status=prior,
            resulting_status=resulting,
            actor_ref_hash=actor_ref_hash,
            evidence_ref_hash=evidence_ref_hash,
            created_at=created_at,
        )

    @staticmethod
    def _lock_scope(
        uow: OperationUnitOfWork,
        envelope: ExternalOperationEnvelope,
        context: UserDataContext | None,
        *,
        allow_closing: bool = False,
    ) -> None:
        if envelope.domain is ExternalOperationDomain.PRODUCT:
            if not isinstance(uow, ExternalOperationUnitOfWork):
                raise TypeError("PRODUCT operations require the full generation-scoped operation UoW")
            if context is None:
                raise ValueError("PRODUCT operation requires immutable UserDataContext")
            validate_product_operation_context(envelope, context)
            uow.lock_product_context(context, allow_closing=allow_closing)
        elif envelope.domain is ExternalOperationDomain.PAYMENT:
            if context is not None:
                raise ValueError("PAYMENT operation must not receive product generation context")
            if envelope.user_id is None:
                raise ValueError("PAYMENT operation requires user_id")
            # The caller must acquire PaymentTransactionCapability.lock_payment_scope
            # before invoking this coordinator inside the same composed UoW.
            # ExternalOperation deliberately has no payment-lock authority.
        elif envelope.operation_type == REMINDER_SEND_OPERATION_TYPE:
            if context is not None:
                raise ValueError("reminder operation must not receive product generation context")
            if envelope.user_id is None or envelope.generation_id is not None:
                raise ValueError("reminder operation must be user-scoped without generation_id")
            if not isinstance(uow, ReminderExternalOperationCapability):
                raise TypeError(
                    "reminder operations require ReminderExternalOperationCapability"
                )
            uow.assert_reminder_fence_locked(envelope.user_id)
        elif envelope.user_id is not None:
            if not isinstance(uow, ExternalOperationUnitOfWork):
                raise TypeError("scoped OPERATIONAL operations require the full operation UoW")
            if context is None:
                raise ValueError("scoped OPERATIONAL operation requires immutable UserDataContext")
            if envelope.user_id != context.user_id or envelope.generation_id != context.generation_id:
                raise ValueError("OPERATIONAL context does not match operation scope")
            uow.lock_product_context(context, allow_closing=allow_closing)
        elif context is not None:
            raise ValueError("global OPERATIONAL operation must not receive product context")

    @staticmethod
    def _validate_aliases(
        envelope: ExternalOperationEnvelope,
        aliases: tuple[ExternalOperationIdentity, ...],
    ) -> tuple[ExternalOperationIdentity, ...]:
        if not isinstance(aliases, tuple) or not aliases or len(aliases) > 16:
            raise ValueError("identity aliases must be a non-empty tuple of at most 16 versions")
        expected = (
            envelope.domain,
            envelope.user_id,
            envelope.provider,
            envelope.operation_type,
        )
        seen: set[tuple[str, str, str]] = set()
        for alias in aliases:
            if not isinstance(alias, ExternalOperationIdentity):
                raise TypeError("identity aliases must contain ExternalOperationIdentity values")
            actual = (alias.domain, alias.user_id, alias.provider, alias.operation_type)
            if actual != expected:
                raise ValueError("identity alias does not match operation domain/user/provider/type")
            alias_key = (
                alias.external_reference_hash,
                alias.reference_algorithm_version,
                alias.reference_key_version,
            )
            if alias_key in seen:
                raise ValueError("duplicate external operation identity alias")
            seen.add(alias_key)
        canonical = envelope.canonical_identity
        if canonical is not None and canonical not in aliases:
            raise ValueError("identity aliases must include the envelope's current digest alias")
        return aliases

    def register_identity_aliases_in(
        self,
        uow: OperationUnitOfWork,
        operation_id: UUID,
        *,
        aliases: tuple[ExternalOperationIdentity, ...],
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> None:
        """Attach HMAC rotation aliases to an existing operation in the caller's UoW."""
        now = self._now()
        current = uow.get_operation(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
        checked_aliases = self._validate_aliases(current.envelope, aliases)
        audit = self._audit(
            operation_id=operation_id,
            domain=current.envelope.domain,
            action_code="operation_identity_aliases_registered",
            prior=current.status,
            resulting=current.status,
            actor_ref_hash=actor_ref_hash,
            created_at=now,
        )
        uow.register_identity_aliases(
            operation_id=operation_id,
            aliases=checked_aliases,
            audit_event=audit,
        )

    def prepare_in(
        self,
        uow: OperationUnitOfWork,
        envelope: ExternalOperationEnvelope,
        *,
        actor_ref_hash: str | None,
        identity_aliases: tuple[ExternalOperationIdentity, ...] | None = None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        """Prepare within a caller-owned transaction; never opens a nested UoW."""
        now = self._now()
        if envelope.created_at > now:
            raise ValueError("operation created_at cannot be in the future")
        self._lock_scope(uow, envelope, context, allow_closing=allow_closing)
        record = new_external_operation(envelope)
        audit = self._audit(
            operation_id=envelope.operation_id,
            domain=envelope.domain,
            action_code="operation_prepared",
            prior=None,
            resulting=ExternalOperationStatus.PREPARED,
            actor_ref_hash=actor_ref_hash,
            created_at=now,
        )
        if (
            envelope.operation_type == REMINDER_SEND_OPERATION_TYPE
            and identity_aliases is not None
        ):
            raise ValueError("reminder operations do not use external-reference identity aliases")
        aliases = identity_aliases
        if envelope.domain is ExternalOperationDomain.PAYMENT and aliases is None:
            raise ValueError("PAYMENT prepare requires the complete HMAC dual-read alias set")
        if aliases is None and envelope.canonical_identity is not None:
            aliases = (envelope.canonical_identity,)
        if aliases is not None:
            checked_aliases = self._validate_aliases(envelope, aliases)
            return uow.insert_operation_if_absent(
                record, aliases=checked_aliases, audit_event=audit
            ).record
        if isinstance(uow, ReminderExternalOperationCapability):
            return uow.insert_operation(record, audit_event=audit)
        if not isinstance(uow, ExternalOperationUnitOfWork):
            raise TypeError("operations without a canonical identity require the full operation UoW")
        return uow.insert_operation(record, audit_event=audit)

    @staticmethod
    def _require_caller_owned_uow(envelope: ExternalOperationEnvelope) -> None:
        """Reject domains whose lock authority must be acquired by a composed caller."""
        if envelope.domain is ExternalOperationDomain.PAYMENT:
            raise RuntimeError(
                "PAYMENT operations require a caller-owned composed UoW; "
                "acquire PaymentTransactionCapability.lock_payment_scope first"
            )
        if envelope.operation_type == REMINDER_SEND_OPERATION_TYPE:
            raise RuntimeError(
                "REMINDER operations require a caller-owned ReminderDispatch UoW"
            )

    @staticmethod
    def _require_non_payment_standalone(envelope: ExternalOperationEnvelope) -> None:
        ExternalOperationCoordinator._require_caller_owned_uow(envelope)

    def prepare(
        self,
        envelope: ExternalOperationEnvelope,
        *,
        actor_ref_hash: str | None,
        identity_aliases: tuple[ExternalOperationIdentity, ...] | None = None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        self._require_caller_owned_payment_uow(envelope)
        with self._repository.unit_of_work(write=True) as uow:
            return self.prepare_in(
                uow, envelope, actor_ref_hash=actor_ref_hash,
                identity_aliases=identity_aliases, context=context,
                allow_closing=allow_closing,
            )

    def claim_in(
        self,
        uow: OperationUnitOfWork,
        operation_id: UUID,
        *,
        owner_id: str,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> tuple[ExternalOperationRecord, ExternalOperationLease]:
        """Claim within a caller-owned transaction using explicit per-operation lease policy."""
        now = self._now()
        current = uow.get_operation(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
        duration = self._lease_policy(current.envelope.domain, current.envelope.operation_type)
        if not isinstance(duration, timedelta) or duration <= timedelta(0):
            raise ValueError("lease policy must return a positive timedelta")
        lease_token = self._id_factory()
        expires = now + duration
        predicted = claim_external_operation(
            current, now=now, lease_token=lease_token,
            lease_expires_at=expires, owner_id=owner_id,
        )
        audit = self._audit(
            operation_id=operation_id, domain=current.envelope.domain,
            action_code="operation_claimed", prior=current.status,
            resulting=predicted.status, actor_ref_hash=actor_ref_hash,
            created_at=now,
        )
        return uow.claim_operation(
            operation_id=operation_id, expected_status=current.status,
            expected_fencing_version=current.fencing_version, now=now,
            owner_id=owner_id, lease_token=lease_token,
            lease_expires_at=expires, audit_event=audit,
        )

    def claim(
        self,
        operation_id: UUID,
        *,
        owner_id: str,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> tuple[ExternalOperationRecord, ExternalOperationLease]:
        with self._repository.unit_of_work(write=True) as uow:
            current = uow.get_operation(operation_id)
            if current is None:
                raise LookupError("external operation not found")
            self._require_non_payment_standalone(current.envelope)
            return self.claim_in(
                uow, operation_id, owner_id=owner_id,
                actor_ref_hash=actor_ref_hash, context=context,
                allow_closing=allow_closing,
            )

    def mark_running_in(
        self,
        uow: OperationUnitOfWork,
        operation_id: UUID,
        *,
        lease_token: UUID,
        fencing_version: int,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        now = self._now()
        current = uow.get_operation(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
        predicted = mark_external_operation_running(
            current, now=now, lease_token=lease_token,
            fencing_version=fencing_version,
        )
        audit = self._audit(
            operation_id=operation_id, domain=current.envelope.domain,
            action_code="operation_running", prior=current.status,
            resulting=predicted.status, actor_ref_hash=actor_ref_hash,
            created_at=now,
        )
        return uow.transition_operation(
            operation_id=operation_id, expected_status=current.status,
            expected_lease_token=lease_token,
            expected_fencing_version=fencing_version,
            target=predicted.status, now=now, audit_event=audit,
        )

    def mark_running(
        self,
        operation_id: UUID,
        *,
        lease_token: UUID,
        fencing_version: int,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        with self._repository.unit_of_work(write=True) as uow:
            current = uow.get_operation(operation_id)
            if current is None:
                raise LookupError("external operation not found")
            self._require_non_payment_standalone(current.envelope)
            return self.mark_running_in(
                uow, operation_id, lease_token=lease_token,
                fencing_version=fencing_version, actor_ref_hash=actor_ref_hash,
                context=context, allow_closing=allow_closing,
            )

    def finish_in(
        self,
        uow: OperationUnitOfWork,
        operation_id: UUID,
        *,
        target: ExternalOperationStatus,
        lease_token: UUID,
        fencing_version: int,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        now = self._now()
        current = uow.get_operation(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
        predicted = finish_external_operation(
            current, target=target, now=now, lease_token=lease_token,
            fencing_version=fencing_version,
        )
        audit = self._audit(
            operation_id=operation_id, domain=current.envelope.domain,
            action_code=f"operation_{target.value}", prior=current.status,
            resulting=predicted.status, actor_ref_hash=actor_ref_hash,
            created_at=now,
        )
        return uow.transition_operation(
            operation_id=operation_id, expected_status=current.status,
            expected_lease_token=lease_token,
            expected_fencing_version=fencing_version,
            target=predicted.status, now=now, audit_event=audit,
        )


    def finish_confirmed_in(
        self,
        uow: OperationUnitOfWork,
        operation_id: UUID,
        *,
        evidence: VerifiedExternalOperationEvidence,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
    ) -> ExternalOperationRecord:
        """Finish a live RUNNING lease only from exact verifier-issued effect evidence."""
        now = self._now()
        current = uow.get_operation(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._lock_scope(uow, current.envelope, context)
        identity = current.envelope.canonical_identity
        if (
            not isinstance(evidence, VerifiedExternalOperationEvidence)
            or evidence.outcome is not ExternalOperationEvidenceOutcome.EFFECT_CONFIRMED
            or not evidence.query_complete
            or evidence.operation_id != operation_id
            or evidence.provider != current.envelope.provider
            or identity is None
            or evidence.external_reference_hash != identity.external_reference_hash
        ):
            raise ExternalOperationEvidenceError("verified effect evidence does not match the running operation")
        if current.status is not ExternalOperationStatus.RUNNING or current.lease_token is None:
            raise ValueError("verified running completion requires the current RUNNING lease")
        predicted = finish_external_operation(
            current,
            target=ExternalOperationStatus.SUCCEEDED,
            now=now,
            lease_token=current.lease_token,
            fencing_version=current.fencing_version,
        )
        audit = self._audit(
            operation_id=operation_id,
            domain=current.envelope.domain,
            action_code="operation_effect_verified",
            prior=current.status,
            resulting=predicted.status,
            actor_ref_hash=actor_ref_hash,
            evidence_ref_hash=evidence.evidence_ref_hash,
            created_at=now,
        )
        return uow.transition_operation(
            operation_id=operation_id,
            expected_status=current.status,
            expected_lease_token=current.lease_token,
            expected_fencing_version=current.fencing_version,
            target=predicted.status,
            now=now,
            audit_event=audit,
        )

    def finish(
        self,
        operation_id: UUID,
        *,
        target: ExternalOperationStatus,
        lease_token: UUID,
        fencing_version: int,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        with self._repository.unit_of_work(write=True) as uow:
            current = uow.get_operation(operation_id)
            if current is None:
                raise LookupError("external operation not found")
            self._require_non_payment_standalone(current.envelope)
            return self.finish_in(
                uow, operation_id, target=target, lease_token=lease_token,
                fencing_version=fencing_version, actor_ref_hash=actor_ref_hash,
                context=context, allow_closing=allow_closing,
            )

    def expire_claimed_in(
        self,
        uow: OperationUnitOfWork,
        operation_id: UUID,
        *,
        proof: ClaimNotStartedProof,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        now = self._now()
        current = uow.get_operation(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
        predicted = release_expired_claimed_external_operation(
            current, now=now, proof=proof
        )
        audit = self._audit(
            operation_id=operation_id, domain=current.envelope.domain,
            action_code="operation_claim_released_not_started",
            prior=current.status, resulting=predicted.status,
            actor_ref_hash=actor_ref_hash,
            evidence_ref_hash=proof.proof_ref_hash,
            created_at=now,
        )
        return uow.release_expired_claimed_operation(
            operation_id=operation_id,
            expected_lease_token=proof.lease_token,
            expected_fencing_version=proof.fencing_version,
            proof=proof, now=now, audit_event=audit,
        )

    def expire_running_in(
        self,
        uow: OperationUnitOfWork,
        operation_id: UUID,
        *,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        now = self._now()
        current = uow.get_operation(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
        if current.lease_token is None:
            raise ValueError("RUNNING operation has no active lease token")
        token = current.lease_token
        fence = current.fencing_version
        predicted = expire_running_external_operation(
            current, now=now, expected_lease_token=token,
            expected_fencing_version=fence,
        )
        audit = self._audit(
            operation_id=operation_id, domain=current.envelope.domain,
            action_code="operation_running_lease_expired_unknown",
            prior=current.status, resulting=predicted.status,
            actor_ref_hash=actor_ref_hash, created_at=now,
        )
        return uow.expire_running_operation(
            operation_id=operation_id, expected_lease_token=token,
            expected_fencing_version=fence, now=now, audit_event=audit,
        )

    def expire_lease(
        self,
        operation_id: UUID,
        *,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        """Compatibility wrapper: only RUNNING expires here; CLAIMED requires proof."""
        with self._repository.unit_of_work(write=True) as uow:
            current = uow.get_operation(operation_id)
            if current is None:
                raise LookupError("external operation not found")
            if current.status is ExternalOperationStatus.CLAIMED:
                raise ValueError("expired CLAIMED requires durable ClaimNotStartedProof")
            self._require_non_payment_standalone(current.envelope)
            return self.expire_running_in(
                uow, operation_id, actor_ref_hash=actor_ref_hash,
                context=context, allow_closing=allow_closing,
            )

    def mark_needs_review_in(
        self,
        uow: OperationUnitOfWork,
        operation_id: UUID,
        *,
        actor_ref_hash: str | None,
        evidence_ref_hash: str | None = None,
        context: UserDataContext | None = None,
    ) -> ExternalOperationRecord:
        """Quarantine an operation when target state is known but request causality is not."""
        now = self._now()
        current = uow.get_operation(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._lock_scope(uow, current.envelope, context)
        if current.status is ExternalOperationStatus.NEEDS_REVIEW:
            return current
        predicted = mark_external_operation_needs_review(
            current, now=now, expected_fencing_version=current.fencing_version,
        )
        audit = self._audit(
            operation_id=operation_id,
            domain=current.envelope.domain,
            action_code="operation_target_state_confirmed_cause_unverified",
            prior=current.status,
            resulting=predicted.status,
            actor_ref_hash=actor_ref_hash,
            evidence_ref_hash=evidence_ref_hash,
            created_at=now,
        )
        return uow.mark_operation_needs_review(
            operation_id=operation_id,
            expected_status=current.status,
            expected_fencing_version=current.fencing_version,
            now=now,
            audit_event=audit,
        )

    def reconcile_in(
        self,
        uow: OperationUnitOfWork,
        operation_id: UUID,
        *,
        evidence: VerifiedExternalOperationEvidence,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        now = self._now()
        current = uow.get_operation(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
        predicted = reconcile_external_operation(
            current, evidence=evidence, now=now,
            expected_fencing_version=current.fencing_version,
        )
        audit = self._audit(
            operation_id=operation_id, domain=current.envelope.domain,
            action_code="operation_reconciled", prior=current.status,
            resulting=predicted.status, actor_ref_hash=actor_ref_hash,
            evidence_ref_hash=evidence.evidence_ref_hash, created_at=now,
        )
        return uow.reconcile_unknown(
            operation_id=operation_id, expected_status=current.status,
            expected_fencing_version=current.fencing_version,
            target=predicted.status, evidence=evidence,
            now=now, audit_event=audit,
        )

    def reconcile(
        self,
        operation_id: UUID,
        *,
        evidence: VerifiedExternalOperationEvidence,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        with self._repository.unit_of_work(write=True) as uow:
            current = uow.get_operation(operation_id)
            if current is None:
                raise LookupError("external operation not found")
            self._require_non_payment_standalone(current.envelope)
            return self.reconcile_in(
                uow, operation_id, evidence=evidence,
                actor_ref_hash=actor_ref_hash, context=context,
                allow_closing=allow_closing,
            )

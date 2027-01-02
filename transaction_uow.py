"""Purpose-bound transaction composition contracts.

This module is deliberately backend-neutral. It defines no SQL, connection
factory, migration, commit implementation, or network/provider behavior.
"""
from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol, runtime_checkable
from user_data_preference_contracts import (
    ExpenseBreakdownSnapshot,
    UserDataExpenseBreakdownCapability,
    ReminderSettingsSnapshot,
    UserDataReminderSettingsCapability,
)
from uuid import UUID

from reminder_repository import (
    ReminderDispatchSourceSnapshot,
    ReminderOccurrence,
    ReminderOccurrenceRepository,
    ReminderSourceKind,
)
from external_operation import (
    ClaimNotStartedProof,
    ExternalOperationIdentity,
    ExternalOperationRecord,
    ExternalOperationStatus,
    VerifiedExternalOperationEvidence,
)
from external_operation_repository import (
    ExternalOperationAuditEvent,
    ExternalOperationLease,
    ExternalOperationPrepareResult,
)
from readiness_contracts import (
    ExternalOperationSchemaReadiness,
    MigrationContextRef,
)
from user_authorization_fence import (
    AuthorizationFenceSnapshot,
    AuthorizationFenceTransition,
    UserAuthorizationFenceRecord,
)


class TransactionPurpose(StrEnum):
    PREPARE = "prepare"
    CLAIM = "claim"
    FINALIZE = "finalize"
    RECONCILE = "reconcile"
    READINESS = "readiness"
    SUBSCRIPTION_UPDATE_SCAN = "subscription_update_scan"
    INBOX_RECEIVE = "inbox_receive"
    SUBSCRIPTION_UPDATE_RECEIVE = "subscription_update_receive"
    SUBSCRIPTION_UPDATE_APPLY = "subscription_update_apply"
    SUBSCRIPTION_CANCELLATION = "subscription_cancellation"
    REFUND = "refund"
    USER_DATA = "user_data"
    PAYMENT_RECOVERY = "payment_recovery"
    REMINDER_DISPATCH = "reminder_dispatch"


_PAYMENT_WRITE_PURPOSES = frozenset({
    TransactionPurpose.PREPARE,
    TransactionPurpose.CLAIM,
    TransactionPurpose.FINALIZE,
    TransactionPurpose.RECONCILE,
})


def validate_transaction_request(*, purpose: TransactionPurpose, write: bool) -> None:
    """Reject capability escalation before a backend opens or uses a connection."""
    if not isinstance(purpose, TransactionPurpose):
        raise TypeError("purpose must be a TransactionPurpose")
    if type(write) is not bool:
        raise TypeError("write must be bool")
    if purpose in {TransactionPurpose.READINESS, TransactionPurpose.SUBSCRIPTION_UPDATE_SCAN} and write:
        raise ValueError(f"{purpose.value.upper()} transactions are strictly read-only")
    if purpose in {TransactionPurpose.INBOX_RECEIVE, TransactionPurpose.SUBSCRIPTION_UPDATE_RECEIVE, TransactionPurpose.SUBSCRIPTION_UPDATE_APPLY, TransactionPurpose.SUBSCRIPTION_CANCELLATION, TransactionPurpose.REFUND, TransactionPurpose.USER_DATA, TransactionPurpose.PAYMENT_RECOVERY, TransactionPurpose.REMINDER_DISPATCH} and not write:
        raise ValueError(f"{purpose.value} requires a write-capable transaction")
    if purpose in _PAYMENT_WRITE_PURPOSES and not write:
        raise ValueError(f"{purpose.value} requires a write-capable transaction")


def validate_payment_transaction_purpose(purpose: TransactionPurpose) -> None:
    """Payment UoWs accept only the four explicitly authorized write purposes."""
    if purpose not in _PAYMENT_WRITE_PURPOSES:
        raise ValueError("payment UoW does not accept READINESS or unknown purposes")


def validate_payment_authorization_fence_purpose(
    purpose: TransactionPurpose,
) -> None:
    """Fence mutation is exposed only within an authorized write-capable Payment UoW."""
    validate_payment_transaction_purpose(purpose)


@runtime_checkable
class PaymentTransactionCapability(Protocol):
    """Payment-domain lock/capability supplied only to a payment transaction."""

    def lock_payment_scope(self, user_id: int) -> None:
        """Acquire the payment mutex before touching payment or operation rows."""
        ...


@dataclass(frozen=True, slots=True)
class RefundPaymentSnapshot:
    """Immutable payment facts revalidated inside the refund transaction."""

    user_id: int
    charge_id: str
    payload: str
    plan: str
    currency: str
    amount: int
    status: str


@dataclass(frozen=True, slots=True)
class RefundChainCandidate:
    """One subscription chain considered for exact refund correlation."""

    initial_charge_id: str
    user_id: int
    invoice_payload: str
    plan: str
    currency: str
    amount: int
    last_charge_id: str
    auto_renew: str
    state: str
    original_payment_matches: bool


@runtime_checkable
class PaymentRefundCapability(Protocol):
    """Narrow payment-ledger mutations for a caller-owned refund UoW."""

    def record_orphan_star_payment_for_refund(
        self, *, charge_id: str, user_id: int, payload: str, amount: int,
        now: datetime,
    ) -> bool:
        """Insert an unmatched refund-only marker after fence and payment locks."""
        ...

    def get_payment_for_refund(
        self, *, user_id: int, charge_id: str
    ) -> RefundPaymentSnapshot | None:
        ...

    def list_refund_chain_candidates(
        self, *, snapshot: RefundPaymentSnapshot
    ) -> tuple[RefundChainCandidate, ...]:
        ...

    def mark_refund_pending(
        self, *, snapshot: RefundPaymentSnapshot, now: datetime
    ) -> bool:
        ...

    def finalize_refund(
        self, *, snapshot: RefundPaymentSnapshot, now: datetime
    ) -> bool:
        ...

    def reconcile_refunded_payment(
        self, *, snapshot: RefundPaymentSnapshot, now: datetime
    ) -> bool:
        ...


@dataclass(frozen=True, slots=True)
class PaymentRefundCapabilitySet:
    """Exact capabilities exposed only to the REFUND transaction purpose."""

    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    external_operations: PaymentExternalOperationCapability
    refund: PaymentRefundCapability


@runtime_checkable
class PaymentIntentCapability(Protocol):
    """Atomic legacy payment-intent rows inside the caller-owned payment UoW."""

    def reserve_payment_intent(
        self, *, user_id: int, plan: str, amount: int, payload: str, now: datetime,
        recurring_consent_version: str, recurring_consent_text_hash: str,
        recurring_consent_accepted_at: datetime, recurring_consent_action_id: str,
        recurring_consent_period_days: int,
    ) -> bool:
        ...

    def claim_payment_intent_for_checkout(
        self, *, payload: str, user_id: int, currency: str, amount: int,
        query_id: str, allowed_plans: tuple[str, ...], now: datetime,
        expected_recurring_consent_version: str,
        expected_recurring_consent_text_hash: str,
        expected_recurring_consent_period_days: int,
    ) -> bool:
        ...

    def create_premium_plan(
        self, *, user_id: int, charge_id: str, privacy_version: str,
        task_titles: tuple[str, ...], due_days: tuple[int, ...], now: datetime,
    ) -> int:
        """Create a premium plan only for the exact latest paid charge and current consent."""
        ...

    def mark_payment_intent_failed(self, *, payload: str, user_id: int) -> bool:
        ...


@runtime_checkable
class PaymentEventCapability(Protocol):
    """Minimal durable Telegram inbox receipt; deliberately no entitlement writes."""

    def record_event(
        self, *, charge_id: str, user_id: int, payload: str, currency: str,
        amount: int, is_recurring: bool, is_first_recurring: bool | None,
        expires_at: datetime | None, received_at: datetime,
    ) -> bool:
        """Insert if absent; compare immutable fields on duplicate; return inserted."""
        ...

    def get_event_status(self, charge_id: str) -> str | None:
        ...


class PaymentSettlementStatus(StrEnum):
    ACTIVATED = "ACTIVATED"
    ALREADY_PROCESSED = "ALREADY_PROCESSED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class PaymentEventReviewStatus(StrEnum):
    REVIEW_RECORDED = "REVIEW_RECORDED"
    ALREADY_IN_REVIEW = "ALREADY_IN_REVIEW"
    ALREADY_PROCESSED = "ALREADY_PROCESSED"
    ALREADY_REFUNDED = "ALREADY_REFUNDED"
    NOT_FOUND = "NOT_FOUND"
    NOT_REVIEWABLE = "NOT_REVIEWABLE"

class PaymentEventReconciliationStatus(StrEnum):
    PROCESSED = "PROCESSED"
    ALREADY_PROCESSED = "ALREADY_PROCESSED"
    NOT_FOUND = "NOT_FOUND"
    NOT_RECONCILABLE = "NOT_RECONCILABLE"
    CONFLICT = "CONFLICT"
    FENCE_BLOCKED = "FENCE_BLOCKED"


@dataclass(frozen=True, slots=True)
class PaymentSettlementResult:
    status: PaymentSettlementStatus
    plan: str | None = None


@dataclass(frozen=True, slots=True)
class SubscriptionUpdateReceipt:
    bot_identity: str
    update_id: int
    user_id: int
    payload_digest: str
    digest_algorithm_version: str
    digest_key_version: str
    state: str
    received_at: datetime
    status: str
    chain_initial_charge_id: str | None = None
    sequence_epoch: int | None = None
    failure_reason: str | None = None
    cancellation_reconciliation_status: str = "not_applicable"
    cancellation_reconciliation_reason: str | None = None


@dataclass(frozen=True, slots=True)
class SubscriptionUpdateRecoveryCandidate:
    """Minimal receipt metadata for the read-only recovery scheduler."""

    user_id: int
    bot_identity: str
    update_id: int
    state: str
    received_at: datetime


@dataclass(frozen=True, slots=True)
class SubscriptionChainCandidate:
    initial_charge_id: str
    invoice_payload: str
    user_id: int
    plan: str
    currency: str
    amount: int
    last_charge_id: str
    auto_renew: str
    state: str


@runtime_checkable
class SubscriptionUpdateInboxCapability(Protocol):
    """T1 receipt-only capability; no fence, payment, or entitlement access."""

    def record_update(
        self, *, bot_identity: str, update_id: int, user_id: int,
        payload_digest: str, digest_algorithm_version: str,
        digest_key_version: str, state: str, received_at: datetime,
    ) -> str:
        ...

    def get_update_receipt(
        self, *, bot_identity: str, update_id: int
    ) -> SubscriptionUpdateReceipt | None:
        ...

    def record_conflict(
        self, *, bot_identity: str, update_id: int, user_id: int,
        incoming_fingerprint: str, received_at: datetime,
    ) -> None:
        ...


@runtime_checkable
class SubscriptionUpdateRecoveryScanCapability(Protocol):
    """Read-only scan; exposes no digest, invoice payload, fence, or mutation API."""

    def list_oldest_received_per_user(
        self, *, after_user_id: int | None, limit: int
    ) -> tuple[SubscriptionUpdateRecoveryCandidate, ...]:
        ...

    def list_pending_canceled_reconciliations(
        self, *, after: SubscriptionUpdateRecoveryCandidate | None, limit: int
    ) -> tuple[SubscriptionUpdateRecoveryCandidate, ...]:
        ...


@runtime_checkable
class SubscriptionUpdateApplicationCapability(Protocol):
    """T2 narrow subscription synchronization surface inside a fenced UoW."""

    def get_update_receipt(
        self, *, bot_identity: str, update_id: int, user_id: int
    ) -> SubscriptionUpdateReceipt | None:
        ...

    def list_chain_candidates(self, *, user_id: int) -> tuple[SubscriptionChainCandidate, ...]:
        ...

    def list_pending_updates(self, *, user_id: int) -> tuple[SubscriptionUpdateReceipt, ...]:
        ...

    def apply_update(
        self, *, bot_identity: str, update_id: int, user_id: int,
        chain_initial_charge_id: str, state: str, sequence_epoch: int,
        now: datetime, allow_blocked_cancellation: bool = False,
    ) -> str:
        ...

    def mark_update_review(
        self, *, bot_identity: str, update_id: int, user_id: int, reason: str,
        chain_initial_charge_id: str | None = None, now: datetime,
    ) -> None:
        ...

    def finish_cancellation_reconciliation(
        self, *, bot_identity: str, update_id: int, user_id: int,
        status: str, reason_code: str | None = None,
    ) -> str:
        ...


@runtime_checkable
class PaymentRecoveryCapability(Protocol):
    """Exact first-payment and renewal recovery mutations inside one fenced UoW."""

    def get_user_id(self, *, charge_id: str) -> int | None:
        ...

    def prepare_first_payment(
        self, *, charge_id: str, admin_id: int, user_id: int, now: datetime
    ) -> dict | None:
        ...

    def prepare_renewal_payment(
        self, *, charge_id: str, admin_id: int, user_id: int, now: datetime
    ) -> dict | None:
        ...

    def claim_confirmation(
        self, *, charge_id: str, admin_id: int, user_id: int,
        auto_renew: bool, bot_identity: str,
        keys: tuple[tuple[str, bytes], ...], now: datetime
    ) -> bool:
        ...

    def release_confirmation(
        self, *, charge_id: str, admin_id: int, user_id: int
    ) -> bool:
        ...

    def recover_first_payment(
        self, *, charge_id: str, admin_id: int, user_id: int,
        bot_identity: str, keys: tuple[tuple[str, bytes], ...], now: datetime
    ) -> bool:
        ...

    def recover_renewal_payment(
        self, *, charge_id: str, admin_id: int, user_id: int,
        bot_identity: str, keys: tuple[tuple[str, bytes], ...], now: datetime
    ) -> bool:
        ...


@runtime_checkable
class PaymentSettlementCapability(Protocol):
    """Fenced payment settlement and review writes inside one payment UoW."""

    def create_premium_plan(
        self, *, user_id: int, charge_id: str, privacy_version: str,
        task_titles: tuple[str, ...], due_days: tuple[int, ...], now: datetime,
    ) -> int:
        """Create a plan only for the exact currently paid premium entitlement."""
        ...

    def settle_confirmed_payment(
        self, *, charge_id: str, user_id: int, now: datetime,
    ) -> PaymentSettlementResult:
        """Return a typed settlement outcome and optional plan."""
        ...

    def record_confirmed_payment_review(
        self, *, charge_id: str, user_id: int, reason: str, now: datetime,
    ) -> bool:
        """Atomically persist review ledger and mark its inbox event needs_review."""
        ...


    def record_admin_payment_event_review(
        self, *, charge_id: str, user_id: int, reason: str, now: datetime,
    ) -> PaymentEventReviewStatus:
        """Record a review-only inbox transition without creating payment or entitlement rows."""
        ...

    def mark_payment_event_processed_from_existing_entitlement(
        self, *, charge_id: str, user_id: int, now: datetime,
    ) -> PaymentEventReconciliationStatus:
        """Resolve an inbox event only when its exact paid entitlement already exists."""
        ...





@dataclass(frozen=True, slots=True)
class SubscriptionCancellationSnapshot:
    """Verified immutable identity and current local state of one exact paid chain."""

    user_id: int
    initial_charge_id: str
    plan: str
    currency: str
    amount: int
    last_charge_id: str
    invoice_payload: str
    expires_at: datetime
    subscription_auto_renew: bool
    chain_auto_renew: str
    chain_state: str

    def __post_init__(self) -> None:
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        for name, value in (
            ("initial_charge_id", self.initial_charge_id),
            ("last_charge_id", self.last_charge_id),
            ("invoice_payload", self.invoice_payload),
            ("plan", self.plan),
            ("currency", self.currency),
        ):
            if not isinstance(value, str) or not value or len(value) > 512:
                raise ValueError(f"{name} must be a bounded non-empty string")
        if type(self.amount) is not int or self.amount <= 0:
            raise ValueError("amount must be a positive integer")
        if not isinstance(self.expires_at, datetime) or self.expires_at.tzinfo is None:
            raise ValueError("expires_at must be timezone-aware")
        if type(self.subscription_auto_renew) is not bool:
            raise TypeError("subscription_auto_renew must be bool")


@runtime_checkable
class SubscriptionCancellationCapability(Protocol):
    """Exact-chain cancellation reads and local finalization in caller-owned UoW."""

    def prepare_chain_cancel_confirmation(
        self, *, initial_charge_id: str, user_id: int, admin_id: int, now: datetime
    ) -> bool:
        """Create a pending admin confirmation while the user's fence is open."""
        ...

    def claim_chain_cancel_confirmation(
        self, *, initial_charge_id: str, user_id: int, admin_id: int,
        now: datetime, max_age: timedelta,
    ) -> bool:
        """Atomically claim a pending confirmation while the user's fence is open."""
        ...

    def finish_chain_cancel_confirmation(
        self, *, initial_charge_id: str, user_id: int, admin_id: int, now: datetime
    ) -> bool:
        """Remove a terminal processing confirmation, including after lifecycle block."""
        ...

    def get_cancellation_snapshot(
        self, *, user_id: int, initial_charge_id: str,
        allow_blocked_after_confirmed_effect: bool = False,
    ) -> SubscriptionCancellationSnapshot | None:
        ...

    def disable_auto_renew(
        self, *, snapshot: SubscriptionCancellationSnapshot, now: datetime,
        allow_blocked_after_confirmed_effect: bool = False,
    ) -> bool:
        ...

    def get_chain_cancel_confirmation_status(
        self, *, initial_charge_id: str, user_id: int
    ) -> str | None:
        """Read one exact queue status under the cancellation UoW locks."""
        ...

    def acknowledge_chain_cancel_confirmation(
        self, *, initial_charge_id: str, user_id: int, admin_id: int, now: datetime
    ) -> str:
        """Acknowledge one unresolved queue row without changing its external operation."""
        ...

@runtime_checkable
class PaymentExternalOperationCapability(Protocol):
    """Restricted ExternalOperation surface available inside a Payment UoW.

    It intentionally excludes PRODUCT generation locks, operational notification
    outboxes, broad queue scans and schema mutation/readiness methods. Payment
    lock acquisition belongs exclusively to the sibling PaymentTransactionCapability.
    """

    def get_operation(self, operation_id: UUID) -> ExternalOperationRecord | None:
        ...

    def get_operation_by_identity(
        self, identity: ExternalOperationIdentity
    ) -> ExternalOperationRecord | None:
        ...

    def get_operation_by_workflow(
        self, *, user_id: int, workflow_id: UUID, operation_type: str
    ) -> ExternalOperationRecord | None:
        """Return the unique payment operation for one user/workflow/type."""
        ...

    def register_identity_aliases(
        self, *, operation_id: UUID, aliases: tuple[ExternalOperationIdentity, ...],
        audit_event: ExternalOperationAuditEvent,
    ) -> None:
        ...

    def insert_operation_if_absent(
        self,
        record: ExternalOperationRecord,
        *,
        aliases: tuple[ExternalOperationIdentity, ...],
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationPrepareResult:
        ...

    def claim_operation(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, now: datetime, owner_id: str,
        lease_token: UUID, lease_expires_at: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> tuple[ExternalOperationRecord, ExternalOperationLease]:
        ...

    def transition_operation(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_lease_token: UUID, expected_fencing_version: int,
        target: ExternalOperationStatus, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...

    def release_expired_claimed_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, proof: ClaimNotStartedProof,
        now: datetime, audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...
    def release_claimed_operation_if_not_started(
        self, *, operation_id: UUID, now: datetime, actor_ref_hash: str | None = None
    ) -> ExternalOperationRecord:
        ...


    def expire_running_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...

    def reconcile_unknown(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, target: ExternalOperationStatus,
        evidence: VerifiedExternalOperationEvidence, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...

    def mark_operation_needs_review(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...




@runtime_checkable
class ReminderExternalOperationCapability(Protocol):
    """ExternalOperation subset bound to a previously acquired reminder fence.

    This capability owns no fence lock itself. Every method verifies that the
    same user's Authorization Fence was acquired first in this transaction.
    """

    def assert_reminder_fence_locked(self, user_id: int) -> None:
        ...

    def assert_ready_to_commit(self) -> None:
        ...

    def get_operation(self, operation_id: UUID) -> ExternalOperationRecord | None:
        ...

    def insert_operation(
        self, record: ExternalOperationRecord, *,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...

    def claim_operation(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, now: datetime, owner_id: str,
        lease_token: UUID, lease_expires_at: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> tuple[ExternalOperationRecord, ExternalOperationLease]:
        ...

    def transition_operation(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_lease_token: UUID, expected_fencing_version: int,
        target: ExternalOperationStatus, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...

    def release_expired_claimed_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, proof: ClaimNotStartedProof,
        now: datetime, audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...

    def expire_running_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...

    def mark_operation_needs_review(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...

    def reconcile_unknown(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, target: ExternalOperationStatus,
        evidence: VerifiedExternalOperationEvidence, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        ...


@runtime_checkable
@runtime_checkable
class ReminderDispatchSourceCapability(Protocol):
    """Fenced source eligibility and success-only schedule projection."""

    def get_due_snapshot(
        self, *, user_id: int, source_kind: ReminderSourceKind,
        source_id: str, privacy_version: str, now: datetime
    ) -> ReminderDispatchSourceSnapshot | None:
        ...

    def get_dispatch_snapshot(
        self, occurrence_id: UUID, *, privacy_version: str, now: datetime
    ) -> ReminderDispatchSourceSnapshot | None:
        ...

    def advance_after_success(self, occurrence_id: UUID, *, now: datetime) -> bool:
        ...


class ReminderOccurrenceCapability(ReminderOccurrenceRepository, Protocol):
    """Occurrence projection capability; its first lock is the user fence."""

    def assert_reminder_fence_locked(self, user_id: int) -> None:
        ...

    def lock_occurrence(self, occurrence_id: UUID) -> ReminderOccurrence:
        ...

    def purge_after_blocked_dispatch(self, occurrence_id: UUID) -> bool:
        """Erase a blocked user's occurrence after its provider operation is terminal."""
        ...


@runtime_checkable
class AuthorizationFenceCapability(Protocol):
    """Per-user fence access scoped to the caller-owned transaction.

    Implementations must fail closed when a fence row is absent. The caller must
    acquire this fence before any domain lock, then perform the expected-version
    transition in the same transaction. No raw connection or general user-data
    mutation surface is exposed here.
    """

    def lock_authorization_fence(self, user_id: int) -> UserAuthorizationFenceRecord:
        """Lock and return the existing fence row; never create an unblocked row."""
        ...

    def read_authorization_fence_snapshot(
        self, user_id: int
    ) -> AuthorizationFenceSnapshot:
        """Read the fence version/state within the current transaction."""
        ...

    def transition_authorization_fence(
        self, transition: AuthorizationFenceTransition
    ) -> UserAuthorizationFenceRecord:
        """Apply an expected-version transition; stale versions must fail closed."""
        ...


@dataclass(frozen=True, slots=True)
class UserPrivacyAcceptance:
    """Existing explicit privacy-consent receipt read inside a user-data UoW."""

    user_id: int
    accepted_at: datetime
    version: str

    def __post_init__(self) -> None:
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("privacy acceptance user_id must be positive")
        if (
            not isinstance(self.accepted_at, datetime)
            or self.accepted_at.tzinfo is None
            or self.accepted_at.utcoffset() is None
        ):
            raise ValueError("privacy acceptance timestamp must be timezone-aware")
        if not isinstance(self.version, str) or not self.version or len(self.version) > 128:
            raise ValueError("privacy acceptance version must be bounded and non-empty")


@dataclass(frozen=True, slots=True)
class UserTaskSnapshot:
    """Immutable active-plan task returned only under current privacy consent."""

    task_id: str
    title: str
    due_at: str
    status: str
    completed_at: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class DiagnosticProfileSnapshot:
    """Immutable completed diagnostic profile read under current privacy consent."""

    user_id: int
    income_kopecks: int
    essential_expenses_kopecks: int
    discretionary_expenses_kopecks: int
    debt_payment_kopecks: int
    savings_kopecks: int
    has_overdue: bool
    tracks_expenses: bool
    has_budget: bool
    impulse_spending: bool
    income_stability: str
    current_step: str


@dataclass(frozen=True, slots=True)
class DiagnosticProgressRecord:
    """Raw versioned diagnostic progress payload read under current privacy consent."""

    user_id: int
    answers_json: str
    current_step: str


@dataclass(frozen=True, slots=True)
class FinancialHistorySnapshot:
    """Immutable financial-history row returned only under current privacy consent."""

    recorded_at: str
    income_kopecks: int
    balance_kopecks: int
    debt_ratio: str | None
    reserve_months: str | None
    risk_level: str


@dataclass(frozen=True, slots=True)
class DiagnosticFinalizationCommand:
    """Validated immutable input for one atomic diagnostic/profile/plan commit."""

    user_id: int
    privacy_version: str
    answers_json: str
    balance_kopecks: int
    debt_ratio: str | None
    reserve_months: str | None
    risk_level: str
    task_titles: tuple[str, ...]
    due_days: tuple[int, ...]
    now: datetime
    plan_id: str
    snapshot_id: str
    expected_subscription_plan: str | None = None

    def __post_init__(self) -> None:
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("diagnostic finalization user_id must be positive")
        if not isinstance(self.privacy_version, str) or not self.privacy_version or len(self.privacy_version) > 128:
            raise ValueError("diagnostic finalization privacy version must be bounded")
        if not isinstance(self.answers_json, str) or not self.answers_json or len(self.answers_json) > 65536:
            raise ValueError("diagnostic finalization answers must be bounded JSON")
        if type(self.balance_kopecks) is not int or self.balance_kopecks < -9_000_000_000_000_000_000 or self.balance_kopecks > 9_000_000_000_000_000_000:
            raise ValueError("diagnostic finalization balance is outside the supported range")
        if not isinstance(self.risk_level, str) or not self.risk_level or len(self.risk_level) > 64:
            raise ValueError("diagnostic finalization risk level must be bounded")
        if self.expected_subscription_plan not in {None, "helper", "premium"}:
            raise ValueError("diagnostic finalization subscription plan is invalid")
        if not isinstance(self.task_titles, tuple) or not self.task_titles or len(self.task_titles) > 100:
            raise ValueError("diagnostic finalization requires a bounded non-empty task tuple")
        if any(not isinstance(title, str) or not title.strip() or len(title.strip()) > 500 for title in self.task_titles):
            raise ValueError("diagnostic finalization task titles must be bounded and non-empty")
        if not isinstance(self.due_days, tuple) or len(self.due_days) != len(self.task_titles):
            raise ValueError("diagnostic finalization due days must match task titles")
        if any(type(day) is not int or not 1 <= day <= 90 for day in self.due_days):
            raise ValueError("diagnostic finalization due days must be between 1 and 90")
        if not isinstance(self.now, datetime) or self.now.tzinfo is None or self.now.utcoffset() is None:
            raise ValueError("diagnostic finalization timestamp must be timezone-aware")
        for value in (self.plan_id, self.snapshot_id):
            if not isinstance(value, str) or len(value) != 32 or any(ch not in "0123456789abcdef" for ch in value):
                raise ValueError("diagnostic finalization identifiers must be lowercase UUID hex")


@runtime_checkable
class UserDataDiagnosticFinalizationCapability(Protocol):
    """Atomic finalization of diagnostic profile, snapshot, tasks and plan."""

    def finalize_diagnostic(
        self, *, command: DiagnosticFinalizationCommand
    ) -> bool:
        """Return False for an exact idempotent retry; reject all unsafe mismatches."""
        ...

@runtime_checkable
class UserDataFinancialHistoryCapability(Protocol):
    def get_snapshots(
        self, *, user_id: int, privacy_version: str, limit: int
    ) -> tuple[FinancialHistorySnapshot, ...] | None:
        """Read a bounded history only after the same-user fence and consent checks."""
        ...


@runtime_checkable
class UserDataDiagnosticProgressCapability(Protocol):
    def save_progress_record(
        self, *, user_id: int, answers_json: str, current_step: str,
        privacy_version: str
    ) -> bool:
        """Save unfinished diagnostic progress only under current privacy consent."""
        ...

    def get_progress_record(
        self, *, user_id: int, privacy_version: str
    ) -> DiagnosticProgressRecord | None:
        """Read unfinished diagnostic progress only under current privacy consent."""
        ...

    def get_completed_profile(
        self, *, user_id: int, privacy_version: str
    ) -> DiagnosticProfileSnapshot | None:
        """Read a completed diagnostic profile only under current privacy consent."""
        ...

    def delete_progress_record(self, *, user_id: int) -> bool:
        """Delete unfinished progress; deletion remains allowed after consent revocation."""
        ...


@dataclass(frozen=True, slots=True)
class PlanHistorySnapshot:
    """Immutable prior-plan summary with its linked diagnostic and revision facts."""

    plan_id: str
    created_at: str
    total: int
    completed: int
    first_due_at: str
    last_due_at: str
    next_revision_source: str | None
    revised_at: str | None
    previous_open_count: int | None
    previous_done_count: int | None
    new_task_count: int | None
    diagnostic_recorded_at: str | None
    diagnostic_snapshot_id: str | None
    diagnostic_income_kopecks: int | None
    diagnostic_balance_kopecks: int | None
    diagnostic_debt_ratio: float | None
    diagnostic_reserve_months: float | None
    diagnostic_risk_level: str | None


@dataclass(frozen=True, slots=True)
class ArchivedTaskSnapshot:
    """Immutable unfinished archived task available for explicit carry-forward."""

    task_id: str
    plan_id: str
    title: str
    due_at: str
    created_at: str
    schedule_locked: bool


@dataclass(frozen=True, slots=True)
class TaskReminderDeliverySnapshot:
    """Minimal task content fetched only after current consent and paid access are verified."""

    task_id: str
    title: str
    due_at: str


@dataclass(frozen=True, slots=True)
class TaskScheduleEventSnapshot:
    """Immutable schedule-change event for one user-owned task."""

    old_due_at: str
    new_due_at: str
    source: str
    created_at: str


@dataclass(frozen=True, slots=True)
class TaskScheduleHistorySnapshot:
    """Immutable task and chronological schedule history returned under paid access."""

    task_id: str
    title: str
    status: str
    due_at: str
    events: tuple[TaskScheduleEventSnapshot, ...]


@dataclass(frozen=True, slots=True)
class PaidFollowupProgressSnapshot:
    """One consistent, authorized projection for the paid /progress command."""

    plan: str
    done: int
    total: int
    completed_on_time: int
    completed_late: int
    open_overdue: int
    average_late_days: float
    repeated_tasks: tuple[tuple[str, str, int], ...]
    financial_snapshots: tuple[
        tuple[str, int | None, int, float | None, float | None, str], ...
    ]


@dataclass(frozen=True, slots=True)
class PaidFollowupTaskCompletionResult:
    """Atomic result of completing one paid-plan task and adapting its calendar."""

    task_title: str | None
    done: int
    total: int
    adjusted_count: int


@runtime_checkable
class UserDataPaidFollowupCapability(Protocol):
    """Atomic consent, entitlement and paid task operations inside one user UoW."""

    def authorize_paid_followup_delivery(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> bool:
        """Recheck current consent, open fence and paid entitlement immediately before delivery."""
        ...

    def get_task_reminder_delivery_snapshot(
        self, *, user_id: int, task_id: str, privacy_version: str, now: datetime
    ) -> TaskReminderDeliverySnapshot | None:
        """Fetch task title/date only for a currently due, consented paid reminder."""
        ...

    def get_progress_snapshot(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> PaidFollowupProgressSnapshot | None:
        """Return None unless the fence, current consent and paid entitlement allow access."""
        ...

    def rebalance_overdue_tasks(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> int | None:
        """Adapt the active plan only while current consent and paid entitlement are valid."""
        ...


    def get_archived_open_tasks(
        self, *, user_id: int, privacy_version: str, now: datetime, limit: int
    ) -> tuple[ArchivedTaskSnapshot, ...] | None:
        """List only uncarried archived tasks under current consent and paid entitlement."""
        ...

    def get_plan_calendar(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> tuple[UserTaskSnapshot, ...] | None:
        """Read the active calendar under current consent and paid entitlement."""
        ...

    def get_plan_history(
        self, *, user_id: int, privacy_version: str, now: datetime, limit: int
    ) -> tuple[PlanHistorySnapshot, ...] | None:
        """Read prior plan and linked diagnostic summaries under current paid access."""
        ...

    def get_task_schedule_history(
        self, *, user_id: int, task_id: str, privacy_version: str, now: datetime
    ) -> TaskScheduleHistorySnapshot | None:
        """Read an owned task and its schedule events under current consent and paid access."""
        ...

    def complete_task_and_rebalance(
        self, *, user_id: int, task_id: str, privacy_version: str, now: datetime
    ) -> PaidFollowupTaskCompletionResult | None:
        """Complete an owned open task and adapt overdue tasks atomically; None means no access."""
        ...

    def reschedule_task(
        self, *, user_id: int, task_id: str, days_from_today: int,
        privacy_version: str, now: datetime
    ) -> bool | None:
        """Reschedule an owned open task atomically; None means no access."""
        ...


    def carry_forward_archived_task(
        self, *, user_id: int, task_id: str, days_from_today: int,
        privacy_version: str, now: datetime
    ) -> str | None:
        """Copy an owned archived task into the active plan atomically."""
        ...


@runtime_checkable
class UserDataPrivacyConsentCapability(Protocol):
    """Narrow privacy-consent surface; every access requires the same user's fence."""

    def get_privacy_acceptance(self, *, user_id: int) -> UserPrivacyAcceptance | None:
        ...

    def get_active_tasks(
        self, *, user_id: int, privacy_version: str
    ) -> tuple[UserTaskSnapshot, ...] | None:
        """Read only this user's active tasks under current consent and open fence."""
        ...


    def authorize_sensitive_data_delivery(
        self, *, user_id: int, privacy_version: str
    ) -> bool:
        """Recheck current consent and open authorization fence immediately before delivery."""
        ...


class AccountCloseCancellationOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    ALREADY_DISABLED = "already_disabled"
    NO_ACTIVE_SUBSCRIPTION = "no_active_subscription"


@dataclass(frozen=True, slots=True)
class AccountCloseCancellationReceipt:
    """Typed terminal result required before local account-close finalization."""

    user_id: int
    outcome: AccountCloseCancellationOutcome
    verified_at: datetime
    initial_charge_id: str | None = None

    def __post_init__(self) -> None:
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("account-close cancellation user_id must be positive")
        if not isinstance(self.outcome, AccountCloseCancellationOutcome):
            raise TypeError("outcome must be an AccountCloseCancellationOutcome")
        if (
            not isinstance(self.verified_at, datetime)
            or self.verified_at.tzinfo is None
            or self.verified_at.utcoffset() is None
        ):
            raise ValueError("cancellation receipt timestamp must be timezone-aware")
        if self.outcome is AccountCloseCancellationOutcome.NO_ACTIVE_SUBSCRIPTION:
            if self.initial_charge_id is not None:
                raise ValueError("no-subscription receipt cannot contain a charge identity")
        elif (
            not isinstance(self.initial_charge_id, str)
            or not self.initial_charge_id
            or self.initial_charge_id != self.initial_charge_id.strip()
            or len(self.initial_charge_id) > 512
        ):
            raise ValueError("cancellation receipt requires an exact bounded charge identity")


@runtime_checkable
class UserDataLifecycleCapability(Protocol):
    """Atomic privacy revoke/account-close mutations inside the caller-owned UoW."""

    def accept_privacy_consent_for_user(
        self, *, user_id: int, version: str, now: datetime
    ) -> None:
        """Persist explicit consent and restore dispatch in the same transaction."""
        ...

    def revoke_privacy_consent_for_user(
        self, *, user_id: int, now: datetime
    ) -> None:
        """Create a blocked legacy fence if absent, revoke consent and erase data."""
        ...

    def begin_account_close_for_user(
        self, *, user_id: int, now: datetime
    ) -> UserAuthorizationFenceRecord:
        """Persist ACCOUNT_CLOSE before any external cancellation call."""
        ...

    def revoke_privacy_consent(
        self, *, transition: AuthorizationFenceTransition
    ) -> None:
        """Block the fence and erase revocable product data in this transaction."""
        ...

    def close_account(
        self, *, transition: AuthorizationFenceTransition,
        cancellation: AccountCloseCancellationReceipt, now: datetime
    ) -> None:
        """Block the fence, erase account data and close local entitlement atomically."""
        ...


@runtime_checkable
class ComposedUnitOfWork(Protocol):
    """Base transaction context; implementation owns one connection and one commit."""

    purpose: TransactionPurpose


@runtime_checkable
class UserDataComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    """Purpose-bound user-data transaction; no payment/provider capabilities."""

    authorization_fence: AuthorizationFenceCapability
    privacy_consent: UserDataPrivacyConsentCapability
    lifecycle: UserDataLifecycleCapability
    paid_followup: UserDataPaidFollowupCapability
    ai_consent: UserDataAIConsentCapability
    diagnostic_progress: UserDataDiagnosticProgressCapability
    reminder_settings: UserDataReminderSettingsCapability
    expense_breakdowns: UserDataExpenseBreakdownCapability
    financial_history: UserDataFinancialHistoryCapability
    diagnostic_finalization: UserDataDiagnosticFinalizationCapability


@runtime_checkable
class ReminderDispatchComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    """Fence-first reminder dispatch transaction; no payment or product context."""

    authorization_fence: AuthorizationFenceCapability
    occurrences: ReminderOccurrenceCapability
    external_operations: ReminderExternalOperationCapability
    source: ReminderDispatchSourceCapability


@runtime_checkable
class PaymentComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    """Payment-only composition: Payment and ExternalOperation share one UoW."""

    payment: PaymentTransactionCapability
    payment_intents: PaymentIntentCapability
    external_operations: PaymentExternalOperationCapability
    settlement: PaymentSettlementCapability | None



@runtime_checkable
class SubscriptionCancellationComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    """Purpose-bound UoW for cancellation; fence and payment lock precede all writes."""

    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    external_operations: PaymentExternalOperationCapability
    subscription_cancellation: SubscriptionCancellationCapability
    subscription_updates: SubscriptionUpdateApplicationCapability


@runtime_checkable
class PaymentRecoveryComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    """Recovery-only UoW; fence and payment locks precede exact recovery reads."""

    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    recovery: PaymentRecoveryCapability


@runtime_checkable
class PaymentRefundComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    """Refund-only composition; no checkout, settlement or general payment writes."""

    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    external_operations: PaymentExternalOperationCapability
    refund: PaymentRefundCapability


@runtime_checkable
class PaymentInboxComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    """T1 write transaction with only the durable Telegram event inbox capability."""

    payment_events: PaymentEventCapability


@runtime_checkable
class FencedPaymentComposedUnitOfWork(PaymentComposedUnitOfWork, Protocol):
    """Payment UoW with the user fence acquired before payment-domain locks."""

    authorization_fence: AuthorizationFenceCapability


@runtime_checkable
class SubscriptionUpdateInboxComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    subscription_updates: SubscriptionUpdateInboxCapability


@runtime_checkable
class FencedSubscriptionUpdateApplicationComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    subscription_updates: SubscriptionUpdateApplicationCapability


@runtime_checkable
class SubscriptionUpdateRecoveryScanComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    subscription_updates: SubscriptionUpdateRecoveryScanCapability


@runtime_checkable
class ReadinessQueryCapability(Protocol):
    """Read-only readiness projection; no insert/update/delete/DDL methods exist."""

    def get_external_operation_readiness(
        self, context: MigrationContextRef
    ) -> ExternalOperationSchemaReadiness:
        ...


@runtime_checkable
class ReadinessComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    """Read-only transaction surface with no payment or mutation capability."""

    readiness: ReadinessQueryCapability


@runtime_checkable
class UserDataAIConsentCapability(Protocol):
    """AI-only consent fence and quota reservation; independent of payment dispatch."""

    def has_ai_consent(self, *, user_id: int) -> bool:
        ...

    def set_ai_consent(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> None:
        """Record explicit AI consent only while current privacy consent is active."""
        ...

    def revoke_ai_consent(self, *, user_id: int, now: datetime) -> None:
        """Revoke AI consent atomically without blocking non-AI product operations."""
        ...

    def reserve_ai_request(
        self, *, user_id: int, privacy_version: str, now: datetime,
        user_limit: int, global_limit: int, reserve_kopecks: int,
        budget_kopecks: int, period: str
    ) -> str | None:
        """Atomically verify consent/entitlement and reserve quota plus request ledger."""
        ...

    def authorize_ai_dispatch(
        self, *, user_id: int, request_id: str, privacy_version: str, now: datetime
    ) -> bool:
        """Recheck AI/privacy consent and reservation immediately before provider dispatch."""
        ...

    def authorize_ai_answer_delivery(
        self, *, user_id: int, request_id: str, privacy_version: str
    ) -> bool:
        """Recheck consent and settled request immediately before delivering the answer."""
        ...


@dataclass(frozen=True, slots=True)
class UserDataCapabilitySet:
    """Exact capabilities exposed only to the USER_DATA transaction purpose."""

    authorization_fence: AuthorizationFenceCapability
    privacy_consent: UserDataPrivacyConsentCapability
    lifecycle: UserDataLifecycleCapability
    paid_followup: UserDataPaidFollowupCapability
    ai_consent: UserDataAIConsentCapability
    diagnostic_progress: UserDataDiagnosticProgressCapability
    reminder_settings: UserDataReminderSettingsCapability
    expense_breakdowns: UserDataExpenseBreakdownCapability
    financial_history: UserDataFinancialHistoryCapability
    diagnostic_finalization: UserDataDiagnosticFinalizationCapability


@dataclass(frozen=True, slots=True)
class ReminderDispatchCapabilitySet:
    """Exact capabilities exposed only to REMINDER_DISPATCH."""

    authorization_fence: AuthorizationFenceCapability
    occurrences: ReminderOccurrenceCapability
    external_operations: ReminderExternalOperationCapability
    source: ReminderDispatchSourceCapability


@dataclass(frozen=True, slots=True)
class PaymentCapabilitySet:
    """Exact capabilities exposed by a backend for one payment UoW."""

    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    payment_intents: PaymentIntentCapability
    external_operations: PaymentExternalOperationCapability
    settlement: PaymentSettlementCapability | None = None
    subscription_cancellation: SubscriptionCancellationCapability | None = None
    subscription_update_application: SubscriptionUpdateApplicationCapability | None = None


@runtime_checkable
class TransactionBackendSession(Protocol):
    """One private backend session; the physical connection is never exposed.

    A failed begin() must leave no active transaction. A failed commit() has an
    unknown outcome and must never be retried by the manager. rollback() is
    attempted at most once after a successful begin().
    """

    def begin(self, *, read_only: bool) -> None:
        """Begin exactly one transaction with the requested access mode."""
        ...

    def user_data_capabilities(self) -> UserDataCapabilitySet:
        """Return only user-data and authorization-fence capabilities."""
        ...

    def reminder_dispatch_capabilities(self) -> ReminderDispatchCapabilitySet:
        """Return only the fence-first occurrence, ExternalOperation and source capabilities."""
        ...

    def payment_capabilities(
        self, *, purpose: TransactionPurpose
    ) -> PaymentCapabilitySet:
        """Return only the capabilities allowed for this payment purpose."""
        ...

    def payment_recovery_capabilities(
        self,
    ) -> tuple[AuthorizationFenceCapability, PaymentTransactionCapability, PaymentRecoveryCapability]:
        """Return only the fenced recovery capability set for PAYMENT_RECOVERY."""
        ...


    def payment_refund_capabilities(self) -> PaymentRefundCapabilitySet:
        """Return only the dedicated refund capability set for REFUND."""
        ...

    def payment_inbox_capability(self) -> PaymentEventCapability:
        """Return only the durable Telegram inbox receipt capability."""
        ...

    def subscription_update_inbox_capability(self) -> SubscriptionUpdateInboxCapability:
        ...

    def subscription_update_recovery_scan_capability(self) -> SubscriptionUpdateRecoveryScanCapability:
        ...

    def subscription_update_application_capabilities(self) -> tuple[AuthorizationFenceCapability, PaymentTransactionCapability, SubscriptionUpdateApplicationCapability]:
        ...

    def readiness_capability(self) -> ReadinessQueryCapability:
        """Return a strictly read-only readiness projection."""
        ...

    def commit(self) -> None:
        """Commit the active transaction exactly once."""
        ...

    def rollback(self) -> None:
        """Roll back the active transaction; the manager calls this at most once."""
        ...

    def close(self) -> None:
        """Close the session and its private connection."""
        ...


@runtime_checkable
class TransactionBackendSessionFactory(Protocol):
    """Create one private backend session per requested unit of work."""

    def __call__(self) -> TransactionBackendSession:
        ...


@runtime_checkable
class TransactionManager(Protocol):
    """Create one purpose-bound transaction; never expose a raw connection."""

    def user_data_unit_of_work(
        self,
    ) -> AbstractContextManager[UserDataComposedUnitOfWork]:
        """Open a write transaction with user-data and fence capabilities only."""
        ...

    def reminder_dispatch_unit_of_work(
        self,
    ) -> AbstractContextManager[ReminderDispatchComposedUnitOfWork]:
        """Open a write transaction with only reminder-dispatch capabilities."""
        ...

    def payment_unit_of_work(
        self, *, purpose: TransactionPurpose
    ) -> AbstractContextManager[FencedPaymentComposedUnitOfWork]:
        """Accept PREPARE/CLAIM/FINALIZE/RECONCILE only; commit or rollback once."""
        ...

    def payment_refund_unit_of_work(self) -> AbstractContextManager[PaymentRefundComposedUnitOfWork]:
        """Open a narrow, fenced refund transaction, separate from generic payment UoWs."""
        ...

    def subscription_cancellation_unit_of_work(self) -> AbstractContextManager[SubscriptionCancellationComposedUnitOfWork]:
        ...

    def payment_inbox_unit_of_work(
        self,
    ) -> AbstractContextManager[PaymentInboxComposedUnitOfWork]:
        """Open a write transaction exposing only PaymentEventCapability."""
        ...

    def subscription_update_inbox_unit_of_work(self) -> AbstractContextManager[SubscriptionUpdateInboxComposedUnitOfWork]:
        ...

    def subscription_update_application_unit_of_work(self) -> AbstractContextManager[FencedSubscriptionUpdateApplicationComposedUnitOfWork]:
        ...

    def subscription_update_recovery_scan_unit_of_work(
        self,
    ) -> AbstractContextManager[SubscriptionUpdateRecoveryScanComposedUnitOfWork]:
        """Open a read-only, minimal-metadata scan of pending subscription receipts."""
        ...

    def readiness_unit_of_work(
        self,
    ) -> AbstractContextManager[ReadinessComposedUnitOfWork]:
        """Open a read-only transaction with no write-capable capability."""
        ...

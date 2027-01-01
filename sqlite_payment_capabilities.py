"""SQLite payment capabilities for one caller-owned transaction.

This adapter never opens, commits, rolls back, migrates, or closes a connection.
The SQLiteTransactionSession owns that lifecycle. The caller must acquire the
authorization fence before the payment lock; ExternalOperation has no lock API.
"""
from __future__ import annotations

import sqlite3
import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from external_operation import (
    ClaimNotStartedProof,
    _issue_claim_not_started_proof,
    ExternalOperationDomain,
    ExternalOperationIdentity,
    ExternalOperationIdentityConflict,
    ExternalOperationLeaseError,
    ExternalOperationRecord,
    ExternalOperationStatus,
    VerifiedExternalOperationEvidence,
    claim_external_operation,
    expire_running_external_operation,
    finish_external_operation,
    mark_external_operation_running,
    mark_external_operation_needs_review,
    reconcile_external_operation,
    release_expired_claimed_external_operation,
    release_claimed_external_operation_if_not_started,
)
from external_operation_repository import (
    ExternalOperationAuditEvent,
    ExternalOperationLease,
    ExternalOperationPrepareResult,
)
from generation_models import GenerationConflict, GenerationOperationFingerprint
from readiness_contracts import (
    ExternalOperationSchemaReadiness,
    MigrationContextRef,
    SchemaReadinessStatus,
)
from transaction_manager import DefaultTransactionManager
from payment_entitlement_evidence import (
    PaymentEntitlementEvidenceStatus,
    verify_existing_paid_entitlement,
)
from sqlite_transaction_lock_order import SQLiteTransactionLockOrder as _SQLiteLockOrder
from payment_recovery_provider_evidence import resolve_payment_recovery_provider_evidence
from sqlite_user_data_capabilities import (
    SQLiteUserDataLifecycleCapability,
    SQLiteUserDataPrivacyConsentCapability,
    SQLiteUserDataPaidFollowupCapability,
    SQLiteUserDataAIConsentCapability,
    SQLiteUserDataDiagnosticProgressCapability,
    SQLiteUserDataFinancialHistoryCapability,
)
from sqlite_user_data_reminder_capability import SQLiteUserDataReminderSettingsCapability
from sqlite_user_data_expense_capability import SQLiteUserDataExpenseBreakdownCapability
from sqlite_user_data_diagnostic_finalization import SQLiteUserDataDiagnosticFinalizationCapability
from sqlite_transaction_session import SQLiteTransactionSessionFactory
from transaction_uow import (
    PaymentCapabilitySet,
    PaymentRefundCapabilitySet,
    RefundPaymentSnapshot,
    RefundChainCandidate,
    PaymentSettlementResult,
    PaymentSettlementStatus,
    PaymentRecoveryCapability,
    PaymentEventReviewStatus,
    PaymentEventReconciliationStatus,
    TransactionPurpose,
    SubscriptionUpdateReceipt,
    SubscriptionChainCandidate,
    SubscriptionUpdateRecoveryCandidate,
    SubscriptionUpdateRecoveryScanCapability,
    SubscriptionCancellationSnapshot,
    UserDataCapabilitySet,
    ReminderDispatchCapabilitySet,
)
from user_authorization_fence import (
    AuthorizationFenceConflict,
    AuthorizationFenceSnapshot,
    AuthorizationFenceTransition,
    UserAuthorizationFenceRecord,
    AuthorizationFenceReason,
    apply_authorization_fence_transition,
    snapshot_authorization_fence,
)

_PAYMENT_PURPOSES = frozenset({
    TransactionPurpose.PREPARE,
    TransactionPurpose.CLAIM,
    TransactionPurpose.FINALIZE,
    TransactionPurpose.RECONCILE,
    TransactionPurpose.SUBSCRIPTION_CANCELLATION,
})
_REQUIRED_TABLES = (
    "schema_migrations",
    "external_operations",
    "external_operation_identity_aliases",
    "external_operation_audit_events",
    "external_operation_notifications",
    "user_authorization_fences",
)
_REQUIRED_COLUMNS = {
    "schema_migrations": {"migration_key", "checksum", "applied_at", "schema_version"},
    "external_operations": {
        "operation_id", "domain", "operation_type", "provider", "user_id",
        "generation_id", "external_reference_hash", "reference_algorithm_version",
        "reference_key_version", "fingerprint_hash", "fingerprint_schema_version",
        "workflow_id", "status", "attempt_count", "fencing_version", "lease_owner",
        "lease_token", "lease_expires_at", "created_at", "envelope_created_at",
        "updated_at", "completed_at",
    },
    "external_operation_identity_aliases": {
        "domain", "user_id", "provider", "operation_type", "external_reference_hash",
        "reference_algorithm_version", "reference_key_version", "operation_id", "created_at",
    },
    "external_operation_audit_events": {
        "event_id", "operation_id", "domain", "action_code", "prior_status",
        "resulting_status", "actor_ref_hash", "evidence_ref_hash", "created_at",
    },
    "external_operation_notifications": {
        "notification_id", "operation_id", "notification_kind", "recipient_ref_hash",
        "template_key", "created_at", "delivered_at", "delivery_unknown",
    },
    "user_authorization_fences": {
        "user_id", "authorization_version", "dispatch_blocked", "reason", "updated_at",
    },
}
_REQUIRED_INDEXES = (
    "idx_external_operations_status_lease_expires_at_updated_at_operation_id",
    "idx_external_operations_status_updated_at_operation_id",
    "idx_external_operations_domain_status_updated_at_operation_id",
    "idx_external_operations_user_id_domain_created_at",
    "idx_external_operations_workflow_id_where_workflow_id_not_null",
    "idx_external_operations_generation_id_domain_status_where_generation_id_not_null",
    "idx_external_operation_identity_aliases_operation_id",
    "idx_external_operation_audit_events_operation_id_created_at_event_id",
    "idx_external_operation_audit_events_created_at_event_id",
    "idx_external_operation_notifications_delivered_at_delivery_unknown_created_at",
)
_REQUIRED_TRIGGERS = (
    "trg_schema_migrations_immutable_before_update",
    "trg_schema_migrations_immutable_before_delete",
    "trg_external_operation_audit_events_immutable_before_update",
    "trg_external_operation_audit_events_immutable_before_delete",
)


def _require_active_transaction(connection: sqlite3.Connection) -> None:
    if not connection.in_transaction:
        raise RuntimeError("SQLite capability cannot be used outside its owning transaction")


def _dump_dt(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _load_dt(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _row_dict(cursor: sqlite3.Cursor, row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return dict(row)
    return dict(zip((item[0] for item in cursor.description or ()), row))


def _record_from_row(row: dict[str, Any]) -> ExternalOperationRecord:
    from external_operation import ExternalOperationEnvelope

    envelope = ExternalOperationEnvelope(
        operation_id=UUID(row["operation_id"]),
        domain=ExternalOperationDomain(row["domain"]),
        operation_type=row["operation_type"],
        provider=row["provider"],
        fingerprint=GenerationOperationFingerprint(row["fingerprint_hash"]),
        created_at=_load_dt(row["envelope_created_at"]),
        user_id=row["user_id"],
        generation_id=UUID(row["generation_id"]) if row["generation_id"] else None,
        external_reference_hash=row["external_reference_hash"],
        reference_algorithm_version=row["reference_algorithm_version"],
        reference_key_version=row["reference_key_version"],
        fingerprint_schema_version=row["fingerprint_schema_version"],
        workflow_id=UUID(row["workflow_id"]) if row["workflow_id"] else None,
    )
    return ExternalOperationRecord(
        envelope=envelope,
        status=ExternalOperationStatus(row["status"]),
        attempt_count=row["attempt_count"],
        fencing_version=row["fencing_version"],
        created_at=_load_dt(row["created_at"]),
        updated_at=_load_dt(row["updated_at"]),
        lease_owner=row["lease_owner"],
        lease_token=UUID(row["lease_token"]) if row["lease_token"] else None,
        lease_expires_at=_load_dt(row["lease_expires_at"]),
        completed_at=_load_dt(row["completed_at"]),
    )


def _operation_values(record: ExternalOperationRecord) -> tuple[Any, ...]:
    envelope = record.envelope
    return (
        str(envelope.operation_id), envelope.domain.value, envelope.operation_type,
        envelope.provider, envelope.user_id,
        str(envelope.generation_id) if envelope.generation_id else None,
        envelope.external_reference_hash, envelope.reference_algorithm_version,
        envelope.reference_key_version, envelope.fingerprint.value,
        envelope.fingerprint_schema_version,
        str(envelope.workflow_id) if envelope.workflow_id else None,
        record.status.value, record.attempt_count, record.fencing_version,
        record.lease_owner, str(record.lease_token) if record.lease_token else None,
        _dump_dt(record.lease_expires_at) if record.lease_expires_at else None,
        _dump_dt(record.created_at), _dump_dt(envelope.created_at),
        _dump_dt(record.updated_at),
        _dump_dt(record.completed_at) if record.completed_at else None,
    )


_RECURRING_CONSENT_PERIOD_DAYS = 30
_RECURRING_CONSENT_VERSION = "2026-12-29-v1"


def _has_recurring_consent(row, *, now: datetime | None = None) -> bool:
    """Validate retained affirmative consent evidence, never provider state."""
    if row is None:
        return False
    version = row["recurring_consent_version"]
    text_hash = row["recurring_consent_text_hash"]
    accepted_at = row["recurring_consent_accepted_at"]
    action_id = row["recurring_consent_action_id"]
    period_days = row["recurring_consent_period_days"]
    if (
        version != _RECURRING_CONSENT_VERSION
        or not isinstance(text_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", text_hash) is None
        or not isinstance(action_id, str) or not action_id.strip() or len(action_id) > 256
        or type(period_days) is not int or period_days != _RECURRING_CONSENT_PERIOD_DAYS
        or not isinstance(accepted_at, str)
    ):
        return False
    try:
        accepted = datetime.fromisoformat(accepted_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    if accepted.tzinfo is None or accepted.utcoffset() is None:
        return False
    return now is None or accepted.astimezone(timezone.utc) <= now.astimezone(timezone.utc)


class SQLiteAuthorizationFenceCapability:
    def __init__(self, connection: sqlite3.Connection, order: _SQLiteLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _read(self, user_id: int) -> UserAuthorizationFenceRecord:
        _require_active_transaction(self._connection)
        cursor = self._connection.execute(
            "SELECT user_id,authorization_version,dispatch_blocked,reason,updated_at "
            "FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            raise AuthorizationFenceConflict("authorization fence is missing; dispatch is blocked")
        return UserAuthorizationFenceRecord(
            user_id=row["user_id"],
            authorization_version=row["authorization_version"],
            dispatch_blocked=bool(row["dispatch_blocked"]),
            reason=AuthorizationFenceReason(row["reason"]) if row["reason"] else None,
            updated_at=_load_dt(row["updated_at"]),
        )

    def lock_authorization_fence(self, user_id: int) -> UserAuthorizationFenceRecord:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.payment_user_id is not None:
            raise RuntimeError("authorization fence must be acquired before payment scope")
        if self._order.fence_user_id not in (None, user_id):
            raise RuntimeError("one transaction cannot lock authorization fences for multiple users")
        record = self._read(user_id)
        self._order.fence_user_id = user_id
        self._order.fence_dispatch_blocked = record.dispatch_blocked
        return record

    def read_authorization_fence_snapshot(self, user_id: int) -> AuthorizationFenceSnapshot:
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked before reading its snapshot")
        return snapshot_authorization_fence(self._read(user_id))

    def transition_authorization_fence(
        self, transition: AuthorizationFenceTransition
    ) -> UserAuthorizationFenceRecord:
        if self._order.fence_user_id != transition.user_id:
            raise RuntimeError("authorization fence must be locked before transition")
        current = self._read(transition.user_id)
        updated = apply_authorization_fence_transition(current, transition)
        cursor = self._connection.execute(
            "UPDATE user_authorization_fences SET authorization_version=?,dispatch_blocked=?,"
            "reason=?,updated_at=? WHERE user_id=? AND authorization_version=?",
            (
                updated.authorization_version, int(updated.dispatch_blocked),
                updated.reason.value if updated.reason else None,
                _dump_dt(updated.updated_at), updated.user_id, transition.expected_version,
            ),
        )
        if cursor.rowcount != 1:
            raise AuthorizationFenceConflict("authorization fence compare-and-swap failed")
        self._order.fence_dispatch_blocked = updated.dispatch_blocked
        return updated



class SQLitePaymentRecoveryCapability:
    """Exact recovery writes; the caller must lock fence, then payment scope."""

    def __init__(self, connection: sqlite3.Connection, order: _SQLiteLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_locked_user(self, user_id: int) -> None:
        _require_active_transaction(self._connection)
        if self._order.fence_user_id != user_id:
            raise RuntimeError("payment recovery requires the same user's authorization fence first")
        if self._order.fence_dispatch_blocked is not False:
            raise AuthorizationFenceConflict("payment recovery is blocked by the authorization fence")
        if self._order.payment_user_id != user_id:
            raise RuntimeError("payment recovery requires the same user's payment scope after the fence")

    def get_user_id(self, *, charge_id: str) -> int | None:
        _require_active_transaction(self._connection)
        if not isinstance(charge_id, str) or not charge_id or len(charge_id) > 512:
            return None
        # The review row is the authoritative owner for a recovery case.
        # A stale confirmation is never allowed to supply or override ownership.
        row = self._connection.execute(
            "SELECT user_id FROM confirmed_payment_reviews WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if row is None or type(row[0]) is not int or row[0] <= 0:
            return None
        return row[0]

    def _provider_evidence(
        self, *, candidate, user_id: int, bot_identity: str,
        keys: tuple[tuple[str, bytes], ...],
        chain_initial_charge_id: str | None = None,
    ):
        rows = self._connection.execute(
            "SELECT bot_identity,update_id,user_id,payload_digest,digest_algorithm_version,"
            "digest_key_version,state,status,chain_initial_charge_id,sequence_epoch,received_at "
            "FROM telegram_subscription_update_inbox "
            "WHERE bot_identity=? AND user_id=? ORDER BY received_at,update_id LIMIT 1001",
            (bot_identity, user_id),
        ).fetchall()
        # Telegram update_id is unique within one bot. A conflicting
        # duplicate may carry a different user_id, so filtering this lookup
        # by the original user's id would hide a cross-user identity collision.
        conflicts = self._connection.execute(
            "SELECT bot_identity,update_id FROM telegram_subscription_update_conflicts "
            "WHERE bot_identity=? LIMIT 1001",
            (bot_identity,),
        ).fetchall()
        return resolve_payment_recovery_provider_evidence(
            rows, user_id=user_id, bot_identity=bot_identity,
            invoice_payload=candidate["payload"], keys=keys,
            conflict_identities=frozenset((row["bot_identity"], row["update_id"]) for row in conflicts),
            chain_initial_charge_id=chain_initial_charge_id,
            require_chain_identity=(
                chain_initial_charge_id is not None
                and chain_initial_charge_id != candidate["charge_id"]
            ),
            truncated=(len(rows) > 1000 or len(conflicts) > 1000),
        )

    @staticmethod
    def _require_same_recovery_evidence(confirmation, evidence) -> None:
        if evidence.ambiguous or evidence.source != confirmation["evidence_source"]:
            raise ValueError("Payment recovery provider evidence changed or is ambiguous")
        if evidence.source == "provider_receipt":
            if (
                confirmation["provider_bot_identity"] != evidence.bot_identity
                or confirmation["provider_update_id"] != evidence.update_id
                or confirmation["auto_renew"] != (1 if evidence.auto_renew else 0)
            ):
                raise ValueError("Payment recovery provider receipt identity changed")
        elif evidence.source != "operator_attestation":
            raise ValueError("Payment recovery evidence source is unsupported")

    def _candidate(self, charge_id: str):
        return self._connection.execute(
            "SELECT r.charge_id,r.user_id,r.payload,r.currency,r.amount,r.is_recurring,"
            "r.is_first_recurring,r.expires_at,r.reason,r.status AS review_status,"
            "e.status AS event_status,e.user_id AS event_user_id,e.payload AS event_payload,"
            "e.currency AS event_currency,e.amount AS event_amount,"
            "e.is_recurring AS event_is_recurring,e.is_first_recurring AS event_is_first_recurring,"
            "e.expires_at AS event_expires_at,"
            "p.user_id AS payment_user_id,p.payload AS payment_payload,"
            "p.currency AS payment_currency,p.amount AS payment_amount,"
            "p.plan AS payment_plan,p.status AS payment_status,"
            "p.recurring_consent_version AS payment_consent_version,"
            "p.recurring_consent_text_hash AS payment_consent_hash,"
            "p.recurring_consent_accepted_at AS payment_consent_at,"
            "p.recurring_consent_action_id AS payment_consent_action_id,"
            "p.recurring_consent_period_days AS payment_consent_period_days,"
            "i.plan AS intent_plan,i.user_id AS intent_user_id,i.currency AS intent_currency,"
            "i.amount AS intent_amount,i.status AS intent_status,"
            "i.recurring_consent_version AS intent_consent_version,"
            "i.recurring_consent_text_hash AS intent_consent_hash,"
            "i.recurring_consent_accepted_at AS intent_consent_at,"
            "i.recurring_consent_action_id AS intent_consent_action_id,"
            "i.recurring_consent_period_days AS intent_consent_period_days "
            "FROM confirmed_payment_reviews r "
            "LEFT JOIN telegram_payment_events e ON e.charge_id=r.charge_id "
            "LEFT JOIN payments p ON p.charge_id=r.charge_id "
            "LEFT JOIN payment_intents i ON i.payload=r.payload "
            "WHERE r.charge_id=?",
            (charge_id,),
        ).fetchone()

    @staticmethod
    def _intent_has_consent(candidate, now: datetime) -> bool:
        return _has_recurring_consent({
            "recurring_consent_version": candidate["intent_consent_version"],
            "recurring_consent_text_hash": candidate["intent_consent_hash"],
            "recurring_consent_accepted_at": candidate["intent_consent_at"],
            "recurring_consent_action_id": candidate["intent_consent_action_id"],
            "recurring_consent_period_days": candidate["intent_consent_period_days"],
        }, now=now)

    @staticmethod
    def _payment_has_consent(payment, now: datetime) -> bool:
        return _has_recurring_consent(payment, now=now)

    @staticmethod
    def _intent_consent_state(candidate, now: datetime) -> bool | None:
        values = (
            candidate["intent_consent_version"], candidate["intent_consent_hash"],
            candidate["intent_consent_at"], candidate["intent_consent_action_id"],
            candidate["intent_consent_period_days"],
        )
        if all(value is None for value in values):
            return False
        return True if SQLitePaymentRecoveryCapability._intent_has_consent(candidate, now) else None

    @staticmethod
    def _payment_consent_state(payment, now: datetime) -> bool | None:
        values = (
            payment["recurring_consent_version"], payment["recurring_consent_text_hash"],
            payment["recurring_consent_accepted_at"], payment["recurring_consent_action_id"],
            payment["recurring_consent_period_days"],
        )
        if all(value is None for value in values):
            return False
        return True if _has_recurring_consent(payment, now=now) else None

    @staticmethod
    def _first_consent_state(candidate, now: datetime) -> bool | None:
        intent_state = SQLitePaymentRecoveryCapability._intent_consent_state(candidate, now)
        if intent_state is not False:
            return intent_state
        payment = {
            "recurring_consent_version": candidate["payment_consent_version"],
            "recurring_consent_text_hash": candidate["payment_consent_hash"],
            "recurring_consent_accepted_at": candidate["payment_consent_at"],
            "recurring_consent_action_id": candidate["payment_consent_action_id"],
            "recurring_consent_period_days": candidate["payment_consent_period_days"],
        }
        return SQLitePaymentRecoveryCapability._payment_consent_state(payment, now)

    def _first_mode(self, candidate, now: datetime) -> str | None:
        if (
            candidate is None
            or candidate["review_status"] != "needs_review"
            or candidate["currency"] != "XTR"
            or candidate["is_recurring"] != 1
            or candidate["is_first_recurring"] != 1
            or candidate["expires_at"] is None
            or candidate["event_status"] not in {"received", "needs_review"}
            or candidate["event_user_id"] != candidate["user_id"]
            or candidate["event_payload"] != candidate["payload"]
            or candidate["event_currency"] != candidate["currency"]
            or candidate["event_amount"] != candidate["amount"]
            or candidate["event_is_recurring"] != 1
            or candidate["event_is_first_recurring"] != 1
            or candidate["event_expires_at"] != candidate["expires_at"]
            or candidate["intent_plan"] not in {"helper", "premium"}
            or candidate["intent_user_id"] != candidate["user_id"]
            or candidate["intent_currency"] != candidate["currency"]
            or candidate["intent_amount"] != candidate["amount"]
            or self._intent_consent_state(candidate, now) is None
        ):
            return None
        payment_fields = (
            candidate["payment_user_id"], candidate["payment_payload"],
            candidate["payment_currency"], candidate["payment_amount"],
            candidate["payment_plan"], candidate["payment_status"],
        )
        if all(value is None for value in payment_fields):
            return (
                "missing_payment_record"
                if candidate["intent_status"] in {"pending", "checkout", "expired"}
                else None
            )
        exact_paid = (
            candidate["payment_status"] == "paid"
            and candidate["payment_user_id"] == candidate["user_id"]
            and candidate["payment_payload"] == candidate["payload"]
            and candidate["payment_currency"] == candidate["currency"]
            and candidate["payment_amount"] == candidate["amount"]
            and candidate["payment_plan"] == candidate["intent_plan"]
        )
        if exact_paid and candidate["intent_status"] == "paid":
            return "existing_payment_record"
        if exact_paid and candidate["intent_status"] == "failed":
            return "existing_payment_record_failed_intent"
        return None

    def _first_chain_matches(self, candidate) -> bool:
        rows = self._connection.execute(
            "SELECT initial_charge_id,user_id,invoice_payload,plan,currency,amount,"
            "last_charge_id,expires_at,state FROM telegram_subscription_chains "
            "WHERE user_id=? AND invoice_payload=?",
            (candidate["user_id"], candidate["payload"]),
        ).fetchall()
        if not rows:
            return True
        if len(rows) != 1:
            return False
        chain = rows[0]
        return (
            chain["initial_charge_id"] == candidate["charge_id"]
            and chain["user_id"] == candidate["user_id"]
            and chain["invoice_payload"] == candidate["payload"]
            and chain["plan"] == candidate["intent_plan"]
            and chain["currency"] == candidate["currency"]
            and chain["amount"] == candidate["amount"]
            and chain["last_charge_id"] == candidate["charge_id"]
            and chain["expires_at"] == candidate["expires_at"]
            and chain["state"] in {"review_required", "active"}
        )

    def _renewal_state(self, candidate, now: datetime):
        if (
            candidate is None
            or candidate["review_status"] != "needs_review"
            or candidate["currency"] != "XTR"
            or candidate["is_recurring"] != 1
            or candidate["is_first_recurring"] != 0
            or candidate["expires_at"] is None
            or candidate["event_status"] not in {"received", "needs_review"}
            or candidate["event_user_id"] != candidate["user_id"]
            or candidate["event_payload"] != candidate["payload"]
            or candidate["event_currency"] != candidate["currency"]
            or candidate["event_amount"] != candidate["amount"]
            or candidate["event_is_recurring"] != 1
            or candidate["event_is_first_recurring"] != 0
            or candidate["event_expires_at"] != candidate["expires_at"]
            or candidate["payment_status"] != "paid"
            or candidate["payment_user_id"] != candidate["user_id"]
            or candidate["payment_payload"] != candidate["payload"]
            or candidate["payment_currency"] != candidate["currency"]
            or candidate["payment_amount"] != candidate["amount"]
            or candidate["payment_plan"] != candidate["intent_plan"]
            or candidate["intent_plan"] not in {"helper", "premium"}
            or candidate["intent_status"] != "paid"
            or candidate["intent_user_id"] != candidate["user_id"]
            or candidate["intent_currency"] != candidate["currency"]
            or candidate["intent_amount"] != candidate["amount"]
        ):
            return None
        expiry = datetime.fromisoformat(candidate["expires_at"])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= now:
            return None
        current = self._connection.execute(
            "SELECT user_id,plan,status,telegram_charge_id,last_payment_charge_id,"
            "expires_at,auto_renew FROM subscriptions WHERE user_id=?",
            (candidate["user_id"],),
        ).fetchone()
        if (
            current is None or current["status"] != "active"
            or current["plan"] != candidate["intent_plan"]
            or not current["telegram_charge_id"] or not current["last_payment_charge_id"]
        ):
            return None
        latest = self._connection.execute(
            "SELECT charge_id,plan,currency,amount FROM payments "
            "WHERE charge_id=? AND payload=? AND user_id=? AND status='paid'",
            (current["last_payment_charge_id"], candidate["payload"], candidate["user_id"]),
        ).fetchone()
        if (
            latest is None or latest["plan"] != candidate["intent_plan"]
            or latest["currency"] != candidate["currency"]
            or latest["amount"] != candidate["amount"]
        ):
            return None
        original = self._connection.execute(
            "SELECT charge_id,payload,user_id,plan,currency,amount,status,created_at,"
            "recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days "
            "FROM payments WHERE charge_id=? AND payload=? AND user_id=? AND status='paid'",
            (current["telegram_charge_id"], candidate["payload"], candidate["user_id"]),
        ).fetchone()
        if (
            original is None or original["plan"] != candidate["intent_plan"]
            or original["currency"] != candidate["currency"]
            or original["amount"] != candidate["amount"]
        ):
            return None
        chains = self._connection.execute(
            "SELECT initial_charge_id,last_charge_id,state,plan,currency,amount,expires_at,auto_renew "
            "FROM telegram_subscription_chains WHERE user_id=? AND invoice_payload=?",
            (candidate["user_id"], candidate["payload"]),
        ).fetchall()
        if (
            len(chains) > 1
            or (
                chains and (
                    chains[0]["initial_charge_id"] != current["telegram_charge_id"]
                    or chains[0]["last_charge_id"] != current["last_payment_charge_id"]
                    or chains[0]["state"] != "active"
                    or chains[0]["plan"] != candidate["intent_plan"]
                    or chains[0]["currency"] != candidate["currency"]
                    or chains[0]["amount"] != candidate["amount"]
                    or chains[0]["expires_at"] != current["expires_at"]
                    or chains[0]["auto_renew"] != ("enabled" if current["auto_renew"] else "disabled")
                )
            )
            or candidate["charge_id"] in {
                current["telegram_charge_id"], current["last_payment_charge_id"]
            }
        ):
            return None
        current_expiry = datetime.fromisoformat(current["expires_at"])
        if current_expiry.tzinfo is None:
            current_expiry = current_expiry.replace(tzinfo=timezone.utc)
        if expiry <= current_expiry:
            return None
        return current, original, chains

    def prepare_first_payment(
        self, *, charge_id: str, admin_id: int, user_id: int, now: datetime
    ) -> dict | None:
        self._require_locked_user(user_id)
        candidate = self._candidate(charge_id)
        mode = self._first_mode(candidate, now)
        if mode is None or candidate["user_id"] != user_id:
            return None
        existing_confirmation = self._connection.execute(
            "SELECT user_id FROM payment_recovery_confirmations WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if existing_confirmation is not None and existing_confirmation["user_id"] != user_id:
            return None
        expiry = datetime.fromisoformat(candidate["expires_at"])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= now:
            return None
        current = self._connection.execute(
            "SELECT telegram_charge_id,expires_at,auto_renew,status "
            "FROM subscriptions WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if current is not None and current["status"] == "active":
            current_expiry = datetime.fromisoformat(current["expires_at"])
            if current_expiry.tzinfo is None:
                current_expiry = current_expiry.replace(tzinfo=timezone.utc)
            if current["auto_renew"] == 1 or current_expiry > now:
                if not (
                    current["telegram_charge_id"] == charge_id
                    and current["expires_at"] == candidate["expires_at"]
                ):
                    return None
        if not self._first_chain_matches(candidate):
            return None
        stale = _dump_dt(now - timedelta(minutes=10))
        self._connection.execute(
            "UPDATE payment_recovery_confirmations SET status='pending',auto_renew=NULL,evidence_source=NULL,provider_bot_identity=NULL,provider_update_id=NULL "
            "WHERE charge_id=? AND status='processing' AND created_at<=? "
            "AND EXISTS (SELECT 1 FROM confirmed_payment_reviews "
            "WHERE confirmed_payment_reviews.charge_id=? "
            "AND confirmed_payment_reviews.status='needs_review')",
            (charge_id, stale, charge_id),
        )
        created = self._connection.execute(
            "INSERT INTO payment_recovery_confirmations "
            "(charge_id,user_id,admin_id,created_at,status) VALUES (?,?,?,?,'pending') "
            "ON CONFLICT(charge_id) DO UPDATE SET user_id=excluded.user_id,"
            "admin_id=excluded.admin_id,created_at=excluded.created_at,status='pending',"
            "auto_renew=NULL,evidence_source=NULL,provider_bot_identity=NULL,provider_update_id=NULL "
            "WHERE payment_recovery_confirmations.status!='processing'",
            (charge_id, user_id, admin_id, _dump_dt(now)),
        )
        return dict(candidate) | {"recovery_mode": mode} if created.rowcount == 1 else None

    def prepare_renewal_payment(
        self, *, charge_id: str, admin_id: int, user_id: int, now: datetime
    ) -> dict | None:
        self._require_locked_user(user_id)
        candidate = self._candidate(charge_id)
        if candidate is None or candidate["user_id"] != user_id:
            return None
        if self._renewal_state(candidate, now) is None:
            return None
        existing_confirmation = self._connection.execute(
            "SELECT user_id FROM payment_recovery_confirmations WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if existing_confirmation is not None and existing_confirmation["user_id"] != user_id:
            return None
        stale = _dump_dt(now - timedelta(minutes=10))
        self._connection.execute(
            "UPDATE payment_recovery_confirmations SET status='pending',auto_renew=NULL,evidence_source=NULL,provider_bot_identity=NULL,provider_update_id=NULL "
            "WHERE charge_id=? AND status='processing' AND created_at<=? "
            "AND EXISTS (SELECT 1 FROM confirmed_payment_reviews "
            "WHERE confirmed_payment_reviews.charge_id=? "
            "AND confirmed_payment_reviews.status='needs_review')",
            (charge_id, stale, charge_id),
        )
        created = self._connection.execute(
            "INSERT INTO payment_recovery_confirmations "
            "(charge_id,user_id,admin_id,created_at,status) VALUES (?,?,?,?,'pending') "
            "ON CONFLICT(charge_id) DO UPDATE SET user_id=excluded.user_id,"
            "admin_id=excluded.admin_id,created_at=excluded.created_at,status='pending',"
            "auto_renew=NULL,evidence_source=NULL,provider_bot_identity=NULL,provider_update_id=NULL "
            "WHERE payment_recovery_confirmations.status!='processing'",
            (charge_id, user_id, admin_id, _dump_dt(now)),
        )
        return dict(candidate) if created.rowcount == 1 else None

    def claim_confirmation(
        self, *, charge_id: str, admin_id: int, user_id: int,
        auto_renew: bool, bot_identity: str,
        keys: tuple[tuple[str, bytes], ...], now: datetime
    ) -> bool:
        self._require_locked_user(user_id)
        if type(auto_renew) is not bool:
            return False
        row = self._connection.execute(
            "SELECT admin_id,user_id,created_at,status FROM payment_recovery_confirmations "
            "WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if (
            row is None or row["admin_id"] != admin_id or row["user_id"] != user_id
            or row["status"] != "pending"
        ):
            return False
        created_at = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        if not (timedelta(0) <= now - created_at.astimezone(timezone.utc) <= timedelta(minutes=10)):
            return False
        candidate = self._candidate(charge_id)
        first_mode = self._first_mode(candidate, now)
        renewal_state = None if first_mode is not None else self._renewal_state(candidate, now)
        if first_mode is None and renewal_state is None:
            return False
        chain_initial_charge_id = (
            renewal_state[0]["telegram_charge_id"] if renewal_state is not None else charge_id
        )
        evidence = self._provider_evidence(
            candidate=candidate, user_id=user_id, bot_identity=bot_identity,
            keys=keys, chain_initial_charge_id=chain_initial_charge_id,
        )
        if evidence.ambiguous:
            return False
        if evidence.source == "provider_receipt":
            if auto_renew != evidence.auto_renew:
                return False
            effective_auto_renew = evidence.auto_renew
        else:
            effective_auto_renew = auto_renew
        if effective_auto_renew:
            consented = (
                self._first_consent_state(candidate, now) is True
                if first_mode is not None
                else self._payment_consent_state(renewal_state[1], now) is True
            )
            if not consented:
                return False
        updated = self._connection.execute(
            "UPDATE payment_recovery_confirmations SET status='processing',auto_renew=?,created_at=?,"
            "evidence_source=?,provider_bot_identity=?,provider_update_id=? "
            "WHERE charge_id=? AND admin_id=? AND user_id=? AND status='pending' AND created_at=?",
            (1 if effective_auto_renew else 0, _dump_dt(now), evidence.source,
             evidence.bot_identity, evidence.update_id, charge_id, admin_id, user_id, row["created_at"]),
        )
        return updated.rowcount == 1

    def release_confirmation(self, *, charge_id: str, admin_id: int, user_id: int) -> bool:
        self._require_locked_user(user_id)
        updated = self._connection.execute(
            "UPDATE payment_recovery_confirmations SET status='pending',auto_renew=NULL,"
            "evidence_source=NULL,provider_bot_identity=NULL,provider_update_id=NULL "
            "WHERE charge_id=? AND admin_id=? AND user_id=? AND status='processing' "
            "AND EXISTS (SELECT 1 FROM confirmed_payment_reviews "
            "WHERE confirmed_payment_reviews.charge_id=? "
            "AND confirmed_payment_reviews.status='needs_review')",
            (charge_id, admin_id, user_id, charge_id),
        )
        return updated.rowcount == 1

    def _confirmation(self, charge_id: str, admin_id: int, user_id: int):
        return self._connection.execute(
            "SELECT admin_id,user_id,auto_renew,status,evidence_source,"
            "provider_bot_identity,provider_update_id FROM payment_recovery_confirmations "
            "WHERE charge_id=?",
            (charge_id,),
        ).fetchone()

    def _retain_first_payment_consent(self, candidate, charge_id: str, user_id: int, now: datetime) -> bool:
        existing = self._connection.execute(
            "SELECT recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days FROM payments WHERE charge_id=? AND user_id=?",
            (charge_id, user_id),
        ).fetchone()
        expected = (
            candidate["intent_consent_version"], candidate["intent_consent_hash"],
            candidate["intent_consent_at"], candidate["intent_consent_action_id"],
            candidate["intent_consent_period_days"],
        )
        if existing is None:
            return False
        actual = tuple(existing)
        if all(value is None for value in expected):
            if all(value is None for value in actual):
                return True
            return self._payment_consent_state(existing, now) is True
        if not self._intent_has_consent(candidate, now):
            return False
        if all(value is None for value in actual):
            updated = self._connection.execute(
                "UPDATE payments SET recurring_consent_version=?,recurring_consent_text_hash=?,"
                "recurring_consent_accepted_at=?,recurring_consent_action_id=?,"
                "recurring_consent_period_days=? WHERE charge_id=? AND user_id=? "
                "AND recurring_consent_version IS NULL AND recurring_consent_text_hash IS NULL "
                "AND recurring_consent_accepted_at IS NULL AND recurring_consent_action_id IS NULL "
                "AND recurring_consent_period_days IS NULL",
                (*expected, charge_id, user_id),
            )
            return updated.rowcount == 1
        return actual == expected

    def recover_first_payment(
        self, *, charge_id: str, admin_id: int, user_id: int,
        bot_identity: str, keys: tuple[tuple[str, bytes], ...], now: datetime
    ) -> bool:
        self._require_locked_user(user_id)
        confirmation = self._confirmation(charge_id, admin_id, user_id)
        if (
            confirmation is None or confirmation["admin_id"] != admin_id
            or confirmation["user_id"] != user_id or confirmation["status"] != "processing"
            or confirmation["auto_renew"] not in (0, 1)
        ):
            raise ValueError("Payment recovery was not confirmed by this administrator")
        candidate = self._candidate(charge_id)
        mode = self._first_mode(candidate, now)
        if mode is None or candidate["user_id"] != user_id:
            raise ValueError("Payment review evidence is missing or inconsistent")
        evidence = self._provider_evidence(
            candidate=candidate, user_id=user_id, bot_identity=bot_identity,
            keys=keys, chain_initial_charge_id=charge_id,
        )
        self._require_same_recovery_evidence(confirmation, evidence)
        if not self._first_chain_matches(candidate):
            raise ValueError("Payment recovery chain identity is inconsistent")
        if confirmation["auto_renew"] == 1 and self._first_consent_state(candidate, now) is not True:
            return False
        expiry = datetime.fromisoformat(candidate["expires_at"])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= now:
            return False
        current = self._connection.execute(
            "SELECT telegram_charge_id,expires_at,auto_renew,status FROM subscriptions WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if current is not None and current["status"] == "active":
            current_expiry = datetime.fromisoformat(current["expires_at"])
            if current_expiry.tzinfo is None:
                current_expiry = current_expiry.replace(tzinfo=timezone.utc)
            if (current["auto_renew"] == 1 or current_expiry > now) and not (
                current["telegram_charge_id"] == charge_id
                and current["expires_at"] == candidate["expires_at"]
            ):
                return False
        now_text = _dump_dt(now)
        if mode == "missing_payment_record":
            conflict = self._connection.execute(
                "SELECT charge_id FROM payments WHERE user_id=? AND payload=? LIMIT 1",
                (user_id, candidate["payload"]),
            ).fetchone()
            if conflict is not None:
                return False
            inserted = self._connection.execute(
                "INSERT INTO payments "
                "(charge_id,payload,user_id,plan,currency,amount,created_at,"
                "recurring_consent_version,recurring_consent_text_hash,"
                "recurring_consent_accepted_at,recurring_consent_action_id,"
                "recurring_consent_period_days) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    charge_id,candidate["payload"],user_id,candidate["intent_plan"],
                    candidate["currency"],candidate["amount"],now_text,
                    candidate["intent_consent_version"],candidate["intent_consent_hash"],
                    candidate["intent_consent_at"],candidate["intent_consent_action_id"],
                    candidate["intent_consent_period_days"],
                ),
            )
            if inserted.rowcount != 1:
                return False
            intent_update = self._connection.execute(
                "UPDATE payment_intents SET status='paid' WHERE payload=? AND user_id=? "
                "AND status IN ('pending','checkout','expired')",
                (candidate["payload"], user_id),
            )
            if intent_update.rowcount != 1:
                raise ValueError("payment intent changed before recovery commit")
        elif mode == "existing_payment_record_failed_intent":
            # Validate/retain consent before changing the intent. A False return
            # from this method commits the UoW, so no earlier write may precede it.
            if not self._retain_first_payment_consent(candidate, charge_id, user_id, now):
                return False
            intent_update = self._connection.execute(
                "UPDATE payment_intents SET status='paid' WHERE payload=? AND user_id=? "
                "AND plan=? AND currency=? AND amount=? AND status='failed'",
                (candidate["payload"],user_id,candidate["intent_plan"],candidate["currency"],candidate["amount"]),
            )
            if intent_update.rowcount != 1:
                raise ValueError("failed payment intent changed before recovery commit")
        elif mode == "existing_payment_record":
            if not self._retain_first_payment_consent(candidate, charge_id, user_id, now):
                return False

        auto_renew = confirmation["auto_renew"]
        subscription = self._connection.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,"
            "last_payment_charge_id,updated_at) VALUES (?,?, 'active',?,?,?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET plan=excluded.plan,status='active',"
            "starts_at=excluded.starts_at,expires_at=excluded.expires_at,"
            "telegram_charge_id=excluded.telegram_charge_id,auto_renew=excluded.auto_renew,"
            "last_payment_charge_id=excluded.last_payment_charge_id,updated_at=excluded.updated_at",
            (user_id,candidate["intent_plan"],now_text,candidate["expires_at"],charge_id,auto_renew,charge_id,now_text),
        )
        if subscription.rowcount != 1:
            raise ValueError("recovered entitlement was not written")
        chain = self._connection.execute(
            "UPDATE telegram_subscription_chains SET last_charge_id=?,expires_at=?,auto_renew=?,"
            "state='active',review_reason=NULL,updated_at=? "
            "WHERE initial_charge_id=? AND user_id=? AND invoice_payload=?",
            (charge_id,candidate["expires_at"],"enabled" if auto_renew else "disabled",
             now_text,charge_id,user_id,candidate["payload"]),
        )
        if chain.rowcount == 0:
            inserted = self._connection.execute(
                "INSERT INTO telegram_subscription_chains "
                "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
                "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,'active',?,?)",
                (charge_id,user_id,candidate["payload"],candidate["intent_plan"],
                 candidate["currency"],candidate["amount"],charge_id,now_text,
                 candidate["expires_at"],"enabled" if auto_renew else "disabled",now_text,now_text),
            )
            if inserted.rowcount != 1:
                raise ValueError("recovered subscription chain was not created")
        self._finish_recovery_records(charge_id, admin_id, now_text)
        return True

    def recover_renewal_payment(
        self, *, charge_id: str, admin_id: int, user_id: int,
        bot_identity: str, keys: tuple[tuple[str, bytes], ...], now: datetime
    ) -> bool:
        self._require_locked_user(user_id)
        confirmation = self._confirmation(charge_id, admin_id, user_id)
        if (
            confirmation is None or confirmation["admin_id"] != admin_id
            or confirmation["user_id"] != user_id or confirmation["status"] != "processing"
            or confirmation["auto_renew"] not in (0, 1)
        ):
            raise ValueError("Renewal recovery was not confirmed by this administrator")
        candidate = self._candidate(charge_id)
        state = self._renewal_state(candidate, now)
        if state is None or candidate["user_id"] != user_id:
            raise ValueError("Renewal payment evidence is missing or inconsistent")
        current, original, chain_rows = state
        evidence = self._provider_evidence(
            candidate=candidate, user_id=user_id, bot_identity=bot_identity,
            keys=keys, chain_initial_charge_id=current["telegram_charge_id"],
        )
        self._require_same_recovery_evidence(confirmation, evidence)
        auto_renew = confirmation["auto_renew"]
        if auto_renew == 1 and self._payment_consent_state(original, now) is not True:
            return False
        now_text = _dump_dt(now)
        updated = self._connection.execute(
            "UPDATE subscriptions SET expires_at=?,last_payment_charge_id=?,auto_renew=?,updated_at=? "
            "WHERE user_id=? AND status='active' AND telegram_charge_id=? AND expires_at=?",
            (candidate["expires_at"],charge_id,auto_renew,now_text,user_id,
             current["telegram_charge_id"],current["expires_at"]),
        )
        if updated.rowcount != 1:
            raise ValueError("subscription changed before renewal recovery")
        chain_update = self._connection.execute(
            "UPDATE telegram_subscription_chains SET last_charge_id=?,expires_at=?,auto_renew=?,"
            "state='active',review_reason=NULL,updated_at=? "
            "WHERE initial_charge_id=? AND user_id=? AND invoice_payload=?",
            (charge_id,candidate["expires_at"],"enabled" if auto_renew else "disabled",
             now_text,current["telegram_charge_id"],user_id,candidate["payload"]),
        )
        if chain_update.rowcount == 0:
            if chain_rows:
                raise ValueError("subscription chain changed before renewal recovery")
            inserted = self._connection.execute(
                "INSERT INTO telegram_subscription_chains "
                "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
                "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,'active',?,?)",
                (current["telegram_charge_id"],user_id,candidate["payload"],candidate["intent_plan"],
                 candidate["currency"],candidate["amount"],charge_id,original["created_at"],
                 candidate["expires_at"],"enabled" if auto_renew else "disabled",now_text,now_text),
            )
            if inserted.rowcount != 1:
                raise ValueError("renewed subscription chain was not created")
        self._finish_recovery_records(charge_id, admin_id, now_text)
        return True

    def _finish_recovery_records(self, charge_id: str, admin_id: int, now_text: str) -> None:
        review = self._connection.execute(
            "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
            "WHERE charge_id=? AND status='needs_review'",
            (now_text, charge_id),
        )
        event = self._connection.execute(
            "UPDATE telegram_payment_events SET status='processed',failure_reason=NULL,processed_at=? "
            "WHERE charge_id=? AND status IN ('received','needs_review')",
            (now_text, charge_id),
        )
        confirmation = self._connection.execute(
            "DELETE FROM payment_recovery_confirmations WHERE charge_id=? AND admin_id=? "
            "AND status='processing'",
            (charge_id, admin_id),
        )
        if review.rowcount != 1 or event.rowcount != 1 or confirmation.rowcount != 1:
            raise ValueError("payment recovery records changed before commit")


class SQLitePaymentTransactionCapability:
    def __init__(self, connection: sqlite3.Connection, order: _SQLiteLockOrder) -> None:
        self._connection = connection
        self._order = order

    def lock_payment_scope(self, user_id: int) -> None:
        _require_active_transaction(self._connection)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("lock the same user's authorization fence before payment scope")
        if self._order.payment_user_id not in (None, user_id):
            raise RuntimeError("one transaction cannot lock payment scopes for multiple users")
        # ponytail: BEGIN IMMEDIATE serializes SQLite writers globally; a per-user
        # lock table adds no safety here. Revisit if this backend gains row locks.
        self._order.payment_user_id = user_id


class SQLitePaymentRefundCapability:
    """Refund ledger and legacy side effects inside the caller-owned refund UoW."""

    def __init__(self, connection: sqlite3.Connection, order: _SQLiteLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_payment_lock(self, user_id: int) -> None:
        _require_active_transaction(self._connection)
        if self._order.fence_user_id != user_id:
            raise RuntimeError("AuthorizationFenceCapability must lock this user first")
        if self._order.payment_user_id != user_id:
            raise RuntimeError("PaymentTransactionCapability must lock this user first")

    @staticmethod
    def _validate_snapshot(snapshot: RefundPaymentSnapshot) -> None:
        if not isinstance(snapshot, RefundPaymentSnapshot):
            raise TypeError("snapshot must be a RefundPaymentSnapshot")
        if type(snapshot.user_id) is not int or snapshot.user_id <= 0:
            raise ValueError("refund snapshot user_id must be positive")
        if not isinstance(snapshot.charge_id, str) or not snapshot.charge_id or len(snapshot.charge_id) > 512:
            raise ValueError("refund snapshot charge_id must be bounded and non-empty")

    def record_orphan_star_payment_for_refund(
        self, *, charge_id: str, user_id: int, payload: str, amount: int,
        now: datetime,
    ) -> bool:
        if (
            not isinstance(charge_id, str) or not charge_id or len(charge_id) > 512
            or not isinstance(payload, str) or not payload or len(payload) > 512
            or type(user_id) is not int or user_id <= 0
            or type(amount) is not int or amount <= 0
        ):
            raise ValueError("Invalid orphan Stars payment identity")
        self._require_payment_lock(user_id)
        if self._order.fence_dispatch_blocked is not False:
            raise AuthorizationFenceConflict(
                "orphan Stars refund marker is blocked by the authorization fence"
            )
        now_text = _dump_dt(now)
        cursor = self._connection.execute(
            "SELECT user_id,payload,currency,amount FROM payments WHERE charge_id=?",
            (charge_id,),
        )
        existing = _row_dict(cursor, cursor.fetchone())
        if existing is not None:
            if (
                existing["user_id"] != user_id
                or existing["payload"] != payload
                or existing["currency"] != "XTR"
                or existing["amount"] != amount
            ):
                raise ValueError(
                    "Orphan Stars charge conflicts with the local payment ledger"
                )
            return True
        self._connection.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (?,?,?,'unmatched','XTR',?, 'paid',?)",
            (charge_id, payload, user_id, amount, now_text),
        )
        return True

    def get_payment_for_refund(
        self, *, user_id: int, charge_id: str
    ) -> RefundPaymentSnapshot | None:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(charge_id, str) or not charge_id or len(charge_id) > 512:
            raise ValueError("charge_id must be bounded and non-empty")
        self._require_payment_lock(user_id)
        cursor = self._connection.execute(
            "SELECT user_id,charge_id,payload,plan,currency,amount,status "
            "FROM payments WHERE user_id=? AND charge_id=?",
            (user_id, charge_id),
        )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            return None
        return RefundPaymentSnapshot(
            user_id=row["user_id"], charge_id=row["charge_id"],
            payload=row["payload"], plan=row["plan"], currency=row["currency"],
            amount=row["amount"], status=row["status"],
        )

    def list_refund_chain_candidates(
        self, *, snapshot: RefundPaymentSnapshot
    ) -> tuple[RefundChainCandidate, ...]:
        self._validate_snapshot(snapshot)
        self._require_payment_lock(snapshot.user_id)
        cursor = self._connection.execute(
            "SELECT c.initial_charge_id,c.user_id,c.invoice_payload,c.plan,c.currency,"
            "c.amount,c.last_charge_id,c.auto_renew,c.state,"
            "CASE WHEN p.charge_id IS NOT NULL AND p.payload=c.invoice_payload "
            "AND p.plan=c.plan AND p.currency=c.currency AND p.amount=c.amount "
            "THEN 1 ELSE 0 END AS original_payment_matches "
            "FROM telegram_subscription_chains c "
            "LEFT JOIN payments p ON p.charge_id=c.initial_charge_id AND p.user_id=c.user_id "
            "WHERE c.user_id=? AND c.invoice_payload=? "
            "ORDER BY c.initial_charge_id",
            (snapshot.user_id, snapshot.payload),
        )
        rows = tuple(
            _row_dict(cursor, row) for row in cursor.fetchall()
        )
        return tuple(
            RefundChainCandidate(
                initial_charge_id=row["initial_charge_id"],
                user_id=row["user_id"],
                invoice_payload=row["invoice_payload"],
                plan=row["plan"],
                currency=row["currency"],
                amount=row["amount"],
                last_charge_id=row["last_charge_id"],
                auto_renew=row["auto_renew"],
                state=row["state"],
                original_payment_matches=bool(row["original_payment_matches"]),
            )
            for row in rows if row is not None
        )

    def _current_status(self, snapshot: RefundPaymentSnapshot) -> str | None:
        self._validate_snapshot(snapshot)
        self._require_payment_lock(snapshot.user_id)
        cursor = self._connection.execute(
            "SELECT payload,plan,currency,amount,status FROM payments "
            "WHERE user_id=? AND charge_id=?",
            (snapshot.user_id, snapshot.charge_id),
        )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            return None
        if (
            row["payload"] != snapshot.payload or row["plan"] != snapshot.plan
            or row["currency"] != snapshot.currency or row["amount"] != snapshot.amount
        ):
            raise RuntimeError("refund payment immutable fields changed")
        return row["status"]

    def mark_refund_pending(
        self, *, snapshot: RefundPaymentSnapshot, now: datetime
    ) -> bool:
        self._validate_snapshot(snapshot)
        self._require_payment_lock(snapshot.user_id)
        _dump_dt(now)
        if snapshot.status != "paid" or self._current_status(snapshot) != "paid":
            return False
        cursor = self._connection.execute(
            "UPDATE payments SET status='refund_pending' "
            "WHERE user_id=? AND charge_id=? AND payload=? AND plan=? "
            "AND currency=? AND amount=? AND status='paid'",
            (snapshot.user_id, snapshot.charge_id, snapshot.payload,
             snapshot.plan, snapshot.currency, snapshot.amount),
        )
        return cursor.rowcount == 1

    def _reconcile_refund_inbox(
        self, *, snapshot: RefundPaymentSnapshot, now_text: str
    ) -> None:
        # Resolve only records whose immutable identity matches the refunded
        # payment. A reused/corrupted charge ID must remain visible for review.
        identity = (
            snapshot.charge_id, snapshot.user_id, snapshot.payload,
            snapshot.currency, snapshot.amount,
        )
        self._connection.execute(
            "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
            "WHERE charge_id=? AND user_id=? AND payload=? AND currency=? "
            "AND amount=? AND status='needs_review'",
            (now_text, *identity),
        )

        event_cursor = self._connection.execute(
            "SELECT user_id,payload,currency,amount,status "
            "FROM telegram_payment_events WHERE charge_id=?",
            (snapshot.charge_id,),
        )
        event = _row_dict(event_cursor, event_cursor.fetchone())
        if event is None or event["status"] not in {"received", "needs_review", "processed"}:
            return

        matches = (
            event["user_id"] == snapshot.user_id
            and event["payload"] == snapshot.payload
            and event["currency"] == snapshot.currency
            and event["amount"] == snapshot.amount
        )
        if matches:
            self._connection.execute(
                "UPDATE telegram_payment_events SET status='processed',"
                "failure_reason=NULL,processed_at=? "
                "WHERE charge_id=? AND user_id=? AND payload=? AND currency=? "
                "AND amount=? AND status IN ('received','needs_review','processed')",
                (now_text, *identity),
            )
            return

        self._connection.execute(
            "UPDATE telegram_payment_events SET status='needs_review',"
            "failure_reason=? WHERE charge_id=? AND status IN ('received','needs_review','processed')",
            (
                "Refund confirmed, but Telegram event immutable fields conflict "
                "with the refunded payment",
                snapshot.charge_id,
            ),
        )

    def finalize_refund(
        self, *, snapshot: RefundPaymentSnapshot, now: datetime
    ) -> bool:
        self._validate_snapshot(snapshot)
        self._require_payment_lock(snapshot.user_id)
        now_text = _dump_dt(now)
        if snapshot.status != "refund_pending" or self._current_status(snapshot) != "refund_pending":
            return False
        cursor = self._connection.execute(
            "UPDATE payments SET status='refunded' "
            "WHERE user_id=? AND charge_id=? AND payload=? AND plan=? "
            "AND currency=? AND amount=? AND status='refund_pending'",
            (snapshot.user_id, snapshot.charge_id, snapshot.payload,
             snapshot.plan, snapshot.currency, snapshot.amount),
        )
        if cursor.rowcount != 1:
            return False
        # An orphan payment is refund-only and must never mutate subscription state.
        if snapshot.plan != "unmatched":
            self._connection.execute(
                "UPDATE subscriptions SET status='cancelled',auto_renew=0,updated_at=? "
                "WHERE user_id=? AND status='active' AND last_payment_charge_id=?",
                (now_text, snapshot.user_id, snapshot.charge_id),
            )
        self._reconcile_refund_inbox(snapshot=snapshot, now_text=now_text)
        if snapshot.plan != "unmatched":
            reason = f"Refund confirmed for Telegram charge {snapshot.charge_id}"
            chain_update = self._connection.execute(
                "UPDATE telegram_subscription_chains SET state='review_required',"
                "review_reason=CASE WHEN review_reason IS NULL OR review_reason='' "
                "THEN ? ELSE review_reason || '; ' || ? END,updated_at=? "
                "WHERE user_id=? AND invoice_payload=? AND plan=? AND currency=? AND amount=?",
                (
                    reason, reason, now_text, snapshot.user_id, snapshot.payload,
                    snapshot.plan, snapshot.currency, snapshot.amount,
                ),
            )
            if chain_update.rowcount != 1:
                raise RuntimeError(
                    "exact subscription chain changed or became ambiguous during refund finalization"
                )
        return True

    def reconcile_refunded_payment(
        self, *, snapshot: RefundPaymentSnapshot, now: datetime
    ) -> bool:
        self._validate_snapshot(snapshot)
        self._require_payment_lock(snapshot.user_id)
        now_text = _dump_dt(now)
        if snapshot.status != "refunded" or self._current_status(snapshot) != "refunded":
            return False
        self._reconcile_refund_inbox(snapshot=snapshot, now_text=now_text)
        return True


class SQLitePaymentIntentCapability:
    """Legacy payment_intents rows, mutated only inside the shared payment UoW."""

    def __init__(self, connection: sqlite3.Connection, order: _SQLiteLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_payment_lock(self, user_id: int) -> None:
        _require_active_transaction(self._connection)
        if self._order.payment_user_id != user_id:
            raise RuntimeError("PaymentTransactionCapability must lock this user first")

    @staticmethod
    def _timestamp(value: datetime) -> str:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("payment timestamp must be timezone-aware")
        return value.astimezone(timezone.utc).isoformat()

    def create_premium_plan(
        self, *, user_id: int, charge_id: str, privacy_version: str,
        task_titles: tuple[str, ...], due_days: tuple[int, ...], now: datetime,
    ) -> int:
        """Atomically verify current premium payment/consent and replace the active plan."""
        self._require_payment_lock(user_id)
        if not isinstance(charge_id, str) or not charge_id or len(charge_id) > 512:
            raise ValueError("charge_id must be bounded and non-empty")
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not isinstance(task_titles, tuple) or not task_titles:
            raise ValueError("premium plan must contain at least one task")
        if not isinstance(due_days, tuple) or len(due_days) != len(task_titles):
            raise ValueError("task titles and due days must have the same number of entries")
        for title in task_titles:
            if not isinstance(title, str) or not title.strip() or len(title.strip()) > 500:
                raise ValueError("every premium plan task title must be bounded and non-empty")
        for day in due_days:
            if type(day) is not int or not 1 <= day <= 90:
                raise ValueError("premium plan due days must be between 1 and 90")
        now_text = self._timestamp(now)

        # The Authorization Fence and Payment scope were acquired in that order.
        # Revalidate every fact that authorizes this paid-plan write in this UoW.
        consent = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, privacy_version),
        ).fetchone()
        if consent is None:
            return 0
        payment = self._connection.execute(
            "SELECT 1 FROM payments WHERE charge_id=? AND user_id=? "
            "AND plan='premium' AND status='paid'",
            (charge_id, user_id),
        ).fetchone()
        if payment is None:
            return 0
        subscription = self._connection.execute(
            "SELECT expires_at FROM subscriptions WHERE user_id=? AND status='active' "
            "AND plan='premium' AND last_payment_charge_id=?",
            (user_id, charge_id),
        ).fetchone()
        if subscription is None:
            return 0
        subscription_expiry = _load_dt(subscription["expires_at"])
        if subscription_expiry is None:
            return 0
        if subscription_expiry.tzinfo is None:
            subscription_expiry = subscription_expiry.replace(tzinfo=timezone.utc)
        if subscription_expiry <= now.astimezone(timezone.utc):
            return 0

        plan_id = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"antibednost:premium-purchase-plan:v1:{user_id}:{charge_id}",
        ).hex
        existing_revision = self._connection.execute(
            "SELECT user_id,source,new_task_count FROM action_plan_revisions WHERE plan_id=?",
            (plan_id,),
        ).fetchone()
        if existing_revision is not None:
            existing_titles = [
                row[0] for row in self._connection.execute(
                    "SELECT title FROM action_tasks WHERE plan_id=? ORDER BY title,task_id",
                    (plan_id,),
                ).fetchall()
            ]
            if (
                existing_revision["user_id"] != user_id
                or existing_revision["source"] != "premium_purchase"
                or existing_revision["new_task_count"] != len(task_titles)
                or sorted(existing_titles) != sorted(title.strip() for title in task_titles)
            ):
                raise RuntimeError(
                    "Premium plan idempotency key is already bound to different plan content"
                )
            return 0

        orphan = self._connection.execute(
            "SELECT COUNT(*) FROM action_tasks WHERE plan_id=?", (plan_id,)
        ).fetchone()
        if orphan is not None and orphan[0]:
            raise RuntimeError("Premium plan idempotency key has task rows without a revision")

        previous = self._connection.execute(
            "SELECT plan_id,COUNT(*) AS total, "
            "SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open_count, "
            "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done_count "
            "FROM action_tasks WHERE user_id=? AND status IN ('open','done') "
            "GROUP BY plan_id ORDER BY MAX(created_at) DESC,plan_id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        previous_plan_id = previous["plan_id"] if previous is not None else None
        previous_open = int(previous["open_count"] or 0) if previous is not None else 0
        previous_done = int(previous["done_count"] or 0) if previous is not None else 0
        self._connection.execute(
            "UPDATE action_tasks SET status=CASE WHEN status='done' "
            "THEN 'archived_done' ELSE 'archived' END,"
            "task_revision=task_revision+1 "
            "WHERE user_id=? AND status IN ('open','done')",
            (user_id,),
        )
        self._connection.execute(
            "UPDATE task_reminders SET enabled=0,"
            "schedule_revision=schedule_revision+1 WHERE user_id=? AND enabled<>0",
            (user_id,),
        )
        for title, due_day in zip(task_titles, due_days):
            task_id = uuid.uuid4().hex
            due_at = self._timestamp(now + timedelta(days=due_day))
            self._connection.execute(
                "INSERT INTO action_tasks "
                "(task_id,user_id,title,due_at,status,created_at,completed_at,plan_id) "
                "VALUES (?,?,?,?,'open',?,NULL,?)",
                (task_id, user_id, title.strip(), due_at, now_text, plan_id),
            )
            self._connection.execute(
                "INSERT INTO task_reminders "
                "(task_id,user_id,enabled,next_at,last_sent_at) VALUES (?,?,1,?,NULL)",
                (task_id, user_id, due_at),
            )
        self._connection.execute(
            "INSERT INTO action_plan_revisions "
            "(plan_id,user_id,previous_plan_id,source,created_at,previous_open_count,"
            "previous_done_count,new_task_count) VALUES (?,?,?,?,?,?,?,?)",
            (
                plan_id, user_id, previous_plan_id, "premium_purchase", now_text,
                previous_open, previous_done, len(task_titles),
            ),
        )
        return len(task_titles)

    def reserve_payment_intent(
        self, *, user_id: int, plan: str, amount: int, payload: str, now: datetime,
        recurring_consent_version: str, recurring_consent_text_hash: str,
        recurring_consent_accepted_at: datetime, recurring_consent_action_id: str,
        recurring_consent_period_days: int,
    ) -> bool:
        self._require_payment_lock(user_id)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(plan, str) or not plan or len(plan) > 40:
            raise ValueError("plan must be a bounded non-empty string")
        if type(amount) is not int or not 1 <= amount <= 1_000_000:
            raise ValueError("amount must be a positive bounded integer")
        if not isinstance(payload, str) or not payload or len(payload) > 128:
            raise ValueError("payload must be a bounded non-empty string")
        if (
            not isinstance(recurring_consent_version, str)
            or not recurring_consent_version.strip()
            or len(recurring_consent_version) > 64
            or not isinstance(recurring_consent_text_hash, str)
            or re.fullmatch(r"[0-9a-f]{64}", recurring_consent_text_hash) is None
            or not isinstance(recurring_consent_accepted_at, datetime)
            or recurring_consent_accepted_at.tzinfo is None
            or recurring_consent_accepted_at.utcoffset() is None
            or recurring_consent_accepted_at.astimezone(timezone.utc) > now.astimezone(timezone.utc)
            or not isinstance(recurring_consent_action_id, str)
            or not recurring_consent_action_id.strip()
            or len(recurring_consent_action_id) > 256
            or type(recurring_consent_period_days) is not int
            or recurring_consent_period_days <= 0
        ):
            raise ValueError("recurring consent evidence is invalid")
        now_text = self._timestamp(now)
        cutoff = self._timestamp(now - timedelta(minutes=30))
        checkout_cutoff = self._timestamp(now - timedelta(minutes=10))
        self._connection.execute(
            "UPDATE payment_intents SET status='expired' "
            "WHERE user_id=? AND status='pending' AND created_at<=?",
            (user_id, cutoff),
        )
        self._connection.execute(
            "UPDATE payment_intents SET status='expired' "
            "WHERE user_id=? AND status='checkout' AND checkout_claimed_at<=?",
            (user_id, checkout_cutoff),
        )
        pending = self._connection.execute(
            "SELECT payload FROM payment_intents "
            "WHERE user_id=? AND status IN ('pending','checkout') LIMIT 1",
            (user_id,),
        ).fetchone()
        if pending is not None:
            return False
        self._connection.execute(
            "INSERT INTO payment_intents "
            "(payload,user_id,plan,currency,amount,status,created_at,"
            "recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days) "
            "VALUES (?,?,?,?,?,'pending',?,?,?,?,?,?)",
            (
                payload, user_id, plan, "XTR", amount, now_text,
                recurring_consent_version, recurring_consent_text_hash,
                self._timestamp(recurring_consent_accepted_at),
                recurring_consent_action_id, recurring_consent_period_days,
            ),
        )
        return True

    def claim_payment_intent_for_checkout(
        self, *, payload: str, user_id: int, currency: str, amount: int,
        query_id: str, allowed_plans: tuple[str, ...], now: datetime,
        expected_recurring_consent_version: str,
        expected_recurring_consent_text_hash: str,
        expected_recurring_consent_period_days: int,
    ) -> bool:
        self._require_payment_lock(user_id)
        if not isinstance(payload, str) or not payload or len(payload) > 128:
            raise ValueError("payload must be a bounded non-empty string")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(currency, str) or len(currency) != 3:
            raise ValueError("currency must be a three-character code")
        if type(amount) is not int or amount <= 0:
            raise ValueError("amount must be a positive integer")
        if not isinstance(query_id, str) or not query_id or len(query_id) > 256:
            raise ValueError("query_id must be a bounded non-empty string")
        if not isinstance(allowed_plans, tuple) or not allowed_plans:
            raise ValueError("allowed_plans must be a non-empty tuple")
        now_text = self._timestamp(now)
        checkout_cutoff = self._timestamp(now - timedelta(minutes=10))
        self._connection.execute(
            "UPDATE payment_intents SET status='expired' "
            "WHERE user_id=? AND status='checkout' AND checkout_claimed_at<=?",
            (user_id, checkout_cutoff),
        )
        cursor = self._connection.execute(
            "SELECT status,created_at,checkout_claimed_at,checkout_query_id,plan,"
            "recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days "
            "FROM payment_intents WHERE payload=? AND user_id=? AND currency=? AND amount=?",
            (payload, user_id, currency, amount),
        )
        intent = _row_dict(cursor, cursor.fetchone())
        if intent is None or intent["plan"] not in allowed_plans:
            return False
        consent_at_value = intent["recurring_consent_accepted_at"]
        if not (
            intent["recurring_consent_version"] == expected_recurring_consent_version
            and intent["recurring_consent_text_hash"] == expected_recurring_consent_text_hash
            and intent["recurring_consent_period_days"] == expected_recurring_consent_period_days
            and isinstance(intent["recurring_consent_action_id"], str)
            and bool(intent["recurring_consent_action_id"].strip())
            and isinstance(consent_at_value, str)
        ):
            return False
        try:
            consent_at = datetime.fromisoformat(consent_at_value.replace("Z", "+00:00"))
        except ValueError:
            return False
        if consent_at.tzinfo is None or consent_at.utcoffset() is None:
            return False
        consent_at = consent_at.astimezone(timezone.utc)
        created_at = datetime.fromisoformat(intent["created_at"])
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        created_at = created_at.astimezone(timezone.utc)
        invoice_age = now.astimezone(timezone.utc) - created_at
        if (
            not timedelta(0) <= invoice_age <= timedelta(minutes=30)
            or consent_at > created_at
            or consent_at > now.astimezone(timezone.utc)
        ):
            return False
        if intent["status"] == "checkout" and intent["checkout_query_id"] == query_id:
            return True
        reusable_expired_claim = (
            intent["status"] == "expired"
            and intent["checkout_claimed_at"] is not None
            and intent["checkout_claimed_at"] <= checkout_cutoff
        )
        if intent["status"] != "pending" and not reusable_expired_claim:
            return False
        other_live_intent = self._connection.execute(
            "SELECT payload FROM payment_intents WHERE user_id=? "
            "AND payload<>? AND status IN ('pending','checkout') LIMIT 1",
            (user_id, payload),
        ).fetchone()
        if other_live_intent is not None:
            return False
        current_subscription = self._connection.execute(
            "SELECT user_id FROM subscriptions WHERE user_id=? AND status='active' "
            "AND (auto_renew=1 OR expires_at>?)",
            (user_id, now_text),
        ).fetchone()
        if current_subscription is not None:
            return False
        updated = self._connection.execute(
            "UPDATE payment_intents SET status='checkout',checkout_claimed_at=?,"
            "checkout_query_id=? WHERE payload=? AND user_id=?",
            (now_text, query_id, payload, user_id),
        )
        return updated.rowcount == 1

    def mark_payment_intent_failed(self, *, payload: str, user_id: int) -> bool:
        self._require_payment_lock(user_id)
        updated = self._connection.execute(
            "UPDATE payment_intents SET status='failed' "
            "WHERE payload=? AND user_id=? AND status='pending'",
            (payload, user_id),
        )
        return updated.rowcount == 1


class SQLitePaymentEventCapability:
    """T1 durable receipt only: insert-if-absent, immutable comparison and status read."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @staticmethod
    def _timestamp(value: datetime) -> str:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("payment timestamp must be timezone-aware")
        return value.astimezone(timezone.utc).isoformat()

    def record_event(
        self, *, charge_id: str, user_id: int, payload: str, currency: str,
        amount: int, is_recurring: bool, is_first_recurring: bool | None,
        expires_at: datetime | None, received_at: datetime,
    ) -> bool:
        _require_active_transaction(self._connection)
        if not isinstance(charge_id, str) or not charge_id or len(charge_id) > 256:
            raise ValueError("charge_id must be a bounded non-empty string")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(payload, str) or not payload or len(payload) > 128:
            raise ValueError("payload must be a bounded non-empty string")
        if not isinstance(currency, str) or not currency or len(currency) > 16:
            raise ValueError("currency must be a bounded non-empty string")
        if type(amount) is not int or amount <= 0:
            raise ValueError("amount must be a positive integer")
        if type(is_recurring) is not bool:
            raise ValueError("is_recurring must be bool")
        if is_first_recurring is not None and type(is_first_recurring) is not bool:
            raise ValueError("is_first_recurring must be bool or None")
        expected = (
            user_id, payload, currency, amount, int(is_recurring),
            None if is_first_recurring is None else int(is_first_recurring),
            self._timestamp(expires_at) if expires_at is not None else None,
        )
        cursor = self._connection.execute(
            "INSERT INTO telegram_payment_events "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status,received_at) VALUES (?,?,?,?,?,?,?,?,'received',?) "
            "ON CONFLICT(charge_id) DO NOTHING",
            (charge_id, *expected, self._timestamp(received_at)),
        )
        if cursor.rowcount == 1:
            return True
        row = self._connection.execute(
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,expires_at "
            "FROM telegram_payment_events WHERE charge_id=?", (charge_id,)
        ).fetchone()
        if row is None:
            raise RuntimeError("Telegram payment event conflict could not be reconciled")
        if tuple(row) != expected:
            raise ValueError("Telegram charge ID conflicts with an existing payment event")
        return False

    def get_event_status(self, charge_id: str) -> str | None:
        _require_active_transaction(self._connection)
        if not isinstance(charge_id, str) or not charge_id:
            raise ValueError("charge_id is required")
        row = self._connection.execute(
            "SELECT status FROM telegram_payment_events WHERE charge_id=?", (charge_id,)
        ).fetchone()
        return row[0] if row is not None else None


class SQLiteSubscriptionUpdateInboxCapability:
    """T1 durable receipt only; it cannot access fences or subscription state."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    @staticmethod
    def _validate_identity(bot_identity: str, update_id: int) -> None:
        if not isinstance(bot_identity, str) or not bot_identity or len(bot_identity) > 80:
            raise ValueError("bot_identity must be a bounded non-empty string")
        if type(update_id) is not int or update_id < 0:
            raise ValueError("update_id must be a non-negative integer")

    @staticmethod
    def _receipt(row) -> SubscriptionUpdateReceipt | None:
        if row is None:
            return None
        return SubscriptionUpdateReceipt(
            bot_identity=row["bot_identity"], update_id=row["update_id"],
            user_id=row["user_id"], payload_digest=row["payload_digest"],
            digest_algorithm_version=row["digest_algorithm_version"],
            digest_key_version=row["digest_key_version"], state=row["state"],
            received_at=_load_dt(row["received_at"]), status=row["status"],
            chain_initial_charge_id=row["chain_initial_charge_id"],
            sequence_epoch=row["sequence_epoch"], failure_reason=row["failure_reason"],
            cancellation_reconciliation_status=row["cancellation_reconciliation_status"],
            cancellation_reconciliation_reason=row["cancellation_reconciliation_reason"],
        )

    def record_update(
        self, *, bot_identity: str, update_id: int, user_id: int,
        payload_digest: str, digest_algorithm_version: str,
        digest_key_version: str, state: str, received_at: datetime,
    ) -> str:
        _require_active_transaction(self._connection)
        self._validate_identity(bot_identity, update_id)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(payload_digest, str) or len(payload_digest) != 64 or any(
            ch not in "0123456789abcdef" for ch in payload_digest
        ):
            raise ValueError("payload_digest must be lowercase SHA-256 hex")
        if digest_algorithm_version != "hmac-sha256-v1":
            raise ValueError("unsupported subscription payload digest algorithm")
        if not isinstance(digest_key_version, str) or not digest_key_version or len(digest_key_version) > 80:
            raise ValueError("digest_key_version is invalid")
        if state not in {"canceled", "active", "failed"}:
            raise ValueError("unsupported Telegram subscription state")
        received_text = _dump_dt(received_at)
        cursor = self._connection.execute(
            "INSERT INTO telegram_subscription_update_inbox "
            "(bot_identity,update_id,user_id,payload_digest,digest_algorithm_version,"
            "digest_key_version,state,received_at,status) "
            "VALUES (?,?,?,?,?,?,?,?,'received') "
            "ON CONFLICT(bot_identity,update_id) DO NOTHING",
            (bot_identity, update_id, user_id, payload_digest,
             digest_algorithm_version, digest_key_version, state, received_text),
        )
        if cursor.rowcount == 1:
            return "inserted"
        receipt = self.get_update_receipt(bot_identity=bot_identity, update_id=update_id)
        expected = (
            user_id, payload_digest, digest_algorithm_version, digest_key_version, state
        )
        actual = (
            receipt.user_id, receipt.payload_digest, receipt.digest_algorithm_version,
            receipt.digest_key_version, receipt.state,
        ) if receipt else None
        if actual != expected:
            fingerprint = hashlib.sha256(
                "|".join(map(str, expected)).encode("utf-8")
            ).hexdigest()
            self.record_conflict(
                bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                incoming_fingerprint=fingerprint, received_at=received_at,
            )
            # A conflicting delivery before T2 must quarantine the original
            # receipt too; otherwise a later retry could apply an identity
            # whose provider payload is no longer unambiguous.
            self._connection.execute(
                "UPDATE telegram_subscription_update_inbox "
                "SET status='needs_review',failure_reason=? "
                "WHERE bot_identity=? AND update_id=? AND status='received'",
                (
                    "Conflicting Telegram subscription update reused this bot/update identity",
                    bot_identity,
                    update_id,
                ),
            )
            return "conflict"
        return "duplicate"

    def get_update_receipt(
        self, *, bot_identity: str, update_id: int
    ) -> SubscriptionUpdateReceipt | None:
        _require_active_transaction(self._connection)
        self._validate_identity(bot_identity, update_id)
        row = self._connection.execute(
            "SELECT bot_identity,update_id,user_id,payload_digest,digest_algorithm_version,"
            "digest_key_version,state,received_at,status,chain_initial_charge_id,"
            "sequence_epoch,failure_reason,cancellation_reconciliation_status,"
            "cancellation_reconciliation_reason FROM telegram_subscription_update_inbox "
            "WHERE bot_identity=? AND update_id=?",
            (bot_identity, update_id),
        ).fetchone()
        return self._receipt(row)

    def record_conflict(
        self, *, bot_identity: str, update_id: int, user_id: int,
        incoming_fingerprint: str, received_at: datetime,
    ) -> None:
        _require_active_transaction(self._connection)
        self._connection.execute(
            "INSERT INTO telegram_subscription_update_conflicts "
            "(bot_identity,update_id,user_id,incoming_fingerprint,received_at) "
            "VALUES (?,?,?,?,?) ON CONFLICT(bot_identity,update_id,incoming_fingerprint) DO NOTHING",
            (bot_identity, update_id, user_id, incoming_fingerprint, _dump_dt(received_at)),
        )


class SQLiteSubscriptionUpdateRecoveryScanCapability:
    """Minimal read-only scan of the oldest pending receipt for each user."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def list_oldest_received_per_user(
        self, *, after_user_id: int | None, limit: int
    ) -> tuple[SubscriptionUpdateRecoveryCandidate, ...]:
        _require_active_transaction(self._connection)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100")
        if after_user_id is not None and (type(after_user_id) is not int or after_user_id <= 0):
            raise ValueError("after_user_id must be a positive integer or None")

        cursor_user_id = after_user_id if after_user_id is not None else 0
        users = self._connection.execute(
            "SELECT user_id FROM telegram_subscription_update_inbox "
            "WHERE status='received' AND user_id>? "
            "GROUP BY user_id ORDER BY user_id LIMIT ?",
            (cursor_user_id, limit),
        ).fetchall()
        candidates = []
        for user_row in users:
            user_id = int(user_row[0])
            row = self._connection.execute(
                "SELECT bot_identity,update_id,state,received_at "
                "FROM telegram_subscription_update_inbox "
                "WHERE user_id=? AND status='received' "
                "ORDER BY received_at,update_id,bot_identity LIMIT 1",
                (user_id,),
            ).fetchone()
            if row is None:
                continue
            received_at = _load_dt(row[3])
            if received_at is None:
                raise RuntimeError("pending subscription receipt has no received_at timestamp")
            candidates.append(SubscriptionUpdateRecoveryCandidate(
                user_id=user_id,
                bot_identity=row[0],
                update_id=row[1],
                state=row[2],
                received_at=received_at,
            ))
        return tuple(candidates)

    def list_pending_canceled_reconciliations(
        self, *, after: SubscriptionUpdateRecoveryCandidate | None, limit: int
    ) -> tuple[SubscriptionUpdateRecoveryCandidate, ...]:
        _require_active_transaction(self._connection)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100")
        params = []
        cursor_clause = ""
        if after is not None:
            if (
                not isinstance(after, SubscriptionUpdateRecoveryCandidate)
                or after.state != "canceled"
                or type(after.user_id) is not int or after.user_id <= 0
                or not isinstance(after.bot_identity, str) or not after.bot_identity
                or type(after.update_id) is not int or after.update_id < 0
                or not isinstance(after.received_at, datetime)
                or after.received_at.tzinfo is None or after.received_at.utcoffset() is None
            ):
                raise ValueError("after must be a valid canceled-reconciliation cursor")
            cursor_clause = "AND (received_at,user_id,bot_identity,update_id) > (?,?,?,?) "
            params.extend((_dump_dt(after.received_at), after.user_id, after.bot_identity, after.update_id))
        rows = self._connection.execute(
            "SELECT user_id,bot_identity,update_id,state,received_at "
            "FROM telegram_subscription_update_inbox "
            "WHERE status='processed' AND state='canceled' "
            "AND cancellation_reconciliation_status='pending' "
            + cursor_clause
            + "ORDER BY received_at,user_id,bot_identity,update_id LIMIT ?",
            (*params, limit),
        ).fetchall()
        candidates = []
        for row in rows:
            received_at = _load_dt(row["received_at"])
            if received_at is None:
                raise RuntimeError("pending canceled receipt has no received_at timestamp")
            candidates.append(SubscriptionUpdateRecoveryCandidate(
                user_id=row["user_id"], bot_identity=row["bot_identity"],
                update_id=row["update_id"], state=row["state"], received_at=received_at,
            ))
        return tuple(candidates)


class SQLiteSubscriptionUpdateApplicationCapability:
    """T2 fenced application; every mutation shares the caller-owned UoW."""

    def __init__(self, connection: sqlite3.Connection, order: _SQLiteLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_lock(self, user_id: int, *, allow_blocked_cancellation: bool = False) -> None:
        _require_active_transaction(self._connection)
        if self._order.fence_user_id != user_id:
            raise RuntimeError("AuthorizationFenceCapability must lock this user first")
        if self._order.payment_user_id != user_id:
            raise RuntimeError("PaymentTransactionCapability must lock this user after the fence")
        if self._order.fence_dispatch_blocked is not False and not allow_blocked_cancellation:
            raise RuntimeError("authorization fence blocks subscription update application")

    def get_update_receipt(
        self, *, bot_identity: str, update_id: int, user_id: int
    ) -> SubscriptionUpdateReceipt | None:
        _require_active_transaction(self._connection)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        SQLiteSubscriptionUpdateInboxCapability._validate_identity(bot_identity, update_id)
        row = self._connection.execute(
            "SELECT bot_identity,update_id,user_id,payload_digest,digest_algorithm_version,"
            "digest_key_version,state,received_at,status,chain_initial_charge_id,"
            "sequence_epoch,failure_reason,cancellation_reconciliation_status,"
            "cancellation_reconciliation_reason FROM telegram_subscription_update_inbox "
            "WHERE bot_identity=? AND update_id=? AND user_id=?",
            (bot_identity, update_id, user_id),
        ).fetchone()
        receipt = SQLiteSubscriptionUpdateInboxCapability._receipt(row)
        if receipt is not None:
            self._require_lock(user_id, allow_blocked_cancellation=True)
        return receipt

    def list_chain_candidates(self, *, user_id: int) -> tuple[SubscriptionChainCandidate, ...]:
        self._require_lock(user_id, allow_blocked_cancellation=True)
        rows = self._connection.execute(
            "SELECT c.initial_charge_id,c.invoice_payload,c.user_id,c.plan,c.currency,c.amount,"
            "c.last_charge_id,c.auto_renew,c.state "
            "FROM telegram_subscription_chains c "
            "JOIN payments p ON p.charge_id=c.initial_charge_id AND p.user_id=c.user_id "
            "AND p.status='paid' "
            "JOIN subscriptions s ON s.user_id=c.user_id "
            "AND s.telegram_charge_id=c.initial_charge_id AND s.status='active' "
            "WHERE c.user_id=? ORDER BY c.created_at,c.initial_charge_id",
            (user_id,),
        ).fetchall()
        return tuple(SubscriptionChainCandidate(**dict(row)) for row in rows)

    def list_pending_updates(self, *, user_id: int) -> tuple[SubscriptionUpdateReceipt, ...]:
        self._require_lock(user_id, allow_blocked_cancellation=True)
        rows = self._connection.execute(
            "SELECT bot_identity,update_id,user_id,payload_digest,digest_algorithm_version,"
            "digest_key_version,state,received_at,status,chain_initial_charge_id,"
            "sequence_epoch,failure_reason,cancellation_reconciliation_status,"
            "cancellation_reconciliation_reason FROM telegram_subscription_update_inbox "
            "WHERE user_id=? AND status='received' ORDER BY received_at,update_id",
            (user_id,),
        ).fetchall()
        return tuple(
            SQLiteSubscriptionUpdateInboxCapability._receipt(row) for row in rows
        )

    def mark_update_review(
        self, *, bot_identity: str, update_id: int, user_id: int, reason: str,
        chain_initial_charge_id: str | None = None, now: datetime,
    ) -> None:
        receipt = self.get_update_receipt(
            bot_identity=bot_identity, update_id=update_id, user_id=user_id
        )
        if receipt is None:
            raise LookupError("subscription update receipt not found for review")
        self._require_lock(user_id, allow_blocked_cancellation=True)
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("review reason is required")
        self._connection.execute(
            "UPDATE telegram_subscription_update_inbox SET status='needs_review',"
            "failure_reason=?,chain_initial_charge_id=COALESCE(?,chain_initial_charge_id) "
            "WHERE bot_identity=? AND update_id=? AND status='received'",
            (reason[:500], chain_initial_charge_id, bot_identity, update_id),
        )

    def finish_cancellation_reconciliation(
        self, *, bot_identity: str, update_id: int, user_id: int,
        status: str, reason_code: str | None = None,
    ) -> str:
        self._require_lock(user_id, allow_blocked_cancellation=True)
        SQLiteSubscriptionUpdateInboxCapability._validate_identity(bot_identity, update_id)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if status not in {"completed", "needs_review"}:
            raise ValueError("reconciliation status must be completed or needs_review")
        if status == "completed" and reason_code is not None:
            raise ValueError("completed reconciliation cannot have a reason code")
        if status == "needs_review" and not isinstance(reason_code, str):
            raise ValueError("needs_review reconciliation requires a reason code")
        allowed_reasons = {
            "receipt_mismatch", "receipt_not_processed_canceled",
            "receipt_missing_chain_sequence", "receipt_hmac_key_unavailable",
            "chain_mismatch", "earlier_receipt_key_unavailable",
            "earlier_receipt_pending", "local_cancellation_not_confirmed",
            "no_matching_cancellation_operation", "operation_identity_mismatch",
            "operation_not_reconcilable", "identity_alias_conflict",
        }
        if reason_code is not None and reason_code not in allowed_reasons:
            raise ValueError("unsupported cancellation reconciliation reason code")
        cursor = self._connection.execute(
            "UPDATE telegram_subscription_update_inbox "
            "SET cancellation_reconciliation_status=?,cancellation_reconciliation_reason=? "
            "WHERE bot_identity=? AND update_id=? AND user_id=? "
            "AND state='canceled' AND status='processed' "
            "AND cancellation_reconciliation_status='pending'",
            (status, reason_code, bot_identity, update_id, user_id),
        )
        if cursor.rowcount == 1:
            return status
        row = self._connection.execute(
            "SELECT cancellation_reconciliation_status,cancellation_reconciliation_reason "
            "FROM telegram_subscription_update_inbox "
            "WHERE bot_identity=? AND update_id=? AND user_id=?",
            (bot_identity, update_id, user_id),
        ).fetchone()
        if row is None:
            raise LookupError("canceled subscription receipt disappeared during reconciliation")
        if row["cancellation_reconciliation_status"] in {"completed", "needs_review"}:
            if (
                row["cancellation_reconciliation_status"] == status
                and row["cancellation_reconciliation_reason"] == reason_code
            ):
                return status
            raise RuntimeError("canceled subscription reconciliation reached a conflicting terminal state")
        raise RuntimeError("canceled subscription reconciliation marker was not pending")

    def apply_update(
        self, *, bot_identity: str, update_id: int, user_id: int,
        chain_initial_charge_id: str, state: str, sequence_epoch: int,
        now: datetime, allow_blocked_cancellation: bool = False,
    ) -> str:
        self._require_lock(
            user_id,
            allow_blocked_cancellation=(allow_blocked_cancellation and state == "canceled"),
        )
        receipt = self.get_update_receipt(
            bot_identity=bot_identity, update_id=update_id, user_id=user_id
        )
        if receipt is None:
            raise LookupError("subscription update receipt is missing or belongs to another user")
        if receipt.status == "processed":
            return "already_processed"
        if receipt.status != "received":
            return "needs_review"
        if state not in {"canceled", "active", "failed"}:
            raise ValueError("unsupported subscription state")
        chain = self._connection.execute(
            "SELECT initial_charge_id,invoice_payload,plan,currency,amount,state "
            "FROM telegram_subscription_chains WHERE initial_charge_id=? AND user_id=?",
            (chain_initial_charge_id, user_id),
        ).fetchone()
        payment = self._connection.execute(
            "SELECT charge_id,payload,plan,currency,amount,status,"
            "recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days "
            "FROM payments WHERE charge_id=? AND user_id=? AND status='paid'",
            (chain_initial_charge_id, user_id),
        ).fetchone()
        subscription = self._connection.execute(
            "SELECT telegram_charge_id FROM subscriptions "
            "WHERE user_id=? AND status='active' AND telegram_charge_id=?",
            (user_id, chain_initial_charge_id),
        ).fetchone()
        if (
            chain is None or payment is None or subscription is None
            or payment["payload"] != chain["invoice_payload"]
            or payment["plan"] != chain["plan"]
            or payment["currency"] != chain["currency"]
            or payment["amount"] != chain["amount"]
        ):
            self.mark_update_review(
                bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                reason="Subscription chain no longer matches a confirmed active subscription",
                chain_initial_charge_id=chain_initial_charge_id, now=now,
            )
            return "needs_review"

        if state == "active" and not _has_recurring_consent(payment, now=now):
            self.mark_update_review(
                bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                reason="Provider reports active auto-renew but exact recurring user consent is missing",
                chain_initial_charge_id=chain_initial_charge_id, now=now,
            )
            return "needs_review"

        if state == "active" and chain["state"] != "active":
            self.mark_update_review(
                bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                reason="Review-required subscription chain cannot re-enable auto-renew",
                chain_initial_charge_id=chain_initial_charge_id, now=now,
            )
            return "needs_review"

        previous = self._connection.execute(
            "SELECT update_id,received_at,sequence_epoch FROM telegram_subscription_update_inbox "
            "WHERE bot_identity=? AND chain_initial_charge_id=? AND status='processed' "
            "ORDER BY received_at DESC,update_id DESC LIMIT 1",
            (bot_identity, chain_initial_charge_id),
        ).fetchone()
        epoch = sequence_epoch
        if previous is not None:
            previous_at = _load_dt(previous["received_at"])
            elapsed = receipt.received_at - previous_at
            if elapsed < timedelta(days=7):
                if update_id <= previous["update_id"]:
                    self.mark_update_review(
                        bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                        reason="Stale or out-of-order Telegram subscription update",
                        chain_initial_charge_id=chain_initial_charge_id, now=now,
                    )
                    return "needs_review"
                epoch = previous["sequence_epoch"] or 1
            else:
                pending = self._connection.execute(
                    "SELECT 1 FROM telegram_subscription_update_inbox "
                    "WHERE bot_identity=? AND chain_initial_charge_id=? AND status='received' "
                    "AND NOT (bot_identity=? AND update_id=?) LIMIT 1",
                    (bot_identity, chain_initial_charge_id, bot_identity, update_id),
                ).fetchone()
                if pending is not None:
                    self.mark_update_review(
                        bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                        reason="Cannot start a new sequence epoch while prior receipts are pending",
                        chain_initial_charge_id=chain_initial_charge_id, now=now,
                    )
                    return "needs_review"
                epoch = (previous["sequence_epoch"] or 1) + 1
        else:
            epoch = max(1, epoch)

        now_text = _dump_dt(now)
        if state == "canceled":
            chain_update = self._connection.execute(
                "UPDATE telegram_subscription_chains SET auto_renew='disabled',updated_at=? "
                "WHERE initial_charge_id=? AND user_id=?",
                (now_text, chain_initial_charge_id, user_id),
            )
            subscription_update = self._connection.execute(
                "UPDATE subscriptions SET auto_renew=0,updated_at=? "
                "WHERE user_id=? AND telegram_charge_id=? AND status='active'",
                (now_text, user_id, chain_initial_charge_id),
            )
            if chain_update.rowcount != 1 or subscription_update.rowcount != 1:
                raise RuntimeError("subscription cancellation sync lost its exact chain match")
        elif state == "active":
            if self._order.fence_dispatch_blocked is not False:
                self.mark_update_review(
                    bot_identity=bot_identity, update_id=update_id, user_id=user_id,
                    reason="Blocked authorization fence prohibits enabling auto-renew",
                    chain_initial_charge_id=chain_initial_charge_id, now=now,
                )
                return "needs_review"
            chain_update = self._connection.execute(
                "UPDATE telegram_subscription_chains SET auto_renew='enabled',updated_at=? "
                "WHERE initial_charge_id=? AND user_id=?",
                (now_text, chain_initial_charge_id, user_id),
            )
            subscription_update = self._connection.execute(
                "UPDATE subscriptions SET auto_renew=1,updated_at=? "
                "WHERE user_id=? AND telegram_charge_id=? AND status='active'",
                (now_text, user_id, chain_initial_charge_id),
            )
            if chain_update.rowcount != 1 or subscription_update.rowcount != 1:
                raise RuntimeError("subscription activation sync lost its exact chain match")
        reconciliation_status = "pending" if state == "canceled" else "not_applicable"
        processed = self._connection.execute(
            "UPDATE telegram_subscription_update_inbox SET status='processed',"
            "chain_initial_charge_id=?,sequence_epoch=?,processed_at=?,failure_reason=NULL,"
            "cancellation_reconciliation_status=?,cancellation_reconciliation_reason=NULL "
            "WHERE bot_identity=? AND update_id=? AND status='received'",
            (chain_initial_charge_id, epoch, now_text, reconciliation_status, bot_identity, update_id),
        )
        if processed.rowcount != 1:
            raise RuntimeError("subscription update receipt changed during application")
        return "processed"



class SQLiteSubscriptionCancellationCapability:
    """Narrow exact-chain snapshot and local auto-renew disable capability."""

    def __init__(self, connection: sqlite3.Connection, order: _SQLiteLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_lock(self, user_id: int, *, allow_blocked_after_confirmed_effect: bool = False) -> None:
        _require_active_transaction(self._connection)
        if self._order.fence_user_id != user_id:
            raise RuntimeError("AuthorizationFenceCapability must lock this user first")
        if self._order.payment_user_id != user_id:
            raise RuntimeError("PaymentTransactionCapability must lock this user after the fence")
        if self._order.fence_dispatch_blocked is not False and not allow_blocked_after_confirmed_effect:
            raise RuntimeError("authorization fence blocks subscription cancellation")

    def prepare_chain_cancel_confirmation(
        self, *, initial_charge_id: str, user_id: int, admin_id: int, now: datetime
    ) -> bool:
        self._require_lock(user_id)
        if (
            not isinstance(initial_charge_id, str)
            or not initial_charge_id
            or initial_charge_id != initial_charge_id.strip()
            or len(initial_charge_id) > 512
            or type(user_id) is not int
            or user_id <= 0
            or type(admin_id) is not int
            or admin_id <= 0
        ):
            raise ValueError("invalid subscription cancellation confirmation identity")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("confirmation time must be timezone-aware")
        chain = self._connection.execute(
            "SELECT user_id,auto_renew FROM telegram_subscription_chains "
            "WHERE initial_charge_id=?",
            (initial_charge_id,),
        ).fetchone()
        if (
            chain is None
            or chain["user_id"] != user_id
            or chain["auto_renew"] != "enabled"
        ):
            return False
        created = self._connection.execute(
            "INSERT INTO subscription_cancel_confirmations "
            "(initial_charge_id,user_id,admin_id,created_at,status) "
            "VALUES (?,?,?,?, 'pending') "
            "ON CONFLICT(initial_charge_id) DO UPDATE SET "
            "user_id=excluded.user_id,admin_id=excluded.admin_id,"
            "created_at=excluded.created_at,status='pending' "
            "WHERE subscription_cancel_confirmations.status NOT IN "
            "('processing','acknowledged_unresolved')",
            (initial_charge_id, user_id, admin_id, _dump_dt(now)),
        )
        return created.rowcount == 1

    def claim_chain_cancel_confirmation(
        self, *, initial_charge_id: str, user_id: int, admin_id: int,
        now: datetime, max_age: timedelta,
    ) -> bool:
        self._require_lock(user_id)
        if (
            not isinstance(initial_charge_id, str)
            or not initial_charge_id
            or initial_charge_id != initial_charge_id.strip()
            or len(initial_charge_id) > 512
            or type(user_id) is not int
            or user_id <= 0
            or type(admin_id) is not int
            or admin_id <= 0
        ):
            return False
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("confirmation time must be timezone-aware")
        if not isinstance(max_age, timedelta) or max_age <= timedelta(0):
            raise ValueError("confirmation max_age must be positive")
        cutoff = _dump_dt(now - max_age)
        row = self._connection.execute(
            "SELECT admin_id,created_at,status FROM subscription_cancel_confirmations "
            "WHERE initial_charge_id=? AND user_id=?",
            (initial_charge_id, user_id),
        ).fetchone()
        if (
            row is None
            or row["admin_id"] != admin_id
            or row["status"] != "pending"
            or row["created_at"] < cutoff
        ):
            return False
        claimed = self._connection.execute(
            "UPDATE subscription_cancel_confirmations SET status='processing' "
            "WHERE initial_charge_id=? AND user_id=? AND admin_id=? "
            "AND status='pending' AND created_at>=?",
            (initial_charge_id, user_id, admin_id, cutoff),
        )
        return claimed.rowcount == 1

    def finish_chain_cancel_confirmation(
        self, *, initial_charge_id: str, user_id: int, admin_id: int, now: datetime
    ) -> bool:
        self._require_lock(user_id, allow_blocked_after_confirmed_effect=True)
        if (
            not isinstance(initial_charge_id, str)
            or not initial_charge_id
            or initial_charge_id != initial_charge_id.strip()
            or len(initial_charge_id) > 512
            or type(user_id) is not int
            or user_id <= 0
            or type(admin_id) is not int
            or admin_id <= 0
        ):
            return False
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("confirmation time must be timezone-aware")
        deleted = self._connection.execute(
            "DELETE FROM subscription_cancel_confirmations "
            "WHERE initial_charge_id=? AND user_id=? AND admin_id=? AND status='processing'",
            (initial_charge_id, user_id, admin_id),
        )
        return deleted.rowcount == 1

    def get_cancellation_snapshot(
        self, *, user_id: int, initial_charge_id: str,
        allow_blocked_after_confirmed_effect: bool = False,
    ) -> SubscriptionCancellationSnapshot | None:
        self._require_lock(user_id, allow_blocked_after_confirmed_effect=allow_blocked_after_confirmed_effect)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(initial_charge_id, str) or not initial_charge_id or len(initial_charge_id) > 512:
            raise ValueError("initial_charge_id must be a bounded non-empty string")
        rows = self._connection.execute(
            "SELECT c.initial_charge_id,c.user_id,c.invoice_payload,c.plan,c.currency,c.amount,"
            "c.last_charge_id,c.expires_at,c.auto_renew AS chain_auto_renew,c.state AS chain_state,"
            "s.auto_renew AS subscription_auto_renew,s.expires_at AS subscription_expires_at,"
            "s.last_payment_charge_id,p.charge_id AS paid_initial_charge_id "
            "FROM telegram_subscription_chains c "
            "JOIN subscriptions s ON s.user_id=c.user_id "
            "AND s.telegram_charge_id=c.initial_charge_id AND s.status='active' "
            "JOIN payments p ON p.charge_id=c.initial_charge_id AND p.user_id=c.user_id "
            "AND p.status='paid' "
            "WHERE c.user_id=? AND c.initial_charge_id=? "
            "AND NOT EXISTS ("
            "SELECT 1 FROM payments pending_refund "
            "WHERE pending_refund.user_id=c.user_id "
            "AND pending_refund.payload=c.invoice_payload "
            "AND pending_refund.plan=c.plan "
            "AND pending_refund.currency=c.currency "
            "AND pending_refund.amount=c.amount "
            "AND pending_refund.status IN ('refund_pending','refunded'))",
            (user_id, initial_charge_id),
        ).fetchall()
        if len(rows) != 1:
            return None
        row = rows[0]
        if (
            row["paid_initial_charge_id"] != initial_charge_id
            or row["last_payment_charge_id"] != row["last_charge_id"]
            or _load_dt(row["expires_at"]) != _load_dt(row["subscription_expires_at"])
            or row["chain_state"] != "active"
        ):
            return None
        expires_at = _load_dt(row["expires_at"])
        if expires_at is None:
            return None
        return SubscriptionCancellationSnapshot(
            user_id=user_id,
            initial_charge_id=row["initial_charge_id"],
            plan=row["plan"],
            currency=row["currency"],
            amount=row["amount"],
            last_charge_id=row["last_charge_id"],
            invoice_payload=row["invoice_payload"],
            expires_at=expires_at,
            subscription_auto_renew=bool(row["subscription_auto_renew"]),
            chain_auto_renew=row["chain_auto_renew"],
            chain_state=row["chain_state"],
        )

    def disable_auto_renew(
        self, *, snapshot: SubscriptionCancellationSnapshot, now: datetime,
        allow_blocked_after_confirmed_effect: bool = False,
    ) -> bool:
        if not isinstance(snapshot, SubscriptionCancellationSnapshot):
            raise TypeError("snapshot must be a SubscriptionCancellationSnapshot")
        self._require_lock(snapshot.user_id, allow_blocked_after_confirmed_effect=allow_blocked_after_confirmed_effect)
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        current = self.get_cancellation_snapshot(
            user_id=snapshot.user_id, initial_charge_id=snapshot.initial_charge_id,
            allow_blocked_after_confirmed_effect=allow_blocked_after_confirmed_effect,
        )
        if current is None or (
            current.user_id != snapshot.user_id
            or current.initial_charge_id != snapshot.initial_charge_id
            or current.plan != snapshot.plan
            or current.currency != snapshot.currency
            or current.amount != snapshot.amount
            or current.last_charge_id != snapshot.last_charge_id
            or current.invoice_payload != snapshot.invoice_payload
            or current.expires_at != snapshot.expires_at
            or current.chain_state != snapshot.chain_state
        ):
            raise RuntimeError("subscription cancellation snapshot changed before finalization")
        if not current.subscription_auto_renew and current.chain_auto_renew == "disabled":
            return True
        if not current.subscription_auto_renew or current.chain_auto_renew != "enabled":
            return False
        now_text = _dump_dt(now)
        chain = self._connection.execute(
            "UPDATE telegram_subscription_chains SET auto_renew='disabled',updated_at=? "
            "WHERE initial_charge_id=? AND user_id=? AND state='active' "
            "AND auto_renew='enabled' AND plan=? AND currency=? AND amount=? "
            "AND last_charge_id=?",
            (now_text, snapshot.initial_charge_id, snapshot.user_id, snapshot.plan,
             snapshot.currency, snapshot.amount, snapshot.last_charge_id),
        )
        subscription = self._connection.execute(
            "UPDATE subscriptions SET auto_renew=0,updated_at=? "
            "WHERE user_id=? AND telegram_charge_id=? AND status='active' "
            "AND auto_renew=1 AND last_payment_charge_id=?",
            (now_text, snapshot.user_id, snapshot.initial_charge_id,
             snapshot.last_charge_id),
        )
        if chain.rowcount != 1 or subscription.rowcount != 1:
            raise RuntimeError("exact subscription chain cancellation lost its compare-and-swap")
        return True

    def get_chain_cancel_confirmation_status(
        self, *, initial_charge_id: str, user_id: int
    ) -> str | None:
        self._require_lock(user_id)
        row = self._connection.execute(
            "SELECT user_id,status,reviewed_by_admin_id,reviewed_at "
            "FROM subscription_cancel_confirmations WHERE initial_charge_id=?",
            (initial_charge_id,),
        ).fetchone()
        if row is None or row["user_id"] != user_id:
            return None
        if row["status"] == "acknowledged_unresolved" and (
            row["reviewed_by_admin_id"] is None or row["reviewed_at"] is None
        ):
            return "invalid_acknowledgement"
        return row["status"]

    def acknowledge_chain_cancel_confirmation(
        self, *, initial_charge_id: str, user_id: int, admin_id: int, now: datetime
    ) -> str:
        self._require_lock(user_id)
        if (
            not isinstance(initial_charge_id, str)
            or not initial_charge_id
            or len(initial_charge_id) > 512
            or type(user_id) is not int
            or user_id <= 0
            or type(admin_id) is not int
            or admin_id <= 0
        ):
            raise ValueError("invalid cancellation review acknowledgement identity")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("review acknowledgement time must be timezone-aware")
        row = self._connection.execute(
            "SELECT user_id,status,reviewed_by_admin_id,reviewed_at "
            "FROM subscription_cancel_confirmations WHERE initial_charge_id=?",
            (initial_charge_id,),
        ).fetchone()
        if row is None or row["user_id"] != user_id:
            return "not_found"
        if row["status"] == "acknowledged_unresolved":
            if row["reviewed_by_admin_id"] is None or row["reviewed_at"] is None:
                return "conflict"
            return "already_acknowledged"
        if (
            row["status"] != "processing"
            or row["reviewed_by_admin_id"] is not None
            or row["reviewed_at"] is not None
        ):
            return "conflict"
        updated = self._connection.execute(
            "UPDATE subscription_cancel_confirmations "
            "SET status='acknowledged_unresolved',reviewed_by_admin_id=?,reviewed_at=? "
            "WHERE initial_charge_id=? AND user_id=? AND status='processing' "
            "AND reviewed_by_admin_id IS NULL AND reviewed_at IS NULL",
            (admin_id, _dump_dt(now), initial_charge_id, user_id),
        )
        return "acknowledged" if updated.rowcount == 1 else "conflict"


class SQLitePaymentSettlementCapability:
    """T2 fenced settlement and review ledger, sharing one payment UoW."""

    def __init__(self, connection: sqlite3.Connection, order: _SQLiteLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_payment_lock(
        self, user_id: int, *, allow_blocked: bool = False
    ) -> None:
        _require_active_transaction(self._connection)
        if self._order.fence_user_id != user_id:
            raise RuntimeError("AuthorizationFenceCapability must lock this user first")
        if self._order.payment_user_id != user_id:
            raise RuntimeError("PaymentTransactionCapability must lock this user first")
        if self._order.fence_dispatch_blocked is not False and not allow_blocked:
            raise RuntimeError("authorization fence blocks payment entitlement settlement")

    @staticmethod
    def _timestamp(value: datetime) -> str:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("payment timestamp must be timezone-aware")
        return value.astimezone(timezone.utc).isoformat()

    def _consume_refunded_payment_event(
        self, event, *, reason: str, now: datetime
    ) -> bool | None:
        """Consume an exact late event for a refunded charge without restoring entitlement.

        Returns None when the charge is not refunded, True when the immutable
        payment identity matches, and False when the event conflicts.
        """
        payment = self._connection.execute(
            "SELECT payload,user_id,currency,amount,status FROM payments WHERE charge_id=?",
            (event["charge_id"],),
        ).fetchone()
        if payment is None or payment["status"] != "refunded":
            return None

        matches = (
            payment["payload"] == event["payload"]
            and payment["user_id"] == event["user_id"]
            and payment["currency"] == event["currency"]
            and payment["amount"] == event["amount"]
        )
        if matches:
            self._connection.execute(
                "UPDATE telegram_payment_events SET status='processed',"
                "failure_reason=NULL,processed_at=? "
                "WHERE charge_id=? AND status IN ('received','needs_review')",
                (self._timestamp(now), event["charge_id"]),
            )
            current = self._connection.execute(
                "SELECT status FROM telegram_payment_events WHERE charge_id=?",
                (event["charge_id"],),
            ).fetchone()
            return current is not None and current["status"] == "processed"

        self._connection.execute(
            "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
            "WHERE charge_id=? AND status IN ('received','needs_review')",
            (reason[:500], event["charge_id"]),
        )
        return False

    def _review(self, event, *, reason: str, now: datetime) -> bool:
        refunded = self._consume_refunded_payment_event(
            event, reason=reason, now=now,
        )
        if refunded is not None:
            return refunded

        charge_id = event["charge_id"]
        existing = self._connection.execute(
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status FROM confirmed_payment_reviews WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if existing is not None:
            exact_review_identity = (
                existing["user_id"] == event["user_id"]
                and existing["payload"] == event["payload"]
                and existing["currency"] == event["currency"]
                and existing["amount"] == event["amount"]
                and existing["is_recurring"] == event["is_recurring"]
                and existing["is_first_recurring"] == event["is_first_recurring"]
                and existing["expires_at"] == event["expires_at"]
            )
            if not exact_review_identity:
                conflict_reason = (
                    "Existing confirmed payment review identity conflicts with durable Telegram event"
                )
                self._connection.execute(
                    "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
                    "WHERE charge_id=? AND status IN ('received','needs_review')",
                    (conflict_reason, charge_id),
                )
                return False
            self._connection.execute(
                "UPDATE confirmed_payment_reviews SET status='needs_review',"
                "reason=?,resolved_at=NULL WHERE charge_id=?",
                (reason[:500], charge_id),
            )
        if existing is None:
            intent = self._connection.execute(
                "SELECT user_id,plan,currency,amount,status,recurring_consent_version,"
                "recurring_consent_text_hash,recurring_consent_accepted_at,"
                "recurring_consent_action_id,recurring_consent_period_days "
                "FROM payment_intents WHERE payload=?",
                (event["payload"],),
            ).fetchone()
            matches = (
                intent is not None and intent["user_id"] == event["user_id"]
                and intent["currency"] == event["currency"]
                and intent["amount"] == event["amount"]
                and intent["plan"] in {"helper", "premium"}
            )
            now_text = self._timestamp(now)
            if matches:
                if event["is_first_recurring"] == 1:
                    self._connection.execute(
                        "INSERT INTO telegram_subscription_chains "
                        "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
                        "starts_at,expires_at,auto_renew,state,review_reason,created_at,updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,'unknown','review_required',?,?,?) "
                        "ON CONFLICT(initial_charge_id) DO NOTHING",
                        (charge_id,event["user_id"],event["payload"],intent["plan"],event["currency"],
                         event["amount"],charge_id,now_text,event["expires_at"],reason[:500],now_text,now_text),
                    )
                consent_source = (
                    intent if _has_recurring_consent(intent, now=now) else None
                )
                self._connection.execute(
                    "INSERT INTO payments "
                    "(charge_id,payload,user_id,plan,currency,amount,status,created_at,"
                    "recurring_consent_version,recurring_consent_text_hash,"
                    "recurring_consent_accepted_at,recurring_consent_action_id,"
                    "recurring_consent_period_days) "
                    "VALUES (?,?,?,?,?,?,'paid',?,?,?,?,?,?) ON CONFLICT(charge_id) DO NOTHING",
                    (
                        charge_id,event["payload"],event["user_id"],intent["plan"],
                        event["currency"],event["amount"],now_text,
                        consent_source["recurring_consent_version"] if consent_source else None,
                        consent_source["recurring_consent_text_hash"] if consent_source else None,
                        consent_source["recurring_consent_accepted_at"] if consent_source else None,
                        consent_source["recurring_consent_action_id"] if consent_source else None,
                        consent_source["recurring_consent_period_days"] if consent_source else None,
                    ),
                )
                if event["is_first_recurring"] == 1 and intent["status"] in {"pending","expired","checkout"}:
                    self._connection.execute(
                        "UPDATE payment_intents SET status='paid' "
                        "WHERE payload=? AND status IN ('pending','expired','checkout')",
                        (event["payload"],),
                    )
            elif event["currency"] == "XTR":
                self._connection.execute(
                    "INSERT INTO payments (charge_id,payload,user_id,plan,currency,amount,status,created_at) "
                    "VALUES (?,?,?,'unmatched',?,?,'paid',?) ON CONFLICT(charge_id) DO NOTHING",
                    (charge_id,event["payload"],event["user_id"],event["currency"],event["amount"],now_text),
                )
            self._connection.execute(
                "INSERT INTO confirmed_payment_reviews "
                "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
                "expires_at,reason,status,created_at) VALUES (?,?,?,?,?,?,?,?,?,'needs_review',?)",
                (charge_id,event["user_id"],event["payload"],event["currency"],event["amount"],
                 event["is_recurring"],event["is_first_recurring"],event["expires_at"],
                 reason[:500],now_text),
            )
        updated = self._connection.execute(
            "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
            "WHERE charge_id=? AND status IN ('received','needs_review')",
            (reason[:500], charge_id),
        )
        return updated.rowcount == 1 or self._connection.execute(
            "SELECT status FROM telegram_payment_events WHERE charge_id=?", (charge_id,)
        ).fetchone()[0] == "needs_review"

    def record_confirmed_payment_review(
        self, *, charge_id: str, user_id: int, reason: str, now: datetime,
    ) -> bool:
        self._require_payment_lock(user_id, allow_blocked=True)
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("review reason is required")
        event = self._connection.execute(
            "SELECT charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if event is None or event["user_id"] != user_id:
            return False
        if event["status"] == "processed":
            return False
        return self._review(event, reason=reason, now=now)

    def record_admin_payment_event_review(
        self, *, charge_id: str, user_id: int, reason: str, now: datetime,
    ) -> PaymentEventReviewStatus:
        """Record only the inbox/review transition; never create payment or entitlement rows."""
        self._require_payment_lock(user_id, allow_blocked=True)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(charge_id, str) or not charge_id or len(charge_id) > 256:
            raise ValueError("charge_id must be a bounded non-empty string")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("review reason is required")
        now_text = self._timestamp(now)
        event = self._connection.execute(
            "SELECT charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if event is None:
            return PaymentEventReviewStatus.NOT_FOUND
        if event["user_id"] != user_id:
            return PaymentEventReviewStatus.NOT_REVIEWABLE

        payment = self._connection.execute(
            "SELECT user_id,status FROM payments WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if payment is not None:
            if payment["user_id"] != user_id:
                return PaymentEventReviewStatus.NOT_REVIEWABLE
            if payment["status"] == "refunded":
                return PaymentEventReviewStatus.ALREADY_REFUNDED

        existing = self._connection.execute(
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status,reason FROM confirmed_payment_reviews WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        exact_review_identity = False
        if existing is not None:
            exact_review_identity = (
                existing["user_id"] == event["user_id"]
                and existing["payload"] == event["payload"]
                and existing["currency"] == event["currency"]
                and existing["amount"] == event["amount"]
                and existing["is_recurring"] == event["is_recurring"]
                and existing["is_first_recurring"] == event["is_first_recurring"]
                and existing["expires_at"] == event["expires_at"]
            )

        if event["status"] == "processed":
            return PaymentEventReviewStatus.ALREADY_PROCESSED
        if event["status"] == "needs_review":
            if exact_review_identity and existing["status"] == "needs_review":
                return PaymentEventReviewStatus.ALREADY_IN_REVIEW
            return PaymentEventReviewStatus.NOT_REVIEWABLE
        if event["status"] != "received":
            return PaymentEventReviewStatus.NOT_REVIEWABLE

        if existing is not None:
            if not exact_review_identity or existing["status"] != "needs_review":
                return PaymentEventReviewStatus.NOT_REVIEWABLE
            updated = self._connection.execute(
                "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
                "WHERE charge_id=? AND user_id=? AND status='received'",
                (existing["reason"][:500], charge_id, user_id),
            )
            if updated.rowcount != 1:
                raise RuntimeError("payment event review compare-and-swap failed")
            return PaymentEventReviewStatus.ALREADY_IN_REVIEW

        self._connection.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,reason,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,'needs_review',?)",
            (
                charge_id, user_id, event["payload"], event["currency"], event["amount"],
                event["is_recurring"], event["is_first_recurring"], event["expires_at"],
                reason[:500], now_text,
            ),
        )
        updated = self._connection.execute(
            "UPDATE telegram_payment_events SET status='needs_review',failure_reason=? "
            "WHERE charge_id=? AND user_id=? AND status='received'",
            (reason[:500], charge_id, user_id),
        )
        if updated.rowcount != 1:
            raise RuntimeError("payment event review compare-and-swap failed")
        return PaymentEventReviewStatus.REVIEW_RECORDED

    def mark_payment_event_processed_from_existing_entitlement(
        self, *, charge_id: str, user_id: int, now: datetime,
    ) -> PaymentEventReconciliationStatus:
        """Resolve only inbox/review status after proving already-active paid access."""
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if (
            not isinstance(charge_id, str)
            or not charge_id
            or charge_id != charge_id.strip()
            or len(charge_id) > 256
        ):
            raise ValueError("charge_id must be a bounded exact string")
        self._require_payment_lock(user_id)
        event = self._connection.execute(
            "SELECT charge_id,user_id,payload,currency,amount,is_recurring,"
            "is_first_recurring,expires_at,status FROM telegram_payment_events "
            "WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if event is None:
            return PaymentEventReconciliationStatus.NOT_FOUND
        if event["user_id"] != user_id:
            return PaymentEventReconciliationStatus.CONFLICT

        review = self._connection.execute(
            "SELECT user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status FROM confirmed_payment_reviews WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if review is not None and (
            review["user_id"] != event["user_id"]
            or review["payload"] != event["payload"]
            or review["currency"] != event["currency"]
            or review["amount"] != event["amount"]
            or review["is_recurring"] != event["is_recurring"]
            or review["is_first_recurring"] != event["is_first_recurring"]
            or review["expires_at"] != event["expires_at"]
        ):
            return PaymentEventReconciliationStatus.CONFLICT

        if event["status"] == "processed":
            if review is not None and review["status"] != "resolved":
                return PaymentEventReconciliationStatus.CONFLICT
            return PaymentEventReconciliationStatus.ALREADY_PROCESSED
        if event["status"] not in {"received", "needs_review"}:
            return PaymentEventReconciliationStatus.NOT_RECONCILABLE
        if review is not None and (
            event["status"] != "needs_review"
            or review["status"] != "needs_review"
        ):
            return PaymentEventReconciliationStatus.CONFLICT

        evidence = verify_existing_paid_entitlement(
            self._connection.execute,
            charge_id=charge_id,
            event=event,
            required_review_status="needs_review",
        )
        if evidence is PaymentEntitlementEvidenceStatus.CONFLICT:
            return PaymentEventReconciliationStatus.CONFLICT
        if evidence is not PaymentEntitlementEvidenceStatus.VERIFIED:
            return PaymentEventReconciliationStatus.NOT_RECONCILABLE

        now_text = self._timestamp(now)
        if review is not None:
            resolved = self._connection.execute(
                "UPDATE confirmed_payment_reviews SET status='resolved',resolved_at=? "
                "WHERE charge_id=? AND status='needs_review'",
                (now_text, charge_id),
            )
            if resolved.rowcount != 1:
                raise RuntimeError("payment review resolution compare-and-swap failed")

        updated = self._connection.execute(
            "UPDATE telegram_payment_events SET status='processed',"
            "failure_reason=NULL,processed_at=? "
            "WHERE charge_id=? AND user_id=? AND status=?",
            (now_text, charge_id, user_id, event["status"]),
        )
        if updated.rowcount != 1:
            raise RuntimeError("payment event reconciliation compare-and-swap failed")
        return PaymentEventReconciliationStatus.PROCESSED

    def create_premium_plan(
        self, *, user_id: int, charge_id: str, privacy_version: str,
        task_titles: tuple[str, ...], due_days: tuple[int, ...], now: datetime,
    ) -> int:
        """Create premium follow-up tasks under the caller's fenced payment UoW."""
        self._require_payment_lock(user_id)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if (
            not isinstance(charge_id, str) or not charge_id
            or charge_id != charge_id.strip() or len(charge_id) > 256
        ):
            raise ValueError("charge_id must be a bounded canonical string")
        if (
            not isinstance(privacy_version, str) or not privacy_version
            or privacy_version != privacy_version.strip() or len(privacy_version) > 128
        ):
            raise ValueError("privacy_version must be a bounded canonical string")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if not isinstance(task_titles, (tuple, list)) or not task_titles:
            raise ValueError("an action plan must contain at least one task")
        if not isinstance(due_days, (tuple, list)) or len(task_titles) != len(due_days):
            raise ValueError("task titles and due days must have the same number of items")

        titles = []
        for title in task_titles:
            if not isinstance(title, str) or not title.strip() or len(title.strip()) > 500:
                raise ValueError("every action-plan task must have a bounded non-empty title")
            titles.append(title.strip())
        days = []
        for value in due_days:
            if type(value) is not int or not 1 <= value <= 90:
                raise ValueError("each task due day must be between 1 and 90")
            days.append(value)

        now_text = self._timestamp(now)
        consent = self._connection.execute(
            "SELECT version FROM privacy_acceptances WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if consent is None or consent["version"] != privacy_version:
            return 0

        payment = self._connection.execute(
            "SELECT user_id,plan,status FROM payments WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        subscription = self._connection.execute(
            "SELECT user_id,status,plan,last_payment_charge_id,expires_at "
            "FROM subscriptions WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if (
            payment is None or payment["user_id"] != user_id
            or payment["plan"] != "premium" or payment["status"] != "paid"
            or subscription is None or subscription["user_id"] != user_id
            or subscription["status"] != "active" or subscription["plan"] != "premium"
            or subscription["last_payment_charge_id"] != charge_id
        ):
            return 0
        try:
            expiry = datetime.fromisoformat(subscription["expires_at"])
        except (TypeError, ValueError):
            return 0
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry.astimezone(timezone.utc) <= now.astimezone(timezone.utc):
            return 0

        plan_id = uuid5(
            NAMESPACE_URL,
            f"antibednost:premium-purchase-plan:v1:{user_id}:{charge_id}",
        ).hex
        existing = self._connection.execute(
            "SELECT user_id,source,created_at,new_task_count FROM action_plan_revisions "
            "WHERE plan_id=?",
            (plan_id,),
        ).fetchone()
        if existing is not None:
            rows = self._connection.execute(
                "SELECT title,due_at FROM action_tasks WHERE plan_id=? ORDER BY title,task_id",
                (plan_id,),
            ).fetchall()
            expected = sorted(
                (title, self._timestamp(
                    now if existing["created_at"] is None
                    else datetime.fromisoformat(existing["created_at"]).replace(
                        tzinfo=timezone.utc
                    ) + timedelta(days=day)
                ))
                for title, day in zip(titles, days)
            )
            actual = sorted((row["title"], row["due_at"]) for row in rows)
            if (
                existing["user_id"] != user_id or existing["source"] != "premium_purchase"
                or existing["new_task_count"] != len(titles) or actual != expected
            ):
                raise RuntimeError("premium plan idempotency key is already bound to different plan content")
            return 0

        orphan = self._connection.execute(
            "SELECT COUNT(*) AS count FROM action_tasks WHERE plan_id=?",
            (plan_id,),
        ).fetchone()
        if orphan is not None and orphan["count"]:
            raise RuntimeError("premium plan idempotency key has task rows without a revision")

        previous = self._connection.execute(
            "SELECT plan_id,SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open_count,"
            "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done_count "
            "FROM action_tasks WHERE user_id=? AND status IN ('open','done') "
            "GROUP BY plan_id ORDER BY MAX(created_at) DESC,plan_id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
        previous_plan_id = previous["plan_id"] if previous else None
        previous_open = int(previous["open_count"] or 0) if previous else 0
        previous_done = int(previous["done_count"] or 0) if previous else 0

        self._connection.execute(
            "UPDATE action_tasks SET status=CASE WHEN status='done' "
            "THEN 'archived_done' ELSE 'archived' END,task_revision=task_revision+1 "
            "WHERE user_id=? AND status IN ('open','done')",
            (user_id,),
        )
        self._connection.execute(
            "UPDATE task_reminders SET enabled=0,schedule_revision=schedule_revision+1 "
            "WHERE user_id=? AND enabled<>0",
            (user_id,),
        )
        for title, day in zip(titles, days):
            task_id = uuid4().hex
            due_at = self._timestamp(now + timedelta(days=day))
            self._connection.execute(
                "INSERT INTO action_tasks "
                "(task_id,user_id,title,due_at,status,created_at,completed_at,plan_id,task_revision) "
                "VALUES (?,?,?,?,'open',?,NULL,?,1)",
                (task_id,user_id,title,due_at,now_text,plan_id),
            )
            self._connection.execute(
                "INSERT INTO task_reminders "
                "(task_id,user_id,enabled,next_at,last_sent_at,schedule_revision) "
                "VALUES (?,?,1,?,NULL,1)",
                (task_id,user_id,due_at),
            )
        self._connection.execute(
            "INSERT INTO action_plan_revisions "
            "(plan_id,user_id,previous_plan_id,source,created_at,previous_open_count,"
            "previous_done_count,new_task_count) VALUES (?,?,?,'premium_purchase',?,?,?,?)",
            (plan_id,user_id,previous_plan_id,now_text,previous_open,previous_done,len(titles)),
        )
        return len(titles)

    def settle_confirmed_payment(
        self, *, charge_id: str, user_id: int, now: datetime,
    ) -> PaymentSettlementResult:
        self._require_payment_lock(user_id)
        event = self._connection.execute(
            "SELECT charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status,failure_reason FROM telegram_payment_events WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if event is None or event["user_id"] != user_id:
            raise LookupError("durable Telegram payment event not found for this user")
        if event["status"] == "processed":
            return PaymentSettlementResult(PaymentSettlementStatus.ALREADY_PROCESSED)
        refunded = self._consume_refunded_payment_event(
            event,
            reason="Late Telegram event conflicts with an already refunded charge",
            now=now,
        )
        if refunded is True:
            return PaymentSettlementResult(PaymentSettlementStatus.ALREADY_PROCESSED)
        if refunded is False:
            return PaymentSettlementResult(PaymentSettlementStatus.REVIEW_REQUIRED)
        if event["status"] == "needs_review":
            self._review(
                event,
                reason=event["failure_reason"] or "Payment event already requires manual review",
                now=now,
            )
            return PaymentSettlementResult(PaymentSettlementStatus.REVIEW_REQUIRED)

        intent = self._connection.execute(
            "SELECT user_id,plan,currency,amount,status,recurring_consent_version,"
            "recurring_consent_text_hash,recurring_consent_accepted_at,"
            "recurring_consent_action_id,recurring_consent_period_days "
            "FROM payment_intents WHERE payload=?",
            (event["payload"],),
        ).fetchone()
        valid = (
            event["currency"] == "XTR" and event["is_recurring"] == 1
            and event["is_first_recurring"] in (0, 1) and event["expires_at"] is not None
            and intent is not None and intent["user_id"] == user_id
            and intent["currency"] == event["currency"] and intent["amount"] == event["amount"]
            and intent["plan"] in {"helper", "premium"}
            and _has_recurring_consent(intent, now=now)
        )
        if not valid:
            self._review(event, reason="Telegram payment event or invoice intent did not match", now=now)
            return PaymentSettlementResult(PaymentSettlementStatus.REVIEW_REQUIRED)

        plan = intent["plan"]
        existing = self._connection.execute(
            "SELECT payload,user_id,plan,currency,amount,status,created_at "
            "FROM payments WHERE charge_id=?",
            (charge_id,),
        ).fetchone()
        if existing is not None:
            if (
                existing["payload"] == event["payload"] and existing["user_id"] == user_id
                and existing["plan"] == plan and existing["currency"] == event["currency"]
                and existing["amount"] == event["amount"] and existing["status"] == "paid"
            ):
                sub = self._connection.execute(
                    "SELECT telegram_charge_id,last_payment_charge_id,expires_at,status,plan "
                    "FROM subscriptions WHERE user_id=?", (user_id,)
                ).fetchone()
                chain = self._connection.execute(
                    "SELECT initial_charge_id,last_charge_id,expires_at,state,plan,currency,amount "
                    "FROM telegram_subscription_chains WHERE user_id=? AND invoice_payload=?",
                    (user_id,event["payload"]),
                ).fetchall()
                event_expiry = _load_dt(event["expires_at"])
                chain_expiry = (
                    _load_dt(chain[0]["expires_at"])
                    if len(chain) == 1 else None
                )
                if event_expiry is not None and event_expiry.tzinfo is None:
                    event_expiry = event_expiry.replace(tzinfo=timezone.utc)
                if chain_expiry is not None and chain_expiry.tzinfo is None:
                    chain_expiry = chain_expiry.replace(tzinfo=timezone.utc)
                is_first = event["is_first_recurring"] == 1
                exact_current_chain = (
                    sub is not None and sub["status"] == "active" and sub["plan"] == plan
                    and sub["last_payment_charge_id"] and len(chain) == 1
                    and chain[0]["state"] == "active"
                    and chain[0]["initial_charge_id"] == sub["telegram_charge_id"]
                    and chain[0]["last_charge_id"] == sub["last_payment_charge_id"]
                    and chain[0]["plan"] == plan and chain[0]["currency"] == event["currency"]
                    and chain[0]["amount"] == event["amount"]
                    and chain[0]["expires_at"] == sub["expires_at"]
                    and chain_expiry is not None and event_expiry is not None
                    and ((is_first and chain[0]["initial_charge_id"] == charge_id)
                         or (not is_first and chain[0]["initial_charge_id"] != charge_id))
                )
                is_current_charge = (
                    exact_current_chain
                    and chain[0]["last_charge_id"] == charge_id
                    and event_expiry == chain_expiry
                )
                is_earlier_charge_in_same_chain = False
                if (
                    exact_current_chain
                    and chain[0]["last_charge_id"] != charge_id
                    and event_expiry is not None
                    and chain_expiry is not None
                    and event_expiry < chain_expiry
                ):
                    latest_payment = self._connection.execute(
                        "SELECT user_id,payload,plan,currency,amount,status,created_at "
                        "FROM payments WHERE charge_id=?",
                        (chain[0]["last_charge_id"],),
                    ).fetchone()
                    existing_created_at = _load_dt(existing["created_at"])
                    latest_created_at = (
                        _load_dt(latest_payment["created_at"])
                        if latest_payment is not None else None
                    )
                    is_earlier_charge_in_same_chain = (
                        latest_payment is not None
                        and latest_payment["user_id"] == user_id
                        and latest_payment["payload"] == event["payload"]
                        and latest_payment["plan"] == plan
                        and latest_payment["currency"] == event["currency"]
                        and latest_payment["amount"] == event["amount"]
                        and latest_payment["status"] == "paid"
                        and existing_created_at is not None
                        and latest_created_at is not None
                        and latest_created_at > existing_created_at
                    )
                if is_current_charge or is_earlier_charge_in_same_chain:
                    finalized = self._connection.execute(
                        "UPDATE telegram_payment_events SET status='processed',failure_reason=NULL,processed_at=? "
                        "WHERE charge_id=? AND status='received'",
                        (self._timestamp(now), charge_id),
                    )
                    if finalized.rowcount != 1:
                        raise RuntimeError("Telegram payment event could not be finalized")
                    return PaymentSettlementResult(PaymentSettlementStatus.ALREADY_PROCESSED, plan)
            self._review(event, reason="Charge exists locally but exact entitlement could not be verified", now=now)
            return PaymentSettlementResult(PaymentSettlementStatus.REVIEW_REQUIRED, plan)

        expiry = datetime.fromisoformat(event["expires_at"])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        now_text = self._timestamp(now)
        first = event["is_first_recurring"] == 1
        if first:
            if intent["status"] not in {"pending", "expired", "checkout"}:
                self._review(event, reason="First recurring payment intent is not payable", now=now)
                return PaymentSettlementResult(PaymentSettlementStatus.REVIEW_REQUIRED, plan)
            current = self._connection.execute(
                "SELECT user_id FROM subscriptions WHERE user_id=? AND status='active' "
                "AND (auto_renew=1 OR expires_at>?)", (user_id, now_text)
            ).fetchone()
            if current is not None:
                self._review(event, reason="User already has an active auto-renewing subscription", now=now)
                return PaymentSettlementResult(PaymentSettlementStatus.REVIEW_REQUIRED, plan)
        else:
            if intent["status"] != "paid":
                self._review(event, reason="Renewal does not match a paid first invoice", now=now)
                return PaymentSettlementResult(PaymentSettlementStatus.REVIEW_REQUIRED, plan)
            current = self._connection.execute(
                "SELECT telegram_charge_id,expires_at,last_payment_charge_id,auto_renew "
                "FROM subscriptions WHERE user_id=? AND status='active'", (user_id,)
            ).fetchone()
            if current is None or not current["last_payment_charge_id"]:
                self._review(event, reason="Renewal has no matching active subscription", now=now)
                return PaymentSettlementResult(PaymentSettlementStatus.REVIEW_REQUIRED, plan)
            original = self._connection.execute(
                "SELECT charge_id,created_at,recurring_consent_version,"
                "recurring_consent_text_hash,recurring_consent_accepted_at,"
                "recurring_consent_action_id,recurring_consent_period_days "
                "FROM payments WHERE charge_id=? AND payload=? "
                "AND user_id=? AND status='paid'",
                (current["telegram_charge_id"],event["payload"],user_id),
            ).fetchone()
            if not _has_recurring_consent(original, now=now):
                self._review(
                    event,
                    reason="Renewal has no valid recurring-consent evidence on its original payment",
                    now=now,
                )
                return PaymentSettlementResult(PaymentSettlementStatus.REVIEW_REQUIRED, plan)
            latest = self._connection.execute(
                "SELECT charge_id,plan,currency,amount FROM payments WHERE charge_id=? AND payload=? "
                "AND user_id=? AND status='paid'",
                (current["last_payment_charge_id"],event["payload"],user_id),
            ).fetchone()
            current_expiry = datetime.fromisoformat(current["expires_at"])
            if current_expiry.tzinfo is None:
                current_expiry = current_expiry.replace(tzinfo=timezone.utc)
            chains = self._connection.execute(
                "SELECT initial_charge_id,last_charge_id,state,auto_renew,expires_at "
                "FROM telegram_subscription_chains WHERE user_id=? AND invoice_payload=?",
                (user_id,event["payload"]),
            ).fetchall()
            initial = self._connection.execute(
                "SELECT initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,state "
                "FROM telegram_subscription_chains WHERE initial_charge_id=?",
                (current["telegram_charge_id"],),
            ).fetchone()
            if (
                original is None or latest is None
                or latest["plan"] != plan or latest["currency"] != event["currency"]
                or latest["amount"] != event["amount"]
                or expiry <= current_expiry or len(chains) > 1
                or (chains and (
                    chains[0]["expires_at"] != current["expires_at"]
                    or chains[0]["auto_renew"] != (
                        "enabled" if current["auto_renew"] else "disabled"
                    )
                ))
                or (initial is not None and (
                    initial["user_id"] != user_id or initial["invoice_payload"] != event["payload"]
                    or initial["plan"] != plan or initial["currency"] != event["currency"]
                    or initial["amount"] != event["amount"]
                ))
                or (chains and chains[0]["initial_charge_id"] != current["telegram_charge_id"])
                or (initial is not None and (
                    initial["last_charge_id"] != current["last_payment_charge_id"]
                    or initial["state"] != "active"
                ))
            ):
                self._review(event, reason="Renewal conflicts with the active subscription chain", now=now)
                return PaymentSettlementResult(PaymentSettlementStatus.REVIEW_REQUIRED, plan)

        consent_source = intent if first else original
        self._connection.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,created_at,"
            "recurring_consent_version,recurring_consent_text_hash,"
            "recurring_consent_accepted_at,recurring_consent_action_id,"
            "recurring_consent_period_days) "
            "VALUES (?,?,?,?,?,?, ?,?,?,?,?,?)",
            (
                charge_id,event["payload"],user_id,plan,event["currency"],event["amount"],
                now_text,consent_source["recurring_consent_version"],
                consent_source["recurring_consent_text_hash"],
                consent_source["recurring_consent_accepted_at"],
                consent_source["recurring_consent_action_id"],
                consent_source["recurring_consent_period_days"],
            ),
        )
        if first:
            updated = self._connection.execute(
                "UPDATE payment_intents SET status='paid' "
                "WHERE payload=? AND status IN ('pending','expired','checkout')",
                (event["payload"],),
            )
            if updated.rowcount != 1:
                raise RuntimeError("First recurring payment intent changed before activation")
            sub = self._connection.execute(
                "INSERT INTO subscriptions "
                "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,"
                "last_payment_charge_id,updated_at) VALUES (?,?, 'active',?,?,?,?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET plan=excluded.plan,status='active',"
                "starts_at=excluded.starts_at,expires_at=excluded.expires_at,"
                "telegram_charge_id=excluded.telegram_charge_id,"
                "last_payment_charge_id=excluded.last_payment_charge_id,auto_renew=1,"
                "updated_at=excluded.updated_at",
                (user_id,plan,now_text,self._timestamp(expiry),charge_id,1,charge_id,now_text),
            )
            if sub.rowcount != 1:
                raise RuntimeError("Subscription entitlement was not written")
            chain = self._connection.execute(
                "INSERT INTO telegram_subscription_chains "
                "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
                "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,'enabled','active',?,?) ON CONFLICT(initial_charge_id) DO NOTHING",
                (charge_id,user_id,event["payload"],plan,event["currency"],event["amount"],
                 charge_id,now_text,self._timestamp(expiry),now_text,now_text),
            )
            if chain.rowcount != 1:
                raise RuntimeError("Subscription chain was not created")
        else:
            updated = self._connection.execute(
                "UPDATE subscriptions SET expires_at=?,last_payment_charge_id=?,updated_at=? "
                "WHERE user_id=? AND telegram_charge_id=? AND status='active'",
                (self._timestamp(expiry),charge_id,now_text,user_id,current["telegram_charge_id"]),
            )
            if updated.rowcount != 1:
                raise RuntimeError("Active subscription changed before renewal was committed")
            chain_update = self._connection.execute(
                "UPDATE telegram_subscription_chains SET last_charge_id=?,expires_at=?,"
                "state='active',review_reason=NULL,updated_at=? "
                "WHERE initial_charge_id=? AND user_id=? AND invoice_payload=?",
                (charge_id,self._timestamp(expiry),now_text,current["telegram_charge_id"],
                 user_id,event["payload"]),
            )
            if chain_update.rowcount == 0:
                if initial is not None:
                    raise RuntimeError("Existing subscription chain could not be advanced")
                chain = self._connection.execute(
                    "INSERT INTO telegram_subscription_chains "
                    "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
                    "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?, 'active',?,?) ON CONFLICT(initial_charge_id) DO NOTHING",
                    (current["telegram_charge_id"],user_id,event["payload"],plan,event["currency"],
                     event["amount"],charge_id,original["created_at"],self._timestamp(expiry),
                     "enabled" if current["auto_renew"] else "disabled",now_text,now_text),
                )
                if chain.rowcount != 1:
                    raise RuntimeError("Renewal subscription chain was not created")
        processed = self._connection.execute(
            "UPDATE telegram_payment_events SET status='processed',failure_reason=NULL,processed_at=? "
            "WHERE charge_id=? AND status IN ('received','needs_review')",
            (now_text,charge_id),
        )
        if processed.rowcount != 1:
            raise RuntimeError("Telegram payment event could not be finalized")
        return PaymentSettlementResult(PaymentSettlementStatus.ACTIVATED, plan)


class SQLiteExternalOperationRepository:
    """Payment-only ExternalOperation capability bound to the caller's connection."""

    def __init__(self, connection: sqlite3.Connection, order: _SQLiteLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_payment_lock(self, user_id: int) -> None:
        _require_active_transaction(self._connection)
        if self._order.payment_user_id != user_id:
            raise RuntimeError("PaymentTransactionCapability must lock this user first")

    def _read(self, operation_id: UUID) -> ExternalOperationRecord | None:
        _require_active_transaction(self._connection)
        if not isinstance(operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        cursor = self._connection.execute(
            "SELECT * FROM external_operations WHERE operation_id=?", (str(operation_id),)
        )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            return None
        record = _record_from_row(row)
        if record.envelope.domain is not ExternalOperationDomain.PAYMENT:
            raise ValueError("payment capability cannot access a non-PAYMENT operation")
        return record

    @staticmethod
    def _check_audit(
        event: ExternalOperationAuditEvent,
        record: ExternalOperationRecord,
        *,
        prior: ExternalOperationStatus | None,
        resulting: ExternalOperationStatus,
    ) -> None:
        if (
            event.operation_id != record.envelope.operation_id
            or event.domain is not ExternalOperationDomain.PAYMENT
            or event.prior_status is not prior
            or event.resulting_status is not resulting
        ):
            raise ValueError("audit event does not match the payment operation transition")

    def _append_audit(self, event: ExternalOperationAuditEvent) -> None:
        values = (
            str(event.event_id), str(event.operation_id), event.domain.value,
            event.action_code, event.prior_status.value if event.prior_status else None,
            event.resulting_status.value, event.actor_ref_hash, event.evidence_ref_hash,
            _dump_dt(event.created_at),
        )
        cursor = self._connection.execute(
            "SELECT operation_id,domain,action_code,prior_status,resulting_status,"
            "actor_ref_hash,evidence_ref_hash,created_at FROM external_operation_audit_events WHERE event_id=?",
            (str(event.event_id),),
        )
        existing = cursor.fetchone()
        if existing is not None:
            if tuple(existing) != values[1:]:
                raise ExternalOperationIdentityConflict("audit event ID already has different content")
            return
        self._connection.execute(
            "INSERT INTO external_operation_audit_events "
            "(event_id,operation_id,domain,action_code,prior_status,resulting_status,"
            "actor_ref_hash,evidence_ref_hash,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            values,
        )

    def _insert_alias(
        self,
        alias: ExternalOperationIdentity,
        operation_id: UUID,
        *,
        created_at: datetime,
    ) -> None:
        if alias.domain is not ExternalOperationDomain.PAYMENT:
            raise ValueError("payment operation aliases must have PAYMENT domain")
        self._connection.execute(
            "INSERT OR IGNORE INTO external_operation_identity_aliases "
            "(domain,user_id,provider,operation_type,external_reference_hash,"
            "reference_algorithm_version,reference_key_version,operation_id,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                alias.domain.value, alias.user_id, alias.provider, alias.operation_type,
                alias.external_reference_hash, alias.reference_algorithm_version,
                alias.reference_key_version, str(operation_id), _dump_dt(created_at),
            ),
        )
        cursor = self._connection.execute(
            "SELECT operation_id FROM external_operation_identity_aliases WHERE "
            "domain=? AND user_id=? AND provider=? AND operation_type=? "
            "AND external_reference_hash=? AND reference_algorithm_version=? AND reference_key_version=?",
            (
                alias.domain.value, alias.user_id, alias.provider, alias.operation_type,
                alias.external_reference_hash, alias.reference_algorithm_version,
                alias.reference_key_version,
            ),
        )
        row = cursor.fetchone()
        if row is None or row[0] != str(operation_id):
            raise ExternalOperationIdentityConflict("identity alias already belongs to another operation")

    def get_operation(self, operation_id: UUID) -> ExternalOperationRecord | None:
        if not isinstance(operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        return self._read(operation_id)

    def get_operation_by_workflow(
        self, *, user_id: int, workflow_id: UUID, operation_type: str
    ) -> ExternalOperationRecord | None:
        self._require_payment_lock(user_id)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(workflow_id, UUID):
            raise TypeError("workflow_id must be a UUID")
        if (
            not isinstance(operation_type, str)
            or not operation_type
            or operation_type != operation_type.strip()
            or len(operation_type) > 100
        ):
            raise ValueError("operation_type must be canonical and bounded")
        cursor = self._connection.execute(
            "SELECT operation_id FROM external_operations "
            "WHERE domain='payment' AND user_id=? AND workflow_id=? "
            "AND operation_type=? ORDER BY created_at,operation_id LIMIT 2",
            (user_id, str(workflow_id), operation_type),
        )
        rows = cursor.fetchall()
        if len(rows) > 1:
            raise ExternalOperationIdentityConflict(
                "multiple payment operations share the same workflow and operation type"
            )
        if not rows:
            return None
        record = self._read(UUID(rows[0][0]))
        if record is None or (
            record.envelope.user_id != user_id
            or record.envelope.workflow_id != workflow_id
            or record.envelope.operation_type != operation_type
        ):
            raise ExternalOperationIdentityConflict(
                "workflow lookup returned an inconsistent payment operation"
            )
        return record

    def get_operation_by_identity(
        self, identity: ExternalOperationIdentity
    ) -> ExternalOperationRecord | None:
        _require_active_transaction(self._connection)
        if not isinstance(identity, ExternalOperationIdentity):
            raise TypeError("identity must be an ExternalOperationIdentity")
        if identity.domain is not ExternalOperationDomain.PAYMENT:
            raise ValueError("payment capability accepts PAYMENT identities only")
        cursor = self._connection.execute(
            "SELECT operation_id FROM external_operation_identity_aliases WHERE "
            "domain=? AND user_id=? AND provider=? AND operation_type=? "
            "AND external_reference_hash=? AND reference_algorithm_version=? AND reference_key_version=?",
            (
                identity.domain.value, identity.user_id, identity.provider,
                identity.operation_type, identity.external_reference_hash,
                identity.reference_algorithm_version, identity.reference_key_version,
            ),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        record = self._read(UUID(row[0]))
        if record is None or (
            record.envelope.user_id != identity.user_id
            or record.envelope.provider != identity.provider
            or record.envelope.operation_type != identity.operation_type
        ):
            raise ExternalOperationIdentityConflict("identity alias points to an inconsistent payment operation")
        return record

    def register_identity_aliases(
        self, *, operation_id: UUID, aliases: tuple[ExternalOperationIdentity, ...],
        audit_event: ExternalOperationAuditEvent,
    ) -> None:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        self._check_audit(audit_event, current, prior=current.status, resulting=current.status)
        for alias in aliases:
            if (
                alias.user_id != current.envelope.user_id
                or alias.provider != current.envelope.provider
                or alias.operation_type != current.envelope.operation_type
            ):
                raise ValueError("identity alias does not match the payment operation")
            self._insert_alias(alias, operation_id, created_at=audit_event.created_at)
        self._append_audit(audit_event)

    def insert_operation_if_absent(
        self, record: ExternalOperationRecord, *,
        aliases: tuple[ExternalOperationIdentity, ...],
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationPrepareResult:
        envelope = record.envelope
        if envelope.domain is not ExternalOperationDomain.PAYMENT or envelope.user_id is None:
            raise ValueError("SQLite payment repository accepts PAYMENT records only")
        self._require_payment_lock(envelope.user_id)
        self._check_audit(audit_event, record, prior=None, resulting=record.status)
        if not aliases:
            raise ValueError("payment operation requires at least one identity alias")

        existing_ids: set[str] = set()
        for alias in aliases:
            if (
                alias.domain is not ExternalOperationDomain.PAYMENT
                or alias.user_id != envelope.user_id
                or alias.provider != envelope.provider
                or alias.operation_type != envelope.operation_type
            ):
                raise ValueError("identity alias does not match the payment operation")
            cursor = self._connection.execute(
                "SELECT operation_id FROM external_operation_identity_aliases WHERE "
                "domain=? AND user_id=? AND provider=? AND operation_type=? "
                "AND external_reference_hash=? AND reference_algorithm_version=? AND reference_key_version=?",
                (
                    alias.domain.value, alias.user_id, alias.provider, alias.operation_type,
                    alias.external_reference_hash, alias.reference_algorithm_version,
                    alias.reference_key_version,
                ),
            )
            row = cursor.fetchone()
            if row:
                existing_ids.add(row[0])
        if len(existing_ids) > 1:
            raise ExternalOperationIdentityConflict("identity aliases resolve to multiple operations")
        if existing_ids:
            existing = self._read(UUID(next(iter(existing_ids))))
            if existing is None:
                raise ExternalOperationIdentityConflict("identity alias points to a missing operation")
            if (
                existing.envelope.user_id != envelope.user_id
                or existing.envelope.provider != envelope.provider
                or existing.envelope.operation_type != envelope.operation_type
            ):
                raise ExternalOperationIdentityConflict("identity alias points to a different payment scope")
            if existing.envelope.fingerprint != envelope.fingerprint:
                raise ExternalOperationIdentityConflict("same identity has a different fingerprint")
            if envelope.workflow_id is not None and existing.envelope.workflow_id != envelope.workflow_id:
                raise ExternalOperationIdentityConflict("workflow correlation does not match")
            for alias in aliases:
                self._insert_alias(
                    alias, existing.envelope.operation_id,
                    created_at=audit_event.created_at,
                )
            return ExternalOperationPrepareResult(existing, False)

        if self._read(envelope.operation_id) is not None:
            raise ExternalOperationIdentityConflict("operation ID already exists")
        self._connection.execute(
            "INSERT INTO external_operations "
            "(operation_id,domain,operation_type,provider,user_id,generation_id,"
            "external_reference_hash,reference_algorithm_version,reference_key_version,"
            "fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,"
            "fencing_version,lease_owner,lease_token,lease_expires_at,created_at,"
            "envelope_created_at,updated_at,completed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            _operation_values(record),
        )
        for alias in aliases:
            self._insert_alias(alias, envelope.operation_id, created_at=audit_event.created_at)
        self._append_audit(audit_event)
        return ExternalOperationPrepareResult(record, True)

    def claim_operation(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, now: datetime, owner_id: str,
        lease_token: UUID, lease_expires_at: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> tuple[ExternalOperationRecord, ExternalOperationLease]:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        if current.status is not expected_status or current.fencing_version != expected_fencing_version:
            raise GenerationConflict("external operation status/fencing compare-and-swap failed")
        updated = claim_external_operation(
            current, now=now, owner_id=owner_id,
            lease_token=lease_token, lease_expires_at=lease_expires_at,
        )
        self._check_audit(audit_event, updated, prior=current.status, resulting=updated.status)
        values = _operation_values(updated)
        cursor = self._connection.execute(
            "UPDATE external_operations SET domain=?,operation_type=?,provider=?,user_id=?,"
            "generation_id=?,external_reference_hash=?,reference_algorithm_version=?,"
            "reference_key_version=?,fingerprint_hash=?,fingerprint_schema_version=?,"
            "workflow_id=?,status=?,attempt_count=?,fencing_version=?,lease_owner=?,"
            "lease_token=?,lease_expires_at=?,created_at=?,envelope_created_at=?,updated_at=?,"
            "completed_at=? WHERE operation_id=? AND status=? AND fencing_version=?",
            values[1:] + (str(operation_id), expected_status.value, expected_fencing_version),
        )
        if cursor.rowcount != 1:
            raise GenerationConflict("external operation claim compare-and-swap failed")
        self._append_audit(audit_event)
        lease = ExternalOperationLease(
            operation_id=operation_id, owner_id=owner_id, lease_token=lease_token,
            fencing_version=updated.fencing_version, expires_at=lease_expires_at,
        )
        return updated, lease

    def transition_operation(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_lease_token: UUID, expected_fencing_version: int,
        target: ExternalOperationStatus, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        if (
            current.status is not expected_status
            or current.lease_token != expected_lease_token
            or current.fencing_version != expected_fencing_version
        ):
            raise GenerationConflict("external operation lease compare-and-swap failed")
        updated = (
            mark_external_operation_running(
                current, now=now, lease_token=expected_lease_token,
                fencing_version=expected_fencing_version,
            )
            if target is ExternalOperationStatus.RUNNING
            else finish_external_operation(
                current, target=target, now=now,
                lease_token=expected_lease_token, fencing_version=expected_fencing_version,
            )
        )
        self._check_audit(audit_event, updated, prior=current.status, resulting=updated.status)
        values = _operation_values(updated)
        cursor = self._connection.execute(
            "UPDATE external_operations SET domain=?,operation_type=?,provider=?,user_id=?,"
            "generation_id=?,external_reference_hash=?,reference_algorithm_version=?,"
            "reference_key_version=?,fingerprint_hash=?,fingerprint_schema_version=?,"
            "workflow_id=?,status=?,attempt_count=?,fencing_version=?,lease_owner=?,"
            "lease_token=?,lease_expires_at=?,created_at=?,envelope_created_at=?,updated_at=?,"
            "completed_at=? WHERE operation_id=? AND status=? AND lease_token=? AND fencing_version=?",
            values[1:] + (
                str(operation_id), expected_status.value, str(expected_lease_token),
                expected_fencing_version,
            ),
        )
        if cursor.rowcount != 1:
            raise GenerationConflict("external operation transition compare-and-swap failed")
        self._append_audit(audit_event)
        return updated

    def release_expired_claimed_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, proof: ClaimNotStartedProof,
        now: datetime, audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        if (
            current.status is not ExternalOperationStatus.CLAIMED
            or current.lease_token != expected_lease_token
            or current.fencing_version != expected_fencing_version
        ):
            raise GenerationConflict("claimed operation lease compare-and-swap failed")
        updated = release_expired_claimed_external_operation(current, now=now, proof=proof)
        self._check_audit(audit_event, updated, prior=current.status, resulting=updated.status)
        cursor = self._connection.execute(
            "UPDATE external_operations SET status=?,attempt_count=?,fencing_version=?,"
            "lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,updated_at=?,completed_at=NULL "
            "WHERE operation_id=? AND status='claimed' AND lease_token=? AND fencing_version=?",
            (
                updated.status.value, updated.attempt_count, updated.fencing_version,
                _dump_dt(updated.updated_at), str(operation_id), str(expected_lease_token),
                expected_fencing_version,
            ),
        )
        if cursor.rowcount != 1:
            raise GenerationConflict("claimed operation release compare-and-swap failed")
        self._append_audit(audit_event)
        return updated

    def release_claimed_operation_if_not_started(
        self, *, operation_id: UUID, now: datetime, actor_ref_hash: str | None = None
    ) -> ExternalOperationRecord:
        """Release CLAIMED only while its durable state proves RUNNING never committed."""
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        if current.status is not ExternalOperationStatus.CLAIMED:
            raise GenerationConflict("only CLAIMED operations can be released before RUNNING")
        if current.lease_token is None:
            raise ExternalOperationLeaseError("CLAIMED operation has no active lease token")

        proof_ref_hash = hashlib.sha256(
            (
                "payment-claim-not-started-v1|"
                f"{current.envelope.operation_id}|{current.lease_token}|"
                f"{current.fencing_version}|{_dump_dt(current.updated_at)}"
            ).encode("utf-8")
        ).hexdigest()
        proof = _issue_claim_not_started_proof(
            operation_id=current.envelope.operation_id,
            lease_token=current.lease_token,
            fencing_version=current.fencing_version,
            proof_ref_hash=proof_ref_hash,
            issued_at=now,
        )
        updated = release_claimed_external_operation_if_not_started(
            current, now=now, proof=proof
        )
        audit_event = ExternalOperationAuditEvent(
            event_id=uuid4(),
            operation_id=current.envelope.operation_id,
            domain=ExternalOperationDomain.PAYMENT,
            action_code="claim_released_before_running",
            prior_status=current.status,
            resulting_status=updated.status,
            actor_ref_hash=actor_ref_hash,
            evidence_ref_hash=proof_ref_hash,
            created_at=now,
        )
        self._check_audit(
            audit_event, updated,
            prior=current.status, resulting=updated.status,
        )
        cursor = self._connection.execute(
            "UPDATE external_operations SET status=?,attempt_count=?,fencing_version=?,"
            "lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,updated_at=?,completed_at=NULL "
            "WHERE operation_id=? AND status='claimed' AND lease_token=? AND fencing_version=?",
            (
                updated.status.value, updated.attempt_count, updated.fencing_version,
                _dump_dt(updated.updated_at), str(operation_id), str(current.lease_token),
                current.fencing_version,
            ),
        )
        if cursor.rowcount != 1:
            raise GenerationConflict("claimed operation release compare-and-swap failed")
        self._append_audit(audit_event)
        return updated

    def expire_running_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        updated = expire_running_external_operation(
            current, now=now, expected_lease_token=expected_lease_token,
            expected_fencing_version=expected_fencing_version,
        )
        self._check_audit(audit_event, updated, prior=current.status, resulting=updated.status)
        cursor = self._connection.execute(
            "UPDATE external_operations SET status='unknown',lease_owner=NULL,lease_token=NULL,"
            "lease_expires_at=NULL,updated_at=?,completed_at=NULL WHERE operation_id=? "
            "AND status='running' AND lease_token=? AND fencing_version=?",
            (
                _dump_dt(updated.updated_at), str(operation_id),
                str(expected_lease_token), expected_fencing_version,
            ),
        )
        if cursor.rowcount != 1:
            raise GenerationConflict("running operation expiry compare-and-swap failed")
        self._append_audit(audit_event)
        return updated

    def mark_operation_needs_review(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        if current.status is not expected_status:
            raise GenerationConflict("external operation review status compare-and-swap failed")
        updated = mark_external_operation_needs_review(
            current, now=now, expected_fencing_version=expected_fencing_version,
        )
        self._check_audit(audit_event, updated, prior=current.status, resulting=updated.status)
        cursor = self._connection.execute(
            "UPDATE external_operations SET status='needs_review',fencing_version=?,"
            "lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,updated_at=?,completed_at=NULL "
            "WHERE operation_id=? AND status=? AND fencing_version=?",
            (
                updated.fencing_version, _dump_dt(updated.updated_at),
                str(operation_id), expected_status.value, expected_fencing_version,
            ),
        )
        if cursor.rowcount != 1:
            raise GenerationConflict("external operation review compare-and-swap failed")
        self._append_audit(audit_event)
        return updated

    def reconcile_unknown(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, target: ExternalOperationStatus,
        evidence: VerifiedExternalOperationEvidence, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        updated = reconcile_external_operation(
            current, evidence=evidence, now=now,
            expected_fencing_version=expected_fencing_version,
        )
        if current.status is not expected_status or updated.status is not target:
            raise GenerationConflict("external operation reconciliation target or state mismatch")
        self._check_audit(audit_event, updated, prior=current.status, resulting=updated.status)
        cursor = self._connection.execute(
            "UPDATE external_operations SET status=?,updated_at=?,completed_at=? "
            "WHERE operation_id=? AND status=? AND fencing_version=?",
            (
                updated.status.value, _dump_dt(updated.updated_at),
                _dump_dt(updated.completed_at) if updated.completed_at else None,
                str(operation_id), expected_status.value, expected_fencing_version,
            ),
        )
        if cursor.rowcount != 1:
            raise GenerationConflict("external operation reconciliation compare-and-swap failed")
        self._append_audit(audit_event)
        return updated


class SQLiteExternalOperationReadinessCapability:
    """Read-only schema inspection; never applies DDL or changes migration state."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def get_external_operation_readiness(
        self, context: MigrationContextRef
    ) -> ExternalOperationSchemaReadiness:
        _require_active_transaction(self._connection)
        if self._connection.execute("PRAGMA query_only").fetchone()[0] != 1:
            raise RuntimeError("readiness capability requires a query-only SQLite transaction")
        checked_at = datetime.now(timezone.utc)
        if context.context_key != "external_operation":
            return ExternalOperationSchemaReadiness(
                context=context, status=SchemaReadinessStatus.NOT_READY,
                checked_at=checked_at, expected_schema_version="1",
                observed_schema_version=None, reason_code="unsupported_context",
            )
        cursor = self._connection.execute(
            "SELECT type,name FROM sqlite_master WHERE type IN ('table','index','trigger')"
        )
        objects = {(row[0], row[1]) for row in cursor.fetchall()}
        missing_items = [
            name for name in _REQUIRED_TABLES
            if ("table", name) not in objects
        ]
        for table, required_columns in _REQUIRED_COLUMNS.items():
            if ("table", table) not in objects:
                continue
            columns = {
                row[1] for row in self._connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            missing_items.extend(
                f"{table}.{column}" for column in sorted(required_columns - columns)
            )
        missing_items.extend(
            name for name in _REQUIRED_INDEXES if ("index", name) not in objects
        )
        missing_items.extend(
            name for name in _REQUIRED_TRIGGERS if ("trigger", name) not in objects
        )
        missing = tuple(missing_items)
        existing_tables = {name for kind, name in objects if kind == "table"}
        observed = None
        if "schema_migrations" in existing_tables:
            cursor = self._connection.execute(
                "SELECT schema_version FROM schema_migrations ORDER BY schema_version DESC LIMIT 1"
            )
            row = cursor.fetchone()
            observed = str(row[0]) if row else "0"
        status = (
            SchemaReadinessStatus.NOT_READY
            if missing
            else SchemaReadinessStatus.MIGRATION_REQUIRED
            if observed != "1"
            else SchemaReadinessStatus.UNKNOWN
        )
        if context.schema_version is not None and context.schema_version != "1":
            status = SchemaReadinessStatus.NOT_READY
        reason = (
            "schema_components_missing" if missing
            else "schema_version_not_applied" if observed != "1"
            else "schema_fingerprint_not_verified"
        )
        return ExternalOperationSchemaReadiness(
            context=context, status=status, checked_at=checked_at,
            expected_schema_version="1", observed_schema_version=observed,
            missing_components=missing, reason_code=reason,
        )


def sqlite_capability_builder(
    connection: sqlite3.Connection, purpose: TransactionPurpose
) -> PaymentCapabilitySet | PaymentRefundCapabilitySet | SQLitePaymentEventCapability | SQLiteSubscriptionUpdateInboxCapability | tuple[SQLiteAuthorizationFenceCapability, SQLitePaymentTransactionCapability, SQLiteSubscriptionUpdateApplicationCapability] | SQLiteExternalOperationReadinessCapability | SubscriptionUpdateRecoveryScanCapability | ReminderDispatchCapabilitySet | UserDataCapabilitySet | tuple[SQLiteAuthorizationFenceCapability, SQLitePaymentTransactionCapability, SQLitePaymentRecoveryCapability]:
    """Build the exact purpose-bound capabilities for SQLiteTransactionSession."""
    if not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
        raise RuntimeError("capabilities require an active SQLite transaction")
    if purpose is TransactionPurpose.REMINDER_DISPATCH:
        from sqlite_reminder_capabilities import (
            SQLiteReminderDispatchSourceCapability,
            SQLiteReminderExternalOperationCapability,
            SQLiteReminderOccurrenceCapability,
        )
        order = _SQLiteLockOrder()
        return ReminderDispatchCapabilitySet(
            authorization_fence=SQLiteAuthorizationFenceCapability(connection, order),
            occurrences=SQLiteReminderOccurrenceCapability(connection, order),
            external_operations=SQLiteReminderExternalOperationCapability(connection, order),
            source=SQLiteReminderDispatchSourceCapability(connection, order),
        )
    if purpose is TransactionPurpose.READINESS:
        return SQLiteExternalOperationReadinessCapability(connection)
    if purpose is TransactionPurpose.SUBSCRIPTION_UPDATE_SCAN:
        return SQLiteSubscriptionUpdateRecoveryScanCapability(connection)
    if purpose is TransactionPurpose.USER_DATA:
        order = _SQLiteLockOrder()
        authorization_fence = SQLiteAuthorizationFenceCapability(connection, order)
        return UserDataCapabilitySet(
            authorization_fence=authorization_fence,
            privacy_consent=SQLiteUserDataPrivacyConsentCapability(connection, order),
            lifecycle=SQLiteUserDataLifecycleCapability(
                connection, order, authorization_fence
            ),
            paid_followup=SQLiteUserDataPaidFollowupCapability(connection, order),
            ai_consent=SQLiteUserDataAIConsentCapability(connection, order),
            diagnostic_progress=SQLiteUserDataDiagnosticProgressCapability(connection, order),
            reminder_settings=SQLiteUserDataReminderSettingsCapability(connection, order),
            expense_breakdowns=SQLiteUserDataExpenseBreakdownCapability(connection, order),
            financial_history=SQLiteUserDataFinancialHistoryCapability(connection, order),
            diagnostic_finalization=SQLiteUserDataDiagnosticFinalizationCapability(connection, order),
        )
    if purpose is TransactionPurpose.INBOX_RECEIVE:
        return SQLitePaymentEventCapability(connection)
    if purpose is TransactionPurpose.SUBSCRIPTION_UPDATE_RECEIVE:
        return SQLiteSubscriptionUpdateInboxCapability(connection)
    if purpose is TransactionPurpose.SUBSCRIPTION_UPDATE_APPLY:
        order = _SQLiteLockOrder()
        return (
            SQLiteAuthorizationFenceCapability(connection, order),
            SQLitePaymentTransactionCapability(connection, order),
            SQLiteSubscriptionUpdateApplicationCapability(connection, order),
        )
    if purpose is TransactionPurpose.PAYMENT_RECOVERY:
        order = _SQLiteLockOrder()
        return (
            SQLiteAuthorizationFenceCapability(connection, order),
            SQLitePaymentTransactionCapability(connection, order),
            SQLitePaymentRecoveryCapability(connection, order),
        )
    if purpose is TransactionPurpose.REFUND:
        order = _SQLiteLockOrder()
        return PaymentRefundCapabilitySet(
            authorization_fence=SQLiteAuthorizationFenceCapability(connection, order),
            payment=SQLitePaymentTransactionCapability(connection, order),
            external_operations=SQLiteExternalOperationRepository(connection, order),
            refund=SQLitePaymentRefundCapability(connection, order),
        )
    if purpose not in _PAYMENT_PURPOSES:
        raise ValueError("unsupported SQLite transaction purpose")
    order = _SQLiteLockOrder()
    return PaymentCapabilitySet(
        authorization_fence=SQLiteAuthorizationFenceCapability(connection, order),
        payment=SQLitePaymentTransactionCapability(connection, order),
        payment_intents=SQLitePaymentIntentCapability(connection, order),
        external_operations=SQLiteExternalOperationRepository(connection, order),
        settlement=SQLitePaymentSettlementCapability(connection, order),
        subscription_cancellation=(
            SQLiteSubscriptionCancellationCapability(connection, order)
            if purpose is TransactionPurpose.SUBSCRIPTION_CANCELLATION else None
        ),
        subscription_update_application=(
            SQLiteSubscriptionUpdateApplicationCapability(connection, order)
            if purpose is TransactionPurpose.SUBSCRIPTION_CANCELLATION else None
        ),
    )


def create_sqlite_transaction_manager(
    connection_factory,
) -> DefaultTransactionManager:
    """Compose the shared transaction manager with injected SQLite connections.

    The caller retains responsibility for selecting the database and configuring
    each connection. This function performs no connection or database I/O.
    """
    if not callable(connection_factory):
        raise TypeError("connection_factory must be callable")
    session_factory = SQLiteTransactionSessionFactory(
        _connection_factory=connection_factory,
        _capability_builder=sqlite_capability_builder,
    )
    return DefaultTransactionManager(session_factory)

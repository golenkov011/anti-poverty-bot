"""PostgreSQL connection/session adapter for the purpose-bound transaction manager.

The connection factory and capability builder are injected by trusted composition
code. This module owns one private psycopg 3 connection per session and does not
select application storage, inspect environment variables, or implement adapters.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row

from transaction_uow import (
    AuthorizationFenceCapability,
    PaymentCapabilitySet,
    PaymentEventCapability,
    PaymentRefundCapabilitySet,
    PaymentTransactionCapability,
    ReadinessQueryCapability,
    SubscriptionUpdateApplicationCapability,
    SubscriptionUpdateInboxCapability,
    SubscriptionUpdateRecoveryScanCapability,
    TransactionBackendSession,
    TransactionPurpose,
    UserDataCapabilitySet,
    ReminderDispatchCapabilitySet,
)


_PAYMENT_WRITE_PURPOSES = frozenset({
    TransactionPurpose.PREPARE,
    TransactionPurpose.CLAIM,
    TransactionPurpose.FINALIZE,
    TransactionPurpose.RECONCILE,
    TransactionPurpose.SUBSCRIPTION_CANCELLATION,
})


class PostgresTransactionConfigurationError(RuntimeError):
    """A safe, normalized PostgreSQL session configuration failure."""


class PostgresTransactionError(RuntimeError):
    """A safe, normalized PostgreSQL transaction lifecycle failure."""


class PostgresCommitOutcomeUnknown(PostgresTransactionError):
    """Commit failed; the database outcome is unknown and must not be retried."""


ConnectionFactory = Callable[[], psycopg.Connection]
CapabilityBuilder = Callable[[psycopg.Connection, TransactionPurpose], object]


def _add_cleanup_note(primary: BaseException, label: str, error: BaseException) -> None:
    """Attach only the secondary exception type, never driver text or SQL."""
    primary.add_note(f"{label} also failed: {type(error).__name__}")


@dataclass(slots=True)
class PostgresTransactionSession:
    """One private psycopg connection with an explicit transaction lifecycle."""

    _connection: psycopg.Connection
    _capability_builder: CapabilityBuilder
    _begin_attempted: bool = False
    _active: bool = False
    _read_only: bool | None = None
    _closed: bool = False
    _close_attempted: bool = False
    _commit_attempted: bool = False
    _rollback_attempted: bool = False
    _capabilities_built: bool = False

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("PostgreSQL transaction session is closed")

    def _require_active(self) -> None:
        self._require_open()
        if not self._active:
            raise RuntimeError("PostgreSQL transaction session has no active transaction")

    def _transaction_status(self):
        try:
            return self._connection.info.transaction_status
        except Exception:
            raise PostgresTransactionError(
                "PostgreSQL transaction status is unavailable"
            ) from None

    def _build(self, purpose: TransactionPurpose):
        self._require_active()
        if self._capabilities_built:
            raise RuntimeError("PostgreSQL transaction capabilities were already built")
        self._capabilities_built = True
        try:
            return self._capability_builder(self._connection, purpose)
        except Exception:
            raise PostgresTransactionError(
                "PostgreSQL capability construction failed"
            ) from None

    def begin(self, *, read_only: bool) -> None:
        """Begin exactly one explicit transaction, leaving no active tx on failure."""
        self._require_open()
        if self._begin_attempted:
            raise RuntimeError("PostgreSQL transaction session begin called more than once")
        if type(read_only) is not bool:
            raise TypeError("read_only must be bool")
        if self._transaction_status() != TransactionStatus.IDLE:
            raise RuntimeError("PostgreSQL connection must be idle before begin")

        self._begin_attempted = True
        statement = "BEGIN READ ONLY" if read_only else "BEGIN"
        try:
            self._connection.execute(statement)
            if self._transaction_status() != TransactionStatus.INTRANS:
                raise PostgresTransactionError(
                    "PostgreSQL did not enter the requested transaction"
                )
            self._active = True
            self._read_only = read_only
        except BaseException as exc:
            # begin() owns cleanup because the manager considers a failed begin
            # not to have started a transaction.
            try:
                if self._transaction_status() != TransactionStatus.IDLE:
                    self._connection.rollback()
            except BaseException as rollback_error:
                _add_cleanup_note(exc, "PostgreSQL begin rollback", rollback_error)
            if isinstance(exc, (PostgresTransactionError, RuntimeError, TypeError, ValueError)):
                raise
            if isinstance(exc, Exception):
                raise PostgresTransactionError(
                    "PostgreSQL transaction begin failed"
                ) from None
            raise

    def user_data_capabilities(self) -> UserDataCapabilitySet:
        """Build the exact, complete USER_DATA capability set for a write tx."""
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError("User data capabilities require a write transaction")
        result = self._build(TransactionPurpose.USER_DATA)
        if type(result) is not UserDataCapabilitySet:
            raise TypeError(
                "PostgreSQL capability builder returned an invalid user-data capability set"
            )
        return result

    def reminder_dispatch_capabilities(self) -> ReminderDispatchCapabilitySet:
        """Fail closed until the independent PostgreSQL reminder adapter exists."""
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError("Reminder-dispatch capabilities require a write transaction")
        if self._capabilities_built:
            raise RuntimeError("PostgreSQL transaction capabilities were already built")
        raise RuntimeError(
            "PostgreSQL reminder dispatch adapter is not implemented"
        )

    def payment_capabilities(
        self, *, purpose: TransactionPurpose
    ) -> PaymentCapabilitySet:
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError("Payment capabilities require a write transaction")
        if (
            not isinstance(purpose, TransactionPurpose)
            or purpose not in _PAYMENT_WRITE_PURPOSES
        ):
            raise ValueError("PostgreSQL payment capabilities reject this transaction purpose")
        result = self._build(purpose)
        if not isinstance(result, PaymentCapabilitySet):
            raise TypeError("PostgreSQL builder returned an invalid payment capability set")
        self._mark_built()
        return result

    def payment_refund_capabilities(self) -> PaymentRefundCapabilitySet:
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError("Payment-refund capabilities require a write transaction")
        result = self._build(TransactionPurpose.REFUND)
        if not isinstance(result, PaymentRefundCapabilitySet):
            raise TypeError("PostgreSQL builder returned an invalid refund capability set")
        self._mark_built()
        return result

    def payment_inbox_capability(self) -> PaymentEventCapability:
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError("Payment inbox capability requires a write transaction")
        result = self._build(TransactionPurpose.INBOX_RECEIVE)
        if not isinstance(result, PaymentEventCapability):
            raise TypeError("PostgreSQL builder returned an invalid inbox capability")
        self._mark_built()
        return result

    def subscription_update_inbox_capability(self) -> SubscriptionUpdateInboxCapability:
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError(
                "Subscription-update inbox requires a write transaction"
            )
        result = self._build(TransactionPurpose.SUBSCRIPTION_UPDATE_RECEIVE)
        if not isinstance(result, SubscriptionUpdateInboxCapability):
            raise TypeError(
                "PostgreSQL builder returned an invalid subscription-update inbox capability"
            )
        self._mark_built()
        return result

    def subscription_update_application_capabilities(
        self,
    ) -> tuple[
        AuthorizationFenceCapability,
        PaymentTransactionCapability,
        SubscriptionUpdateApplicationCapability,
    ]:
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError(
                "Subscription-update application requires a write transaction"
            )
        result = self._build(TransactionPurpose.SUBSCRIPTION_UPDATE_APPLY)
        if (
            not isinstance(result, tuple)
            or len(result) != 3
            or not isinstance(result[0], AuthorizationFenceCapability)
            or not isinstance(result[1], PaymentTransactionCapability)
            or not isinstance(result[2], SubscriptionUpdateApplicationCapability)
        ):
            raise TypeError(
                "PostgreSQL builder returned invalid subscription-update application capabilities"
            )
        self._mark_built()
        return result

    def subscription_update_recovery_scan_capability(self) -> SubscriptionUpdateRecoveryScanCapability:
        """Fail closed until PostgreSQL has a reviewed scan adapter and parity tests."""
        self._require_active()
        if self._read_only is not True:
            raise RuntimeError("subscription-update recovery scan requires a read-only transaction")
        raise RuntimeError("PostgreSQL subscription-update recovery scan is not implemented")

    def readiness_capability(self) -> ReadinessQueryCapability:
        """Build only a read-only readiness projection."""
        self._require_active()
        if self._read_only is not True:
            raise RuntimeError("Readiness capability requires a read-only transaction")
        result = self._build(TransactionPurpose.READINESS)
        if not isinstance(result, ReadinessQueryCapability):
            raise TypeError("PostgreSQL builder returned an invalid readiness capability")
        self._mark_built()
        return result

    def commit(self) -> None:
        """Attempt commit once; a failure always has an unknown outcome."""
        self._require_active()
        if self._commit_attempted:
            raise RuntimeError("PostgreSQL transaction commit called more than once")
        self._commit_attempted = True
        if self._transaction_status() == TransactionStatus.IDLE:
            self._active = False
            raise PostgresCommitOutcomeUnknown(
                "PostgreSQL transaction ended before commit; outcome may be unknown"
            )
        try:
            self._connection.commit()
        except Exception:
            raise PostgresCommitOutcomeUnknown(
                "PostgreSQL transaction commit failed; outcome may be unknown"
            ) from None
        self._active = False

    def rollback(self) -> None:
        """Attempt rollback at most once while the transaction remains active."""
        self._require_open()
        if self._rollback_attempted:
            raise RuntimeError("PostgreSQL transaction rollback called more than once")
        if not self._begin_attempted or not self._active:
            raise RuntimeError("PostgreSQL transaction session has no rollbackable transaction")
        self._rollback_attempted = True
        try:
            if self._transaction_status() != TransactionStatus.IDLE:
                self._connection.rollback()
        except Exception:
            raise PostgresTransactionError(
                "PostgreSQL transaction rollback failed"
            ) from None
        self._active = False

    def close(self) -> None:
        """Close the private connection exactly once."""
        if self._close_attempted:
            raise RuntimeError("PostgreSQL transaction session close called more than once")
        self._close_attempted = True
        self._closed = True
        self._active = False
        try:
            self._connection.close()
        except Exception:
            raise PostgresTransactionError(
                "PostgreSQL transaction connection close failed"
            ) from None


@dataclass(frozen=True, slots=True)
class PostgresTransactionSessionFactory:
    """Create one private, idle psycopg connection per session request.

    The injected connection factory owns connection establishment. This factory
    applies the required autocommit and named-row configuration without issuing
    SQL, opening transactions, reading environment variables, or checking schema.
    """

    _connection_factory: ConnectionFactory
    _capability_builder: CapabilityBuilder

    def __post_init__(self) -> None:
        if not callable(self._connection_factory):
            raise TypeError("connection_factory must be callable")
        if not callable(self._capability_builder):
            raise TypeError("capability_builder must be callable")

    def __call__(self) -> TransactionBackendSession:
        try:
            connection = self._connection_factory()
        except Exception:
            raise PostgresTransactionConfigurationError(
                "PostgreSQL connection factory failed"
            ) from None

        if not isinstance(connection, psycopg.Connection):
            raise TypeError("connection_factory must return a psycopg.Connection")

        try:
            if connection.info.transaction_status != TransactionStatus.IDLE:
                raise RuntimeError(
                    "PostgreSQL connection factory must return a fresh idle connection"
                )
            connection.autocommit = True
            connection.row_factory = dict_row
        except BaseException as exc:
            try:
                connection.close()
            except BaseException as close_error:
                _add_cleanup_note(exc, "PostgreSQL factory connection close", close_error)
            if not isinstance(exc, Exception):
                raise
            if isinstance(exc, RuntimeError):
                raise
            raise PostgresTransactionConfigurationError(
                "PostgreSQL connection configuration failed"
            ) from None

        return PostgresTransactionSession(
            _connection=connection,
            _capability_builder=self._capability_builder,
        )

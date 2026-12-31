"""SQLite connection/session adapter for the purpose-bound transaction manager.

The connection factory and capability builder are injected by trusted composition
code. This module owns one private connection per session and deliberately does
not select an application database path, inspect environment variables, import
legacy storage helpers, or implement domain repositories.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Callable

from transaction_uow import (
    PaymentCapabilitySet,
    PaymentRefundCapabilitySet,
    PaymentEventCapability,
    ReadinessQueryCapability,
    TransactionBackendSession,
    TransactionPurpose,
    SubscriptionUpdateInboxCapability,
    SubscriptionUpdateApplicationCapability,
    SubscriptionUpdateRecoveryScanCapability,
    AuthorizationFenceCapability,
    PaymentTransactionCapability,
    PaymentRecoveryCapability,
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


CapabilityBuilder = Callable[
    [sqlite3.Connection, TransactionPurpose],
    PaymentCapabilitySet | PaymentRefundCapabilitySet | PaymentEventCapability | SubscriptionUpdateInboxCapability | UserDataCapabilitySet | ReminderDispatchCapabilitySet | tuple[AuthorizationFenceCapability, PaymentTransactionCapability, SubscriptionUpdateApplicationCapability] | ReadinessQueryCapability | SubscriptionUpdateRecoveryScanCapability | tuple[AuthorizationFenceCapability, PaymentTransactionCapability, PaymentRecoveryCapability],
]
ConnectionFactory = Callable[[], sqlite3.Connection]


def _add_cleanup_note(primary: BaseException, label: str, error: BaseException) -> None:
    """Attach safe cleanup metadata without copying driver messages or SQL."""
    primary.add_note(f"{label} also failed: {type(error).__name__}")


@dataclass(slots=True)
class SQLiteTransactionSession:
    """One private SQLite connection with a strict transaction lifecycle.

    The injected capability builder is trusted composition code. It receives
    the private connection solely to construct narrowly scoped domain
    capabilities; neither this session nor the manager exposes the connection.
    """

    _connection: sqlite3.Connection
    _capability_builder: CapabilityBuilder
    _begin_attempted: bool = False
    _active: bool = False
    _read_only: bool | None = None
    _closed: bool = False
    _close_attempted: bool = False
    _capabilities_built: bool = False

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("SQLite transaction session is closed")

    def _require_active(self) -> None:
        self._require_open()
        if not self._active:
            raise RuntimeError("SQLite transaction session has no active transaction")

    def _read_pragma_int(self, pragma: str) -> int:
        # pragma is a fixed internal literal at each call site, never user input.
        row = self._connection.execute(f"PRAGMA {pragma}").fetchone()
        if row is None or not row:
            raise RuntimeError(f"SQLite could not verify {pragma}")
        return int(row[0])

    def begin(self, *, read_only: bool) -> None:
        """Configure and begin one explicit transaction.

        If setup fails, any partial transaction is rolled back when possible,
        then the original failure is re-raised. If rollback also fails, this
        session retains connection-close ownership with the manager; the
        manager's final close is the containment boundary.
        """
        self._require_open()
        if self._begin_attempted:
            raise RuntimeError("SQLite transaction session begin called more than once")
        if type(read_only) is not bool:
            raise TypeError("read_only must be bool")
        if self._connection.in_transaction:
            raise RuntimeError("SQLite connection must be idle before begin")
        self._begin_attempted = True

        try:
            self._connection.execute("PRAGMA foreign_keys = ON")
            if self._read_pragma_int("foreign_keys") != 1:
                raise RuntimeError("SQLite foreign-key enforcement is unavailable")

            if read_only:
                self._connection.execute("PRAGMA query_only = ON")
                if self._read_pragma_int("query_only") != 1:
                    raise RuntimeError("SQLite read-only enforcement is unavailable")
                self._connection.execute("BEGIN")
            else:
                self._connection.execute("PRAGMA query_only = OFF")
                if self._read_pragma_int("query_only") != 0:
                    raise RuntimeError("SQLite write transaction mode is unavailable")
                self._connection.execute("BEGIN IMMEDIATE")

            if not self._connection.in_transaction:
                raise RuntimeError("SQLite did not enter the requested transaction")
            self._active = True
            self._read_only = read_only
        except BaseException as exc:
            if self._connection.in_transaction:
                try:
                    self._connection.rollback()
                except BaseException as rollback_error:
                    # Preserve the begin failure and leave final connection
                    # cleanup to the manager, which owns session.close().
                    _add_cleanup_note(exc, "SQLite begin cleanup rollback", rollback_error)
            raise

    def user_data_capabilities(self) -> UserDataCapabilitySet:
        """Build only user-data and fence capabilities for a fresh write transaction."""
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError("User data capabilities require a write transaction")
        if self._capabilities_built:
            raise RuntimeError("SQLite transaction capabilities were already built")

        capabilities = self._capability_builder(
            self._connection, TransactionPurpose.USER_DATA
        )
        if not isinstance(capabilities, UserDataCapabilitySet):
            raise TypeError("SQLite capability builder returned an invalid user-data capability set")
        self._capabilities_built = True
        return capabilities

    def reminder_dispatch_capabilities(self) -> ReminderDispatchCapabilitySet:
        """Build only fence-first reminder capabilities for a fresh write transaction."""
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError("Reminder-dispatch capabilities require a write transaction")
        if self._capabilities_built:
            raise RuntimeError("SQLite transaction capabilities were already built")

        capabilities = self._capability_builder(
            self._connection, TransactionPurpose.REMINDER_DISPATCH
        )
        if not isinstance(capabilities, ReminderDispatchCapabilitySet):
            raise TypeError(
                "SQLite capability builder returned an invalid reminder-dispatch capability set"
            )
        self._capabilities_built = True
        return capabilities

    def payment_capabilities(self, *, purpose: TransactionPurpose) -> PaymentCapabilitySet:
        """Build the payment-only capability set for an active write transaction."""
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError("Payment capabilities require a write transaction")
        if not isinstance(purpose, TransactionPurpose) or purpose not in _PAYMENT_WRITE_PURPOSES:
            raise ValueError("SQLite payment capabilities reject this transaction purpose")
        if self._capabilities_built:
            raise RuntimeError("SQLite transaction capabilities were already built")

        capabilities = self._capability_builder(self._connection, purpose)
        if not isinstance(capabilities, PaymentCapabilitySet):
            raise TypeError("SQLite capability builder returned an invalid payment capability set")
        self._capabilities_built = True
        return capabilities

    def payment_recovery_capabilities(
        self,
    ) -> tuple[AuthorizationFenceCapability, PaymentTransactionCapability, PaymentRecoveryCapability]:
        """Build only the fenced recovery capabilities for a fresh write transaction."""
        self._require_active()
        if self._read_only is not False or self._capabilities_built:
            raise RuntimeError("payment recovery requires a fresh write transaction")
        capabilities = self._capability_builder(
            self._connection, TransactionPurpose.PAYMENT_RECOVERY
        )
        if (
            not isinstance(capabilities, tuple) or len(capabilities) != 3
            or not isinstance(capabilities[0], AuthorizationFenceCapability)
            or not isinstance(capabilities[1], PaymentTransactionCapability)
            or not isinstance(capabilities[2], PaymentRecoveryCapability)
        ):
            raise TypeError("SQLite builder returned invalid payment-recovery capabilities")
        self._capabilities_built = True
        return capabilities

    def payment_refund_capabilities(self) -> PaymentRefundCapabilitySet:
        """Build only the dedicated refund capability set for REFUND."""
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError("Payment-refund capabilities require a write transaction")
        if self._capabilities_built:
            raise RuntimeError("SQLite transaction capabilities were already built")

        capabilities = self._capability_builder(
            self._connection, TransactionPurpose.REFUND
        )
        if not isinstance(capabilities, PaymentRefundCapabilitySet):
            raise TypeError("SQLite capability builder returned an invalid refund capability set")
        self._capabilities_built = True
        return capabilities

    def payment_inbox_capability(self) -> PaymentEventCapability:
        """Build only the inbox receipt capability for INBOX_RECEIVE."""
        self._require_active()
        if self._read_only is not False:
            raise RuntimeError("Payment inbox capability requires a write transaction")
        if self._capabilities_built:
            raise RuntimeError("SQLite transaction capabilities were already built")
        capability = self._capability_builder(
            self._connection, TransactionPurpose.INBOX_RECEIVE
        )
        if not isinstance(capability, PaymentEventCapability):
            raise TypeError("SQLite capability builder returned an invalid inbox capability")
        self._capabilities_built = True
        return capability

    def subscription_update_inbox_capability(self) -> SubscriptionUpdateInboxCapability:
        self._require_active()
        if self._read_only is not False or self._capabilities_built:
            raise RuntimeError("subscription-update inbox requires a fresh write transaction")
        capability = self._capability_builder(
            self._connection, TransactionPurpose.SUBSCRIPTION_UPDATE_RECEIVE
        )
        if not isinstance(capability, SubscriptionUpdateInboxCapability):
            raise TypeError("SQLite builder returned an invalid subscription-update inbox capability")
        self._capabilities_built = True
        return capability

    def subscription_update_application_capabilities(self) -> tuple[AuthorizationFenceCapability, PaymentTransactionCapability, SubscriptionUpdateApplicationCapability]:
        self._require_active()
        if self._read_only is not False or self._capabilities_built:
            raise RuntimeError("subscription-update application requires a fresh write transaction")
        capabilities = self._capability_builder(
            self._connection, TransactionPurpose.SUBSCRIPTION_UPDATE_APPLY
        )
        if (
            not isinstance(capabilities, tuple) or len(capabilities) != 3
            or not isinstance(capabilities[0], AuthorizationFenceCapability)
            or not isinstance(capabilities[1], PaymentTransactionCapability)
            or not isinstance(capabilities[2], SubscriptionUpdateApplicationCapability)
        ):
            raise TypeError("SQLite builder returned invalid subscription-update application capabilities")
        self._capabilities_built = True
        return capabilities

    def subscription_update_recovery_scan_capability(self) -> SubscriptionUpdateRecoveryScanCapability:
        self._require_active()
        if self._read_only is not True or self._capabilities_built:
            raise RuntimeError("subscription-update recovery scan requires a fresh read-only transaction")
        capability = self._capability_builder(
            self._connection, TransactionPurpose.SUBSCRIPTION_UPDATE_SCAN
        )
        if not isinstance(capability, SubscriptionUpdateRecoveryScanCapability):
            raise TypeError("SQLite builder returned an invalid subscription-update recovery scan capability")
        self._capabilities_built = True
        return capability

    def readiness_capability(self) -> ReadinessQueryCapability:
        """Build only the read-only readiness capability for READINESS."""
        self._require_active()
        if self._read_only is not True:
            raise RuntimeError("Readiness capability requires a read-only transaction")
        if self._capabilities_built:
            raise RuntimeError("SQLite transaction capabilities were already built")

        capability = self._capability_builder(
            self._connection, TransactionPurpose.READINESS
        )
        if not isinstance(capability, ReadinessQueryCapability):
            raise TypeError("SQLite capability builder returned an invalid readiness capability")
        self._capabilities_built = True
        return capability

    def commit(self) -> None:
        """Commit the active transaction exactly once; never retry internally."""
        self._require_active()
        try:
            self._connection.commit()
        except BaseException:
            # The outcome may be unknown. Do not retry or mark it successful.
            raise RuntimeError("SQLite transaction commit failed; outcome may be unknown") from None
        self._active = False

    def rollback(self) -> None:
        """Roll back an active transaction at most once."""
        self._require_active()
        try:
            self._connection.rollback()
        except BaseException:
            raise RuntimeError("SQLite transaction rollback failed") from None
        self._active = False

    def close(self) -> None:
        """Close the private connection once; repeated close is rejected."""
        if self._close_attempted:
            raise RuntimeError("SQLite transaction session close called more than once")
        self._close_attempted = True
        self._closed = True
        self._active = False
        try:
            self._connection.close()
        except BaseException:
            raise RuntimeError("SQLite transaction connection close failed") from None


@dataclass(frozen=True, slots=True)
class SQLiteTransactionSessionFactory:
    """Create one session around one fresh, idle connection per invocation.

    The supplied connection factory must return a newly opened SQLite
    connection on every call. The adapter verifies that it is idle before
    beginning a transaction; it never reuses or discovers application storage.
    """

    _connection_factory: ConnectionFactory
    _capability_builder: CapabilityBuilder

    def __post_init__(self) -> None:
        if not callable(self._connection_factory):
            raise TypeError("connection_factory must be callable")
        if not callable(self._capability_builder):
            raise TypeError("capability_builder must be callable")

    def __call__(self) -> TransactionBackendSession:
        connection = self._connection_factory()
        if not isinstance(connection, sqlite3.Connection):
            raise TypeError("connection_factory must return sqlite3.Connection")
        if connection.in_transaction:
            try:
                connection.close()
            except BaseException:
                raise RuntimeError(
                    "SQLite connection factory returned a non-idle connection; close also failed"
                ) from None
            raise RuntimeError("SQLite connection factory must return a fresh idle connection")
        return SQLiteTransactionSession(
            _connection=connection,
            _capability_builder=self._capability_builder,
        )

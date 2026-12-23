"""Purpose-bound transaction composition contracts.

This module is deliberately backend-neutral. It defines no SQL, connection
factory, migration, commit implementation, or network/provider behavior.
"""
from __future__ import annotations

from contextlib import AbstractContextManager
from enum import StrEnum
from typing import Protocol, runtime_checkable

from external_operation_repository import ExternalOperationUnitOfWork
from readiness_contracts import MigrationContextRef, SchemaReadinessReport


class TransactionPurpose(StrEnum):
    PREPARE = "prepare"
    CLAIM = "claim"
    FINALIZE = "finalize"
    RECONCILE = "reconcile"
    READINESS = "readiness"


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
    if purpose is TransactionPurpose.READINESS and write:
        raise ValueError("READINESS transactions are strictly read-only")
    if purpose in _PAYMENT_WRITE_PURPOSES and not write:
        raise ValueError(f"{purpose.value} requires a write-capable transaction")


@runtime_checkable
class PaymentTransactionCapability(Protocol):
    """Narrow payment view supplied only to an approved payment transaction."""

    def lock_payment_scope(self, user_id: int) -> None:
        """Acquire the payment mutex before touching payment or operation rows."""
        ...


@runtime_checkable
class ComposedUnitOfWork(Protocol):
    """Base transaction context; implementation owns one connection and one commit."""

    purpose: TransactionPurpose


@runtime_checkable
class PaymentComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    """Payment-only composition: Payment and ExternalOperation share one UoW."""

    payment: PaymentTransactionCapability
    external_operations: ExternalOperationUnitOfWork


@runtime_checkable
class ReadinessQueryCapability(Protocol):
    """Read-only readiness projection; no insert/update/delete/DDL methods exist."""

    def get_readiness_report(
        self, context: MigrationContextRef
    ) -> SchemaReadinessReport:
        ...


@runtime_checkable
class ReadinessComposedUnitOfWork(ComposedUnitOfWork, Protocol):
    """Read-only transaction surface with no payment or mutation capability."""

    readiness: ReadinessQueryCapability


@runtime_checkable
class TransactionManager(Protocol):
    """Create one purpose-bound transaction; never expose a raw connection."""

    def payment_unit_of_work(
        self, *, purpose: TransactionPurpose
    ) -> AbstractContextManager[PaymentComposedUnitOfWork]:
        """Accept PREPARE/CLAIM/FINALIZE/RECONCILE only; commit or rollback once."""
        ...

    def readiness_unit_of_work(
        self,
    ) -> AbstractContextManager[ReadinessComposedUnitOfWork]:
        """Open a read-only transaction with no write-capable capability."""
        ...

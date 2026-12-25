"""Backend-neutral orchestration for purpose-bound database transactions.

This module owns transaction lifecycle only. A backend session privately owns
its connection and supplies the exact capability set for the requested UoW.
No SQL, driver, environment, filesystem, network, provider or Telegram behavior
belongs here.
"""
from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import Callable, Iterator, TypeVar

from transaction_uow import (
    AuthorizationFenceCapability,
    FencedPaymentComposedUnitOfWork,
    PaymentEventCapability,
    PaymentInboxComposedUnitOfWork,
    PaymentExternalOperationCapability,
    PaymentIntentCapability,
    PaymentSettlementCapability,
    PaymentTransactionCapability,
    ReadinessComposedUnitOfWork,
    ReadinessQueryCapability,
    TransactionBackendSession,
    TransactionBackendSessionFactory,
    TransactionPurpose,
    validate_payment_authorization_fence_purpose,
    validate_transaction_request,
)


_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class _PaymentUnitOfWork:
    """Narrow payment composition; no backend session or raw connection leaks."""

    purpose: TransactionPurpose
    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    payment_intents: PaymentIntentCapability
    external_operations: PaymentExternalOperationCapability
    settlement: PaymentSettlementCapability | None


@dataclass(frozen=True, slots=True)
class _PaymentInboxUnitOfWork:
    purpose: TransactionPurpose
    payment_events: PaymentEventCapability


@dataclass(frozen=True, slots=True)
class _ReadinessUnitOfWork:
    """Read-only readiness composition with no mutation capability."""

    purpose: TransactionPurpose
    readiness: ReadinessQueryCapability


class DefaultTransactionManager:
    """Create one backend session and one transaction for each UoW."""

    def __init__(self, session_factory: TransactionBackendSessionFactory) -> None:
        if not callable(session_factory):
            raise TypeError("session_factory must be callable")
        self._session_factory = session_factory

    @staticmethod
    def _add_secondary_error(
        primary: BaseException, label: str, secondary: BaseException
    ) -> None:
        """Preserve the original failure while recording cleanup failures."""
        primary.add_note(f"{label} also failed: {type(secondary).__name__}")

    @contextmanager
    def _unit_of_work(
        self,
        *,
        read_only: bool,
        build: Callable[[TransactionBackendSession], _T],
    ) -> Iterator[_T]:
        """Run one transaction; never retry commit or rollback."""
        session: TransactionBackendSession = self._session_factory()
        transaction_started = False
        primary_error: BaseException | None = None

        try:
            # Backend contract: if begin() raises, it leaves no active transaction.
            session.begin(read_only=read_only)
            transaction_started = True
            unit = build(session)
            yield unit
            session.commit()
            transaction_started = False
        except BaseException as exc:
            primary_error = exc
            if transaction_started:
                # One attempt only. In particular, never retry a failed commit.
                transaction_started = False
                try:
                    session.rollback()
                except BaseException as rollback_error:
                    self._add_secondary_error(exc, "Rollback", rollback_error)
            raise
        finally:
            try:
                session.close()
            except BaseException as close_error:
                if primary_error is not None:
                    self._add_secondary_error(primary_error, "Session close", close_error)
                else:
                    raise

    def payment_unit_of_work(
        self, *, purpose: TransactionPurpose
    ) -> AbstractContextManager[FencedPaymentComposedUnitOfWork]:
        """Open a fenced payment transaction for an explicitly allowed purpose."""
        validate_payment_authorization_fence_purpose(purpose)
        validate_transaction_request(purpose=purpose, write=True)

        def build(session: TransactionBackendSession) -> FencedPaymentComposedUnitOfWork:
            capabilities = session.payment_capabilities(purpose=purpose)
            if not isinstance(capabilities.authorization_fence, AuthorizationFenceCapability):
                raise TypeError("backend did not provide an authorization-fence capability")
            if not isinstance(capabilities.payment, PaymentTransactionCapability):
                raise TypeError("backend did not provide a payment capability")
            if not isinstance(capabilities.payment_intents, PaymentIntentCapability):
                raise TypeError("backend did not provide a payment-intent capability")
            if not isinstance(
                capabilities.external_operations, PaymentExternalOperationCapability
            ):
                raise TypeError("backend did not provide a payment ExternalOperation capability")
            if capabilities.settlement is not None and not isinstance(
                capabilities.settlement, PaymentSettlementCapability
            ):
                raise TypeError("backend provided an invalid payment-settlement capability")
            return _PaymentUnitOfWork(
                purpose=purpose,
                authorization_fence=capabilities.authorization_fence,
                payment=capabilities.payment,
                payment_intents=capabilities.payment_intents,
                external_operations=capabilities.external_operations,
                settlement=capabilities.settlement,
            )

        return self._unit_of_work(read_only=False, build=build)

    def payment_inbox_unit_of_work(
        self,
    ) -> AbstractContextManager[PaymentInboxComposedUnitOfWork]:
        """Open T1 with only the durable inbox capability and no authorization fence."""
        purpose = TransactionPurpose.INBOX_RECEIVE
        validate_transaction_request(purpose=purpose, write=True)

        def build(session: TransactionBackendSession) -> PaymentInboxComposedUnitOfWork:
            capability = session.payment_inbox_capability()
            if not isinstance(capability, PaymentEventCapability):
                raise TypeError("backend did not provide a payment-event capability")
            return _PaymentInboxUnitOfWork(
                purpose=purpose, payment_events=capability
            )

        return self._unit_of_work(read_only=False, build=build)

    def readiness_unit_of_work(
        self,
    ) -> AbstractContextManager[ReadinessComposedUnitOfWork]:
        """Open a read-only readiness transaction without mutation capabilities."""
        purpose = TransactionPurpose.READINESS
        validate_transaction_request(purpose=purpose, write=False)

        def build(session: TransactionBackendSession) -> ReadinessComposedUnitOfWork:
            capability = session.readiness_capability()
            if not isinstance(capability, ReadinessQueryCapability):
                raise TypeError("backend did not provide a read-only readiness capability")
            return _ReadinessUnitOfWork(purpose=purpose, readiness=capability)

        return self._unit_of_work(read_only=True, build=build)

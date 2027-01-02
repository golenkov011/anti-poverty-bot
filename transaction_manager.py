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

from user_data_preference_contracts import (
    UserDataReminderSettingsCapability,
    UserDataExpenseBreakdownCapability,
)
from transaction_uow import (
    AuthorizationFenceCapability,
    FencedPaymentComposedUnitOfWork,
    PaymentEventCapability,
    PaymentInboxComposedUnitOfWork,
    PaymentExternalOperationCapability,
    PaymentIntentCapability,
    PaymentSettlementCapability,
    PaymentRefundCapability,
    PaymentRecoveryCapability,
    PaymentRecoveryComposedUnitOfWork,
    PaymentRefundCapabilitySet,
    PaymentRefundComposedUnitOfWork,
    PaymentTransactionCapability,
    SubscriptionCancellationCapability,
    SubscriptionCancellationComposedUnitOfWork,
    SubscriptionUpdateInboxCapability,
    SubscriptionUpdateApplicationCapability,
    SubscriptionUpdateInboxComposedUnitOfWork,
    FencedSubscriptionUpdateApplicationComposedUnitOfWork,
    SubscriptionUpdateRecoveryScanCapability,
    SubscriptionUpdateRecoveryScanComposedUnitOfWork,
    ReadinessComposedUnitOfWork,
    ReadinessQueryCapability,
    ReminderDispatchCapabilitySet,
    ReminderDispatchComposedUnitOfWork,
    ReminderOccurrenceCapability,
    ReminderExternalOperationCapability,
    ReminderDispatchSourceCapability,
    TransactionBackendSession,
    TransactionBackendSessionFactory,
    TransactionPurpose,
    validate_payment_authorization_fence_purpose,
    validate_transaction_request,
    UserDataCapabilitySet,
    UserDataComposedUnitOfWork,
    UserDataPrivacyConsentCapability,
    UserDataLifecycleCapability,
    UserDataPaidFollowupCapability,
    UserDataAIConsentCapability,
    UserDataDiagnosticProgressCapability,
    UserDataFinancialHistoryCapability,
    UserDataDiagnosticFinalizationCapability,
)


_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class _ReminderDispatchUnitOfWork:
    """Fence-first reminder composition without payment or product context."""

    purpose: TransactionPurpose
    authorization_fence: AuthorizationFenceCapability
    occurrences: ReminderOccurrenceCapability
    external_operations: ReminderExternalOperationCapability
    source: ReminderDispatchSourceCapability

    def validate_before_commit(self) -> None:
        self.external_operations.assert_ready_to_commit()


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
class _PaymentRecoveryUnitOfWork:
    purpose: TransactionPurpose
    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    recovery: PaymentRecoveryCapability


@dataclass(frozen=True, slots=True)
class _PaymentRefundUnitOfWork:
    """Refund-only composition; checkout and settlement capabilities are absent."""

    purpose: TransactionPurpose
    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    external_operations: PaymentExternalOperationCapability
    refund: PaymentRefundCapability


@dataclass(frozen=True, slots=True)
class _SubscriptionCancellationUnitOfWork:
    purpose: TransactionPurpose
    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    external_operations: PaymentExternalOperationCapability
    subscription_cancellation: SubscriptionCancellationCapability
    subscription_updates: SubscriptionUpdateApplicationCapability


@dataclass(frozen=True, slots=True)
class _PaymentInboxUnitOfWork:
    purpose: TransactionPurpose
    payment_events: PaymentEventCapability


@dataclass(frozen=True, slots=True)
class _SubscriptionUpdateInboxUnitOfWork:
    purpose: TransactionPurpose
    subscription_updates: SubscriptionUpdateInboxCapability


@dataclass(frozen=True, slots=True)
class _FencedSubscriptionUpdateApplicationUnitOfWork:
    purpose: TransactionPurpose
    authorization_fence: AuthorizationFenceCapability
    payment: PaymentTransactionCapability
    subscription_updates: SubscriptionUpdateApplicationCapability


@dataclass(frozen=True, slots=True)
class _SubscriptionUpdateRecoveryScanUnitOfWork:
    purpose: TransactionPurpose
    subscription_updates: SubscriptionUpdateRecoveryScanCapability


@dataclass(frozen=True, slots=True)
class _ReadinessUnitOfWork:
    """Read-only readiness composition with no mutation capability."""

    purpose: TransactionPurpose
    readiness: ReadinessQueryCapability


@dataclass(frozen=True, slots=True)
class _UserDataUnitOfWork:
    """Narrow user-data composition; no payment or provider capabilities."""

    purpose: TransactionPurpose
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
            if isinstance(unit, _ReminderDispatchUnitOfWork):
                unit.validate_before_commit()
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

    def user_data_unit_of_work(
        self,
    ) -> AbstractContextManager[UserDataComposedUnitOfWork]:
        """Open one write transaction with only user-data and fence capabilities."""
        purpose = TransactionPurpose.USER_DATA
        validate_transaction_request(purpose=purpose, write=True)

        def build(session: TransactionBackendSession) -> UserDataComposedUnitOfWork:
            capabilities = session.user_data_capabilities()
            if not isinstance(capabilities, UserDataCapabilitySet):
                raise TypeError("backend did not provide a dedicated user-data capability set")
            if not isinstance(capabilities.authorization_fence, AuthorizationFenceCapability):
                raise TypeError("backend did not provide an authorization-fence capability for user data")
            if not isinstance(capabilities.privacy_consent, UserDataPrivacyConsentCapability):
                raise TypeError("backend did not provide a privacy-consent capability")
            if not isinstance(capabilities.lifecycle, UserDataLifecycleCapability):
                raise TypeError("backend did not provide a user-data lifecycle capability")
            if not isinstance(capabilities.paid_followup, UserDataPaidFollowupCapability):
                raise TypeError("backend did not provide a paid follow-up capability")
            if not isinstance(capabilities.ai_consent, UserDataAIConsentCapability):
                raise TypeError("backend did not provide an AI consent capability")
            if not isinstance(capabilities.diagnostic_progress, UserDataDiagnosticProgressCapability):
                raise TypeError("backend did not provide a diagnostic progress capability")
            if not isinstance(capabilities.reminder_settings, UserDataReminderSettingsCapability):
                raise TypeError("backend did not provide a reminder settings capability")
            if not isinstance(capabilities.expense_breakdowns, UserDataExpenseBreakdownCapability):
                raise TypeError("backend did not provide an expense breakdown capability")
            if not isinstance(capabilities.financial_history, UserDataFinancialHistoryCapability):
                raise TypeError("backend did not provide a financial history capability")
            if not isinstance(capabilities.diagnostic_finalization, UserDataDiagnosticFinalizationCapability):
                raise TypeError("backend did not provide a diagnostic finalization capability")
            return _UserDataUnitOfWork(
                purpose=purpose,
                authorization_fence=capabilities.authorization_fence,
                privacy_consent=capabilities.privacy_consent,
                lifecycle=capabilities.lifecycle,
                paid_followup=capabilities.paid_followup,
                ai_consent=capabilities.ai_consent,
                diagnostic_progress=capabilities.diagnostic_progress,
                reminder_settings=capabilities.reminder_settings,
                expense_breakdowns=capabilities.expense_breakdowns,
                financial_history=capabilities.financial_history,
                diagnostic_finalization=capabilities.diagnostic_finalization,
            )

        return self._unit_of_work(read_only=False, build=build)

    def reminder_dispatch_unit_of_work(
        self,
    ) -> AbstractContextManager[ReminderDispatchComposedUnitOfWork]:
        """Open one write transaction with only fence-first reminder capabilities."""
        purpose = TransactionPurpose.REMINDER_DISPATCH
        validate_transaction_request(purpose=purpose, write=True)

        def build(session: TransactionBackendSession) -> ReminderDispatchComposedUnitOfWork:
            capabilities = session.reminder_dispatch_capabilities()
            if not isinstance(capabilities, ReminderDispatchCapabilitySet):
                raise TypeError("backend did not provide a dedicated reminder-dispatch capability set")
            if not isinstance(capabilities.authorization_fence, AuthorizationFenceCapability):
                raise TypeError("backend did not provide an authorization-fence capability for reminders")
            if not isinstance(capabilities.occurrences, ReminderOccurrenceCapability):
                raise TypeError("backend did not provide a reminder occurrence capability")
            if not isinstance(capabilities.external_operations, ReminderExternalOperationCapability):
                raise TypeError("backend did not provide a reminder ExternalOperation capability")
            if not isinstance(capabilities.source, ReminderDispatchSourceCapability):
                raise TypeError("backend did not provide a reminder source capability")
            return _ReminderDispatchUnitOfWork(
                purpose=purpose,
                authorization_fence=capabilities.authorization_fence,
                occurrences=capabilities.occurrences,
                external_operations=capabilities.external_operations,
                source=capabilities.source,
            )

        return self._unit_of_work(read_only=False, build=build)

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


    def payment_recovery_unit_of_work(
        self,
    ) -> AbstractContextManager[PaymentRecoveryComposedUnitOfWork]:
        """Open a narrow fenced UoW for first-payment and renewal recovery."""
        purpose = TransactionPurpose.PAYMENT_RECOVERY
        validate_transaction_request(purpose=purpose, write=True)

        def build(session: TransactionBackendSession) -> PaymentRecoveryComposedUnitOfWork:
            fence, payment, recovery = session.payment_recovery_capabilities()
            if not isinstance(fence, AuthorizationFenceCapability):
                raise TypeError("backend did not provide an authorization-fence capability")
            if not isinstance(payment, PaymentTransactionCapability):
                raise TypeError("backend did not provide a payment lock capability")
            if not isinstance(recovery, PaymentRecoveryCapability):
                raise TypeError("backend did not provide a payment-recovery capability")
            return _PaymentRecoveryUnitOfWork(
                purpose=purpose, authorization_fence=fence,
                payment=payment, recovery=recovery,
            )

        return self._unit_of_work(read_only=False, build=build)


    def payment_refund_unit_of_work(
        self,
    ) -> AbstractContextManager[PaymentRefundComposedUnitOfWork]:
        """Open a narrow refund transaction without widening generic payment access."""
        purpose = TransactionPurpose.REFUND
        validate_transaction_request(purpose=purpose, write=True)

        def build(session: TransactionBackendSession) -> PaymentRefundComposedUnitOfWork:
            capabilities = session.payment_refund_capabilities()
            if not isinstance(capabilities, PaymentRefundCapabilitySet):
                raise TypeError("backend did not provide a dedicated refund capability set")
            if not isinstance(capabilities.authorization_fence, AuthorizationFenceCapability):
                raise TypeError("backend did not provide an authorization-fence capability for refund")
            if not isinstance(capabilities.payment, PaymentTransactionCapability):
                raise TypeError("backend did not provide a payment lock capability for refund")
            if not isinstance(capabilities.external_operations, PaymentExternalOperationCapability):
                raise TypeError("backend did not provide an ExternalOperation capability for refund")
            if not isinstance(capabilities.refund, PaymentRefundCapability):
                raise TypeError("backend did not provide a payment-refund capability")
            return _PaymentRefundUnitOfWork(
                purpose=purpose,
                authorization_fence=capabilities.authorization_fence,
                payment=capabilities.payment,
                external_operations=capabilities.external_operations,
                refund=capabilities.refund,
            )

        return self._unit_of_work(read_only=False, build=build)


    def subscription_cancellation_unit_of_work(
        self,
    ) -> AbstractContextManager[SubscriptionCancellationComposedUnitOfWork]:
        """Open only the exact capability set required by subscription cancellation."""
        purpose = TransactionPurpose.SUBSCRIPTION_CANCELLATION
        validate_transaction_request(purpose=purpose, write=True)

        def build(session: TransactionBackendSession) -> SubscriptionCancellationComposedUnitOfWork:
            capabilities = session.payment_capabilities(purpose=purpose)
            if not isinstance(capabilities.authorization_fence, AuthorizationFenceCapability):
                raise TypeError("backend did not provide an authorization-fence capability")
            if not isinstance(capabilities.payment, PaymentTransactionCapability):
                raise TypeError("backend did not provide a payment capability")
            if not isinstance(capabilities.external_operations, PaymentExternalOperationCapability):
                raise TypeError("backend did not provide a payment ExternalOperation capability")
            if not isinstance(capabilities.subscription_cancellation, SubscriptionCancellationCapability):
                raise TypeError("backend did not provide a subscription-cancellation capability")
            if not isinstance(capabilities.subscription_update_application, SubscriptionUpdateApplicationCapability):
                raise TypeError("backend did not provide a subscription-update verifier capability")
            return _SubscriptionCancellationUnitOfWork(
                purpose=purpose,
                authorization_fence=capabilities.authorization_fence,
                payment=capabilities.payment,
                external_operations=capabilities.external_operations,
                subscription_cancellation=capabilities.subscription_cancellation,
                subscription_updates=capabilities.subscription_update_application,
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

    def subscription_update_inbox_unit_of_work(
        self,
    ) -> AbstractContextManager[SubscriptionUpdateInboxComposedUnitOfWork]:
        purpose = TransactionPurpose.SUBSCRIPTION_UPDATE_RECEIVE
        validate_transaction_request(purpose=purpose, write=True)

        def build(session: TransactionBackendSession) -> SubscriptionUpdateInboxComposedUnitOfWork:
            capability = session.subscription_update_inbox_capability()
            if not isinstance(capability, SubscriptionUpdateInboxCapability):
                raise TypeError("backend did not provide a subscription-update inbox capability")
            return _SubscriptionUpdateInboxUnitOfWork(
                purpose=purpose, subscription_updates=capability
            )

        return self._unit_of_work(read_only=False, build=build)

    def subscription_update_application_unit_of_work(
        self,
    ) -> AbstractContextManager[FencedSubscriptionUpdateApplicationComposedUnitOfWork]:
        purpose = TransactionPurpose.SUBSCRIPTION_UPDATE_APPLY
        validate_transaction_request(purpose=purpose, write=True)

        def build(session: TransactionBackendSession) -> FencedSubscriptionUpdateApplicationComposedUnitOfWork:
            fence, payment, capability = session.subscription_update_application_capabilities()
            if not isinstance(fence, AuthorizationFenceCapability):
                raise TypeError("backend did not provide an authorization-fence capability")
            if not isinstance(payment, PaymentTransactionCapability):
                raise TypeError("backend did not provide a payment capability")
            if not isinstance(capability, SubscriptionUpdateApplicationCapability):
                raise TypeError("backend did not provide a subscription-update application capability")
            return _FencedSubscriptionUpdateApplicationUnitOfWork(
                purpose=purpose, authorization_fence=fence, payment=payment,
                subscription_updates=capability,
            )

        return self._unit_of_work(read_only=False, build=build)

    def subscription_update_recovery_scan_unit_of_work(
        self,
    ) -> AbstractContextManager[SubscriptionUpdateRecoveryScanComposedUnitOfWork]:
        """Open a read-only, minimal-metadata subscription receipt scan."""
        purpose = TransactionPurpose.SUBSCRIPTION_UPDATE_SCAN
        validate_transaction_request(purpose=purpose, write=False)

        def build(session: TransactionBackendSession) -> SubscriptionUpdateRecoveryScanComposedUnitOfWork:
            capability = session.subscription_update_recovery_scan_capability()
            if not isinstance(capability, SubscriptionUpdateRecoveryScanCapability):
                raise TypeError("backend did not provide a read-only subscription-update scan capability")
            return _SubscriptionUpdateRecoveryScanUnitOfWork(
                purpose=purpose, subscription_updates=capability
            )

        return self._unit_of_work(read_only=True, build=build)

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

"""SQLite user-data capabilities scoped to the caller-owned transaction."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from sqlite_transaction_lock_order import SQLiteTransactionLockOrder
from transaction_uow import (
    AccountCloseCancellationOutcome,
    AccountCloseCancellationReceipt,
    AuthorizationFenceCapability,
    UserPrivacyAcceptance,
)
from user_authorization_fence import (
    AuthorizationFenceReason,
    AuthorizationFenceTransition,
    UserAuthorizationFenceRecord,
)


class SQLiteUserDataPrivacyConsentCapability:
    """Read existing privacy consent only after the same user's fence is locked."""

    def __init__(
        self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder
    ) -> None:
        self._connection = connection
        self._order = order

    def get_privacy_acceptance(self, *, user_id: int) -> UserPrivacyAcceptance | None:
        if not self._connection.in_transaction:
            raise RuntimeError("SQLite capability cannot be used outside its owning transaction")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must be locked first for privacy-consent access")
        row = self._connection.execute(
            "SELECT user_id,accepted_at,version FROM privacy_acceptances WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        accepted_at = row[1]
        if not isinstance(accepted_at, str) or not accepted_at:
            raise RuntimeError("privacy acceptance timestamp is missing")
        parsed_at = datetime.fromisoformat(accepted_at.replace("Z", "+00:00"))
        return UserPrivacyAcceptance(
            user_id=row[0], accepted_at=parsed_at, version=row[2],
        )


class SQLiteUserDataLifecycleCapability:
    """Atomic fence transition and bounded user-data deletion in one SQLite UoW."""

    _REVOKE_TABLES = (
        "privacy_acceptances", "user_answers", "diagnostic_progress",
        "financial_snapshots", "plan_diagnostic_links", "task_reminders",
        "task_schedule_events", "action_tasks", "action_plan_revisions",
        "user_reminders", "ai_consents", "ai_usage", "ai_requests",
        "expense_breakdowns", "payment_intents", "payment_recovery_confirmations",
    )
    _CLOSE_TABLES = (
        "task_reminders", "task_schedule_events", "action_tasks",
        "plan_diagnostic_links", "action_plan_revisions", "user_reminders",
        "ai_consents", "ai_usage", "ai_requests", "terms_acceptances",
        "privacy_acceptances", "expense_breakdowns", "payment_intents",
        "payment_recovery_confirmations", "financial_snapshots",
        "diagnostic_progress", "user_answers",
    )

    def __init__(
        self,
        connection: sqlite3.Connection,
        order: SQLiteTransactionLockOrder,
        authorization_fence: AuthorizationFenceCapability,
    ) -> None:
        self._connection = connection
        self._order = order
        self._authorization_fence = authorization_fence

    def _require_fence(
        self,
        transition: AuthorizationFenceTransition,
        reason: AuthorizationFenceReason,
    ) -> None:
        if not self._connection.in_transaction:
            raise RuntimeError("SQLite capability cannot be used outside its owning transaction")
        if not isinstance(transition, AuthorizationFenceTransition):
            raise TypeError("transition must be an AuthorizationFenceTransition")
        if transition.reason is not reason or not transition.dispatch_blocked:
            raise ValueError("lifecycle transition has an invalid reason or dispatch state")
        if self._order.fence_user_id != transition.user_id:
            raise RuntimeError("authorization fence must be locked first for user-data lifecycle")

    @staticmethod
    def _validate_user_and_time(user_id: int, now: datetime) -> None:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if (
            not isinstance(now, datetime)
            or now.tzinfo is None
            or now.utcoffset() is None
        ):
            raise ValueError("now must be timezone-aware")

    def _lock_or_create_blocked_fence(
        self, *, user_id: int, now: datetime
    ) -> UserAuthorizationFenceRecord:
        """Create only the fail-closed v0 fence; never bootstrap an allowed state."""
        self._validate_user_and_time(user_id, now)
        if not self._connection.in_transaction:
            raise RuntimeError("SQLite lifecycle capability requires its owning transaction")
        if self._order.fence_user_id not in (None, user_id):
            raise RuntimeError("one transaction cannot lock authorization fences for multiple users")
        created_at = (
            now.astimezone(timezone.utc).isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )
        self._connection.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (?,0,1,NULL,?) ON CONFLICT(user_id) DO NOTHING",
            (user_id, created_at),
        )
        return self._authorization_fence.lock_authorization_fence(user_id)

    def accept_privacy_consent_for_user(
        self, *, user_id: int, version: str, now: datetime
    ) -> None:
        """Atomically store explicit consent and restore only a non-closed account."""
        self._validate_user_and_time(user_id, now)
        acceptance = UserPrivacyAcceptance(
            user_id=user_id,
            accepted_at=now,
            version=version,
        )
        record = self._lock_or_create_blocked_fence(user_id=user_id, now=now)
        if record.reason is AuthorizationFenceReason.ACCOUNT_CLOSE:
            raise RuntimeError("account close is irreversible")
        if record.dispatch_blocked:
            transition = AuthorizationFenceTransition(
                user_id=user_id,
                expected_version=record.authorization_version,
                reason=AuthorizationFenceReason.AUTHORIZED_RESTORE,
                dispatch_blocked=False,
                updated_at=now,
            )
            self._authorization_fence.transition_authorization_fence(transition)
        accepted_at = (
            acceptance.accepted_at.astimezone(timezone.utc).isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )
        self._connection.execute(
            "INSERT INTO privacy_acceptances (user_id,accepted_at,version) "
            "VALUES (?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "accepted_at=excluded.accepted_at,version=excluded.version",
            (user_id, accepted_at, acceptance.version),
        )

    def revoke_privacy_consent_for_user(
        self, *, user_id: int, now: datetime
    ) -> None:
        """Atomically block dispatch, record privacy revoke and erase product data."""
        record = self._lock_or_create_blocked_fence(user_id=user_id, now=now)
        if record.reason is AuthorizationFenceReason.ACCOUNT_CLOSE:
            raise RuntimeError("account close is already in progress")
        transition = AuthorizationFenceTransition(
            user_id=user_id,
            expected_version=record.authorization_version,
            reason=AuthorizationFenceReason.PRIVACY_REVOKE,
            dispatch_blocked=True,
            updated_at=now,
        )
        self.revoke_privacy_consent(transition=transition)

    def begin_account_close_for_user(
        self, *, user_id: int, now: datetime
    ) -> UserAuthorizationFenceRecord:
        """Commit ACCOUNT_CLOSE before external cancellation; keep all user data."""
        record = self._lock_or_create_blocked_fence(user_id=user_id, now=now)
        if (
            record.dispatch_blocked
            and record.reason is AuthorizationFenceReason.ACCOUNT_CLOSE
        ):
            self._connection.execute(
                "DELETE FROM privacy_acceptances WHERE user_id=?",
                (user_id,),
            )
            return record
        transition = AuthorizationFenceTransition(
            user_id=user_id,
            expected_version=record.authorization_version,
            reason=AuthorizationFenceReason.ACCOUNT_CLOSE,
            dispatch_blocked=True,
            updated_at=now,
        )
        updated = self._authorization_fence.transition_authorization_fence(transition)
        # The user has explicitly requested account closure. Withdraw the
        # processing consent immediately while retaining data for safe finalization.
        self._connection.execute(
            "DELETE FROM privacy_acceptances WHERE user_id=?",
            (user_id,),
        )
        return updated

    def _delete_product_rows(self, *, user_id: int, tables: tuple[str, ...]) -> None:
        # This fixed allowlist intentionally excludes payments, subscriptions,
        # ExternalOperation records, Telegram inbox events and audit evidence.
        self._connection.execute(
            "DELETE FROM ai_request_reconciliation_confirmations "
            "WHERE request_id IN (SELECT request_id FROM ai_requests WHERE user_id=?)",
            (user_id,),
        )
        for table in tables:
            self._connection.execute(
                f"DELETE FROM {table} WHERE user_id=?",
                (user_id,),
            )

    def revoke_privacy_consent(
        self, *, transition: AuthorizationFenceTransition
    ) -> None:
        """Block all new authorized dispatch and erase revocable product data."""
        self._require_fence(transition, AuthorizationFenceReason.PRIVACY_REVOKE)
        self._authorization_fence.transition_authorization_fence(transition)
        self._delete_product_rows(user_id=transition.user_id, tables=self._REVOKE_TABLES)

    def close_account(
        self,
        *,
        transition: AuthorizationFenceTransition,
        cancellation: AccountCloseCancellationReceipt,
        now: datetime,
    ) -> None:
        """Persist close only after a verified terminal provider-cancellation result."""
        self._require_fence(transition, AuthorizationFenceReason.ACCOUNT_CLOSE)
        if not isinstance(cancellation, AccountCloseCancellationReceipt):
            raise TypeError("cancellation must be an AccountCloseCancellationReceipt")
        if cancellation.user_id != transition.user_id:
            raise ValueError("cancellation receipt does not match the account owner")
        if cancellation.outcome is AccountCloseCancellationOutcome.NO_ACTIVE_SUBSCRIPTION:
            subscription = self._connection.execute(
                "SELECT status,auto_renew FROM subscriptions WHERE user_id=?",
                (transition.user_id,),
            ).fetchone()
            if subscription is not None and (
                subscription[0] == "active" or bool(subscription[1])
            ):
                raise ValueError("active or auto-renewing subscription requires exact cancellation evidence")
            active_chain = self._connection.execute(
                "SELECT initial_charge_id FROM telegram_subscription_chains "
                "WHERE user_id=? AND (auto_renew IN ('enabled','unknown') "
                "OR state IN ('unknown','review_required')) LIMIT 1",
                (transition.user_id,),
            ).fetchone()
            if active_chain is not None:
                raise ValueError("enabled or unknown provider chain requires exact cancellation evidence")
        else:
            subscription = self._connection.execute(
                "SELECT telegram_charge_id,auto_renew FROM subscriptions WHERE user_id=?",
                (transition.user_id,),
            ).fetchone()
            if (
                subscription is None
                or subscription[0] != cancellation.initial_charge_id
            ):
                raise ValueError("cancellation receipt does not match the current subscription chain")
            if bool(subscription[1]):
                raise ValueError("local subscription auto-renew is not confirmed disabled")
            chain = self._connection.execute(
                "SELECT auto_renew,state FROM telegram_subscription_chains "
                "WHERE user_id=? AND initial_charge_id=?",
                (transition.user_id, cancellation.initial_charge_id),
            ).fetchone()
            if (
                chain is None
                or chain[0] != "disabled"
                or chain[1] != "active"
            ):
                raise ValueError("provider chain is missing or not locally confirmed disabled")
        if (
            not isinstance(now, datetime)
            or now.tzinfo is None
            or now.utcoffset() is None
        ):
            raise ValueError("now must be timezone-aware")
        self._authorization_fence.transition_authorization_fence(transition)
        self._delete_product_rows(user_id=transition.user_id, tables=self._CLOSE_TABLES)
        updated_at = (
            now.astimezone(timezone.utc).isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )
        self._connection.execute(
            "UPDATE subscriptions SET status='cancelled',auto_renew=0,updated_at=? "
            "WHERE user_id=?",
            (updated_at, transition.user_id),
        )

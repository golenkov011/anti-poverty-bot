"""PostgreSQL USER_DATA adapters scoped to the caller-owned transaction."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone, time
import json
import re
import uuid

from psycopg.pq import TransactionStatus

from models import MAX_MONEY_KOPECKS
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from postgres_authorization_fence import PostgresTransactionLockOrder
from user_data_preference_contracts import (
    ExpenseBreakdownSnapshot,
    ReminderSettingsSnapshot,
)
from transaction_uow import (
    AccountCloseCancellationOutcome,
    AccountCloseCancellationReceipt,
    DiagnosticFinalizationCommand,
    DiagnosticProfileSnapshot,
    FinancialHistorySnapshot,
    DiagnosticProgressRecord,
    UserPrivacyAcceptance,
    UserTaskSnapshot,
)
from user_authorization_fence import (
    AuthorizationFenceReason,
    AuthorizationFenceTransition,
    UserAuthorizationFenceRecord,
)


class PostgresUserDataPrivacyConsentCapability:
    """Read privacy consent and active tasks under the same user's locked fence."""

    def __init__(self, connection, order: PostgresTransactionLockOrder) -> None:
        if connection is None or not callable(getattr(connection, "execute", None)):
            raise TypeError("connection must provide execute()")
        if not isinstance(order, PostgresTransactionLockOrder):
            raise TypeError("order must be a PostgresTransactionLockOrder")
        self._connection = connection
        self._order = order

    def _require_user_transaction(self, user_id: int) -> None:
        try:
            status = self._connection.info.transaction_status
        except Exception:
            raise RuntimeError("PostgreSQL transaction status is unavailable") from None
        if status != TransactionStatus.INTRANS:
            raise RuntimeError(
                "PostgreSQL privacy capability requires its active owning transaction"
            )
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError(
                "authorization fence must be locked first for privacy-consent access"
            )

    @staticmethod
    def _validate_privacy_version(privacy_version: str, *, bounded: bool) -> None:
        if not isinstance(privacy_version, str) or not privacy_version.strip():
            raise ValueError("privacy_version is required")
        if bounded and len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")

    @staticmethod
    def _mapping(row, label: str) -> dict:
        if not isinstance(row, dict):
            raise RuntimeError(f"persisted {label} row has an invalid mapping")
        return row

    def get_privacy_acceptance(self, *, user_id: int) -> UserPrivacyAcceptance | None:
        self._require_user_transaction(user_id)
        row = self._connection.execute(
            "SELECT user_id,accepted_at,version FROM privacy_acceptances "
            "WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        row = self._mapping(row, "privacy acceptance")
        accepted_at = row.get("accepted_at")
        if not isinstance(accepted_at, str) or not accepted_at:
            raise RuntimeError("privacy acceptance timestamp is missing")
        try:
            parsed_at = datetime.fromisoformat(accepted_at.replace("Z", "+00:00"))
            return UserPrivacyAcceptance(
                user_id=row["user_id"],
                accepted_at=parsed_at,
                version=row["version"],
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raise RuntimeError("persisted privacy acceptance row is invalid") from None

    def authorize_sensitive_data_delivery(
        self, *, user_id: int, privacy_version: str
    ) -> bool:
        """Recheck current consent and open fence immediately before delivery."""
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=False)
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (user_id, privacy_version),
        ).fetchone()
        if fence is None:
            return False
        fence = self._mapping(fence, "authorization fence")
        return fence.get("dispatch_blocked") is False and acceptance is not None

    def get_active_tasks(
        self, *, user_id: int, privacy_version: str
    ) -> tuple[UserTaskSnapshot, ...] | None:
        """Read only this user's active tasks under current consent and open fence."""
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if fence is None:
            return None
        fence = self._mapping(fence, "authorization fence")
        if fence.get("dispatch_blocked") is not False:
            return None
        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (user_id, privacy_version),
        ).fetchone()
        if acceptance is None:
            return None
        rows = self._connection.execute(
            "SELECT task_id,title,due_at,status,completed_at,created_at "
            "FROM action_tasks WHERE user_id=%s AND status IN ('open','done') "
            "ORDER BY due_at,created_at",
            (user_id,),
        ).fetchall()
        result = []
        for row in rows:
            row = self._mapping(row, "active task")
            try:
                result.append(
                    UserTaskSnapshot(
                        task_id=str(row["task_id"]),
                        title=str(row["title"]),
                        due_at=str(row["due_at"]),
                        status=str(row["status"]),
                        completed_at=(
                            str(row["completed_at"])
                            if row["completed_at"] is not None else None
                        ),
                        created_at=str(row["created_at"]),
                    )
                )
            except (KeyError, TypeError, ValueError):
                raise RuntimeError("persisted active task row is invalid") from None
        return tuple(result)

class PostgresUserDataDiagnosticProgressCapability(
    PostgresUserDataPrivacyConsentCapability
):
    """Persist diagnostic progress and read completed profiles under current consent."""

    def _has_current_consent(self, user_id: int, privacy_version: str) -> bool:
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if fence is None:
            return False
        fence = self._mapping(fence, "authorization fence")
        if fence.get("dispatch_blocked") is not False:
            return False
        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (user_id, privacy_version),
        ).fetchone()
        return acceptance is not None

    def save_progress_record(
        self, *, user_id: int, answers_json: str, current_step: str,
        privacy_version: str
    ) -> bool:
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
        if not isinstance(answers_json, str) or not answers_json or len(answers_json) > 65536:
            raise ValueError("diagnostic progress JSON must be bounded and non-empty")
        if not isinstance(current_step, str) or not current_step or len(current_step) > 64:
            raise ValueError("diagnostic progress step must be bounded and non-empty")
        try:
            payload = json.loads(answers_json)
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError("diagnostic progress must be valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("diagnostic progress JSON must be an object")
        if type(payload.get("user_id")) is not int or payload["user_id"] != user_id:
            raise ValueError("diagnostic progress user_id does not match its database key")
        if payload.get("current_step") != current_step:
            raise ValueError("diagnostic progress step does not match its JSON payload")
        if not self._has_current_consent(user_id, privacy_version):
            return False
        self._connection.execute(
            "INSERT INTO diagnostic_progress (user_id,answers_json,current_step) "
            "VALUES (%s,%s,%s) ON CONFLICT(user_id) DO UPDATE SET "
            "answers_json=excluded.answers_json,current_step=excluded.current_step",
            (user_id, answers_json, current_step),
        )
        return True

    def get_progress_record(
        self, *, user_id: int, privacy_version: str
    ) -> DiagnosticProgressRecord | None:
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
        if not self._has_current_consent(user_id, privacy_version):
            return None
        row = self._connection.execute(
            "SELECT answers_json,current_step FROM diagnostic_progress WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        row = self._mapping(row, "diagnostic progress")
        try:
            answers_json = row["answers_json"]
            current_step = row["current_step"]
            if not isinstance(answers_json, str) or not isinstance(current_step, str):
                raise ValueError("progress fields are not text")
            return DiagnosticProgressRecord(
                user_id=user_id,
                answers_json=answers_json,
                current_step=current_step,
            )
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("persisted diagnostic progress row is invalid") from None

    def get_completed_profile(
        self, *, user_id: int, privacy_version: str
    ) -> DiagnosticProfileSnapshot | None:
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
        if not self._has_current_consent(user_id, privacy_version):
            return None
        row = self._connection.execute(
            "SELECT user_id,income_kopecks,essential_expenses_kopecks,"
            "discretionary_expenses_kopecks,debt_payment_kopecks,savings_kopecks,"
            "has_overdue,tracks_expenses,has_budget,impulse_spending,"
            "income_stability,current_step FROM user_answers "
            "WHERE user_id=%s AND current_step='complete'",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        row = self._mapping(row, "completed diagnostic profile")
        try:
            return DiagnosticProfileSnapshot(
                user_id=int(row["user_id"]),
                income_kopecks=int(row["income_kopecks"] or 0),
                essential_expenses_kopecks=int(row["essential_expenses_kopecks"] or 0),
                discretionary_expenses_kopecks=int(row["discretionary_expenses_kopecks"] or 0),
                debt_payment_kopecks=int(row["debt_payment_kopecks"] or 0),
                savings_kopecks=int(row["savings_kopecks"] or 0),
                has_overdue=bool(row["has_overdue"]),
                tracks_expenses=bool(row["tracks_expenses"]),
                has_budget=bool(row["has_budget"]),
                impulse_spending=bool(row["impulse_spending"]),
                income_stability=str(row["income_stability"] or "stable"),
                current_step=str(row["current_step"] or "start"),
            )
        except (KeyError, TypeError, ValueError, OverflowError):
            raise RuntimeError("persisted completed diagnostic profile is invalid") from None

    def delete_progress_record(self, *, user_id: int) -> bool:
        self._require_user_transaction(user_id)
        self._connection.execute(
            "DELETE FROM diagnostic_progress WHERE user_id=%s",
            (user_id,),
        )
        return True

class PostgresUserDataFinancialHistoryCapability(
    PostgresUserDataPrivacyConsentCapability
):
    """Read bounded financial snapshots under current privacy consent."""

    def get_snapshots(
        self, *, user_id: int, privacy_version: str, limit: int
    ) -> tuple[FinancialHistorySnapshot, ...] | None:
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
        if type(limit) is not int or not 1 <= limit <= 12:
            raise ValueError("financial history limit must be between 1 and 12")
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if fence is None:
            return None
        fence = self._mapping(fence, "authorization fence")
        if fence.get("dispatch_blocked") is not False:
            return None
        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (user_id, privacy_version),
        ).fetchone()
        if acceptance is None:
            return None
        rows = self._connection.execute(
            "SELECT recorded_at,income_kopecks,balance_kopecks,debt_ratio,"
            "reserve_months,risk_level FROM financial_snapshots "
            "WHERE user_id=%s ORDER BY recorded_at DESC LIMIT %s",
            (user_id, limit),
        ).fetchall()
        result = []
        for row in rows:
            row = self._mapping(row, "financial snapshot")
            try:
                result.append(
                    FinancialHistorySnapshot(
                        recorded_at=str(row["recorded_at"]),
                        income_kopecks=int(row["income_kopecks"]),
                        balance_kopecks=int(row["balance_kopecks"]),
                        debt_ratio=(
                            str(row["debt_ratio"])
                            if row["debt_ratio"] is not None else None
                        ),
                        reserve_months=(
                            str(row["reserve_months"])
                            if row["reserve_months"] is not None else None
                        ),
                        risk_level=str(row["risk_level"]),
                    )
                )
            except (KeyError, TypeError, ValueError, OverflowError):
                raise RuntimeError("persisted financial snapshot row is invalid") from None
        return tuple(result)

class PostgresUserDataExpenseBreakdownCapability(
    PostgresUserDataPrivacyConsentCapability
):
    """Save, read and delete completed expense reports in the caller's USER_DATA UoW."""

    _MAX_ITEMS = 12
    _MAX_CATEGORY_LENGTH = 40
    _RETENTION_DAYS = 30

    @staticmethod
    def _utc_now(now: datetime) -> datetime:
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        return now.astimezone(timezone.utc)

    @staticmethod
    def _parse_timestamp(value: object, field: str) -> datetime:
        if not isinstance(value, str) or not value:
            raise RuntimeError(f"saved expense breakdown {field} is missing")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise RuntimeError(f"saved expense breakdown {field} is invalid") from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def _has_current_consent(self, user_id: int, privacy_version: str) -> bool:
        self._validate_privacy_version(privacy_version, bounded=True)
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if fence is None:
            return False
        fence = self._mapping(fence, "authorization fence")
        if fence.get("dispatch_blocked") is not False:
            return False
        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (user_id, privacy_version),
        ).fetchone()
        return acceptance is not None

    def _has_paid_access(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> bool:
        if not self._has_current_consent(user_id, privacy_version):
            return False
        subscription = self._connection.execute(
            "SELECT expires_at FROM subscriptions "
            "WHERE user_id=%s AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return False
        subscription = self._mapping(subscription, "subscription")
        expires_at = self._parse_timestamp(
            subscription.get("expires_at"), "subscription expiry"
        )
        return expires_at > self._utc_now(now)

    def _normalize_items(
        self, items: tuple[tuple[str, int], ...]
    ) -> tuple[tuple[str, int], ...]:
        if not isinstance(items, tuple) or not 1 <= len(items) <= self._MAX_ITEMS:
            raise ValueError("Expense breakdown must contain 1 to 12 items")
        normalized: list[tuple[str, int]] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, tuple) or len(item) != 2:
                raise ValueError("Invalid expense item")
            category, amount = item
            if (
                not isinstance(category, str)
                or not 1 <= len(category.strip()) <= self._MAX_CATEGORY_LENGTH
            ):
                raise ValueError("Invalid expense category")
            if (
                type(amount) is not int
                or amount < 0
                or amount > MAX_MONEY_KOPECKS
            ):
                raise ValueError("Invalid expense amount")
            normalized_category = category.strip()
            key = normalized_category.casefold()
            if key in seen:
                raise ValueError("Duplicate expense category")
            seen.add(key)
            normalized.append((normalized_category, amount))
        return tuple(normalized)

    def save_breakdown(
        self, *, user_id: int, items: tuple[tuple[str, int], ...],
        privacy_version: str, now: datetime
    ) -> bool | None:
        self._require_user_transaction(user_id)
        now_utc = self._utc_now(now)
        normalized = self._normalize_items(items)
        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now_utc
        ):
            return None
        payload = [
            {"category": category, "amount_kopecks": amount}
            for category, amount in normalized
        ]
        self._connection.execute(
            "INSERT INTO expense_breakdowns (user_id,data_json,updated_at,expires_at) "
            "VALUES (%s,%s,%s,%s) ON CONFLICT(user_id) DO UPDATE SET "
            "data_json=excluded.data_json,updated_at=excluded.updated_at,"
            "expires_at=excluded.expires_at",
            (
                user_id,
                json.dumps(payload, ensure_ascii=False),
                now_utc.isoformat(),
                (now_utc + timedelta(days=self._RETENTION_DAYS)).isoformat(),
            ),
        )
        return True

    def get_breakdown(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> ExpenseBreakdownSnapshot | None:
        self._require_user_transaction(user_id)
        now_utc = self._utc_now(now)
        if not self._has_current_consent(user_id, privacy_version):
            return None
        row = self._connection.execute(
            "SELECT data_json,updated_at,expires_at FROM expense_breakdowns "
            "WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if row is None:
            return None
        row = self._mapping(row, "expense breakdown")
        updated_at = self._parse_timestamp(row.get("updated_at"), "updated_at")
        expires_at = self._parse_timestamp(row.get("expires_at"), "expires_at")
        if expires_at <= now_utc:
            self._connection.execute(
                "DELETE FROM expense_breakdowns WHERE user_id=%s AND expires_at<=%s",
                (user_id, now_utc.isoformat()),
            )
            return None
        try:
            raw_items = json.loads(row["data_json"])
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("saved expense breakdown JSON is invalid") from None
        if not isinstance(raw_items, list):
            raise RuntimeError("saved expense breakdown has an invalid shape")
        parsed_items: list[tuple[str, int]] = []
        for item in raw_items:
            if not isinstance(item, dict):
                raise RuntimeError("saved expense breakdown contains an invalid item")
            category = item.get("category")
            amount = item.get("amount_kopecks")
            if (
                not isinstance(category, str)
                or not 1 <= len(category.strip()) <= self._MAX_CATEGORY_LENGTH
                or type(amount) is not int
                or amount < 0
                or amount > MAX_MONEY_KOPECKS
            ):
                raise RuntimeError("saved expense breakdown contains invalid values")
            parsed_items.append((category.strip(), amount))
        try:
            items = self._normalize_items(tuple(parsed_items))
        except ValueError:
            raise RuntimeError("saved expense breakdown contains invalid categories") from None
        return ExpenseBreakdownSnapshot(
            items=items, updated_at=updated_at, expires_at=expires_at
        )

    def delete_breakdown(self, *, user_id: int) -> bool:
        self._require_user_transaction(user_id)
        cursor = self._connection.execute(
            "DELETE FROM expense_breakdowns WHERE user_id=%s",
            (user_id,),
        )
        return cursor.rowcount > 0

class PostgresUserDataLifecycleCapability:
    """Atomic fence transitions and privacy/account-close deletion in one UoW."""

    _REVOKE_TABLES = (
        "privacy_acceptances", "user_answers", "diagnostic_progress",
        "financial_snapshots", "plan_diagnostic_links", "task_reminders",
        "task_schedule_events", "action_tasks", "action_plan_revisions",
        "user_reminders", "ai_consents", "ai_usage", "ai_requests",
        "expense_breakdowns", "payment_intents", "payment_recovery_confirmations",
        "reminder_deliveries",
    )
    _CLOSE_TABLES = (
        "task_reminders", "task_schedule_events", "action_tasks",
        "plan_diagnostic_links", "action_plan_revisions", "user_reminders",
        "ai_consents", "ai_usage", "ai_requests", "terms_acceptances",
        "privacy_acceptances", "expense_breakdowns", "payment_intents",
        "payment_recovery_confirmations", "financial_snapshots",
        "diagnostic_progress", "user_answers", "reminder_deliveries",
    )

    def __init__(self, connection, order: PostgresTransactionLockOrder, authorization_fence) -> None:
        if connection is None or not callable(getattr(connection, "execute", None)):
            raise TypeError("connection must provide execute()")
        if not isinstance(order, PostgresTransactionLockOrder):
            raise TypeError("order must be a PostgresTransactionLockOrder")
        if not callable(getattr(authorization_fence, "lock_authorization_fence", None)):
            raise TypeError("authorization_fence must provide lock_authorization_fence()")
        if not callable(getattr(authorization_fence, "transition_authorization_fence", None)):
            raise TypeError("authorization_fence must provide transition_authorization_fence()")
        self._connection = connection
        self._order = order
        self._authorization_fence = authorization_fence

    def _require_active(self) -> None:
        try:
            status = self._connection.info.transaction_status
        except Exception:
            raise RuntimeError("PostgreSQL transaction status is unavailable") from None
        if status != TransactionStatus.INTRANS:
            raise RuntimeError(
                "PostgreSQL lifecycle capability requires its active owning transaction"
            )

    def _require_fence(
        self,
        transition: AuthorizationFenceTransition,
        reason: AuthorizationFenceReason,
    ) -> None:
        self._require_active()
        if not isinstance(transition, AuthorizationFenceTransition):
            raise TypeError("transition must be an AuthorizationFenceTransition")
        if transition.reason is not reason or not transition.dispatch_blocked:
            raise ValueError("lifecycle transition has an invalid reason or dispatch state")
        if self._order.fence_user_id != transition.user_id:
            raise RuntimeError(
                "authorization fence must be locked first for user-data lifecycle"
            )

    @staticmethod
    def _validate_user_and_time(user_id: int, now: datetime) -> None:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")

    @staticmethod
    def _timestamp(now: datetime) -> str:
        return (
            now.astimezone(timezone.utc).isoformat(timespec="microseconds")
            .replace("+00:00", "Z")
        )

    @staticmethod
    def _mapping(row, label: str) -> dict:
        if not isinstance(row, dict):
            raise RuntimeError(f"persisted {label} row has an invalid mapping")
        return row

    def _lock_or_create_blocked_fence(
        self, *, user_id: int, now: datetime
    ) -> UserAuthorizationFenceRecord:
        """Create only a fail-closed version-zero fence; never bootstrap allowed state."""
        self._validate_user_and_time(user_id, now)
        self._require_active()
        if self._order.fence_user_id not in (None, user_id):
            raise RuntimeError(
                "one transaction cannot lock authorization fences for multiple users"
            )
        self._connection.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (%s,0,TRUE,NULL,%s) ON CONFLICT (user_id) DO NOTHING",
            (user_id, self._timestamp(now)),
        )
        return self._authorization_fence.lock_authorization_fence(user_id)

    def accept_privacy_consent_for_user(
        self, *, user_id: int, version: str, now: datetime
    ) -> None:
        """Persist explicit consent and restore only a non-closed account."""
        self._validate_user_and_time(user_id, now)
        acceptance = UserPrivacyAcceptance(
            user_id=user_id, accepted_at=now, version=version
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
        self._connection.execute(
            "INSERT INTO privacy_acceptances (user_id,accepted_at,version) "
            "VALUES (%s,%s,%s) ON CONFLICT (user_id) DO UPDATE SET "
            "accepted_at=excluded.accepted_at,version=excluded.version",
            (user_id, self._timestamp(acceptance.accepted_at), acceptance.version),
        )

    def revoke_privacy_consent_for_user(
        self, *, user_id: int, now: datetime
    ) -> None:
        """Block dispatch, record privacy revoke and erase revocable product data."""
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
        """Block dispatch before external cancellation; retain data until verified."""
        record = self._lock_or_create_blocked_fence(user_id=user_id, now=now)
        if (
            record.dispatch_blocked
            and record.reason is AuthorizationFenceReason.ACCOUNT_CLOSE
        ):
            self._connection.execute(
                "DELETE FROM privacy_acceptances WHERE user_id=%s",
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
        self._connection.execute(
            "DELETE FROM privacy_acceptances WHERE user_id=%s",
            (user_id,),
        )
        return updated

    def _delete_product_rows(self, *, user_id: int, tables: tuple[str, ...]) -> None:
        # Fixed allowlist excludes payments, subscriptions, ExternalOperation and audit evidence.
        self._connection.execute(
            "DELETE FROM ai_request_reconciliation_confirmations "
            "WHERE request_id IN (SELECT request_id FROM ai_requests WHERE user_id=%s)",
            (user_id,),
        )
        if "reminder_deliveries" in tables:
            self._connection.execute(
                "DELETE FROM reminder_deliveries WHERE user_id=%s AND ("
                "external_operation_id IS NULL OR NOT EXISTS ("
                "SELECT 1 FROM external_operations eo "
                "WHERE eo.operation_id=reminder_deliveries.external_operation_id "
                "AND eo.status IN ('claimed','running')))",
                (user_id,),
            )
        for table in tables:
            if table == "reminder_deliveries":
                continue
            self._connection.execute(
                f"DELETE FROM {table} WHERE user_id=%s",
                (user_id,),
            )

    def revoke_privacy_consent(
        self, *, transition: AuthorizationFenceTransition
    ) -> None:
        self._require_fence(transition, AuthorizationFenceReason.PRIVACY_REVOKE)
        self._authorization_fence.transition_authorization_fence(transition)
        self._delete_product_rows(
            user_id=transition.user_id, tables=self._REVOKE_TABLES
        )

    def close_account(
        self,
        *,
        transition: AuthorizationFenceTransition,
        cancellation: AccountCloseCancellationReceipt,
        now: datetime,
    ) -> None:
        """Erase product data only after exact terminal subscription cancellation proof."""
        self._require_fence(transition, AuthorizationFenceReason.ACCOUNT_CLOSE)
        if not isinstance(cancellation, AccountCloseCancellationReceipt):
            raise TypeError("cancellation must be an AccountCloseCancellationReceipt")
        if cancellation.user_id != transition.user_id:
            raise ValueError("cancellation receipt does not match the account owner")
        if (
            not isinstance(now, datetime)
            or now.tzinfo is None
            or now.utcoffset() is None
        ):
            raise ValueError("now must be timezone-aware")

        if cancellation.outcome is AccountCloseCancellationOutcome.NO_ACTIVE_SUBSCRIPTION:
            subscription = self._connection.execute(
                "SELECT status,auto_renew FROM subscriptions WHERE user_id=%s",
                (transition.user_id,),
            ).fetchone()
            if subscription is not None:
                subscription = self._mapping(subscription, "subscription")
                if subscription["status"] == "active" or bool(subscription["auto_renew"]):
                    raise ValueError(
                        "active or auto-renewing subscription requires exact cancellation evidence"
                    )
            active_chain = self._connection.execute(
                "SELECT initial_charge_id FROM telegram_subscription_chains "
                "WHERE user_id=%s AND (auto_renew IN ('enabled','unknown') "
                "OR state IN ('unknown','review_required')) LIMIT 1",
                (transition.user_id,),
            ).fetchone()
            if active_chain is not None:
                raise ValueError(
                    "enabled or unknown provider chain requires exact cancellation evidence"
                )
        else:
            subscription = self._connection.execute(
                "SELECT telegram_charge_id,auto_renew FROM subscriptions WHERE user_id=%s",
                (transition.user_id,),
            ).fetchone()
            if subscription is None:
                raise ValueError(
                    "cancellation receipt does not match the current subscription chain"
                )
            subscription = self._mapping(subscription, "subscription")
            if subscription["telegram_charge_id"] != cancellation.initial_charge_id:
                raise ValueError(
                    "cancellation receipt does not match the current subscription chain"
                )
            if bool(subscription["auto_renew"]):
                raise ValueError("local subscription auto-renew is not confirmed disabled")
            chain = self._connection.execute(
                "SELECT auto_renew,state FROM telegram_subscription_chains "
                "WHERE user_id=%s AND initial_charge_id=%s",
                (transition.user_id, cancellation.initial_charge_id),
            ).fetchone()
            if chain is None:
                raise ValueError(
                    "provider chain is missing or not locally confirmed disabled"
                )
            chain = self._mapping(chain, "subscription chain")
            if chain["auto_renew"] != "disabled" or chain["state"] != "active":
                raise ValueError(
                    "provider chain is missing or not locally confirmed disabled"
                )

        self._authorization_fence.transition_authorization_fence(transition)
        self._delete_product_rows(
            user_id=transition.user_id, tables=self._CLOSE_TABLES
        )
        self._connection.execute(
            "UPDATE subscriptions SET status='cancelled',auto_renew=0,updated_at=%s "
            "WHERE user_id=%s",
            (self._timestamp(now), transition.user_id),
        )

class PostgresUserDataReminderSettingsCapability(
    PostgresUserDataPrivacyConsentCapability
):
    """Read and update reminder preferences under the same user's consent fence."""

    _DEFAULT_INTERVAL_HOURS = 24
    _DEFAULT_TIMEZONE = "UTC"
    _DEFAULT_DAILY_TIME = "09:00"
    _ALLOWED_INTERVALS = frozenset({24, 48, 72, 168})

    def _has_current_consent(self, user_id: int, privacy_version: str) -> bool:
        self._validate_privacy_version(privacy_version, bounded=True)
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if fence is None:
            return False
        fence = self._mapping(fence, "authorization fence")
        if fence.get("dispatch_blocked") is not False:
            return False
        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (user_id, privacy_version),
        ).fetchone()
        return acceptance is not None

    def _has_paid_access(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> bool:
        now_utc = self._utc_now(now)
        if not self._has_current_consent(user_id, privacy_version):
            return False
        subscription = self._connection.execute(
            "SELECT expires_at FROM subscriptions "
            "WHERE user_id=%s AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return False
        subscription = self._mapping(subscription, "subscription")
        expires_at = PostgresUserDataExpenseBreakdownCapability._parse_timestamp(
            subscription.get("expires_at"), "subscription expiry"
        )
        return expires_at > now_utc

    @staticmethod
    def _utc_now(now: datetime) -> datetime:
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        return now.astimezone(timezone.utc)

    @staticmethod
    def _next_daily_reminder_at(
        now: datetime, interval_hours: int, timezone_name: str, daily_time: str
    ) -> datetime:
        try:
            zone = ZoneInfo(timezone_name)
            target_time = time.fromisoformat(daily_time)
        except (ZoneInfoNotFoundError, ValueError, TypeError) as exc:
            raise ValueError("Invalid reminder timezone or local time") from exc
        local_now = now.astimezone(zone)
        candidate = datetime.combine(
            local_now.date(), target_time, tzinfo=zone
        )
        if candidate <= local_now:
            candidate = datetime.combine(
                local_now.date() + timedelta(days=interval_hours // 24),
                target_time,
                tzinfo=zone,
            )
        normalized = candidate.astimezone(timezone.utc).astimezone(zone)
        if normalized.replace(tzinfo=None) != candidate.replace(tzinfo=None):
            candidate = normalized
        return candidate.astimezone(timezone.utc)

    def _read_settings(self, user_id: int) -> ReminderSettingsSnapshot:
        row = self._connection.execute(
            "SELECT interval_hours,timezone_name,daily_time,enabled "
            "FROM user_reminders WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        if row is None:
            return ReminderSettingsSnapshot(
                interval_hours=self._DEFAULT_INTERVAL_HOURS,
                timezone_name=self._DEFAULT_TIMEZONE,
                daily_time=self._DEFAULT_DAILY_TIME,
                enabled=False,
            )
        row = self._mapping(row, "reminder settings")
        try:
            return ReminderSettingsSnapshot(
                interval_hours=int(row["interval_hours"]),
                timezone_name=str(row["timezone_name"]),
                daily_time=str(row["daily_time"]),
                enabled=bool(row["enabled"]),
            )
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("persisted reminder settings row is invalid") from None

    def get_settings(
        self, *, user_id: int, privacy_version: str
    ) -> ReminderSettingsSnapshot | None:
        self._require_user_transaction(user_id)
        self._validate_privacy_version(privacy_version, bounded=True)
        if not self._has_current_consent(user_id, privacy_version):
            return None
        return self._read_settings(user_id)

    def update_settings(
        self, *, user_id: int, privacy_version: str, now: datetime,
        enabled: bool | None = None, interval_hours: int | None = None,
        timezone_name: str | None = None, daily_time: str | None = None,
    ) -> ReminderSettingsSnapshot | None:
        self._require_user_transaction(user_id)
        now_utc = self._utc_now(now)
        supplied = sum(
            value is not None
            for value in (enabled, interval_hours, timezone_name, daily_time)
        )
        if supplied != 1:
            raise ValueError("exactly one reminder setting must be updated")
        now_text = now_utc.isoformat()

        if enabled is not None:
            if type(enabled) is not bool:
                raise ValueError("enabled must be bool")
            if not enabled:
                self._connection.execute(
                    "UPDATE user_reminders SET enabled=0,updated_at=%s,"
                    "schedule_revision=schedule_revision+1 "
                    "WHERE user_id=%s AND enabled<>0",
                    (now_text, user_id),
                )
                if self._has_current_consent(user_id, privacy_version):
                    return self._read_settings(user_id)
                return ReminderSettingsSnapshot(
                    interval_hours=self._DEFAULT_INTERVAL_HOURS,
                    timezone_name=self._DEFAULT_TIMEZONE,
                    daily_time=self._DEFAULT_DAILY_TIME,
                    enabled=False,
                )
            if not self._has_paid_access(
                user_id=user_id, privacy_version=privacy_version, now=now_utc
            ):
                return None
            current = self._read_settings(user_id)
            next_at = self._next_daily_reminder_at(
                now_utc, current.interval_hours,
                current.timezone_name, current.daily_time,
            )
            self._connection.execute(
                "INSERT INTO user_reminders "
                "(user_id,enabled,next_at,updated_at,interval_hours,timezone_name,daily_time,schedule_revision) "
                "VALUES (%s,1,%s,%s,%s,%s,%s,1) ON CONFLICT (user_id) DO UPDATE SET "
                "schedule_revision=user_reminders.schedule_revision+CASE "
                "WHEN user_reminders.enabled<>1 OR user_reminders.next_at<>excluded.next_at "
                "THEN 1 ELSE 0 END,"
                "enabled=1,next_at=excluded.next_at,updated_at=excluded.updated_at",
                (
                    user_id, next_at.isoformat(), now_text, current.interval_hours,
                    current.timezone_name, current.daily_time,
                ),
            )
            return self._read_settings(user_id)

        if not self._has_paid_access(
            user_id=user_id, privacy_version=privacy_version, now=now_utc
        ):
            return None

        current = self._read_settings(user_id)
        next_interval = current.interval_hours
        next_timezone = current.timezone_name
        next_daily_time = current.daily_time
        changed_interval = False

        if interval_hours is not None:
            if type(interval_hours) is not int or interval_hours not in self._ALLOWED_INTERVALS:
                raise ValueError("Reminder interval must be 24, 48, 72 or 168 hours")
            next_interval = interval_hours
            changed_interval = True
        elif timezone_name is not None:
            if not isinstance(timezone_name, str) or not timezone_name.strip():
                raise ValueError("Reminder timezone is required")
            next_timezone = timezone_name.strip()
            try:
                ZoneInfo(next_timezone)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError("Unknown IANA timezone") from exc
        elif daily_time is not None:
            if not isinstance(daily_time, str) or not re.fullmatch(
                r"(?:[01]\d|2[0-3]):[0-5]\d", daily_time
            ):
                raise ValueError("Reminder time must use HH:MM")
            parsed_time = time.fromisoformat(daily_time)
            if parsed_time.second or parsed_time.microsecond or parsed_time.tzinfo is not None:
                raise ValueError("Reminder time must use HH:MM without a timezone offset")
            next_daily_time = parsed_time.strftime("%H:%M")

        next_at = (
            self._next_daily_reminder_at(
                now_utc, next_interval, next_timezone, next_daily_time
            )
            if current.enabled else now_utc + timedelta(hours=next_interval)
        )
        self._connection.execute(
            "INSERT INTO user_reminders "
            "(user_id,enabled,next_at,updated_at,interval_hours,timezone_name,daily_time,schedule_revision) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,1) ON CONFLICT (user_id) DO UPDATE SET "
            "schedule_revision=user_reminders.schedule_revision+CASE "
            "WHEN user_reminders.interval_hours<>excluded.interval_hours "
            "OR user_reminders.timezone_name<>excluded.timezone_name "
            "OR user_reminders.daily_time<>excluded.daily_time "
            "OR (user_reminders.enabled=1 AND user_reminders.next_at<>excluded.next_at) "
            "THEN 1 ELSE 0 END,"
            "interval_hours=excluded.interval_hours,timezone_name=excluded.timezone_name,"
            "daily_time=excluded.daily_time,next_at=excluded.next_at,updated_at=excluded.updated_at",
            (
                user_id, int(current.enabled), next_at.isoformat(), now_text,
                next_interval, next_timezone, next_daily_time,
            ),
        )

        if changed_interval:
            sent = self._connection.execute(
                "SELECT tr.task_id,tr.last_sent_at FROM task_reminders tr "
                "JOIN action_tasks at ON at.task_id=tr.task_id AND at.user_id=tr.user_id "
                "WHERE tr.user_id=%s AND tr.enabled=1 AND tr.last_sent_at IS NOT NULL "
                "AND at.status='open'",
                (user_id,),
            ).fetchall()
            for reminder in sent:
                reminder = self._mapping(reminder, "task reminder")
                last_sent = PostgresUserDataExpenseBreakdownCapability._parse_timestamp(
                    reminder.get("last_sent_at"), "task reminder last_sent_at"
                )
                next_task_at = (
                    last_sent + timedelta(hours=next_interval)
                ).isoformat()
                self._connection.execute(
                    "UPDATE task_reminders SET next_at=%s,"
                    "schedule_revision=schedule_revision+CASE "
                    "WHEN next_at<>%s THEN 1 ELSE 0 END "
                    "WHERE task_id=%s AND user_id=%s AND enabled=1",
                    (
                        next_task_at, next_task_at,
                        reminder["task_id"], user_id,
                    ),
                )
        return self._read_settings(user_id)

class PostgresUserDataDiagnosticFinalizationCapability(
    PostgresUserDataPrivacyConsentCapability
):
    """Atomically finalize the diagnostic profile, snapshot and new action plan."""

    def finalize_diagnostic(self, *, command: DiagnosticFinalizationCommand) -> bool:
        if not isinstance(command, DiagnosticFinalizationCommand):
            raise TypeError("command must be a DiagnosticFinalizationCommand")
        self._require_user_transaction(command.user_id)

        from storage import StorageError, _validate_progress_payload

        try:
            expected_answers = json.loads(command.answers_json)
        except (TypeError, ValueError):
            raise ValueError("diagnostic finalization answers are invalid JSON") from None
        if not isinstance(expected_answers, dict):
            raise ValueError("diagnostic finalization answers must be an object")
        if (
            type(expected_answers.get("user_id")) is not int
            or expected_answers["user_id"] != command.user_id
        ):
            raise ValueError("diagnostic finalization answers belong to another user")
        if expected_answers.get("current_step") != "complete":
            raise ValueError("diagnostic finalization answers are not complete")
        final_income_stability = expected_answers.get("income_stability")
        if (
            not isinstance(final_income_stability, str)
            or final_income_stability.strip().casefold() not in {
                "stable", "unstable", "стабильный", "нестабильный", "нестабильная"
            }
        ):
            raise ValueError("final diagnostic income stability is invalid")
        expected_answers["current_step"] = "stability"

        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=%s",
            (command.user_id,),
        ).fetchone()
        acceptance = self._connection.execute(
            "SELECT 1 AS present FROM privacy_acceptances "
            "WHERE user_id=%s AND version=%s",
            (command.user_id, command.privacy_version),
        ).fetchone()
        if fence is None:
            raise StorageError(
                "Current privacy consent is unavailable for diagnostic finalization"
            )
        fence = self._mapping(fence, "authorization fence")
        if fence.get("dispatch_blocked") is not False or acceptance is None:
            raise StorageError(
                "Current privacy consent is unavailable for diagnostic finalization"
            )

        subscription = self._connection.execute(
            "SELECT plan,expires_at FROM subscriptions "
            "WHERE user_id=%s AND status='active'",
            (command.user_id,),
        ).fetchone()
        active_subscription_plan = None
        if subscription is not None:
            subscription = self._mapping(subscription, "subscription")
            try:
                expires_at = PostgresUserDataExpenseBreakdownCapability._parse_timestamp(
                    subscription.get("expires_at"), "subscription expiry"
                )
                if expires_at > command.now.astimezone(timezone.utc):
                    active_subscription_plan = str(subscription["plan"])
            except (KeyError, TypeError, ValueError, OverflowError, RuntimeError):
                raise StorageError(
                    "Subscription state cannot be verified during diagnostic finalization"
                ) from None
        if active_subscription_plan != command.expected_subscription_plan:
            raise StorageError(
                "Subscription changed during diagnostic finalization; retry the last answer"
            )

        now_text = command.now.astimezone(timezone.utc).isoformat()
        progress = self._connection.execute(
            "SELECT user_id,current_step,answers_json FROM diagnostic_progress "
            "WHERE user_id=%s",
            (command.user_id,),
        ).fetchone()
        if progress is not None:
            progress = self._mapping(progress, "diagnostic progress")
            if progress.get("current_step") != "stability":
                raise StorageError(
                    "Saved diagnostic progress is not at the final questionnaire step"
                )
            try:
                saved_answers = json.loads(progress["answers_json"])
                if not isinstance(saved_answers, dict):
                    raise ValueError("Progress payload must be a JSON object")
                _validate_progress_payload(
                    saved_answers, command.user_id, progress["current_step"]
                )
                last_message_id = saved_answers.pop("last_message_id", None)
                if last_message_id is not None and (
                    type(last_message_id) is not int or last_message_id <= 0
                ):
                    raise ValueError("Progress last_message_id is invalid")
                saved_answers["current_step"] = progress["current_step"]
                expected_answers["income_stability"] = saved_answers["income_stability"]
                if saved_answers != expected_answers:
                    raise StorageError(
                        "Submitted diagnostic answers do not match persisted progress"
                    )
                expected_answers["income_stability"] = final_income_stability
            except StorageError:
                raise
            except (TypeError, ValueError, KeyError, OverflowError):
                raise StorageError(
                    "Saved diagnostic progress cannot be verified safely"
                ) from None
        else:
            profile = self._connection.execute(
                "SELECT income_kopecks,essential_expenses_kopecks,"
                "discretionary_expenses_kopecks,debt_payment_kopecks,savings_kopecks,"
                "has_overdue,tracks_expenses,has_budget,impulse_spending,income_stability,"
                "current_step FROM user_answers WHERE user_id=%s",
                (command.user_id,),
            ).fetchone()
            expected_profile = (
                expected_answers["income_kopecks"],
                expected_answers["essential_expenses_kopecks"],
                expected_answers["discretionary_expenses_kopecks"],
                expected_answers["debt_payment_kopecks"],
                expected_answers["savings_kopecks"],
                bool(expected_answers["has_overdue"]),
                bool(expected_answers["tracks_expenses"]),
                bool(expected_answers["has_budget"]),
                bool(expected_answers["impulse_spending"]),
                expected_answers["income_stability"],
                "complete",
            )
            if profile is None:
                raise StorageError(
                    "No matching in-progress diagnostic or committed profile exists"
                )
            profile = self._mapping(profile, "completed diagnostic profile")
            profile_fields = (
                "income_kopecks", "essential_expenses_kopecks",
                "discretionary_expenses_kopecks", "debt_payment_kopecks",
                "savings_kopecks", "has_overdue", "tracks_expenses",
                "has_budget", "impulse_spending", "income_stability", "current_step",
            )
            if tuple(profile.get(field) for field in profile_fields) != expected_profile:
                raise StorageError(
                    "No matching in-progress diagnostic or committed profile exists"
                )
            snapshot = self._connection.execute(
                "SELECT snapshot_id FROM financial_snapshots WHERE user_id=%s "
                "AND income_kopecks=%s AND balance_kopecks=%s AND risk_level=%s "
                "ORDER BY recorded_at DESC LIMIT 1",
                (
                    command.user_id, expected_answers["income_kopecks"],
                    command.balance_kopecks, command.risk_level,
                ),
            ).fetchone()
            if snapshot is None:
                raise StorageError(
                    "Completed profile exists without its diagnostic snapshot"
                )
            return False

        values = (
            command.user_id,
            expected_answers["income_kopecks"],
            expected_answers["essential_expenses_kopecks"],
            expected_answers["discretionary_expenses_kopecks"],
            expected_answers["debt_payment_kopecks"],
            expected_answers["savings_kopecks"],
            bool(expected_answers["has_overdue"]),
            bool(expected_answers["tracks_expenses"]),
            bool(expected_answers["has_budget"]),
            bool(expected_answers["impulse_spending"]),
            expected_answers["income_stability"],
            "complete",
        )
        self._connection.execute(
            "INSERT INTO user_answers "
            "(user_id,income_kopecks,essential_expenses_kopecks,"
            "discretionary_expenses_kopecks,debt_payment_kopecks,savings_kopecks,"
            "has_overdue,tracks_expenses,has_budget,impulse_spending,income_stability,current_step) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (user_id) DO UPDATE SET "
            "income_kopecks=excluded.income_kopecks,"
            "essential_expenses_kopecks=excluded.essential_expenses_kopecks,"
            "discretionary_expenses_kopecks=excluded.discretionary_expenses_kopecks,"
            "debt_payment_kopecks=excluded.debt_payment_kopecks,"
            "savings_kopecks=excluded.savings_kopecks,has_overdue=excluded.has_overdue,"
            "tracks_expenses=excluded.tracks_expenses,has_budget=excluded.has_budget,"
            "impulse_spending=excluded.impulse_spending,income_stability=excluded.income_stability,"
            "current_step=excluded.current_step",
            values,
        )
        deleted = self._connection.execute(
            "DELETE FROM diagnostic_progress WHERE user_id=%s",
            (command.user_id,),
        )
        if deleted.rowcount != 1:
            raise StorageError("Diagnostic progress changed during finalization")

        self._connection.execute(
            "INSERT INTO financial_snapshots "
            "(snapshot_id,user_id,recorded_at,income_kopecks,balance_kopecks,"
            "debt_ratio,reserve_months,risk_level) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                command.snapshot_id, command.user_id, now_text,
                expected_answers["income_kopecks"], command.balance_kopecks,
                command.debt_ratio, command.reserve_months, command.risk_level,
            ),
        )
        self._connection.execute(
            "DELETE FROM financial_snapshots WHERE user_id=%s AND snapshot_id NOT IN "
            "(SELECT snapshot_id FROM financial_snapshots WHERE user_id=%s "
            "ORDER BY recorded_at DESC LIMIT 12)",
            (command.user_id, command.user_id),
        )
        previous = self._connection.execute(
            "SELECT plan_id,COUNT(*) AS total,"
            "SUM(CASE WHEN status='open' THEN 1 ELSE 0 END) AS open_count,"
            "SUM(CASE WHEN status='done' THEN 1 ELSE 0 END) AS done_count "
            "FROM action_tasks WHERE user_id=%s AND status IN ('open','done') "
            "GROUP BY plan_id ORDER BY MAX(created_at) DESC,plan_id DESC LIMIT 1",
            (command.user_id,),
        ).fetchone()
        previous_plan_id = None
        previous_open = 0
        previous_done = 0
        if previous is not None:
            previous = self._mapping(previous, "previous action plan")
            previous_plan_id = previous["plan_id"]
            previous_open = int(previous["open_count"] or 0)
            previous_done = int(previous["done_count"] or 0)

        self._connection.execute(
            "UPDATE action_tasks SET status=CASE WHEN status='done' "
            "THEN 'archived_done' ELSE 'archived' END,"
            "task_revision=task_revision+1 "
            "WHERE user_id=%s AND status IN ('open','done')",
            (command.user_id,),
        )
        self._connection.execute(
            "UPDATE task_reminders SET enabled=0,"
            "schedule_revision=schedule_revision+1 WHERE user_id=%s AND enabled<>0",
            (command.user_id,),
        )
        for title, due_days in zip(command.task_titles, command.due_days):
            task_id = uuid.uuid4().hex
            due_at = (
                command.now.astimezone(timezone.utc) + timedelta(days=due_days)
            ).isoformat()
            self._connection.execute(
                "INSERT INTO action_tasks "
                "(task_id,user_id,title,due_at,status,created_at,completed_at,plan_id) "
                "VALUES (%s,%s,%s,%s,'open',%s,NULL,%s)",
                (
                    task_id, command.user_id, title.strip(), due_at,
                    now_text, command.plan_id,
                ),
            )
            self._connection.execute(
                "INSERT INTO task_reminders "
                "(task_id,user_id,enabled,next_at,last_sent_at) "
                "VALUES (%s,%s,1,%s,NULL)",
                (task_id, command.user_id, due_at),
            )
        self._connection.execute(
            "INSERT INTO action_plan_revisions "
            "(plan_id,user_id,previous_plan_id,source,created_at,previous_open_count,"
            "previous_done_count,new_task_count) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                command.plan_id, command.user_id, previous_plan_id,
                "diagnostic_refresh", now_text, previous_open,
                previous_done, len(command.task_titles),
            ),
        )
        self._connection.execute(
            "INSERT INTO plan_diagnostic_links "
            "(plan_id,user_id,snapshot_id,recorded_at,income_kopecks,balance_kopecks,"
            "debt_ratio,reserve_months,risk_level) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                command.plan_id, command.user_id, command.snapshot_id, now_text,
                expected_answers["income_kopecks"], command.balance_kopecks,
                command.debt_ratio, command.reserve_months, command.risk_level,
            ),
        )
        return True


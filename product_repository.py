"""Backend-neutral, generation-bound product repository contracts.

This module is intentionally unused by the current bot runtime. It contains no
SQL, connection handling, environment access, network calls or migrations.
Concrete adapters and caller integration require the separate owner/test gates.
"""
from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol, Sequence, runtime_checkable
from uuid import UUID

from generation_models import UserDataContext
from models import UserAnswers


class ProductRepositoryError(Exception):
    """Base error for context-bound product persistence."""


class ProductContextMismatch(ProductRepositoryError):
    """The immutable context does not own the requested product record."""


class ProductWriteConflict(ProductRepositoryError):
    """An optimistic write or expected-state transition lost a race."""


class ProductRecordNotFound(ProductRepositoryError):
    """The requested record does not exist inside the supplied context."""


class ProductPersistenceUnavailable(ProductRepositoryError):
    """The backend cannot safely complete the requested operation."""


@dataclass(frozen=True, slots=True)
class ProductOwnerKey:
    """Stable owner key for product data; never construct from user_id alone."""

    user_id: int
    generation_id: UUID

    def __post_init__(self) -> None:
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(self.generation_id, UUID):
            raise TypeError("generation_id must be a UUID")

    @classmethod
    def from_context(cls, context: UserDataContext) -> ProductOwnerKey:
        if not isinstance(context, UserDataContext):
            raise TypeError("context must be a UserDataContext")
        return cls(
            user_id=context.user_id,
            generation_id=context.generation_id,
        )


@dataclass(frozen=True, slots=True)
class DiagnosticProgress:
    """Persisted unfinished diagnostic metadata for one generation."""

    answers: UserAnswers
    current_step: str
    last_message_id: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.answers, UserAnswers):
            raise TypeError("answers must be UserAnswers")
        if not isinstance(self.current_step, str) or not self.current_step.strip():
            raise ValueError("current_step must be a non-empty string")
        if self.last_message_id is not None and (
            type(self.last_message_id) is not int or self.last_message_id <= 0
        ):
            raise ValueError("last_message_id must be a positive integer")


@dataclass(frozen=True, slots=True)
class FinancialSnapshot:
    snapshot_id: str
    recorded_at: datetime
    income_kopecks: int
    balance_kopecks: int
    debt_ratio: Decimal | None
    reserve_months: Decimal | None
    risk_level: str

    def __post_init__(self) -> None:
        if not isinstance(self.snapshot_id, str) or not self.snapshot_id.strip():
            raise ValueError("snapshot_id must be non-empty")
        _require_aware(self.recorded_at, "recorded_at")
        if type(self.income_kopecks) is not int or self.income_kopecks < 0:
            raise ValueError("income_kopecks must be a non-negative integer")
        if type(self.balance_kopecks) is not int:
            raise TypeError("balance_kopecks must be an integer")
        for field, value in (
            ("debt_ratio", self.debt_ratio),
            ("reserve_months", self.reserve_months),
        ):
            if value is not None and (
                not isinstance(value, Decimal) or not value.is_finite()
            ):
                raise ValueError(f"{field} must be a finite Decimal or None")
        if not isinstance(self.risk_level, str) or not self.risk_level.strip():
            raise ValueError("risk_level must be non-empty")


@dataclass(frozen=True, slots=True)
class PlanRevision:
    plan_id: str
    previous_plan_id: str | None
    source: str
    created_at: datetime
    previous_open_count: int
    previous_done_count: int
    new_task_count: int

    def __post_init__(self) -> None:
        if not isinstance(self.plan_id, str) or not self.plan_id.strip():
            raise ValueError("plan_id must be non-empty")
        if self.previous_plan_id is not None and (
            not isinstance(self.previous_plan_id, str)
            or not self.previous_plan_id.strip()
        ):
            raise ValueError("previous_plan_id must be non-empty or None")
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("source must be non-empty")
        _require_aware(self.created_at, "created_at")
        for field, value in (
            ("previous_open_count", self.previous_open_count),
            ("previous_done_count", self.previous_done_count),
            ("new_task_count", self.new_task_count),
        ):
            if type(value) is not int or value < 0:
                raise ValueError(f"{field} must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class PlanDiagnosticLink:
    plan_id: str
    snapshot_id: str
    recorded_at: datetime
    income_kopecks: int
    balance_kopecks: int
    debt_ratio: Decimal | None
    reserve_months: Decimal | None
    risk_level: str

    def __post_init__(self) -> None:
        for field, value in (
            ("plan_id", self.plan_id),
            ("snapshot_id", self.snapshot_id),
            ("risk_level", self.risk_level),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be non-empty")
        _require_aware(self.recorded_at, "recorded_at")
        if type(self.income_kopecks) is not int or self.income_kopecks < 0:
            raise ValueError("income_kopecks must be a non-negative integer")
        if type(self.balance_kopecks) is not int:
            raise TypeError("balance_kopecks must be an integer")
        for field, value in (
            ("debt_ratio", self.debt_ratio),
            ("reserve_months", self.reserve_months),
        ):
            if value is not None and (
                not isinstance(value, Decimal) or not value.is_finite()
            ):
                raise ValueError(f"{field} must be a finite Decimal or None")


@dataclass(frozen=True, slots=True)
class ActionTask:
    task_id: str
    title: str
    due_at: datetime
    status: str
    created_at: datetime
    completed_at: datetime | None = None
    plan_id: str = ""
    supersedes_task_id: str | None = None
    schedule_locked: bool = False

    def __post_init__(self) -> None:
        for field, value in (
            ("task_id", self.task_id),
            ("title", self.title),
            ("status", self.status),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be non-empty")
        _require_aware(self.due_at, "due_at")
        _require_aware(self.created_at, "created_at")
        if self.completed_at is not None:
            _require_aware(self.completed_at, "completed_at")
        if not isinstance(self.plan_id, str):
            raise TypeError("plan_id must be a string")
        if self.plan_id and not self.plan_id.strip():
            raise ValueError("plan_id must be non-empty or empty")
        if self.supersedes_task_id is not None and (
            not isinstance(self.supersedes_task_id, str)
            or not self.supersedes_task_id.strip()
        ):
            raise ValueError("supersedes_task_id must be non-empty or None")
        if type(self.schedule_locked) is not bool:
            raise TypeError("schedule_locked must be bool")


@dataclass(frozen=True, slots=True)
class TaskScheduleEvent:
    event_id: str
    task_id: str
    old_due_at: datetime
    new_due_at: datetime
    source: str
    created_at: datetime

    def __post_init__(self) -> None:
        for field, value in (
            ("event_id", self.event_id),
            ("task_id", self.task_id),
            ("source", self.source),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be non-empty")
        _require_aware(self.old_due_at, "old_due_at")
        _require_aware(self.new_due_at, "new_due_at")
        _require_aware(self.created_at, "created_at")


@dataclass(frozen=True, slots=True)
class PlanProgress:
    total: int
    open_count: int
    done_count: int
    archived_count: int = 0

    def __post_init__(self) -> None:
        values = (self.total, self.open_count, self.done_count, self.archived_count)
        if any(type(value) is not int or value < 0 for value in values):
            raise ValueError("plan progress counts must be non-negative integers")
        if self.open_count + self.done_count + self.archived_count > self.total:
            raise ValueError("plan progress categories cannot exceed total")


@dataclass(frozen=True, slots=True)
class RepeatedlyRescheduledTask:
    task: ActionTask
    change_count: int

    def __post_init__(self) -> None:
        if not isinstance(self.task, ActionTask):
            raise TypeError("task must be ActionTask")
        if type(self.change_count) is not int or self.change_count < 0:
            raise ValueError("change_count must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class ExpenseBreakdown:
    data_json: str
    updated_at: datetime
    expires_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.data_json, str) or not self.data_json.strip():
            raise ValueError("data_json must be a non-empty serialized payload")
        _require_aware(self.updated_at, "updated_at")
        _require_aware(self.expires_at, "expires_at")
        if self.expires_at <= self.updated_at:
            raise ValueError("expires_at must be later than updated_at")


@dataclass(frozen=True, slots=True)
class ReminderSettings:
    enabled: bool
    next_at: datetime
    updated_at: datetime
    interval_hours: int
    timezone_name: str
    daily_time: str

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise TypeError("enabled must be bool")
        _require_aware(self.next_at, "next_at")
        _require_aware(self.updated_at, "updated_at")
        if type(self.interval_hours) is not int or self.interval_hours not in {24, 48, 72, 168}:
            raise ValueError("interval_hours must be one of 24, 48, 72 or 168")
        if not isinstance(self.timezone_name, str) or not self.timezone_name.strip():
            raise ValueError("timezone_name must be non-empty")
        if (
            not isinstance(self.daily_time, str)
            or len(self.daily_time) != 5
            or self.daily_time[2] != ":"
            or not self.daily_time[:2].isdigit()
            or not self.daily_time[3:].isdigit()
            or not 0 <= int(self.daily_time[:2]) <= 23
            or not 0 <= int(self.daily_time[3:]) <= 59
        ):
            raise ValueError("daily_time must use a valid HH:MM value")


@dataclass(frozen=True, slots=True)
class TaskReminder:
    task_id: str
    enabled: bool
    next_at: datetime
    last_sent_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.task_id, str) or not self.task_id.strip():
            raise ValueError("task_id must be non-empty")
        if type(self.enabled) is not bool:
            raise TypeError("enabled must be bool")
        _require_aware(self.next_at, "next_at")
        if self.last_sent_at is not None:
            _require_aware(self.last_sent_at, "last_sent_at")


@dataclass(frozen=True, slots=True)
class DiagnosticFinalizationCommand:
    """Atomic finalization input with a stable, generation-bound operation ID."""

    operation_id: UUID
    fingerprint: str
    fingerprint_key_version: str
    expected_progress: DiagnosticProgress
    answers: UserAnswers
    snapshot: FinancialSnapshot
    revision: PlanRevision
    link: PlanDiagnosticLink
    tasks: tuple[ActionTask, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        if (
            not isinstance(self.fingerprint, str)
            or len(self.fingerprint) != 64
            or any(ch not in "0123456789abcdef" for ch in self.fingerprint)
        ):
            raise ValueError("fingerprint must be a lowercase HMAC-SHA-256 hex digest")
        if (
            not isinstance(self.fingerprint_key_version, str)
            or not self.fingerprint_key_version.strip()
        ):
            raise ValueError("fingerprint_key_version must be non-empty")
        if not isinstance(self.expected_progress, DiagnosticProgress):
            raise TypeError("expected_progress must be DiagnosticProgress")
        if not isinstance(self.answers, UserAnswers):
            raise TypeError("answers must be UserAnswers")
        if not isinstance(self.snapshot, FinancialSnapshot):
            raise TypeError("snapshot must be FinancialSnapshot")
        if not isinstance(self.revision, PlanRevision):
            raise TypeError("revision must be PlanRevision")
        if not isinstance(self.link, PlanDiagnosticLink):
            raise TypeError("link must be PlanDiagnosticLink")
        if not isinstance(self.tasks, tuple) or any(
            not isinstance(task, ActionTask) for task in self.tasks
        ):
            raise TypeError("tasks must be a tuple of ActionTask")
        owner_id = self.answers.user_id
        if (
            self.expected_progress.answers.user_id != owner_id
            or self.revision.plan_id != self.link.plan_id
            or self.snapshot.snapshot_id != self.link.snapshot_id
            or any(task.plan_id != self.revision.plan_id for task in self.tasks)
            or self.revision.new_task_count != len(self.tasks)
            or self.snapshot.income_kopecks != self.answers.income_kopecks
            or self.link.income_kopecks != self.snapshot.income_kopecks
            or self.link.balance_kopecks != self.snapshot.balance_kopecks
            or self.link.debt_ratio != self.snapshot.debt_ratio
            or self.link.reserve_months != self.snapshot.reserve_months
            or self.link.risk_level != self.snapshot.risk_level
            or self.link.recorded_at != self.snapshot.recorded_at
        ):
            raise ValueError("finalization DTO ownership/link identities do not match")
        if self.answers.current_step != "complete":
            raise ValueError("final answers must be marked complete")
        if self.expected_progress.current_step != "stability":
            raise ValueError("expected progress must be at the stability step")


@dataclass(frozen=True, slots=True)
class DiagnosticFinalizationResult:
    operation_id: UUID
    snapshot_id: str
    plan_id: str
    task_ids: tuple[str, ...]
    already_committed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        for field, value in (
            ("snapshot_id", self.snapshot_id),
            ("plan_id", self.plan_id),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be non-empty")
        if not isinstance(self.task_ids, tuple) or any(
            not isinstance(task_id, str) or not task_id.strip()
            for task_id in self.task_ids
        ):
            raise TypeError("task_ids must be a tuple of non-empty strings")
        if type(self.already_committed) is not bool:
            raise TypeError("already_committed must be bool")


def _require_aware(value: datetime, field: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")


@runtime_checkable
class ProductUnitOfWork(Protocol):
    """One product transaction bound to one immutable UserDataContext.

    Adapters must validate the context/fence before every operation. A write
    UoW commits only on clean exit and rolls back on any exception. No method
    may commit independently or open a second connection.
    """

    @property
    def owner(self) -> ProductOwnerKey:
        """Exact user/generation owner key for this transaction."""
        ...

    def get_user(self) -> UserAnswers | None:
        """Read the profile belonging to this exact generation."""
        ...

    def save_user(self, answers: UserAnswers) -> None:
        """Insert/update profile; answers.user_id must equal owner.user_id."""
        ...

    def get_progress(self) -> DiagnosticProgress | None:
        """Read unfinished diagnostic state for this generation only."""
        ...

    def save_progress(self, progress: DiagnosticProgress) -> None:
        """Insert/update progress; progress.answers.user_id must match owner."""
        ...

    def delete_progress(self) -> int:
        """Delete this generation's progress and return exact affected row count."""
        ...

    def insert_snapshot(self, snapshot: FinancialSnapshot) -> None:
        """Insert a snapshot with exact owner identity."""
        ...

    def list_snapshots(self, *, limit: int = 12) -> tuple[FinancialSnapshot, ...]:
        """List snapshots for this generation, newest first."""
        ...

    def create_plan_revision(self, revision: PlanRevision) -> None:
        """Create a plan revision under this generation."""
        ...

    def create_plan_diagnostic_link(self, link: PlanDiagnosticLink) -> None:
        """Link a plan and snapshot owned by this same generation."""
        ...

    def insert_tasks(self, tasks: Sequence[ActionTask]) -> None:
        """Insert a task batch under this generation."""
        ...

    def finalize_diagnostic(
        self,
        command: DiagnosticFinalizationCommand,
    ) -> DiagnosticFinalizationResult:
        """Atomically persist profile, snapshot, plan, tasks, reminders and progress.

        Repeated operation_id + identical key version/fingerprint returns the prior result.
        Reusing the operation_id with a different digest or key version must conflict.
        """
        ...

    def list_tasks(
        self, *, statuses: tuple[str, ...] = ()
    ) -> tuple[ActionTask, ...]:
        """List tasks belonging only to this generation."""
        ...

    def complete_task(
        self,
        task_id: str,
        *,
        expected_status: str,
        completed_at: datetime,
    ) -> bool:
        """CAS one task; return False when expected state no longer matches."""
        ...

    def reschedule_task(
        self,
        task_id: str,
        *,
        expected_due_at: datetime,
        new_due_at: datetime,
        recorded_at: datetime,
        source: str,
        event_id: str,
    ) -> bool:
        """Atomically update task, reminder schedule and schedule event."""
        ...

    def list_task_schedule_events(
        self, task_id: str
    ) -> tuple[TaskScheduleEvent, ...]:
        """List schedule events for this task and generation only."""
        ...




@runtime_checkable
class ProductRepository(Protocol):
    """Factory for context-bound product transactions; no implicit migrations."""

    def unit_of_work(
        self,
        context: UserDataContext,
        *,
        write: bool = False,
    ) -> AbstractContextManager[ProductUnitOfWork]:
        """Open one transaction for the exact captured user generation.

        The adapter must reject non-ACTIVE generations and any mismatch in
        user_id, generation_id, generation_no or consent_version. It must not
        silently capture a replacement/current generation.
        """
        ...


@runtime_checkable
class ProductPlanUnitOfWork(Protocol):
    """Context-bound plan/query UoW; no bare user_id ownership methods."""

    @property
    def owner(self) -> ProductOwnerKey: ...

    def get_plan_calendar(self) -> tuple[ActionTask, ...]: ...
    def get_plan_history(self, *, limit: int = 5) -> tuple[PlanRevision, ...]: ...
    def get_plan_adherence(self, *, now: datetime) -> PlanProgress: ...
    def get_task_progress(self) -> PlanProgress: ...
    def get_repeatedly_rescheduled_tasks(
        self, *, min_count: int = 2, limit: int = 5
    ) -> tuple[RepeatedlyRescheduledTask, ...]: ...
    def get_archived_open_tasks(self, *, limit: int = 30) -> tuple[ActionTask, ...]: ...
    def carry_forward_archived_task(
        self, source_task_id: str, new_task: ActionTask
    ) -> bool: ...
    def rebalance_overdue_tasks(self, *, now: datetime) -> int: ...


@runtime_checkable
class ProductPlanRepository(Protocol):
    def unit_of_work(
        self, context: UserDataContext, *, write: bool = False
    ) -> AbstractContextManager[ProductPlanUnitOfWork]:
        """Open a plan UoW bound to one immutable UserDataContext."""
        ...


@runtime_checkable
class ExpenseBreakdownUnitOfWork(Protocol):
    @property
    def owner(self) -> ProductOwnerKey: ...

    def save_expense_breakdown(self, breakdown: ExpenseBreakdown) -> None: ...
    def get_expense_breakdown(self) -> ExpenseBreakdown | None: ...
    def delete_expense_breakdown(self) -> bool: ...
    def cleanup_expired_expense_breakdown(self, *, now: datetime) -> bool: ...


@runtime_checkable
class ExpenseBreakdownRepository(Protocol):
    def unit_of_work(
        self, context: UserDataContext, *, write: bool = False
    ) -> AbstractContextManager[ExpenseBreakdownUnitOfWork]:
        """Open an expense-report UoW bound to one immutable generation."""
        ...


@runtime_checkable
class ReminderSettingsUnitOfWork(Protocol):
    @property
    def owner(self) -> ProductOwnerKey: ...

    def get_reminder_settings(self) -> ReminderSettings | None: ...
    def save_reminder_settings(self, settings: ReminderSettings) -> None: ...
    def get_task_reminder(self, task_id: str) -> TaskReminder | None: ...
    def save_task_reminder(self, reminder: TaskReminder) -> None: ...


@runtime_checkable
class ReminderSettingsRepository(Protocol):
    def unit_of_work(
        self, context: UserDataContext, *, write: bool = False
    ) -> AbstractContextManager[ReminderSettingsUnitOfWork]:
        """Open reminder-settings UoW for one immutable generation."""
        ...

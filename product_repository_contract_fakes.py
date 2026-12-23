"""Deterministic in-memory fake for ProductRepository contract work.

Test-only support. No SQL, DB connection, environment lookup, network calls or
application runtime imports. This fake is not a production persistence adapter.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Iterator, Sequence

from generation_models import UserDataContext
from models import UserAnswers
from product_repository import (
    ActionTask,
    DiagnosticFinalizationCommand,
    DiagnosticFinalizationResult,
    DiagnosticProgress,
    FinancialSnapshot,
    PlanDiagnosticLink,
    PlanRevision,
    ProductContextMismatch,
    ProductOwnerKey,
    ProductRecordNotFound,
    ProductRepository,
    ProductUnitOfWork,
    ProductWriteConflict,
    TaskScheduleEvent,
)


class InjectedProductFailure(RuntimeError):
    """Raised by a test fake at a deterministic write boundary."""


@dataclass
class _State:
    users: dict
    progress: dict
    snapshots: dict
    revisions: dict
    links: dict
    tasks: dict
    schedule_events: dict
    task_reminder_due_at: dict
    operation_receipts: dict


class FakeProductRepository(ProductRepository):
    """In-memory transaction fake with exact generation ownership and rollback."""

    def __init__(self, *, fail_after_write: int | None = None) -> None:
        if fail_after_write is not None and (
            type(fail_after_write) is not int or fail_after_write <= 0
        ):
            raise ValueError("fail_after_write must be a positive integer or None")
        self._active: dict[int, UserDataContext] = {}
        self._state = _State({}, {}, {}, {}, {}, {}, {}, {}, {})
        self.fail_after_write = fail_after_write

    def register_active_context(self, context: UserDataContext) -> None:
        if not isinstance(context, UserDataContext):
            raise TypeError("context must be a UserDataContext")
        self._active[context.user_id] = context

    def close_generation(self, user_id: int) -> None:
        self._active.pop(user_id, None)

    def seed_task_reminder(
        self,
        context: UserDataContext,
        task_id: str,
        due_at: datetime,
    ) -> None:
        self._validate_context(context)
        _require_aware(due_at, "due_at")
        owner = ProductOwnerKey.from_context(context)
        self._state.task_reminder_due_at[(owner, task_id)] = due_at

    def reminder_due_at(
        self,
        context: UserDataContext,
        task_id: str,
    ) -> datetime | None:
        self._validate_context(context)
        owner = ProductOwnerKey.from_context(context)
        return self._state.task_reminder_due_at.get((owner, task_id))

    def _validate_context(self, context: UserDataContext) -> ProductOwnerKey:
        if not isinstance(context, UserDataContext):
            raise TypeError("context must be a UserDataContext")
        active = self._active.get(context.user_id)
        if active is None or (
            active.generation_id != context.generation_id
            or active.generation_no != context.generation_no
            or active.consent_version != context.consent_version
        ):
            raise ProductContextMismatch("UserDataContext is not the active generation")
        return ProductOwnerKey.from_context(context)

    @contextmanager
    def unit_of_work(
        self,
        context: UserDataContext,
        *,
        write: bool = False,
    ) -> Iterator[ProductUnitOfWork]:
        owner = self._validate_context(context)
        working = deepcopy(self._state)
        uow = FakeProductUnitOfWork(
            repository=self,
            context=context,
            owner=owner,
            state=working,
            write=write,
        )
        yield uow
        # The final check simulates a close/revoke racing with an open UoW.
        self._validate_context(context)
        if write:
            self._state = working


class FakeProductUnitOfWork(ProductUnitOfWork):
    def __init__(
        self,
        *,
        repository: FakeProductRepository,
        context: UserDataContext,
        owner: ProductOwnerKey,
        state: _State,
        write: bool,
    ) -> None:
        self._repository = repository
        self._context = context
        self._owner = owner
        self._state = state
        self._write = write
        self._write_count = 0

    @property
    def owner(self) -> ProductOwnerKey:
        return self._owner

    def _check(self) -> None:
        self._repository._validate_context(self._context)

    def _record_write(self) -> None:
        if not self._write:
            raise PermissionError("read-only ProductUnitOfWork")
        self._check()
        self._write_count += 1
        limit = self._repository.fail_after_write
        if limit is not None and self._write_count == limit:
            raise InjectedProductFailure(
                f"injected failure after write {self._write_count}"
            )

    def get_user(self) -> UserAnswers | None:
        self._check()
        value = self._state.users.get(self._owner)
        return deepcopy(value)

    def save_user(self, answers: UserAnswers) -> None:
        self._check()
        if not isinstance(answers, UserAnswers):
            raise TypeError("answers must be UserAnswers")
        if answers.user_id != self._owner.user_id:
            raise ProductContextMismatch("profile user_id does not match owner")
        self._record_write()
        self._state.users[self._owner] = deepcopy(answers)

    def get_progress(self) -> DiagnosticProgress | None:
        self._check()
        return deepcopy(self._state.progress.get(self._owner))

    def save_progress(self, progress: DiagnosticProgress) -> None:
        self._check()
        if not isinstance(progress, DiagnosticProgress):
            raise TypeError("progress must be DiagnosticProgress")
        if progress.answers.user_id != self._owner.user_id:
            raise ProductContextMismatch("progress user_id does not match owner")
        self._record_write()
        self._state.progress[self._owner] = deepcopy(progress)

    def delete_progress(self) -> int:
        self._check()
        exists = self._owner in self._state.progress
        self._record_write()
        self._state.progress.pop(self._owner, None)
        return 1 if exists else 0

    def insert_snapshot(self, snapshot: FinancialSnapshot) -> None:
        self._check()
        if not isinstance(snapshot, FinancialSnapshot):
            raise TypeError("snapshot must be FinancialSnapshot")
        key = (self._owner, snapshot.snapshot_id)
        if key in self._state.snapshots:
            raise ProductWriteConflict("snapshot_id already exists in this generation")
        self._record_write()
        self._state.snapshots[key] = snapshot

    def list_snapshots(self, *, limit: int = 12) -> tuple[FinancialSnapshot, ...]:
        self._check()
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100")
        values = [
            value for (owner, _), value in self._state.snapshots.items()
            if owner == self._owner
        ]
        return tuple(sorted(values, key=lambda x: (x.recorded_at, x.snapshot_id), reverse=True)[:limit])

    def create_plan_revision(self, revision: PlanRevision) -> None:
        self._check()
        if not isinstance(revision, PlanRevision):
            raise TypeError("revision must be PlanRevision")
        key = (self._owner, revision.plan_id)
        if key in self._state.revisions:
            raise ProductWriteConflict("plan_id already exists in this generation")
        if revision.previous_plan_id is not None and (
            self._owner, revision.previous_plan_id
        ) not in self._state.revisions:
            raise ProductRecordNotFound("previous plan is not owned by this generation")
        self._record_write()
        self._state.revisions[key] = revision

    def create_plan_diagnostic_link(self, link: PlanDiagnosticLink) -> None:
        self._check()
        if not isinstance(link, PlanDiagnosticLink):
            raise TypeError("link must be PlanDiagnosticLink")
        if (self._owner, link.plan_id) not in self._state.revisions:
            raise ProductRecordNotFound("plan is not owned by this generation")
        if (self._owner, link.snapshot_id) not in self._state.snapshots:
            raise ProductRecordNotFound("snapshot is not owned by this generation")
        key = (self._owner, link.plan_id)
        if key in self._state.links:
            raise ProductWriteConflict("plan link already exists in this generation")
        self._record_write()
        self._state.links[key] = link

    def insert_tasks(self, tasks: Sequence[ActionTask]) -> None:
        self._check()
        batch = tuple(tasks)
        if any(not isinstance(task, ActionTask) for task in batch):
            raise TypeError("all tasks must be ActionTask")
        keys = [(self._owner, task.task_id) for task in batch]
        if len(set(keys)) != len(keys) or any(key in self._state.tasks for key in keys):
            raise ProductWriteConflict("task_id already exists in this generation")
        for task in batch:
            if task.plan_id and (self._owner, task.plan_id) not in self._state.revisions:
                raise ProductRecordNotFound("task plan is not owned by this generation")
        for task, key in zip(batch, keys):
            self._record_write()
            self._state.tasks[key] = task

    def finalize_diagnostic(
        self,
        command: DiagnosticFinalizationCommand,
    ) -> DiagnosticFinalizationResult:
        self._check()
        if not isinstance(command, DiagnosticFinalizationCommand):
            raise TypeError("command must be DiagnosticFinalizationCommand")
        if command.answers.user_id != self._owner.user_id:
            raise ProductContextMismatch("finalization answers do not match owner")

        receipt_key = (self._owner, command.operation_id)
        existing = self._state.operation_receipts.get(receipt_key)
        if existing is not None:
            if (
                existing[0] != command.fingerprint_key_version
                or existing[1] != command.fingerprint
            ):
                raise ProductWriteConflict(
                    "operation_id was already used with a different fingerprint"
                )
            return replace(existing[1], already_committed=True)

        progress = self._state.progress.get(self._owner)
        if progress is None or progress != command.expected_progress:
            raise ProductWriteConflict(
                "diagnostic progress changed or does not match finalization command"
            )

        # Archive the previous generation-local plan before inserting its successor.
        for key, task in tuple(self._state.tasks.items()):
            owner, _ = key
            if owner == self._owner and task.status in {"open", "done"}:
                self._record_write()
                target = "archived_done" if task.status == "done" else "archived"
                self._state.tasks[key] = replace(task, status=target)

        for key in tuple(self._state.task_reminder_due_at):
            if key[0] == self._owner:
                self._record_write()
                self._state.task_reminder_due_at.pop(key, None)

        self.save_user(command.answers)
        self.insert_snapshot(command.snapshot)
        self.create_plan_revision(command.revision)
        self.insert_tasks(command.tasks)

        # New task reminders are created in the same transaction as their tasks.
        for task in command.tasks:
            self._record_write()
            self._state.task_reminder_due_at[(self._owner, task.task_id)] = task.due_at

        self.create_plan_diagnostic_link(command.link)
        deleted = self.delete_progress()
        if deleted != 1:
            raise ProductWriteConflict("diagnostic progress changed during finalization")

        result = DiagnosticFinalizationResult(
            operation_id=command.operation_id,
            snapshot_id=command.snapshot.snapshot_id,
            plan_id=command.revision.plan_id,
            task_ids=tuple(task.task_id for task in command.tasks),
        )
        self._record_write()
        self._state.operation_receipts[receipt_key] = (
            command.fingerprint_key_version,
            command.fingerprint,
            result,
        )
        return result

    def list_tasks(self, *, statuses: tuple[str, ...] = ()) -> tuple[ActionTask, ...]:
        self._check()
        values = [
            value for (owner, _), value in self._state.tasks.items()
            if owner == self._owner and (not statuses or value.status in statuses)
        ]
        return tuple(sorted(values, key=lambda x: (x.due_at, x.created_at, x.task_id)))

    def complete_task(
        self,
        task_id: str,
        *,
        expected_status: str,
        completed_at: datetime,
    ) -> bool:
        self._check()
        _require_aware(completed_at, "completed_at")
        key = (self._owner, task_id)
        task = self._state.tasks.get(key)
        if task is None or task.status != expected_status:
            return False
        self._record_write()
        self._state.tasks[key] = replace(
            task,
            status="done",
            completed_at=completed_at,
        )
        reminder_key = (self._owner, task_id)
        if reminder_key in self._state.task_reminder_due_at:
            self._record_write()
            self._state.task_reminder_due_at.pop(reminder_key, None)
        return True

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
        self._check()
        _require_aware(expected_due_at, "expected_due_at")
        _require_aware(new_due_at, "new_due_at")
        _require_aware(recorded_at, "recorded_at")
        key = (self._owner, task_id)
        task = self._state.tasks.get(key)
        if task is None or task.status != "open" or task.due_at != expected_due_at:
            return False
        if task.schedule_locked:
            return False
        event_key = (self._owner, event_id)
        if event_key in self._state.schedule_events:
            raise ProductWriteConflict("event_id already exists in this generation")
        self._record_write()
        self._state.tasks[key] = replace(task, due_at=new_due_at)
        reminder_key = (self._owner, task_id)
        if reminder_key in self._state.task_reminder_due_at:
            self._record_write()
            self._state.task_reminder_due_at[reminder_key] = new_due_at
        event = TaskScheduleEvent(
            event_id=event_id,
            task_id=task_id,
            old_due_at=expected_due_at,
            new_due_at=new_due_at,
            source=source,
            created_at=recorded_at,
        )
        self._record_write()
        self._state.schedule_events[event_key] = event
        return True

    def list_task_schedule_events(
        self, task_id: str
    ) -> tuple[TaskScheduleEvent, ...]:
        self._check()
        values = [
            event for (owner, _), event in self._state.schedule_events.items()
            if owner == self._owner and event.task_id == task_id
        ]
        return tuple(sorted(values, key=lambda x: (x.created_at, x.event_id)))


def _require_aware(value: datetime, field: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")

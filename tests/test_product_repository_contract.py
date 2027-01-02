from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from generation_models import UserDataContext
from models import UserAnswers
from product_repository import (
    ActionTask,
    DiagnosticFinalizationCommand,
    DiagnosticProgress,
    FinancialSnapshot,
    PlanDiagnosticLink,
    PlanRevision,
    ProductContextMismatch,
    ProductOwnerKey,
    ProductWriteConflict,
)
from product_repository_contract_fakes import (
    FakeProductRepository,
    InjectedProductFailure,
)


def make_context(*, user_id=101, generation_no=1, consent_version="privacy-v1"):
    return UserDataContext(
        user_id=user_id,
        generation_id=uuid4(),
        generation_no=generation_no,
        consent_version=consent_version,
        captured_at=datetime.now(timezone.utc),
    )


def make_task(task_id="task-1", due_at=None):
    now = datetime.now(timezone.utc)
    return ActionTask(
        task_id=task_id,
        title="Составить бюджет",
        due_at=due_at or now + timedelta(days=1),
        status="open",
        created_at=now,
    )


def make_snapshot(snapshot_id="snapshot-1"):
    return FinancialSnapshot(
        snapshot_id=snapshot_id,
        recorded_at=datetime.now(timezone.utc),
        income_kopecks=100_000_00,
        balance_kopecks=20_000_00,
        debt_ratio=Decimal("0.20"),
        reserve_months=Decimal("1.5"),
        risk_level="low",
    )



def make_finalization_command(
    context,
    *,
    operation_id=None,
    fingerprint="a" * 64,
    fingerprint_key_version="test-key-v1",
):
    now = datetime.now(timezone.utc)
    progress_answers = UserAnswers(
        user_id=context.user_id,
        income_kopecks=100_000_00,
        current_step="stability",
    )
    final_answers = UserAnswers(
        user_id=context.user_id,
        income_kopecks=100_000_00,
        current_step="complete",
    )
    progress = DiagnosticProgress(
        answers=progress_answers,
        current_step="stability",
        last_message_id=9001,
    )
    snapshot = make_snapshot()
    plan = PlanRevision(
        plan_id="plan-final",
        previous_plan_id=None,
        source="diagnostic",
        created_at=now,
        previous_open_count=0,
        previous_done_count=0,
        new_task_count=1,
    )
    task = ActionTask(
        task_id="task-final",
        title="Проверить бюджет",
        due_at=now + timedelta(days=1),
        status="open",
        created_at=now,
        plan_id=plan.plan_id,
    )
    link = PlanDiagnosticLink(
        plan_id=plan.plan_id,
        snapshot_id=snapshot.snapshot_id,
        recorded_at=snapshot.recorded_at,
        income_kopecks=snapshot.income_kopecks,
        balance_kopecks=snapshot.balance_kopecks,
        debt_ratio=snapshot.debt_ratio,
        reserve_months=snapshot.reserve_months,
        risk_level=snapshot.risk_level,
    )
    return progress, DiagnosticFinalizationCommand(
        operation_id=operation_id or uuid4(),
        fingerprint=fingerprint,
        fingerprint_key_version=fingerprint_key_version,
        expected_progress=progress,
        answers=final_answers,
        snapshot=snapshot,
        revision=plan,
        link=link,
        tasks=(task,),
    )

def test_owner_key_requires_exact_user_and_generation():
    context = make_context()
    owner = ProductOwnerKey.from_context(context)
    assert owner.user_id == context.user_id
    assert owner.generation_id == context.generation_id


def test_closed_or_replaced_generation_rejects_stale_context():
    repo = FakeProductRepository()
    old_context = make_context()
    repo.register_active_context(old_context)
    repo.close_generation(old_context.user_id)

    with pytest.raises(ProductContextMismatch):
        with repo.unit_of_work(old_context):
            pass


def test_two_generations_of_same_user_are_isolated():
    repo = FakeProductRepository()
    first = make_context(user_id=202, generation_no=1)
    second = make_context(user_id=202, generation_no=2)
    repo.register_active_context(first)

    with repo.unit_of_work(first, write=True) as uow:
        uow.save_user(UserAnswers(user_id=202, income_kopecks=100_00))

    repo.register_active_context(second)
    with repo.unit_of_work(second, write=True) as uow:
        uow.save_user(UserAnswers(user_id=202, income_kopecks=900_00))

    with pytest.raises(ProductContextMismatch):
        with repo.unit_of_work(first):
            pass

    with repo.unit_of_work(second) as uow:
        assert uow.get_user().income_kopecks == 900_00


def test_injected_failure_rolls_back_profile_write():
    repo = FakeProductRepository(fail_after_write=1)
    context = make_context()
    repo.register_active_context(context)

    with pytest.raises(InjectedProductFailure):
        with repo.unit_of_work(context, write=True) as uow:
            uow.save_user(UserAnswers(user_id=context.user_id, income_kopecks=500_00))

    with repo.unit_of_work(context) as uow:
        assert uow.get_user() is None


def test_plan_snapshot_link_and_task_batch_rollback_together():
    repo = FakeProductRepository(fail_after_write=4)
    context = make_context()
    repo.register_active_context(context)
    snapshot = make_snapshot()
    plan = PlanRevision(
        plan_id="plan-1",
        previous_plan_id=None,
        source="diagnostic",
        created_at=datetime.now(timezone.utc),
        previous_open_count=0,
        previous_done_count=0,
        new_task_count=1,
    )
    link = PlanDiagnosticLink(
        plan_id=plan.plan_id,
        snapshot_id=snapshot.snapshot_id,
        recorded_at=snapshot.recorded_at,
        income_kopecks=snapshot.income_kopecks,
        balance_kopecks=snapshot.balance_kopecks,
        debt_ratio=snapshot.debt_ratio,
        reserve_months=snapshot.reserve_months,
        risk_level=snapshot.risk_level,
    )

    with pytest.raises(InjectedProductFailure):
        with repo.unit_of_work(context, write=True) as uow:
            uow.insert_snapshot(snapshot)
            uow.create_plan_revision(plan)
            uow.create_plan_diagnostic_link(link)
            uow.insert_tasks((make_task(),))

    with repo.unit_of_work(context) as uow:
        assert uow.list_snapshots() == ()
        assert uow.list_tasks() == ()


def test_task_completion_disables_exact_generation_reminder():
    repo = FakeProductRepository()
    context = make_context()
    repo.register_active_context(context)
    task = make_task()

    with repo.unit_of_work(context, write=True) as uow:
        uow.insert_tasks((task,))

    repo.seed_task_reminder(context, task.task_id, task.due_at)
    with repo.unit_of_work(context, write=True) as uow:
        assert uow.complete_task(
            task.task_id,
            expected_status="open",
            completed_at=datetime.now(timezone.utc),
        )

    with repo.unit_of_work(context) as uow:
        assert uow.list_tasks(statuses=("done",))[0].status == "done"
    assert repo.reminder_due_at(context, task.task_id) is None


def test_reschedule_failure_rolls_back_task_reminder_and_event():
    repo = FakeProductRepository(fail_after_write=2)
    context = make_context()
    repo.register_active_context(context)
    task = make_task()
    repo.seed_task_reminder(context, task.task_id, task.due_at)

    with repo.unit_of_work(context, write=True) as uow:
        uow.insert_tasks((task,))

    new_due = task.due_at + timedelta(days=2)
    with pytest.raises(InjectedProductFailure):
        with repo.unit_of_work(context, write=True) as uow:
            uow.reschedule_task(
                task.task_id,
                expected_due_at=task.due_at,
                new_due_at=new_due,
                recorded_at=datetime.now(timezone.utc),
                source="test",
                event_id="event-1",
            )

    with repo.unit_of_work(context) as uow:
        assert uow.list_tasks()[0].due_at == task.due_at
        assert uow.list_task_schedule_events(task.task_id) == ()
    assert repo.reminder_due_at(context, task.task_id) == task.due_at


def test_diagnostic_finalization_is_idempotent_for_same_operation_and_fingerprint():
    repo = FakeProductRepository()
    context = make_context()
    repo.register_active_context(context)
    progress, command = make_finalization_command(context)
    with repo.unit_of_work(context, write=True) as uow:
        uow.save_progress(progress)

    with repo.unit_of_work(context, write=True) as uow:
        first = uow.finalize_diagnostic(command)
    with repo.unit_of_work(context, write=True) as uow:
        retry = uow.finalize_diagnostic(command)

    assert first.already_committed is False
    assert retry.already_committed is True
    assert retry.operation_id == first.operation_id
    assert retry.snapshot_id == first.snapshot_id
    with repo.unit_of_work(context) as uow:
        assert len(uow.list_snapshots()) == 1
        assert len(uow.list_tasks()) == 1
        assert uow.get_progress() is None


def test_diagnostic_finalization_rejects_operation_id_fingerprint_reuse():
    repo = FakeProductRepository()
    context = make_context()
    repo.register_active_context(context)
    progress, command = make_finalization_command(context)
    with repo.unit_of_work(context, write=True) as uow:
        uow.save_progress(progress)
    with repo.unit_of_work(context, write=True) as uow:
        uow.finalize_diagnostic(command)

    conflicting = make_finalization_command(
        context,
        operation_id=command.operation_id,
        fingerprint="b" * 64,
    )[1]
    with pytest.raises(ProductWriteConflict):
        with repo.unit_of_work(context, write=True) as uow:
            uow.finalize_diagnostic(conflicting)


def test_diagnostic_finalization_failure_rolls_back_every_write_and_keeps_progress():
    repo = FakeProductRepository(fail_after_write=5)
    context = make_context()
    repo.register_active_context(context)
    progress, command = make_finalization_command(context)
    with repo.unit_of_work(context, write=True) as uow:
        uow.save_progress(progress)

    with pytest.raises(InjectedProductFailure):
        with repo.unit_of_work(context, write=True) as uow:
            uow.finalize_diagnostic(command)

    with repo.unit_of_work(context) as uow:
        assert uow.get_user() is None
        assert uow.get_progress() == progress
        assert uow.list_snapshots() == ()
        assert uow.list_tasks() == ()


def test_diagnostic_finalization_rejects_key_version_mismatch():
    repo = FakeProductRepository()
    context = make_context()
    repo.register_active_context(context)
    progress, command = make_finalization_command(context)
    with repo.unit_of_work(context, write=True) as uow:
        uow.save_progress(progress)
    with repo.unit_of_work(context, write=True) as uow:
        uow.finalize_diagnostic(command)

    conflicting = make_finalization_command(
        context,
        operation_id=command.operation_id,
        fingerprint=command.fingerprint,
        fingerprint_key_version="rotated-key-v2",
    )[1]
    with pytest.raises(ProductWriteConflict):
        with repo.unit_of_work(context, write=True) as uow:
            uow.finalize_diagnostic(conflicting)

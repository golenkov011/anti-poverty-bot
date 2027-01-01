"""Restart/recovery regression tests for the persistent diagnostic progress."""

import sqlite3
from types import SimpleNamespace

import pytest

pytest.importorskip("aiogram")

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

import bot as bot_module
import storage
from commercial_storage import add_plan_tasks, init_commercial_db
from bot import (
    DiagnosticForm,
    cmd_cancel,
    cmd_last_result,
    cmd_start,
    start_diag,
)
from models import UserAnswers
from sqlite_migrations import apply_sqlite_migrations


class FakeMessage:
    def __init__(self, text="", user_id=101):
        self.text = text
        self.from_user = SimpleNamespace(id=user_id)
        self.answers = []

    async def answer(self, text, **kwargs):
        self.answers.append((text, kwargs))


def make_state(user_id=101):
    memory = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=memory, key=key)


@pytest.fixture
def isolated_sqlite(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.delenv("SQLITE_DB_PATH", raising=False)
    storage.init_db()
    init_commercial_db()
    # Mirror the explicit production bootstrap: USER_DATA UoWs require the
    # versioned authorization-fence schema, not just legacy application tables.
    apply_sqlite_migrations(storage.DB_PATH, allow_unversioned_baseline=True)
    with sqlite3.connect(storage.DB_PATH) as connection:
        connection.execute(
            "INSERT INTO user_authorization_fences "
            "(user_id,authorization_version,dispatch_blocked,reason,updated_at) "
            "VALUES (101,1,0,'authorized_restore','2026-12-28T12:00:00+00:00')"
        )
        connection.execute(
            "INSERT INTO privacy_acceptances (user_id,accepted_at,version) "
            "VALUES (101,'2026-12-28T12:00:00+00:00',?)",
            (bot_module.PRIVACY_NOTICE_VERSION,),
        )
    monkeypatch.setattr(bot_module, "has_privacy_consent", lambda user_id: True)


def run(coro):
    import asyncio
    return asyncio.run(coro)


def test_restart_restores_saved_question_and_keeps_completed_profile(
    isolated_sqlite,
):
    completed = UserAnswers(
        user_id=101,
        income=90_000,
        essential_expenses=30_000,
        current_step="complete",
    )
    storage.save_user(completed)
    partial = UserAnswers(
        user_id=101,
        income=75_000,
        essential_expenses=25_000,
        discretionary_expenses=8_000,
    )
    storage.save_progress(partial, "debt", last_message_id=777)

    async def scenario():
        # A fresh MemoryStorage represents a new worker process after restart.
        restarted_state = make_state()
        await cmd_start(FakeMessage("/start"), restarted_state)
        assert await restarted_state.get_state() is None

        message = FakeMessage("Начать диагностику")
        await start_diag(message, restarted_state)

        assert await restarted_state.get_state() == DiagnosticForm.debt.state
        restored = (await restarted_state.get_data())["user_answers"]
        assert restored.income_kopecks == 7_500_000
        assert restored.essential_expenses_kopecks == 2_500_000
        assert restored.discretionary_expenses_kopecks == 800_000
        assert restored.last_message_id == 777
        assert "Вопрос 4/10" in message.answers[-1][0]

    run(scenario())
    assert storage.get_user(101) == completed
    assert storage.get_progress(101).current_step == "debt"


def test_corrupt_progress_is_preserved_until_user_explicitly_cancels(
    isolated_sqlite,
):
    completed = UserAnswers(user_id=101, income=88_000, current_step="complete")
    storage.save_user(completed)
    corrupt_json = '{"user_id": 101, "schema_version": 2, "income_kopecks": '
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
            "VALUES (?, ?, ?)",
            (101, corrupt_json, "income"),
        )
        conn.commit()

    async def scenario():
        state = make_state()
        message = FakeMessage("Начать диагностику")
        await start_diag(message, state)

        assert await state.get_state() is None
        assert "не удалось безопасно восстановить" in message.answers[-1][0].lower()
        assert " /cancel" in message.answers[-1][0]

        with storage.get_db() as conn:
            row = conn.execute(
                "SELECT answers_json, current_step FROM diagnostic_progress WHERE user_id=?",
                (101,),
            ).fetchone()
        assert row["answers_json"] == corrupt_json
        assert row["current_step"] == "income"

        await cmd_cancel(FakeMessage("/cancel"), state)
        assert await state.get_state() is None

    run(scenario())
    assert storage.get_progress(101) is None
    assert storage.get_user(101) == completed


def test_temporary_database_read_failure_does_not_overwrite_or_delete_progress(
    isolated_sqlite, monkeypatch
):
    completed = UserAnswers(user_id=101, income=91_000, current_step="complete")
    storage.save_user(completed)
    partial = UserAnswers(user_id=101, income=72_000)
    storage.save_progress(partial, "savings", last_message_id=900)

    class FailingUnitOfWork:
        def __enter__(self):
            raise sqlite3.OperationalError("simulated temporary database outage")

        def __exit__(self, exc_type, exc, traceback):
            return False

    class FailingTransactionManager:
        def user_data_unit_of_work(self):
            return FailingUnitOfWork()

    # Inject the failure at the current USER_DATA UoW boundary. Patching the
    # legacy storage.get_db helper no longer exercises this read path.
    monkeypatch.setattr(
        bot_module,
        "_user_data_transaction_manager",
        lambda: FailingTransactionManager(),
    )

    async def scenario():
        state = make_state()
        message = FakeMessage("Начать диагностику")
        await start_diag(message, state)

        assert await state.get_state() is None
        assert await state.get_data() == {}
        assert "сохранённые ответы не удалены" in message.answers[-1][0].lower()

    run(scenario())
    assert storage.get_user(101) == completed
    restored = storage.get_progress(101)
    assert restored.income_kopecks == 7_200_000
    assert restored.current_step == "savings"
    assert restored.last_message_id == 900


def test_last_result_restores_committed_report_from_database(isolated_sqlite):
    completed = UserAnswers(
        user_id=101,
        income=100_000,
        essential_expenses=50_000,
        discretionary_expenses=10_000,
        debt_payment=10_000,
        savings=100_000,
        tracks_expenses=True,
        has_budget=True,
        income_stability="стабильный",
        current_step="complete",
    )
    storage.save_user(completed)
    add_plan_tasks(101, ["Сохранённая задача из последнего плана"])

    async def scenario():
        message = FakeMessage("/last_result")
        await cmd_last_result(message)

        report = message.answers[-1][0]
        assert "РЕЗУЛЬТАТ ДИАГНОСТИКИ" in report
        assert "Уровень риска: низкий" in report
        assert "Сохранённая задача из последнего плана — в работе" in report

    run(scenario())
    # The recovery command is read-only and does not change the completed profile.
    assert storage.get_user(101) == completed
    assert storage.get_progress(101) is None


def test_last_result_does_not_show_an_unfinished_profile(isolated_sqlite):
    unfinished = UserAnswers(user_id=101, income=70_000, current_step="income")
    storage.save_user(unfinished)

    async def scenario():
        message = FakeMessage("/last_result")
        await cmd_last_result(message)
        response = message.answers[-1][0]
        assert "Завершённого результата пока нет" in response
        assert "РЕЗУЛЬТАТ ДИАГНОСТИКИ" not in response

    run(scenario())


def test_last_result_requires_current_privacy_consent(isolated_sqlite, monkeypatch):
    def forbidden_profile_read(user_id):
        raise AssertionError("Profile must not be read without current consent")

    monkeypatch.setattr(bot_module, "has_privacy_consent", lambda user_id: False)
    monkeypatch.setattr(bot_module, "get_user", forbidden_profile_read)

    async def scenario():
        message = FakeMessage("/last_result")
        await cmd_last_result(message)
        response = message.answers[-1][0].lower()
        assert "необходимо действующее согласие" in response
        assert "результат диагностики" not in response

    run(scenario())

"""Handler-level tests for the Telegram diagnostic flow.

These tests use aiogram's real FSMContext/MemoryStorage but fake Telegram messages,
so they exercise our handlers without contacting Telegram.
"""
import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

aiogram = pytest.importorskip("aiogram")

import bot as bot_module
from bot import (
    DiagnosticForm,
    cmd_cancel,
    cmd_info,
    cmd_delete_me,
    confirm_delete_me,
    AccountActions,
    PrivacyActions,
    cmd_start,
    cmd_accept_privacy,
    cmd_accept_privacy_command,
    cmd_revoke_privacy,
    confirm_privacy_revoke,
    p_budget,
    p_debt,
    p_discretionary,
    p_essential,
    p_impulse,
    p_income,
    p_overdue,
    p_savings,
    p_stability,
    p_tracking,
    parse_income_stability,
    parse_yes_no,
    start_diag,
)
from storage import StorageError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey
from models import UserAnswers


class FakeMessage:
    def __init__(self, text="", user_id=101, message_id=None):
        self.text = text
        self.message_id = message_id
        self.from_user = SimpleNamespace(id=user_id)
        self.answers = []

    async def answer(self, text, **kwargs):
        self.answers.append((text, kwargs))


def make_state(user_id=101):
    storage = MemoryStorage()
    key = StorageKey(bot_id=1, chat_id=user_id, user_id=user_id)
    return FSMContext(storage=storage, key=key)


def run(coro):
    return asyncio.run(coro)


def _patch_diagnostic_uow(
    monkeypatch, *, progress=None, read_error=None, save_error=None,
    delete_error=None, saved=None, deleted=None, reads=None, raw_record=None,
):
    """Provide the current consent-fenced USER_DATA boundary to handler tests."""
    record = raw_record
    if record is None and progress is not None:
        record = SimpleNamespace(
            answers_json=bot_module.serialize_progress_payload(
                progress, progress.current_step, getattr(progress, "last_message_id", None)
            ),
            current_step=progress.current_step,
        )

    class FakeDiagnosticProgress:
        def get_progress_record(self, *, user_id, privacy_version):
            assert privacy_version == bot_module.PRIVACY_NOTICE_VERSION
            if reads is not None:
                reads.append(user_id)
            if read_error is not None:
                if isinstance(read_error, BaseException):
                    raise read_error
                read_error(user_id)
            return record

        def save_progress_record(
            self, *, user_id, answers_json, current_step, privacy_version
        ):
            assert privacy_version == bot_module.PRIVACY_NOTICE_VERSION
            if save_error is not None:
                if isinstance(save_error, BaseException):
                    raise save_error
                save_error(user_id, answers_json, current_step, privacy_version)
            answers = bot_module.deserialize_progress_record(
                user_id, answers_json, current_step
            )
            if saved is not None:
                saved.append((answers, current_step, answers.last_message_id))
            return True

        def delete_progress_record(self, *, user_id):
            if delete_error is not None:
                if isinstance(delete_error, BaseException):
                    raise delete_error
                delete_error(user_id)
            if deleted is not None:
                deleted.append(user_id)
            return True

    class FakeFence:
        def lock_authorization_fence(self, user_id):
            return None

    class FakeUnitOfWork:
        def __enter__(self):
            self.authorization_fence = FakeFence()
            self.diagnostic_progress = FakeDiagnosticProgress()
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

    class FakeManager:
        def user_data_unit_of_work(self):
            return FakeUnitOfWork()

    manager = FakeManager()
    monkeypatch.setattr(
        bot_module, "_user_data_transaction_manager", lambda: manager
    )
    return manager


def _patch_diagnostic_result_delivery(monkeypatch):
    """Keep handler tests independent from consent and snapshot storage reads."""
    monkeypatch.setattr(
        bot_module, "get_financial_snapshots_with_consent",
        lambda user_id, limit: [],
    )
    monkeypatch.setattr(
        bot_module, "authorize_sensitive_data_delivery", lambda user_id: True
    )


@pytest.fixture(autouse=True)
def assume_existing_test_users_have_accepted_privacy_notice(monkeypatch):
    # Existing diagnostic-flow tests model users who already completed the consent step.
    monkeypatch.setattr(bot_module, "has_privacy_consent", lambda user_id: True)


def test_diagnostic_is_blocked_without_privacy_consent(monkeypatch):
    progress_reads = []
    monkeypatch.setattr(bot_module, "has_privacy_consent", lambda user_id: False)
    def forbidden_progress_read():
        progress_reads.append("progress_storage_accessed")
        raise AssertionError("progress storage must not be accessed without privacy consent")

    monkeypatch.setattr(
        bot_module, "_user_data_transaction_manager", forbidden_progress_read
    )

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.income)
        msg = FakeMessage("Начать диагностику")
        await start_diag(msg, state)

        assert await state.get_state() is None
        response = msg.answers[-1][0].lower()
        assert "/privacy" in response
        assert "согласие" in response
        assert "финансовые ответы не собираются" in response
        assert progress_reads == []

    run(scenario())


def test_active_diagnostic_stops_if_privacy_consent_is_missing(monkeypatch):
    persisted = []
    monkeypatch.setattr(bot_module, "has_privacy_consent", lambda user_id: False)
    async def record_persist_attempt(*args, **kwargs):
        persisted.append(args)

    monkeypatch.setattr(bot_module, "persist_progress", record_persist_attempt)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.income)
        await p_income(FakeMessage("100000"), state)

        assert await state.get_state() is None
        assert persisted == []

    run(scenario())


def test_active_diagnostic_fails_closed_if_consent_storage_is_unavailable(monkeypatch):
    def fail_lookup(user_id):
        raise RuntimeError("storage unavailable")

    monkeypatch.setattr(bot_module, "has_privacy_consent", fail_lookup)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.income)
        msg = FakeMessage("100000")
        await p_income(msg, state)

        assert await state.get_state() is None
        assert "не обработан" in msg.answers[-1][0].lower()

    run(scenario())


def test_start_does_not_request_consent_again_when_current_consent_exists(monkeypatch):
    monkeypatch.setattr(bot_module, "has_privacy_consent", lambda user_id: True)

    async def scenario():
        msg = FakeMessage("/start", user_id=404)
        await cmd_start(msg, make_state(user_id=404))

        assert len(msg.answers) == 1
        assert "согласие" in msg.answers[0][0].lower()
        keyboard = msg.answers[0][1]["reply_markup"]
        assert keyboard.keyboard[0][0].text == "Начать диагностику"

    run(scenario())


def test_start_shows_separate_consent_button_and_button_records_consent(monkeypatch):
    accepted = []
    monkeypatch.setattr(
        bot_module, "accept_privacy_consent", lambda user_id: accepted.append(user_id)
    )
    monkeypatch.setattr(bot_module, "has_privacy_consent", lambda user_id: False)

    async def scenario():
        state = make_state(user_id=303)
        msg = FakeMessage("/start", user_id=303)
        await cmd_start(msg, state)

        assert len(msg.answers) == 3
        assert "УВЕДОМЛЕНИЕ О ДАННЫХ" in msg.answers[1][0]
        assert bot_module.PRIVACY_NOTICE_VERSION in msg.answers[1][0]
        assert "остатки задолженности" in msg.answers[1][0]
        assert "не записывается" in msg.answers[1][0]
        assert "черновик диалога" in msg.answers[1][0]
        assert bot_module.PRIVACY_NOTICE_VERSION in msg.answers[1][0]
        assert "сумма финансовой цели" in msg.answers[1][0]
        assert "ежемесячный взнос" in msg.answers[1][0]
        assert "ввод расходов и расчёты долгов и накоплений" in msg.answers[1][0]
        assert "не более 30 дней" in msg.answers[1][0] and "/expenses_delete" in msg.answers[1][0]
        keyboard = msg.answers[2][1]["reply_markup"]
        assert keyboard.keyboard[0][0].text == "Даю согласие на обработку данных"
        assert accepted == []

        accepted_msg = FakeMessage("Даю согласие на обработку данных", user_id=303)
        await bot_module.cmd_accept_privacy(accepted_msg)
        assert accepted == [303]
        next_keyboard = accepted_msg.answers[-1][1]["reply_markup"]
        assert next_keyboard.keyboard[0][0].text == "Начать диагностику"

    run(scenario())


def test_accept_privacy_command_shows_notice_but_does_not_record_consent(monkeypatch):
    accepted = []
    monkeypatch.setattr(
        bot_module, "accept_privacy_consent", lambda user_id: accepted.append(user_id)
    )

    async def scenario():
        msg = FakeMessage("/accept_privacy", user_id=505)
        await cmd_accept_privacy_command(msg)

        assert len(msg.answers) == 2
        assert "УВЕДОМЛЕНИЕ О ДАННЫХ" in msg.answers[0][0]
        assert "сама по себе согласием не является" in msg.answers[1][0]
        keyboard = msg.answers[1][1]["reply_markup"]
        assert keyboard.keyboard[0][0].text == "Даю согласие на обработку данных"
        assert accepted == []

    run(scenario())


def test_accept_privacy_storage_failure_does_not_claim_consent(monkeypatch):
    def fail_accept(user_id):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(bot_module, "accept_privacy_consent", fail_accept)

    async def scenario():
        msg = FakeMessage("Даю согласие на обработку данных", user_id=606)
        await cmd_accept_privacy(msg)

        response = msg.answers[-1][0].lower()
        assert "не удалось сохранить согласие" in response
        assert "согласие не подтверждено" in response
        assert len(msg.answers) == 1
        assert "Начать диагностику" not in str(msg.answers[-1][1])

    run(scenario())


def test_accept_privacy_records_explicit_consent(monkeypatch):
    accepted = []
    monkeypatch.setattr(
        bot_module, "accept_privacy_consent", lambda user_id: accepted.append(user_id)
    )

    async def scenario():
        msg = FakeMessage("Даю согласие на обработку данных", user_id=202)
        await cmd_accept_privacy(msg)
        assert accepted == [202]
        assert "сохранено" in msg.answers[-1][0].lower()

    run(scenario())


def test_privacy_withdrawal_requires_confirmation_and_clears_state(monkeypatch):
    revoked = []
    monkeypatch.setattr(
        bot_module, "revoke_privacy_consent", lambda user_id: revoked.append(user_id)
    )

    async def scenario():
        state = make_state()
        await cmd_revoke_privacy(FakeMessage("/revoke_privacy"), state)
        assert await state.get_state() == PrivacyActions.revoke_confirmation.state
        assert revoked == []

        await confirm_privacy_revoke(FakeMessage("ОТМЕНА"), state)
        assert await state.get_state() is None
        assert revoked == []

        await cmd_revoke_privacy(FakeMessage("/revoke_privacy"), state)
        await confirm_privacy_revoke(FakeMessage("ОТКАЗ"), state)
        assert await state.get_state() is None
        assert revoked == [101]

    run(scenario())


def test_full_ten_question_flow_saves_profile_and_clears_progress(monkeypatch):
    saved_progress = []
    completed_users = []
    _patch_diagnostic_uow(monkeypatch, saved=saved_progress)
    # This handler test covers orchestration, not the commercial subscription database.
    monkeypatch.setattr(bot_module, "get_subscription", lambda user_id: None)
    monkeypatch.setattr(bot_module, "finalize_diagnostic", lambda *args, **kwargs: completed_users.append(args[0]) or True)
    _patch_diagnostic_result_delivery(monkeypatch)

    async def scenario():
        state = make_state()
        msg = FakeMessage("Начать диагностику")
        await start_diag(msg, state)
        assert await state.get_state() == DiagnosticForm.income.state
        assert "Вопрос 1/10" in msg.answers[-1][0]

        numeric_handlers = [
            (p_income, "100000.50", DiagnosticForm.essential),
            (p_essential, "30000", DiagnosticForm.discretionary),
            (p_discretionary, "10000", DiagnosticForm.debt),
            (p_debt, "15000", DiagnosticForm.savings),
            (p_savings, "50000", DiagnosticForm.overdue),
        ]
        for handler, value, expected_state in numeric_handlers:
            await handler(FakeMessage(value), state)
            assert await state.get_state() == expected_state.state

        binary_handlers = [
            (p_overdue, "Нет", DiagnosticForm.tracking),
            (p_tracking, "Да", DiagnosticForm.budget),
            (p_budget, "Да", DiagnosticForm.impulse),
            (p_impulse, "Нет", DiagnosticForm.stability),
        ]
        for handler, value, expected_state in binary_handlers:
            await handler(FakeMessage(value), state)
            assert await state.get_state() == expected_state.state

        final_message = FakeMessage("Нестабильный")
        await p_stability(final_message, state)
        assert await state.get_state() is None
        assert len(completed_users) == 1
        profile = completed_users[0]
        assert profile.income == 100000.50
        assert profile.essential_expenses == 30000
        assert profile.discretionary_expenses == 10000
        assert profile.debt_payment == 15000
        assert profile.savings == 50000
        assert profile.income_stability == "нестабильный"
        assert "ПЛАН ДЕЙСТВИЙ:" in final_message.answers[0][0]
        assert "ВЫЯВЛЕННЫЕ ПРОБЛЕМЫ И СИГНАЛЫ:" in final_message.answers[0][0]
        assert "Приоритет — срочность отдельной проблемы" in final_message.answers[0][0]
        assert "Нестабильный доход" in final_message.answers[0][0]
        assert "Основание: Доход нестабилен" in final_message.answers[0][0]
        assert "средний приоритет" in final_message.answers[0][0]
        assert "Уровень риска: низкий" in final_message.answers[0][0]
        assert "Долговая нагрузка: 15%" in final_message.answers[0][0]
        assert "15%%" not in final_message.answers[0][0]
        assert "1. Планировать расходы исходя из консервативной оценки дохода" in final_message.answers[0][0]
        assert len(saved_progress) == 10
        assert len(final_message.answers) == 2

    run(scenario())


def test_invalid_numeric_answer_does_not_advance_or_save(monkeypatch):
    saved = []
    _patch_diagnostic_uow(monkeypatch, saved=saved)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.income)
        await state.update_data(user_answers=UserAnswers(user_id=101))
        msg = FakeMessage("сто тысяч")
        await p_income(msg, state)
        assert await state.get_state() == DiagnosticForm.income.state
        assert "конечное число" in msg.answers[-1][0]
        assert saved == []

    run(scenario())


@pytest.mark.parametrize("invalid_amount", ["1,001", "1.0001", "50 00,50"])
def test_sub_kopeck_or_malformed_amount_does_not_advance_or_save(
    invalid_amount, monkeypatch
):
    saved = []
    _patch_diagnostic_uow(monkeypatch, saved=saved)

    async def scenario():
        state = make_state()
        original = UserAnswers(user_id=101)
        await state.set_state(DiagnosticForm.income)
        await state.update_data(user_answers=original)
        msg = FakeMessage(invalid_amount)

        await p_income(msg, state)

        assert await state.get_state() == DiagnosticForm.income.state
        assert "конечное число" in msg.answers[-1][0]
        assert saved == []
        assert (await state.get_data())["user_answers"] == original

    run(scenario())


def test_start_resumes_saved_progress(monkeypatch):
    progress = UserAnswers(user_id=101, income=75000, current_step="discretionary")
    _patch_diagnostic_uow(monkeypatch, progress=progress)

    async def scenario():
        state = make_state()
        # A restarted process has no in-memory FSM state; SQLite is the source of progress.
        msg = FakeMessage("Начать диагностику")
        await start_diag(msg, state)
        assert await state.get_state() == DiagnosticForm.discretionary.state
        assert "Продолжим диагностику" in msg.answers[-1][0]
        data = await state.get_data()
        assert data["user_answers"] == progress

    run(scenario())


def test_cancel_clears_only_unfinished_progress(monkeypatch):
    deleted = []
    _patch_diagnostic_uow(monkeypatch, deleted=deleted)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.debt)
        msg = FakeMessage("/cancel")
        await cmd_cancel(msg, state)
        assert await state.get_state() is None
        assert deleted == [101]
        assert "отменена" in msg.answers[-1][0]

    run(scenario())


@pytest.mark.parametrize(
    ("handler", "state_name"),
    [
        (p_overdue, DiagnosticForm.overdue),
        (p_tracking, DiagnosticForm.tracking),
        (p_budget, DiagnosticForm.budget),
        (p_impulse, DiagnosticForm.impulse),
    ],
)
def test_invalid_binary_answer_does_not_advance_or_save(
    handler, state_name, monkeypatch
):
    saved = []
    _patch_diagnostic_uow(monkeypatch, saved=saved)

    async def scenario():
        state = make_state()
        await state.set_state(state_name)
        answers = UserAnswers(user_id=101)
        await state.update_data(user_answers=answers)
        msg = FakeMessage("maybe")
        await handler(msg, state)
        assert await state.get_state() == state_name.state
        assert "Ответь Да или Нет" in msg.answers[-1][0]
        assert saved == []
        assert await state.get_data() == {"user_answers": answers}

    run(scenario())


def test_invalid_stability_answer_does_not_complete_profile(monkeypatch):
    completed_users = []
    monkeypatch.setattr(bot_module, "finalize_diagnostic", lambda *args, **kwargs: completed_users.append(args[0]) or True)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.stability)
        answers = UserAnswers(user_id=101)
        await state.update_data(user_answers=answers)
        msg = FakeMessage("Иногда")
        await p_stability(msg, state)
        assert await state.get_state() == DiagnosticForm.stability.state
        assert "Ответь Стабильный или Нестабильный" in msg.answers[-1][0]
        assert completed_users == []

    run(scenario())


def test_start_command_clears_memory_state_but_preserves_saved_progress(monkeypatch):
    deleted = []
    _patch_diagnostic_uow(monkeypatch, deleted=deleted)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.savings)
        msg = FakeMessage("/start")
        await cmd_start(msg, state)
        assert await state.get_state() is None
        assert "С возвращением!" in msg.answers[-1][0]
        assert deleted == []

    run(scenario())


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("да", True), (" ДА ", True), ("Нет", False), (" нет ", False)],
)
def test_parse_yes_no_is_case_and_whitespace_insensitive(raw, expected):
    assert parse_yes_no(raw) is expected


def test_parse_yes_no_rejects_other_values():
    assert parse_yes_no("maybe") is None
    assert parse_yes_no(None) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("стабильный", "стабильный"),
        (" СТАБИЛЬНЫЙ ", "стабильный"),
        ("нестабильный", "нестабильный"),
        (" НЕСТАБИЛЬНЫЙ ", "нестабильный"),
    ],
)
def test_parse_income_stability_normalizes_case_and_whitespace(raw, expected):
    assert parse_income_stability(raw) == expected


def test_parse_income_stability_rejects_other_values():
    assert parse_income_stability("иногда") is None
    assert parse_income_stability(None) is None


@pytest.mark.parametrize(
    ("handler", "state_name", "field"),
    [
        (p_overdue, DiagnosticForm.overdue, "has_overdue"),
        (p_tracking, DiagnosticForm.tracking, "tracks_expenses"),
        (p_budget, DiagnosticForm.budget, "has_budget"),
        (p_impulse, DiagnosticForm.impulse, "impulse_spending"),
    ],
)
def test_binary_handlers_accept_lowercase_and_surrounding_spaces(
    handler, state_name, field, monkeypatch
):
    saved = []
    _patch_diagnostic_uow(monkeypatch, saved=saved)

    async def scenario():
        state = make_state()
        answers = UserAnswers(user_id=101)
        await state.set_state(state_name)
        await state.update_data(user_answers=answers)
        await handler(FakeMessage("  дА  "), state)
        updated = (await state.get_data())["user_answers"]
        assert getattr(updated, field) is True
        assert getattr(answers, field) is False
        assert await state.get_state() != state_name.state
        assert saved

    run(scenario())


def test_stability_handler_accepts_lowercase_and_surrounding_spaces(monkeypatch):
    completed_users = []
    # Keep this handler test independent from the commercial subscription database.
    monkeypatch.setattr(bot_module, "get_subscription", lambda user_id: None)
    monkeypatch.setattr(bot_module, "finalize_diagnostic", lambda *args, **kwargs: completed_users.append(args[0]) or True)
    _patch_diagnostic_result_delivery(monkeypatch)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.stability)
        await state.update_data(user_answers=UserAnswers(user_id=101))
        await p_stability(FakeMessage("  НЕСТАБИЛЬНЫЙ  "), state)
        assert completed_users[0].income_stability == "нестабильный"
        assert await state.get_state() is None

    run(scenario())


@pytest.mark.parametrize(
    ("handler", "initial_state", "next_state", "answer_text"),
    [
        (p_income, DiagnosticForm.income, DiagnosticForm.essential, "50000"),
        (p_overdue, DiagnosticForm.overdue, DiagnosticForm.tracking, "Нет"),
    ],
)
def test_state_advances_before_telegram_prompt_is_sent(
    handler, initial_state, next_state, answer_text, monkeypatch
):
    _patch_diagnostic_uow(monkeypatch)

    class FailingMessage(FakeMessage):
        async def answer(self, text, **kwargs):
            raise RuntimeError("simulated Telegram send failure")

    async def scenario():
        state = make_state()
        await state.set_state(initial_state)
        await state.update_data(user_answers=UserAnswers(user_id=101))
        with pytest.raises(RuntimeError, match="simulated Telegram send failure"):
            await handler(FailingMessage(answer_text), state)
        assert await state.get_state() == next_state.state

    run(scenario())


def test_start_does_not_enter_questionnaire_when_postgres_initial_save_fails(monkeypatch):
    def fail_save(*args):
        raise StorageError("PostgreSQL operation failed")

    _patch_diagnostic_uow(monkeypatch, save_error=fail_save)

    async def scenario():
        state = make_state()
        msg = FakeMessage("Начать диагностику")
        await start_diag(msg, state)

        assert await state.get_state() is None
        assert "не удалось безопасно сохранить ответ" in msg.answers[-1][0].lower()
        assert await state.get_data() == {}

    run(scenario())


def test_start_does_not_overwrite_progress_when_storage_read_fails(monkeypatch):
    attempted_saves = []

    def fail_read(user_id):
        raise StorageError("PostgreSQL operation failed")

    _patch_diagnostic_uow(
        monkeypatch, read_error=fail_read, saved=attempted_saves
    )

    async def scenario():
        state = make_state()
        msg = FakeMessage("Начать диагностику")
        await start_diag(msg, state)

        assert await state.get_state() is None
        assert "сохранённые ответы не удалены" in msg.answers[-1][0].lower()
        assert attempted_saves == []

    run(scenario())


def test_corrupt_saved_progress_is_reported_without_automatic_deletion(monkeypatch):
    deleted = []
    _patch_diagnostic_uow(
        monkeypatch, raw_record=SimpleNamespace(
            answers_json='{"invalid":', current_step="income"
        ), deleted=deleted,
    )

    async def scenario():
        state = make_state()
        msg = FakeMessage("Начать диагностику")
        await start_diag(msg, state)
        assert "не удалось безопасно восстановить" in msg.answers[-1][0].lower()
        assert " /cancel" in msg.answers[-1][0]
        assert await state.get_state() is None
        assert deleted == []

    run(scenario())


def test_impulse_handler_sets_next_state_before_sending_prompt(monkeypatch):
    _patch_diagnostic_uow(monkeypatch)

    class FailingMessage(FakeMessage):
        async def answer(self, text, **kwargs):
            raise RuntimeError("simulated Telegram send failure")

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.impulse)
        await state.update_data(user_answers=UserAnswers(user_id=101))
        with pytest.raises(RuntimeError, match="simulated Telegram send failure"):
            await p_impulse(FailingMessage("Нет"), state)
        assert await state.get_state() == DiagnosticForm.stability.state

    run(scenario())




def test_unknown_saved_step_is_rejected_without_overwriting_progress(monkeypatch):
    progress = UserAnswers(user_id=101, income=75_000, current_step="unknown-step")
    deleted = []
    _patch_diagnostic_uow(monkeypatch, progress=progress, deleted=deleted)

    async def scenario():
        state = make_state()
        msg = FakeMessage("Начать диагностику")
        await start_diag(msg, state)

        assert await state.get_state() is None
        assert "не удалось безопасно восстановить" in msg.answers[-1][0].lower()
        assert " /cancel" in msg.answers[-1][0]
        assert deleted == []

    run(scenario())


def test_duplicate_telegram_message_is_ignored_after_question_advanced(monkeypatch):
    persisted = []
    _patch_diagnostic_uow(monkeypatch, saved=persisted)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.essential)
        answers = UserAnswers(user_id=101, income=70_000)
        answers.last_message_id = 777
        await state.update_data(user_answers=answers)
        msg = FakeMessage("20000", message_id=777)

        await p_essential(msg, state)

        assert await state.get_state() == DiagnosticForm.essential.state
        assert persisted == []
        assert "уже был принят" in msg.answers[-1][0].lower()
        assert (await state.get_data())["user_answers"].essential_expenses_kopecks == 0

    run(scenario())


def test_duplicate_telegram_message_is_ignored_after_diagnostic_resume(monkeypatch):
    persisted = []
    progress = UserAnswers(user_id=101, income=70_000, current_step="essential")
    progress.last_message_id = 777
    _patch_diagnostic_uow(monkeypatch, progress=progress, saved=persisted)

    async def scenario():
        state = make_state()
        start_msg = FakeMessage("Начать диагностику", message_id=900)
        await start_diag(start_msg, state)
        assert await state.get_state() == DiagnosticForm.essential.state

        duplicate = FakeMessage("20000", message_id=777)
        await p_essential(duplicate, state)

        assert await state.get_state() == DiagnosticForm.essential.state
        assert persisted == []
        assert "уже был принят" in duplicate.answers[-1][0].lower()

    run(scenario())


def test_same_answer_text_with_new_telegram_message_id_is_processed(monkeypatch):
    persisted = []
    _patch_diagnostic_uow(monkeypatch, saved=persisted)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.essential)
        answers = UserAnswers(user_id=101, income=70_000)
        answers.last_message_id = 777
        await state.update_data(user_answers=answers)
        msg = FakeMessage("20000", message_id=778)

        await p_essential(msg, state)

        assert await state.get_state() == DiagnosticForm.discretionary.state
        assert len(persisted) == 1
        assert persisted[0][2] == 778
        assert (await state.get_data())["user_answers"].essential_expenses_kopecks == 2_000_000

    run(scenario())


def test_repeated_start_button_does_not_restart_active_diagnostic(monkeypatch):
    progress_reads = []
    _patch_diagnostic_uow(monkeypatch, reads=progress_reads)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.debt)
        await state.update_data(user_answers=UserAnswers(user_id=101, income=70_000))
        msg = FakeMessage("Начать диагностику")
        await start_diag(msg, state)

        assert await state.get_state() == DiagnosticForm.debt.state
        assert "уже идёт" in msg.answers[-1][0].lower()
        assert progress_reads == []
        data = await state.get_data()
        assert data["user_answers"].income == 70_000

    run(scenario())



def test_database_save_failure_does_not_advance_numeric_question(monkeypatch):
    def fail_save(*args):
        raise sqlite3.OperationalError("database is locked")

    _patch_diagnostic_uow(monkeypatch, save_error=fail_save)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.income)
        original = UserAnswers(user_id=101)
        await state.update_data(user_answers=original)
        msg = FakeMessage("50000")
        await p_income(msg, state)

        assert await state.get_state() == DiagnosticForm.income.state
        assert "не удалось безопасно сохранить ответ" in msg.answers[-1][0].lower()
        data = await state.get_data()
        assert data["user_answers"].income == 0

    run(scenario())


@pytest.mark.parametrize(
    ("handler", "initial_state", "answer_text"),
    [
        (p_income, DiagnosticForm.income, "50000"),
        (p_essential, DiagnosticForm.essential, "20000"),
        (p_discretionary, DiagnosticForm.discretionary, "5000"),
        (p_debt, DiagnosticForm.debt, "10000"),
        (p_savings, DiagnosticForm.savings, "30000"),
        (p_overdue, DiagnosticForm.overdue, "Нет"),
        (p_tracking, DiagnosticForm.tracking, "Да"),
        (p_budget, DiagnosticForm.budget, "Да"),
        (p_impulse, DiagnosticForm.impulse, "Нет"),
    ],
)
def test_database_save_failure_preserves_every_question_and_fsm_answers(
    monkeypatch, handler, initial_state, answer_text
):
    def fail_save(*args):
        raise sqlite3.OperationalError("database is locked")

    _patch_diagnostic_uow(monkeypatch, save_error=fail_save)

    async def scenario():
        state = make_state()
        original = UserAnswers(user_id=101, income=50_000, savings=10_000)
        await state.set_state(initial_state)
        await state.update_data(user_answers=original)
        msg = FakeMessage(answer_text)

        await handler(msg, state)

        assert await state.get_state() == initial_state.state
        assert "не удалось безопасно сохранить ответ" in msg.answers[-1][0].lower()
        data = await state.get_data()
        assert data["user_answers"] == original

    run(scenario())


@pytest.mark.parametrize(
    ("handler", "initial_state", "answer_text"),
    [
        (p_income, DiagnosticForm.income, "50000"),
        (p_essential, DiagnosticForm.essential, "20000"),
        (p_discretionary, DiagnosticForm.discretionary, "5000"),
        (p_debt, DiagnosticForm.debt, "10000"),
        (p_savings, DiagnosticForm.savings, "30000"),
        (p_overdue, DiagnosticForm.overdue, "Нет"),
        (p_tracking, DiagnosticForm.tracking, "Да"),
        (p_budget, DiagnosticForm.budget, "Да"),
        (p_impulse, DiagnosticForm.impulse, "Нет"),
    ],
)
def test_postgres_storage_error_keeps_question_and_answers_unchanged(
    monkeypatch, handler, initial_state, answer_text
):
    def fail_save(*args):
        raise StorageError("PostgreSQL operation failed")

    _patch_diagnostic_uow(monkeypatch, save_error=fail_save)

    async def scenario():
        state = make_state()
        original = UserAnswers(user_id=101, income=50_000, savings=10_000)
        await state.set_state(initial_state)
        await state.update_data(user_answers=original)
        msg = FakeMessage(answer_text)

        await handler(msg, state)

        assert await state.get_state() == initial_state.state
        assert "не удалось безопасно сохранить ответ" in msg.answers[-1][0].lower()
        assert (await state.get_data())["user_answers"] == original

    run(scenario())


def test_database_completion_failure_keeps_final_question_active(monkeypatch):
    def fail_complete(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(bot_module, "finalize_diagnostic", fail_complete)

    async def scenario():
        state = make_state()
        answers = UserAnswers(user_id=101, income=50_000)
        await state.set_state(DiagnosticForm.stability)
        await state.update_data(user_answers=answers)
        msg = FakeMessage("Нестабильный")
        await p_stability(msg, state)

        assert await state.get_state() == DiagnosticForm.stability.state
        assert "ошибки базы данных" in msg.answers[-1][0].lower()
        assert "РЕЗУЛЬТАТ ДИАГНОСТИКИ" not in msg.answers[-1][0]

    run(scenario())



def test_postgres_finalization_failure_keeps_final_question_active(monkeypatch):
    def fail_complete(*args, **kwargs):
        raise StorageError("PostgreSQL operation failed")

    monkeypatch.setattr(bot_module, "finalize_diagnostic", fail_complete)

    async def scenario():
        state = make_state()
        answers = UserAnswers(user_id=101, income=50_000)
        await state.set_state(DiagnosticForm.stability)
        await state.update_data(user_answers=answers)
        msg = FakeMessage("Нестабильный", message_id=880)

        await p_stability(msg, state)

        assert await state.get_state() == DiagnosticForm.stability.state
        assert "ошибки базы данных" in msg.answers[-1][0].lower()
        assert "РЕЗУЛЬТАТ ДИАГНОСТИКИ" not in msg.answers[-1][0]

    run(scenario())


def test_final_result_delivery_retry_does_not_duplicate_finalization(monkeypatch):
    finalizations = []
    result = SimpleNamespace(
        plan=["Проверь расходы"],
        findings=[],
        reserve_months=None,
        debt_ratio=None,
        balance_kopecks=0,
        level="high",
        summary="Проверь финансовую ситуацию.",
    )
    monkeypatch.setattr(bot_module, "diagnose", lambda answers: result)
    monkeypatch.setattr(bot_module, "get_subscription", lambda user_id: None)
    def finalize_once(*args, **kwargs):
        finalizations.append(args[0])
        return len(finalizations) == 1

    monkeypatch.setattr(bot_module, "finalize_diagnostic", finalize_once)
    _patch_diagnostic_result_delivery(monkeypatch)

    class FailFirstDelivery(FakeMessage):
        def __init__(self, text, message_id):
            super().__init__(text, message_id=message_id)
            self.delivery_attempts = 0

        async def answer(self, text, **kwargs):
            self.delivery_attempts += 1
            if self.delivery_attempts == 1:
                raise RuntimeError("simulated Telegram send failure")
            self.answers.append((text, kwargs))

    async def scenario():
        state = make_state()
        answers = UserAnswers(user_id=101, income=50_000)
        await state.set_state(DiagnosticForm.stability)
        await state.update_data(user_answers=answers)
        msg = FailFirstDelivery("Нестабильный", message_id=880)

        with pytest.raises(RuntimeError, match="send failure"):
            await p_stability(msg, state)

        assert await state.get_state() == DiagnosticForm.stability.state
        assert len(finalizations) == 1

        await p_stability(msg, state)

        assert len(finalizations) == 2
        assert await state.get_state() is None
        assert len(msg.answers) == 2
        assert "РЕЗУЛЬТАТ ДИАГНОСТИКИ" in msg.answers[0][0]

    run(scenario())


def test_calculation_failure_does_not_save_or_clear_previous_profile(monkeypatch):
    completed = []
    monkeypatch.setattr(
        bot_module, "diagnose",
        lambda answers: (_ for _ in ()).throw(ValueError("invalid financial profile")),
    )
    monkeypatch.setattr(
        bot_module, "finalize_diagnostic", lambda *args, **kwargs: completed.append(args[0]) or True
    )

    async def scenario():
        state = make_state()
        original = UserAnswers(user_id=101, income=50_000)
        await state.set_state(DiagnosticForm.stability)
        await state.update_data(user_answers=original)
        msg = FakeMessage("Нестабильный")
        await p_stability(msg, state)

        assert await state.get_state() == DiagnosticForm.stability.state
        assert completed == []
        assert original.income_stability == "stable"
        assert "предыдущий профиль не изменён" in msg.answers[-1][0].lower()

    run(scenario())



def test_zero_income_report_does_not_show_fake_debt_percentage(monkeypatch):
    completed = []
    monkeypatch.setattr(bot_module, "get_subscription", lambda user_id: None)
    monkeypatch.setattr(bot_module, "finalize_diagnostic", lambda *args, **kwargs: completed.append(args[0]) or True)
    _patch_diagnostic_result_delivery(monkeypatch)

    async def scenario():
        state = make_state()
        answers = UserAnswers(user_id=101, income=0, debt_payment=10_000)
        await state.set_state(DiagnosticForm.stability)
        await state.update_data(user_answers=answers)
        msg = FakeMessage("Нестабильный")

        await p_stability(msg, state)

        report = msg.answers[0][0]
        assert "Уровень риска: высокий" in report
        assert "Долговая нагрузка: не рассчитывается (доход равен нулю)" in report
        assert "Долговая нагрузка: 100%" not in report
        assert completed[0].income == 0
        assert completed[0].debt_payment == 10_000

    run(scenario())



def test_privacy_revoke_storage_failure_keeps_confirmation_and_does_not_claim_success(monkeypatch):
    def fail_revoke(user_id):
        raise StorageError("PostgreSQL operation failed")

    monkeypatch.setattr(bot_module, "revoke_privacy_consent", fail_revoke)

    async def scenario():
        state = make_state()
        await cmd_revoke_privacy(FakeMessage("/revoke_privacy"), state)
        msg = FakeMessage("ОТКАЗ")
        await confirm_privacy_revoke(msg, state)

        assert await state.get_state() == PrivacyActions.revoke_confirmation.state
        response = msg.answers[-1][0].lower()
        assert "не удалось завершить отзыв согласия" in response
        assert "состояние данных не подтверждено" in response
        assert "согласие отозвано" not in response

    run(scenario())


def test_delete_me_requires_confirmation_and_deletes_user_records(monkeypatch):
    deleted = []
    monkeypatch.setattr(bot_module, "begin_account_close", lambda user_id: None)
    monkeypatch.setattr(bot_module, "get_account_close_subscription_state", lambda user_id: None)
    monkeypatch.setattr(
        bot_module, "finalize_account_close",
        lambda user_id, receipt: deleted.append(user_id),
    )

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.debt)
        await state.update_data(user_answers=UserAnswers(user_id=101, income=70000))
        prompt = FakeMessage("/delete_me")
        await cmd_delete_me(prompt, state)

        assert await state.get_state() == AccountActions.delete_confirmation.state
        assert deleted == []
        assert "УДАЛИТЬ" in prompt.answers[-1][0]

        invalid = FakeMessage("да")
        await confirm_delete_me(invalid, state)
        assert deleted == []
        assert await state.get_state() == AccountActions.delete_confirmation.state

        confirm = FakeMessage("УДАЛИТЬ")
        await confirm_delete_me(confirm, state)
        assert deleted == [101]
        assert await state.get_state() is None
        assert "удалены" in confirm.answers[-1][0].lower()

    run(scenario())


def test_delete_me_cancel_preserves_records(monkeypatch):
    deleted = []

    async def scenario():
        state = make_state()
        await cmd_delete_me(FakeMessage("/delete_me"), state)
        msg = FakeMessage("ОТМЕНА")
        await confirm_delete_me(msg, state)

        assert deleted == []
        assert await state.get_state() is None
        assert "отменено" in msg.answers[-1][0].lower()

    run(scenario())


def test_delete_me_storage_failure_does_not_claim_success(monkeypatch):
    def fail_finalize(user_id, receipt):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(bot_module, "begin_account_close", lambda user_id: None)
    monkeypatch.setattr(bot_module, "get_account_close_subscription_state", lambda user_id: None)
    monkeypatch.setattr(bot_module, "finalize_account_close", fail_finalize)

    async def scenario():
        state = make_state()
        await cmd_delete_me(FakeMessage("/delete_me"), state)
        msg = FakeMessage("УДАЛИТЬ")
        await confirm_delete_me(msg, state)

        assert await state.get_state() == AccountActions.delete_confirmation.state
        response = msg.answers[-1][0].lower()
        assert "удаление пока не завершено" in response
        assert "данные сохранены" in response
        assert "аккаунт может оставаться заблокированным" in response
        assert "удалены" not in response

    run(scenario())


def test_cancel_handles_postgres_storage_error_without_clearing_fsm(monkeypatch):
    def fail_delete(user_id):
        raise StorageError("PostgreSQL operation failed")

    _patch_diagnostic_uow(monkeypatch, delete_error=fail_delete)

    async def scenario():
        state = make_state()
        await state.set_state(DiagnosticForm.debt)
        await state.update_data(user_answers=UserAnswers(user_id=101, income=70000))
        msg = FakeMessage("/cancel")
        await cmd_cancel(msg, state)

        assert await state.get_state() == DiagnosticForm.debt.state
        assert (await state.get_data())["user_answers"].income == 70000
        response = msg.answers[-1][0]
        assert "Не удалось отменить диагностику" in response
        assert "Сохранённый прогресс не подтверждён как удалённый" in response

    run(scenario())


@pytest.mark.parametrize(
    "pending_state",
    [AccountActions.delete_confirmation, PrivacyActions.revoke_confirmation],
)
def test_cancel_of_account_action_does_not_delete_diagnostic_progress(
    pending_state, monkeypatch
):
    deleted = []
    _patch_diagnostic_uow(monkeypatch, deleted=deleted)

    async def scenario():
        state = make_state()
        await state.set_state(pending_state)
        await state.update_data(user_answers=UserAnswers(user_id=101, income=70000))
        msg = FakeMessage("/cancel")
        await cmd_cancel(msg, state)

        assert await state.get_state() is None
        assert await state.get_data() == {}
        assert deleted == []
        assert "Сохранённые данные не изменены" in msg.answers[-1][0]

    run(scenario())


@pytest.mark.parametrize(
    ("raw", "expected_kopecks"),
    [
        ("50000", 5_000_000),
        ("50 000,50", 5_000_050),
        ("50\u00a0000.50 руб.", 5_000_050),
        ("50000 ₽", 5_000_000),
        ("0", 0),
        (",50", 50),
        (".50", 50),
    ],
)
def test_parse_money_accepts_supported_ruble_formats(raw, expected_kopecks):
    assert bot_module.parse_money(raw) == expected_kopecks


def test_parse_money_accepts_exact_database_money_limit():
    from models import MAX_MONEY_KOPECKS

    raw = "90000000000000000,00"
    assert bot_module.parse_money(raw) == MAX_MONEY_KOPECKS


@pytest.mark.parametrize(
    "raw",
    [
        "-1",
        "1 00",
        "1,001",
        "1.000",
        "NaN",
        "Infinity",
        "1e3",
        "90000000000000000,01",
    ],
)
def test_parse_money_rejects_negative_malformed_or_out_of_range_values(raw):
    with pytest.raises(ValueError):
        bot_module.parse_money(raw)


@pytest.mark.parametrize(
    "wizard_state",
    [
        "ExpenseAnalysisForm:entering",
        "DebtPlanForm:monthly_income",
        "SavingsPlanForm:target",
    ],
)
def test_cancel_paid_financial_wizard_preserves_saved_diagnostic_progress(
    wizard_state, monkeypatch
):
    deleted = []
    _patch_diagnostic_uow(monkeypatch, deleted=deleted)

    async def scenario():
        state = make_state()
        await state.set_state(wizard_state)
        await state.update_data(private_financial_draft={"amount": 12345})
        msg = FakeMessage("/cancel")

        await cmd_cancel(msg, state)

        assert await state.get_state() is None
        assert await state.get_data() == {}
        assert deleted == []
        assert "сохранённый прогресс диагностики не изменён" in msg.answers[-1][0]

    run(scenario())


def test_delete_me_uses_unified_cancellation_service_before_deleting_records(monkeypatch):
    from subscription_cancellation_service import (
        CancellationActorKind,
        CancellationResult,
        CancellationResultStatus,
    )
    import subscription_cancellation_service as cancellation_service

    deleted = []
    service_calls = []
    provider_calls = []
    subscription = {
        "telegram_charge_id": "original-charge",
        "expires_at": "2027-01-21T00:00:00+00:00",
        "auto_renew": 1,
    }
    monkeypatch.setattr(bot_module, "begin_account_close", lambda user_id: None)
    monkeypatch.setattr(
        bot_module, "get_account_close_subscription_state",
        lambda user_id: {
            "subscription": subscription,
            "chain_auto_renew": "enabled",
            "chain_state": "active",
        },
    )
    monkeypatch.setattr(
        bot_module, "finalize_account_close",
        lambda user_id, receipt: deleted.append(user_id),
    )

    async def cancel_subscription(**kwargs):
        provider_calls.append(kwargs)
        return True

    async def execute(request, *, telegram_call):
        service_calls.append(request)
        assert await telegram_call(request.user_id, request.initial_charge_id) is True
        return CancellationResult(CancellationResultStatus.SUCCEEDED)

    monkeypatch.setattr(
        cancellation_service, "execute_subscription_cancellation", execute
    )

    async def scenario():
        state = make_state()
        await cmd_delete_me(FakeMessage("/delete_me"), state)
        msg = FakeMessage("УДАЛИТЬ")
        msg.bot = SimpleNamespace(edit_user_star_subscription=cancel_subscription)

        await confirm_delete_me(msg, state)

        assert len(service_calls) == 1
        assert service_calls[0].user_id == 101
        assert service_calls[0].initial_charge_id == "original-charge"
        assert service_calls[0].actor_id == 101
        assert service_calls[0].actor_kind is CancellationActorKind.ACCOUNT_CLOSE
        assert provider_calls == [{
            "user_id": 101,
            "telegram_payment_charge_id": "original-charge",
            "is_canceled": True,
        }]
        assert deleted == [101]
        assert await state.get_state() is None
        assert "удалены" in msg.answers[-1][0].lower()

    run(scenario())


def test_delete_me_keeps_records_when_cancellation_service_is_uncertain(monkeypatch):
    from subscription_cancellation_service import (
        CancellationResult,
        CancellationResultStatus,
    )
    import subscription_cancellation_service as cancellation_service

    deleted = []
    service_calls = []
    provider_calls = []
    subscription = {
        "telegram_charge_id": "original-charge",
        "expires_at": "2027-01-21T00:00:00+00:00",
        "auto_renew": 1,
    }
    monkeypatch.setattr(bot_module, "begin_account_close", lambda user_id: None)
    monkeypatch.setattr(
        bot_module, "get_account_close_subscription_state",
        lambda user_id: {
            "subscription": subscription,
            "chain_auto_renew": "enabled",
            "chain_state": "active",
        },
    )
    monkeypatch.setattr(
        bot_module, "finalize_account_close",
        lambda user_id, receipt: deleted.append(user_id),
    )

    async def cancel_subscription(**kwargs):
        provider_calls.append(kwargs)
        return True

    async def execute(request, *, telegram_call):
        service_calls.append(request)
        return CancellationResult(CancellationResultStatus.UNKNOWN)

    monkeypatch.setattr(
        cancellation_service, "execute_subscription_cancellation", execute
    )

    async def scenario():
        state = make_state()
        await cmd_delete_me(FakeMessage("/delete_me"), state)
        msg = FakeMessage("УДАЛИТЬ")
        msg.bot = SimpleNamespace(edit_user_star_subscription=cancel_subscription)

        await confirm_delete_me(msg, state)

        assert len(service_calls) == 1
        assert provider_calls == []
        assert deleted == []
        assert await state.get_state() == AccountActions.delete_confirmation.state
        assert "удаление пока не завершено" in msg.answers[-1][0].lower()

    run(scenario())


@pytest.mark.parametrize(
    "wizard_state",
    [
        "ExpenseAnalysisForm:entering",
        "DebtPlanForm:monthly_income",
        "SavingsPlanForm:target",
    ],
)
def test_start_warns_before_clearing_paid_financial_draft(wizard_state, monkeypatch):
    async def scenario():
        state = make_state()
        await state.set_state(wizard_state)
        await state.update_data(private_financial_draft={"amount": 12345})
        msg = FakeMessage("/start")

        await cmd_start(msg, state)

        assert await state.get_state() is None
        assert await state.get_data() == {}
        assert "черновик удалён из памяти диалога" in msg.answers[0][0]
        assert "сохранённый прогресс диагностики не изменён" in msg.answers[0][0]
        assert "С возвращением" in msg.answers[-1][0]

    run(scenario())


@pytest.mark.parametrize(
    ("command_handler", "expected_state"),
    [
        (cmd_revoke_privacy, PrivacyActions.revoke_confirmation),
        (cmd_delete_me, AccountActions.delete_confirmation),
    ],
)
def test_account_privacy_commands_warn_before_clearing_paid_draft(
    command_handler, expected_state
):
    async def scenario():
        state = make_state()
        await state.set_state("DebtPlanForm:monthly_income")
        await state.update_data(private_financial_draft={"income": 90000})
        msg = FakeMessage("/account_action")

        await command_handler(msg, state)

        assert await state.get_state() == expected_state.state
        assert "активный временный черновик платного расчёта" in msg.answers[-1][0].lower()
        assert "памяти диалога" in msg.answers[-1][0].lower()

    run(scenario())

def test_info_exposes_paid_calendar_and_task_commands():
    message = FakeMessage("/info")

    run(cmd_info(message))

    output = "\\n".join(answer[0] for answer in message.answers)
    assert "/calendar" in output
    assert "/reschedule ID ДНИ" in output
    assert "/plan_history" in output
    assert "/progress" in output

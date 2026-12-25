"""Opt-in integration tests against a dedicated PostgreSQL test database.

These tests are intentionally skipped unless BOTH opt-in variables are set.
Never point POSTGRES_TEST_DATABASE_URL at production or the live bot database.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
import uuid
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

import bot as bot_module
from models import UserAnswers
from diagnostic import diagnose
import storage
from commercial_storage import (
    activate_subscription,
    delete_account_data,
    accept_privacy_consent,
    has_privacy_consent,
    revoke_privacy_consent,
    save_expense_breakdown,
    get_expense_breakdown,
    mark_payment_refund_pending,
    mark_payment_refunded,
    get_payment_by_charge_id,
    has_unresolved_payment_activity,
    record_orphan_star_payment_for_refund,
    reconcile_payment_event_as_processed,
    record_confirmed_payment_for_review,
    prepare_payment_recovery_confirmation,
    claim_payment_recovery_confirmation,
    recover_confirmed_first_payment,
    prepare_payment_renewal_recovery_confirmation,
    recover_confirmed_renewal_payment,
    release_payment_recovery_confirmation,
    list_payment_recovery_confirmations,
    record_telegram_payment_event,
    mark_telegram_payment_event_review,
    get_telegram_payment_event_status,
    mark_telegram_payment_event_processed,
    list_pending_telegram_payment_events,
    list_confirmed_payment_reviews,
    list_telegram_subscription_chains,
    get_telegram_subscription_chain,
    prepare_chain_cancel_confirmation,
    claim_chain_cancel_confirmation,
    finish_chain_cancel_confirmation,
    list_chain_cancel_confirmations,
    mark_telegram_subscription_chain_cancelled,
    reserve_ai_request,
    begin_ai_request,
    settle_ai_request_by_id,
    fail_ai_request_by_id,
    list_pending_ai_requests,
    get_operational_queue_summary,
    add_plan_tasks,
    get_plan_calendar,
    get_plan_history,
    get_archived_open_tasks,
    carry_forward_archived_task,
    reschedule_task,
    rebalance_overdue_tasks,
    complete_task,
    create_payment_intent,
    claim_payment_intent_for_checkout,
    get_payment_intent,
    get_subscription,
    mark_subscription_cancelled,
    sync_subscription_auto_renew,
    get_financial_snapshots,
    init_commercial_db,
    record_financial_snapshot,
    finalize_diagnostic,
    list_tasks,
    task_progress,
    set_reminders,
    advance_reminder,
    get_reminder_interval_hours,
    set_reminder_interval_hours,
    set_reminder_timezone,
    set_reminder_daily_time,
    get_due_reminders,
    is_reminder_due,
    advance_reminder,
    get_due_task_reminders,
    is_task_reminder_due,
    advance_task_reminder,
    utc_now,
)


def _validate_test_database_target(database_url: str, allowed_host: str) -> None:
    """Fail closed unless the URL targets the explicitly allowlisted test endpoint."""
    parsed_url = urlsplit(database_url)
    if parsed_url.scheme not in {"postgres", "postgresql"} or not parsed_url.hostname:
        raise ValueError("POSTGRES_TEST_DATABASE_URL must be a valid PostgreSQL URL")
    normalized_allowed_host = allowed_host.strip().casefold()
    if not normalized_allowed_host:
        raise ValueError("POSTGRES_TEST_ALLOWED_HOST must identify the isolated test endpoint")
    if parsed_url.hostname.casefold() != normalized_allowed_host:
        raise ValueError(
            "Database host does not match the explicitly allowlisted isolated test endpoint"
        )


@pytest.mark.parametrize(
    ("database_url", "allowed_host", "valid"),
    [
        (
            "postgresql://test:secret@ep-test.example.neon.tech/db",
            "ep-test.example.neon.tech",
            True,
        ),
        (
            "postgresql://prod:secret@ep-production.example.neon.tech/db",
            "ep-test.example.neon.tech",
            False,
        ),
        (
            "postgresql://test:secret@ep-test.example.neon.tech/db",
            "",
            False,
        ),
        ("https://ep-test.example.neon.tech/db", "ep-test.example.neon.tech", False),
    ],
)
def test_postgres_test_target_requires_exact_allowlisted_host(
    database_url, allowed_host, valid
):
    if valid:
        _validate_test_database_target(database_url, allowed_host)
    else:
        with pytest.raises(ValueError):
            _validate_test_database_target(database_url, allowed_host)


@pytest.fixture
def postgres_user_id(monkeypatch):
    database_url = os.getenv("POSTGRES_TEST_DATABASE_URL", "").strip()
    if not database_url or os.getenv("RUN_POSTGRES_INTEGRATION") != "1":
        pytest.skip(
            "Set RUN_POSTGRES_INTEGRATION=1 and POSTGRES_TEST_DATABASE_URL "
            "for an isolated PostgreSQL test database"
        )
    # A separate URL secret alone is not a safety boundary: it could be
    # accidentally populated with the production URL. Require an explicit
    # hostname allowlist supplied by the workflow and fail closed on mismatch.
    allowed_host = os.getenv("POSTGRES_TEST_ALLOWED_HOST", "")
    if not allowed_host:
        pytest.skip(
            "PostgreSQL integration tests require POSTGRES_TEST_ALLOWED_HOST "
            "to identify the isolated test endpoint"
        )
    try:
        _validate_test_database_target(database_url, allowed_host)
    except ValueError as exc:
        pytest.fail(f"Refusing PostgreSQL integration tests: {exc}")

    configured_database_url = os.getenv("DATABASE_URL", "").strip()
    if configured_database_url and configured_database_url == database_url:
        pytest.fail(
            "Refusing PostgreSQL integration tests because the test URL matches DATABASE_URL"
        )

    monkeypatch.setenv("STORAGE_BACKEND", "postgres")
    monkeypatch.setenv("ALLOW_LEGACY_MONEY_MIGRATION", "1")
    monkeypatch.setenv("DATABASE_URL", database_url)

    # Negative IDs are valid BIGINT keys and avoid collision with Telegram IDs.
    user_id = -(uuid.uuid4().int % (2**62))
    storage.init_db()
    init_commercial_db()
    try:
        yield user_id
    finally:
        # Delete only this test's uniquely generated rows.
        import psycopg

        with psycopg.connect(database_url) as conn:
            conn.execute(
                "DELETE FROM diagnostic_progress WHERE user_id = %s",
                (user_id,),
            )
            conn.execute(
                "DELETE FROM action_tasks WHERE user_id = %s",
                (user_id,),
            )
            for table in (
                "user_reminders", "task_reminders", "ai_consents", "ai_usage", "ai_requests",
                "terms_acceptances", "privacy_acceptances", "subscriptions", "payments", "confirmed_payment_reviews", "telegram_payment_events", "telegram_subscription_chains", "subscription_cancel_confirmations", "payment_recovery_confirmations", "payment_intents", "payment_user_locks",
                "financial_snapshots",
            ):
                conn.execute(f"DELETE FROM {table} WHERE user_id = %s", (user_id,))
            conn.execute(
                "DELETE FROM user_answers WHERE user_id = %s",
                (user_id,),
            )


def test_postgres_schema_initialization_creates_all_required_tables(postgres_user_id):
    expected_tables = {
        "user_answers",
        "diagnostic_progress",
        "action_tasks",
        "ai_consents",
        "ai_requests",
        "ai_usage",
        "confirmed_payment_reviews",
        "financial_snapshots",
        "payment_intents",
        "payment_recovery_confirmations",
        "payment_user_locks",
        "payments",
        "privacy_acceptances",
        "subscription_cancel_confirmations",
        "subscriptions",
        "telegram_payment_events",
        "telegram_subscription_chains",
        "terms_acceptances",
        "user_reminders",
    }

    # Both initializers are called by the fixture and must remain safe on restart.
    storage.init_db()
    init_commercial_db()
    with storage.get_db() as conn:
        actual_tables = {
            row["table_name"]
            for row in conn.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='public' AND table_type='BASE TABLE'"
            ).fetchall()
        }

    assert expected_tables.issubset(actual_tables)

    expected_indexes = {
        "idx_subscription_chains_user_state",
        "idx_subscription_chains_user_payload",
        "idx_subscription_chains_last_charge",
        "idx_telegram_payment_events_status_received",
    }
    with storage.get_db() as conn:
        actual_indexes = {
            row["indexname"]
            for row in conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname='public'"
            ).fetchall()
        }
        money_columns = conn.execute(
            "SELECT column_name,data_type,is_nullable "
            "FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name='user_answers'"
        ).fetchall()
    money_schema = {
        row["column_name"]: (row["data_type"], row["is_nullable"])
        for row in money_columns
    }

    assert expected_indexes.issubset(actual_indexes)
    for field in (
        "income_kopecks",
        "essential_expenses_kopecks",
        "discretionary_expenses_kopecks",
        "debt_payment_kopecks",
        "savings_kopecks",
    ):
        assert money_schema[field] == ("bigint", "NO")


def _create_legacy_postgres_profile_table(conn, income_value):
    conn.execute(
        "ALTER TABLE user_answers RENAME TO user_answers_migration_backup"
    )
    conn.execute(
        "CREATE TABLE user_answers ("
        "user_id BIGINT, "
        "income DOUBLE PRECISION NOT NULL DEFAULT 0, "
        "essential_expenses DOUBLE PRECISION NOT NULL DEFAULT 0, "
        "discretionary_expenses DOUBLE PRECISION NOT NULL DEFAULT 0, "
        "debt_payment DOUBLE PRECISION NOT NULL DEFAULT 0, "
        "savings DOUBLE PRECISION NOT NULL DEFAULT 0, "
        "has_overdue BOOLEAN NOT NULL DEFAULT FALSE, "
        "tracks_expenses BOOLEAN NOT NULL DEFAULT FALSE, "
        "has_budget BOOLEAN NOT NULL DEFAULT FALSE, "
        "impulse_spending BOOLEAN NOT NULL DEFAULT FALSE, "
        "income_stability TEXT NOT NULL DEFAULT 'stable', "
        "current_step TEXT NOT NULL DEFAULT 'start', "
        "CONSTRAINT user_answers_legacy_test_pkey PRIMARY KEY (user_id))"
    )
    conn.execute(
        "INSERT INTO user_answers (user_id, income, current_step) "
        "VALUES (%s, %s, 'complete')",
        (-70001, income_value),
    )


def test_postgres_legacy_money_migration_converts_exact_values_and_rolls_back(
    postgres_user_id,
):
    with storage.get_db() as conn:
        conn.execute("SAVEPOINT postgres_money_migration_test")
        try:
            _create_legacy_postgres_profile_table(conn, 42000.01)

            storage._migrate_postgres_money_schema(conn)

            row = conn.execute(
                "SELECT income_kopecks FROM user_answers WHERE user_id = %s",
                (-70001,),
            ).fetchone()
            column = conn.execute(
                "SELECT data_type, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'user_answers' "
                "AND column_name = 'income_kopecks'"
            ).fetchone()

            assert row["income_kopecks"] == 4_200_001
            assert column["data_type"] == "bigint"
            assert column["is_nullable"] == "NO"
        finally:
            # The migration fixture is transaction-scoped and must never persist.
            conn.execute("ROLLBACK TO SAVEPOINT postgres_money_migration_test")
            conn.execute("RELEASE SAVEPOINT postgres_money_migration_test")


def test_postgres_legacy_money_migration_rejects_sub_kopeck_values_and_rolls_back(
    postgres_user_id,
):
    with storage.get_db() as conn:
        conn.execute("SAVEPOINT postgres_money_migration_test")
        try:
            _create_legacy_postgres_profile_table(conn, 1.001)

            with pytest.raises(
                storage.StorageError,
                match="fractions of a kopeck",
            ):
                storage._migrate_postgres_money_schema(conn)
        finally:
            # The old schema and original canonical table must never persist changes.
            conn.execute("ROLLBACK TO SAVEPOINT postgres_money_migration_test")
            conn.execute("RELEASE SAVEPOINT postgres_money_migration_test")

        # Rolling back the savepoint restores the original canonical schema,
        # so verify no fixture row remains using its canonical column names.
        row = conn.execute(
            "SELECT income_kopecks FROM user_answers WHERE user_id = %s",
            (-70001,),
        ).fetchone()
        assert row is None


def test_postgres_money_columns_use_bigint(postgres_user_id):
    # Repeated startup must leave the canonical schema unchanged.
    storage.init_db()
    expected_columns = {
        "income_kopecks",
        "essential_expenses_kopecks",
        "discretionary_expenses_kopecks",
        "debt_payment_kopecks",
        "savings_kopecks",
    }
    with storage.get_db() as conn:
        rows = conn.execute(
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'user_answers'"
        ).fetchall()

    types = {
        row["column_name"]: (row["data_type"], row["is_nullable"])
        for row in rows
    }
    assert all(types.get(column) == ("bigint", "NO") for column in expected_columns)


def test_postgres_completed_profile_round_trip_and_upsert(postgres_user_id):
    original = UserAnswers(
        user_id=postgres_user_id,
        income=72000.51,
        essential_expenses=25000,
        discretionary_expenses=7000,
        debt_payment=12000,
        savings=18000,
        has_overdue=True,
        tracks_expenses=True,
        has_budget=False,
        impulse_spending=True,
        income_stability="нестабильный",
        current_step="complete",
    )

    storage.save_user(original)
    restored = storage.get_user(postgres_user_id)
    assert restored == original
    assert restored.income_kopecks == 7_200_051

    updated = UserAnswers(
        user_id=postgres_user_id,
        income=81000,
        savings=22000,
        current_step="complete",
    )
    storage.save_user(updated)
    assert storage.get_user(postgres_user_id) == updated


def test_postgres_legacy_progress_rubles_restore_as_exact_kopecks(postgres_user_id):
    import json

    user_id = postgres_user_id
    legacy_payload = {
        "user_id": user_id,
        "income": 12345.67,
        "essential_expenses": 1000.01,
        "discretionary_expenses": 0,
        "debt_payment": 500.5,
        "savings": 9999.99,
        "has_overdue": False,
        "tracks_expenses": False,
        "has_budget": False,
        "impulse_spending": False,
        "income_stability": "stable",
        "current_step": "debt",
    }
    with storage.get_db() as conn:
        storage._execute(
            conn,
            "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
            "VALUES (?, ?, ?)",
            (user_id, json.dumps(legacy_payload), "debt"),
        )
        conn.commit()

    restored = storage.get_progress(user_id)

    assert restored.income_kopecks == 1_234_567
    assert restored.essential_expenses_kopecks == 100_001
    assert restored.debt_payment_kopecks == 50_050
    assert restored.savings_kopecks == 999_999
    assert restored.current_step == "debt"


def test_postgres_progress_round_trip_and_profile_isolation(postgres_user_id):
    completed = UserAnswers(
        user_id=postgres_user_id,
        income=90000,
        current_step="complete",
    )
    partial = UserAnswers(
        user_id=postgres_user_id,
        income=70000,
        essential_expenses=23000,
        debt_payment=15000,
        income_stability="нестабильный",
    )

    storage.save_user(completed)
    storage.save_progress(partial, "debt")

    assert storage.get_progress(postgres_user_id) == UserAnswers(
        user_id=postgres_user_id,
        income=70000,
        essential_expenses=23000,
        debt_payment=15000,
        income_stability="нестабильный",
        current_step="debt",
    )
    assert storage.get_user(postgres_user_id) == completed


def test_postgres_complete_diagnostic_replaces_profile_and_clears_progress(
    postgres_user_id,
):
    storage.save_user(
        UserAnswers(user_id=postgres_user_id, income=50000, current_step="complete")
    )
    storage.save_progress(
        UserAnswers(user_id=postgres_user_id, income=65000), "savings"
    )

    completed = UserAnswers(
        user_id=postgres_user_id,
        income=85000,
        essential_expenses=27000,
        savings=19000,
        income_stability="stable",
        current_step="complete",
    )
    storage.complete_diagnostic(completed)

    assert storage.get_user(postgres_user_id) == completed
    assert storage.get_progress(postgres_user_id) is None


def test_postgres_complete_diagnostic_rolls_back_if_progress_delete_fails(
    postgres_user_id, monkeypatch
):
    import psycopg

    previous_profile = UserAnswers(
        user_id=postgres_user_id,
        income=50000,
        current_step="complete",
    )
    unfinished = UserAnswers(
        user_id=postgres_user_id,
        income=65000,
        essential_expenses=20000,
    )
    replacement_profile = UserAnswers(
        user_id=postgres_user_id,
        income=85000,
        current_step="complete",
    )

    storage.save_user(previous_profile)
    storage.save_progress(unfinished, "savings")

    real_execute = storage._execute

    def fail_progress_delete(conn, query, params=()):
        if query.startswith("DELETE FROM diagnostic_progress"):
            raise psycopg.OperationalError("simulated progress deletion failure")
        return real_execute(conn, query, params)

    monkeypatch.setattr(storage, "_execute", fail_progress_delete)

    with pytest.raises(storage.StorageError, match="PostgreSQL operation failed"):
        storage.complete_diagnostic(replacement_profile)

    # Closing the failed transaction must roll back the preceding profile UPSERT.
    assert storage.get_user(postgres_user_id) == previous_profile
    assert storage.get_progress(postgres_user_id) == UserAnswers(
        user_id=postgres_user_id,
        income=65000,
        essential_expenses=20000,
        current_step="savings",
    )


def test_postgres_delete_user_removes_profile_and_progress(postgres_user_id):
    profile = UserAnswers(
        user_id=postgres_user_id,
        income=61000,
        current_step="complete",
    )
    storage.save_user(profile)
    storage.save_progress(
        UserAnswers(user_id=postgres_user_id, income=62000),
        "income",
    )

    storage.delete_user(postgres_user_id)

    assert storage.get_progress(postgres_user_id) is None
    assert storage.get_user(postgres_user_id) == UserAnswers(user_id=postgres_user_id)


def test_postgres_delete_user_rolls_back_if_second_delete_fails(
    postgres_user_id, monkeypatch
):
    import psycopg

    profile = UserAnswers(
        user_id=postgres_user_id,
        income=61000,
        current_step="complete",
    )
    progress = UserAnswers(user_id=postgres_user_id, income=62000)
    storage.save_user(profile)
    storage.save_progress(progress, "income")

    real_execute = storage._execute

    def fail_profile_delete(conn, query, params=()):
        if query.startswith("DELETE FROM user_answers"):
            raise psycopg.OperationalError("simulated profile deletion failure")
        return real_execute(conn, query, params)

    monkeypatch.setattr(storage, "_execute", fail_profile_delete)

    with pytest.raises(storage.StorageError, match="PostgreSQL operation failed"):
        storage.delete_user(postgres_user_id)

    assert storage.get_user(postgres_user_id) == profile
    assert storage.get_progress(postgres_user_id) == UserAnswers(
        user_id=postgres_user_id,
        income=62000,
        current_step="income",
    )


def test_postgres_delete_progress_keeps_completed_profile(postgres_user_id):
    completed = UserAnswers(
        user_id=postgres_user_id,
        income=61000,
        current_step="complete",
    )
    storage.save_user(completed)
    storage.save_progress(UserAnswers(user_id=postgres_user_id, income=62000), "income")

    storage.delete_progress(postgres_user_id)

    assert storage.get_progress(postgres_user_id) is None
    assert storage.get_user(postgres_user_id) == completed



def test_postgres_saved_progress_restores_through_bot_handler(postgres_user_id):
    """A fresh in-memory FSM resumes the user's actual PostgreSQL progress."""

    class FakeMessage:
        def __init__(self):
            self.from_user = SimpleNamespace(id=postgres_user_id)
            self.answers = []

        async def answer(self, text, **kwargs):
            self.answers.append((text, kwargs))

    async def scenario():
        progress = UserAnswers(
            user_id=postgres_user_id,
            income=74000,
            essential_expenses=26000,
            discretionary_expenses=8000,
            current_step="discretionary",
        )
        storage.save_progress(progress, "discretionary")

        # A fresh MemoryStorage represents a restarted bot process.
        state = FSMContext(
            storage=MemoryStorage(),
            key=StorageKey(
                bot_id=1,
                chat_id=postgres_user_id,
                user_id=postgres_user_id,
            ),
        )
        message = FakeMessage()

        await bot_module.start_diag(message, state)

        assert await state.get_state() == bot_module.DiagnosticForm.discretionary.state
        assert "Продолжим диагностику" in message.answers[-1][0]
        assert "Вопрос 3/10" in message.answers[-1][0]
        restored = (await state.get_data())["user_answers"]
        assert restored == UserAnswers(
            user_id=postgres_user_id,
            income=74000,
            essential_expenses=26000,
            discretionary_expenses=8000,
            current_step="discretionary",
        )

    asyncio.run(scenario())



def test_postgres_ai_reservations_serialize_global_quota_and_budget(
    postgres_user_id, monkeypatch
):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "1")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "1.00")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(
                lambda _: reserve_ai_request(postgres_user_id, 10, 100),
                range(8),
            )
        )

    assert sum(results) == 1


def test_postgres_refund_only_revokes_the_matching_subscription_charge(
    postgres_user_id
):
    from datetime import timedelta
    from commercial_storage import utc_now

    user_id = postgres_user_id
    create_payment_intent(user_id, "helper", 300, f"refund:{abs(user_id)}:first")
    assert activate_subscription(
        charge_id=f"refund-charge:{abs(user_id)}:first",
        payload=f"refund:{abs(user_id)}:first",
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert activate_subscription(
        charge_id=f"refund-charge:{abs(user_id)}:renewal",
        payload=f"refund:{abs(user_id)}:first",
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=60),
        is_first_recurring=False,
    )

    first_charge = f"refund-charge:{abs(user_id)}:first"
    renewal_charge = f"refund-charge:{abs(user_id)}:renewal"
    assert get_payment_by_charge_id(first_charge)["status"] == "paid"
    assert mark_payment_refund_pending(first_charge)
    assert mark_payment_refunded(first_charge)
    assert get_payment_by_charge_id(first_charge)["status"] == "refunded"
    assert get_subscription(user_id) is not None
    chain = list_telegram_subscription_chains(user_id)[0]
    assert chain["state"] == "review_required"
    assert first_charge in chain["review_reason"]

    assert mark_payment_refund_pending(renewal_charge)
    assert mark_payment_refunded(renewal_charge)
    assert get_payment_by_charge_id(renewal_charge)["status"] == "refunded"
    assert get_subscription(user_id) is None
    chain = list_telegram_subscription_chains(user_id)[0]
    assert chain["state"] == "review_required"
    assert renewal_charge in chain["review_reason"]


def test_postgres_refunding_intermediate_renewal_flags_chain_and_preserves_latest_access(postgres_user_id):
    from datetime import timedelta
    from commercial_storage import utc_now

    user_id = postgres_user_id
    payload = f"intermediate-refund:{abs(user_id)}"
    create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=f"intermediate-first:{abs(user_id)}", payload=payload,
        user_id=user_id, plan="helper", currency="XTR", amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert activate_subscription(
        charge_id=f"intermediate-middle:{abs(user_id)}", payload=payload,
        user_id=user_id, plan="helper", currency="XTR", amount=300,
        expires_at=utc_now() + timedelta(days=60), is_first_recurring=False,
    )
    assert activate_subscription(
        charge_id=f"intermediate-latest:{abs(user_id)}", payload=payload,
        user_id=user_id, plan="helper", currency="XTR", amount=300,
        expires_at=utc_now() + timedelta(days=90), is_first_recurring=False,
    )

    middle_charge = f"intermediate-middle:{abs(user_id)}"
    assert mark_payment_refund_pending(middle_charge)
    assert mark_payment_refunded(middle_charge)
    entitlement = get_subscription(user_id)
    assert entitlement is not None
    assert entitlement["last_payment_charge_id"] == f"intermediate-latest:{abs(user_id)}"
    chain = get_telegram_subscription_chain(f"intermediate-first:{abs(user_id)}")
    assert chain["state"] == "review_required"
    assert middle_charge in chain["review_reason"]


def test_postgres_confirmed_payment_can_activate_after_intent_ttl(postgres_user_id):
    user_id = postgres_user_id
    payload = f"late-success:{abs(user_id)}"
    charge = f"late-success-charge:{abs(user_id)}"
    assert create_payment_intent(user_id, "helper", 300, payload)
    with storage.get_db() as conn:
        conn.execute(
            "UPDATE payment_intents SET status='expired' WHERE payload=%s",
            (payload,),
        )
        conn.commit()
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert get_payment_intent(payload)["status"] == "paid"
    assert get_subscription(user_id) is not None
    chain_rows = list_telegram_subscription_chains(user_id)
    assert len(chain_rows) == 1
    assert chain_rows[0]["initial_charge_id"] == charge
    assert chain_rows[0]["last_charge_id"] == charge
    assert chain_rows[0]["state"] == "active"


def test_postgres_first_payment_can_activate_from_claimed_checkout(postgres_user_id):
    user_id = postgres_user_id
    payload = f"claimed-checkout:{abs(user_id)}"
    charge = f"claimed-checkout-charge:{abs(user_id)}"
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert claim_payment_intent_for_checkout(
        payload, user_id, "XTR", 300, f"checkout-query:{abs(user_id)}"
    )
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert get_payment_intent(payload)["status"] == "paid"
    assert get_subscription(user_id) is not None



def test_postgres_confirmed_payment_conflict_is_retained_without_overwriting_entitlement(
    postgres_user_id,
):
    user_id = postgres_user_id
    first_payload = f"review-first:{abs(user_id)}"
    second_payload = f"review-second:{abs(user_id)}"
    first_charge = f"review-first-charge:{abs(user_id)}"
    second_charge = f"review-second-charge:{abs(user_id)}"
    expiry = utc_now() + timedelta(days=30)

    assert create_payment_intent(user_id, "helper", 300, first_payload)
    assert activate_subscription(
        charge_id=first_charge,
        payload=first_payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert create_payment_intent(user_id, "premium", 500, second_payload)
    assert record_confirmed_payment_for_review(
        charge_id=second_charge,
        payload=second_payload,
        user_id=user_id,
        currency="XTR",
        amount=500,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry + timedelta(days=30),
        reason="Concurrent first payment conflict",
    )
    assert get_payment_intent(second_payload)["status"] == "paid"
    assert get_payment_by_charge_id(second_charge)["status"] == "paid"
    assert get_subscription(user_id)["telegram_charge_id"] == first_charge
    reviews = list_confirmed_payment_reviews(user_id)
    assert len(reviews) == 1
    assert reviews[0]["charge_id"] == second_charge



def test_postgres_renewal_fails_closed_for_ambiguous_payload(postgres_user_id):
    user_id = postgres_user_id
    payload = f"ambiguous-chain:{abs(user_id)}"
    first_charge = f"ambiguous-first:{abs(user_id)}"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=first_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,"
            "starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'unknown','review_required',%s,%s)",
            (
                f"ambiguous-second:{abs(user_id)}", user_id, payload, "helper", "XTR",
                300, f"ambiguous-second:{abs(user_id)}", "2026-12-22", None,
                "2026-12-22", "2026-12-22",
            ),
        )
        conn.commit()

    with pytest.raises(ValueError, match="multiple subscription chains"):
        activate_subscription(
            charge_id=f"ambiguous-renewal:{abs(user_id)}",
            payload=payload,
            user_id=user_id,
            plan="helper",
            currency="XTR",
            amount=300,
            expires_at=expiry + timedelta(days=30),
            is_first_recurring=False,
        )
    assert not sync_subscription_auto_renew(payload, user_id, False)
    assert get_subscription(user_id)["expires_at"] == expiry.isoformat()



def test_postgres_chain_cancellation_requires_confirmation_and_preserves_expiry(
    postgres_user_id,
):
    user_id = postgres_user_id
    payload = f"chain-cancel:{abs(user_id)}"
    charge = f"chain-cancel-original:{abs(user_id)}"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert get_telegram_subscription_chain(charge)["auto_renew"] == "enabled"
    assert prepare_chain_cancel_confirmation(charge, user_id, 9001)
    assert not claim_chain_cancel_confirmation(charge, 9002)
    assert claim_chain_cancel_confirmation(charge, 9001)
    assert not claim_chain_cancel_confirmation(charge, 9001)
    pending = list_chain_cancel_confirmations()
    assert any(
        row["initial_charge_id"] == charge and row["status"] == "processing"
        for row in pending
    )
    assert finish_chain_cancel_confirmation(charge, 9001)
    assert prepare_chain_cancel_confirmation(charge, user_id, 9001)
    assert claim_chain_cancel_confirmation(charge, 9001)
    assert mark_telegram_subscription_chain_cancelled(charge, user_id)
    assert finish_chain_cancel_confirmation(charge, 9001)
    chain = get_telegram_subscription_chain(charge)
    subscription = get_subscription(user_id)
    assert chain["auto_renew"] == "disabled"
    assert subscription["auto_renew"] == 0
    assert subscription["expires_at"] == expiry.isoformat()
    assert chain["expires_at"] == expiry.isoformat()



@pytest.mark.parametrize("missing_record", ["chain", "subscription"])
def test_postgres_chain_cancellation_rolls_back_when_either_ledger_row_is_missing(
    postgres_user_id, missing_record
):
    user_id = postgres_user_id
    payload = f"chain-cancel-partial-{missing_record}:{abs(user_id)}"
    charge = f"chain-cancel-partial-charge-{missing_record}:{abs(user_id)}"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )

    with storage.get_db() as conn:
        if missing_record == "chain":
            storage._execute(
                conn,
                "DELETE FROM telegram_subscription_chains WHERE initial_charge_id=?",
                (charge,),
            )
        else:
            storage._execute(
                conn,
                "DELETE FROM subscriptions WHERE user_id=?",
                (user_id,),
            )
        conn.commit()

    assert mark_telegram_subscription_chain_cancelled(charge, user_id) is False
    with storage.get_db() as conn:
        if missing_record == "chain":
            row = storage._execute(
                conn,
                "SELECT auto_renew,expires_at FROM subscriptions WHERE user_id=?",
                (user_id,),
            ).fetchone()
            assert row["auto_renew"] == 1
            assert row["expires_at"] == expiry.isoformat()
        else:
            row = storage._execute(
                conn,
                "SELECT auto_renew,expires_at FROM telegram_subscription_chains "
                "WHERE initial_charge_id=?",
                (charge,),
            ).fetchone()
            assert row["auto_renew"] == "enabled"
            assert row["expires_at"] == expiry.isoformat()


def test_postgres_refund_state_is_durable_and_idempotent(postgres_user_id):
    user_id = postgres_user_id
    payload = f"refund-state:{abs(user_id)}"
    charge = f"refund-state-charge:{abs(user_id)}"
    create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert mark_payment_refund_pending(charge)
    assert get_payment_by_charge_id(charge)["status"] == "refund_pending"
    assert mark_payment_refunded(charge)
    assert mark_payment_refunded(charge)
    assert get_payment_by_charge_id(charge)["status"] == "refunded"


def test_postgres_parallel_refund_finalization_is_idempotent(postgres_user_id):
    user_id = postgres_user_id
    payload = f"refund-parallel:{abs(user_id)}"
    charge = f"refund-parallel-charge:{abs(user_id)}"
    create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert mark_payment_refund_pending(charge)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: mark_payment_refunded(charge), range(2)))
    assert results == [True, True]
    assert get_payment_by_charge_id(charge)["status"] == "refunded"


def test_postgres_ai_request_ledger_is_idempotent(postgres_user_id, monkeypatch):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "1.00")
    period = "2026-12"

    request_id = begin_ai_request(postgres_user_id, 5, 60, period)
    assert request_id
    assert any(
        row["request_id"] == request_id for row in list_pending_ai_requests()
    )
    assert settle_ai_request_by_id(request_id, 120, 30, 17)
    assert not settle_ai_request_by_id(request_id, 120, 30, 17)

    with storage.get_db() as conn:
        usage = conn.execute(
            "SELECT request_count,input_tokens,output_tokens,cost_kopecks "
            "FROM ai_usage WHERE user_id=%s AND period=%s",
            (postgres_user_id, period),
        ).fetchone()
        ledger = conn.execute(
            "SELECT status,actual_cost_kopecks FROM ai_requests WHERE request_id=%s",
            (request_id,),
        ).fetchone()
    assert (
        usage["request_count"], usage["input_tokens"], usage["output_tokens"],
        usage["cost_kopecks"],
    ) == (1, 120, 30, 17)
    assert (ledger["status"], ledger["actual_cost_kopecks"]) == ("settled", 17)

    failed_id = begin_ai_request(postgres_user_id, 5, 40, period)
    assert failed_id
    assert fail_ai_request_by_id(failed_id)
    assert not fail_ai_request_by_id(failed_id)
    with storage.get_db() as conn:
        failed = conn.execute(
            "SELECT status FROM ai_requests WHERE request_id=%s",
            (failed_id,),
        ).fetchone()
        usage_after_failure = conn.execute(
            "SELECT cost_kopecks FROM ai_usage WHERE user_id=%s AND period=%s",
            (postgres_user_id, period),
        ).fetchone()
    assert failed["status"] == "failed"
    assert usage_after_failure["cost_kopecks"] == 17


def test_postgres_privacy_consent_can_be_accepted_and_revoked(postgres_user_id):
    accept_privacy_consent(postgres_user_id)
    save_expense_breakdown(postgres_user_id, [{"category": "Продукты", "amount_kopecks": 125000}])
    assert get_expense_breakdown(postgres_user_id)["items"][0]["category"] == "Продукты"
    assert has_privacy_consent(postgres_user_id)

    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO user_answers (user_id) VALUES (%s)",
            (postgres_user_id,),
        )
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id,answers_json,current_step) "
            "VALUES (%s,'{}','income')",
            (postgres_user_id,),
        )
        ai_request_id = f"privacy-revoke-ai:{postgres_user_id}"
        conn.execute(
            "INSERT INTO ai_requests "
            "(request_id,user_id,period,reserve_kopecks,status,created_at) "
            "VALUES (%s,%s,'2026-12',25,'reserved','2026-12-23')",
            (ai_request_id, postgres_user_id),
        )
        conn.execute(
            "INSERT INTO ai_request_reconciliation_confirmations "
            "(request_id,admin_id,created_at,status) "
            "VALUES (%s,9001,'2026-12-23','pending')",
            (ai_request_id,),
        )
        charge_id = f"privacy-retained-charge:{postgres_user_id}"
        payload = f"privacy-retained-payload:{postgres_user_id}"
        conn.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (%s,%s,%s,'helper','XTR',300,'paid','2026-12-23')",
            (charge_id,payload,postgres_user_id),
        )
        conn.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,last_payment_charge_id,updated_at) "
            "VALUES (%s,'helper','active','2026-12-23','2027-01-22',%s,1,%s,'2026-12-23')",
            (postgres_user_id,charge_id,charge_id),
        )
        conn.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (%s,%s,%s,'helper','XTR',300,%s,'2026-12-23','2027-01-22','enabled','active','2026-12-23','2026-12-23')",
            (charge_id,postgres_user_id,payload,charge_id),
        )
        conn.execute(
            "INSERT INTO telegram_payment_events "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,status,received_at) "
            "VALUES (%s,%s,%s,'XTR',300,0,0,'processed','2026-12-23')",
            (charge_id,postgres_user_id,payload),
        )
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,reason,status,created_at) "
            "VALUES (%s,%s,%s,'XTR',300,0,0,'verified','resolved','2026-12-23')",
            (charge_id,postgres_user_id,payload),
        )
        conn.execute(
            "INSERT INTO subscription_cancel_confirmations "
            "(initial_charge_id,user_id,admin_id,created_at,status) "
            "VALUES (%s,%s,9001,'2026-12-23','completed')",
            (charge_id,postgres_user_id),
        )
        conn.execute(
            "INSERT INTO payment_user_locks (user_id) VALUES (%s) "
            "ON CONFLICT(user_id) DO NOTHING",
            (postgres_user_id,),
        )
        conn.commit()

    assert add_plan_tasks(postgres_user_id, ["Проверить бюджет"], 30) == 1
    revoke_privacy_consent(postgres_user_id)

    assert not has_privacy_consent(postgres_user_id)
    assert get_expense_breakdown(postgres_user_id) is None
    with storage.get_db() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM user_answers WHERE user_id=%s",
            (postgres_user_id,),
        ).fetchone()["count"] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM diagnostic_progress WHERE user_id=%s",
            (postgres_user_id,),
        ).fetchone()["count"] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM action_plan_revisions WHERE user_id=%s",
            (postgres_user_id,),
        ).fetchone()["count"] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM ai_requests WHERE user_id=%s",
            (postgres_user_id,),
        ).fetchone()["count"] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM ai_request_reconciliation_confirmations WHERE request_id=%s",
            (ai_request_id,),
        ).fetchone()["count"] == 0
        for table in (
            "payments",
            "subscriptions",
            "telegram_subscription_chains",
            "telegram_payment_events",
            "confirmed_payment_reviews",
            "subscription_cancel_confirmations",
            "payment_user_locks",
        ):
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id=%s",
                (postgres_user_id,),
            ).fetchone()["count"] == 1



def test_postgres_privacy_revoke_rolls_back_on_storage_failure(postgres_user_id, monkeypatch):
    import psycopg

    user_id = postgres_user_id
    accept_privacy_consent(user_id)
    storage.save_user(UserAnswers(user_id=user_id, income=61000, current_step="complete"))
    storage.save_progress(UserAnswers(user_id=user_id, income=62000), "income")

    real_execute = commercial_storage._execute

    def fail_before_progress_delete(conn, query, params=()):
        if query.startswith("DELETE FROM diagnostic_progress"):
            raise psycopg.OperationalError("simulated privacy revoke failure")
        return real_execute(conn, query, params)

    monkeypatch.setattr(commercial_storage, "_execute", fail_before_progress_delete)
    with pytest.raises(storage.StorageError, match="PostgreSQL operation failed"):
        revoke_privacy_consent(user_id)

    assert has_privacy_consent(user_id)
    assert storage.get_user(user_id) == UserAnswers(
        user_id=user_id, income=61000, current_step="complete"
    )
    assert storage.get_progress(user_id) == UserAnswers(
        user_id=user_id, income=62000, current_step="income"
    )


def test_postgres_allows_only_one_pending_payment_intent(postgres_user_id):
    first = f"postgres-pending:{abs(postgres_user_id)}:first"
    second = f"postgres-pending:{abs(postgres_user_id)}:second"
    assert create_payment_intent(postgres_user_id, "helper", 300, first)
    assert not create_payment_intent(postgres_user_id, "premium", 500, second)
    assert get_payment_intent(first)["status"] == "pending"
    assert get_payment_intent(second) is None


def test_postgres_parallel_invoice_requests_reserve_only_one(postgres_user_id):
    from concurrent.futures import ThreadPoolExecutor

    attempts = [
        ("helper", 300, f"postgres-parallel:{abs(postgres_user_id)}:one"),
        ("premium", 500, f"postgres-parallel:{abs(postgres_user_id)}:two"),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda item: create_payment_intent(
                    postgres_user_id, item[0], item[1], item[2]
                ),
                attempts,
            )
        )
    assert sum(results) == 1
    with storage.get_db() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM payment_intents "
            "WHERE user_id=%s AND status='pending'",
            (postgres_user_id,),
        ).fetchone()["count"]
    assert count == 1


def test_postgres_parallel_checkout_claims_allow_only_one_query(postgres_user_id):
    payload = f"postgres-checkout-claim:{abs(postgres_user_id)}"
    assert create_payment_intent(postgres_user_id, "helper", 300, payload)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda query_id: claim_payment_intent_for_checkout(
                payload, postgres_user_id, "XTR", 300, query_id
            ),
            ("query-a", "query-b"),
        ))
    assert sum(results) == 1
    assert get_payment_intent(payload)["status"] == "checkout"


def test_postgres_subscription_update_is_bound_to_original_charge(postgres_user_id):
    from datetime import timedelta
    from commercial_storage import utc_now

    payload = f"postgres-subscription:{abs(postgres_user_id)}"
    charge_id = f"postgres-original-charge:{abs(postgres_user_id)}"
    create_payment_intent(postgres_user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge_id,
        payload=payload,
        user_id=postgres_user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )

    chains = list_telegram_subscription_chains(postgres_user_id)
    assert len(chains) == 1
    assert chains[0]["initial_charge_id"] == charge_id
    assert chains[0]["auto_renew"] == "enabled"
    assert sync_subscription_auto_renew(payload, postgres_user_id, False)
    assert get_subscription(postgres_user_id)["auto_renew"] == 0
    assert list_telegram_subscription_chains(postgres_user_id)[0]["auto_renew"] == "disabled"
    assert sync_subscription_auto_renew(payload, postgres_user_id, True)
    assert get_subscription(postgres_user_id)["auto_renew"] == 1
    assert list_telegram_subscription_chains(postgres_user_id)[0]["auto_renew"] == "enabled"
    assert not sync_subscription_auto_renew(
        "stale-invoice-payload", postgres_user_id, False
    )
    assert get_subscription(postgres_user_id)["auto_renew"] == 1


def test_postgres_subscription_webhook_sync_requires_matching_entitlement(postgres_user_id):
    from datetime import timedelta
    user_id = postgres_user_id
    payload = f"postgres-webhook-atomic:{abs(user_id)}"
    charge_id = f"postgres-webhook-atomic-charge:{abs(user_id)}"
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )

    with storage.get_db() as conn:
        storage._execute(
            conn, "DELETE FROM subscriptions WHERE user_id=?", (user_id,)
        )
        conn.commit()

    assert sync_subscription_auto_renew(payload, user_id, False) is False
    assert list_telegram_subscription_chains(user_id)[0]["auto_renew"] == "enabled"


def test_postgres_commercial_payment_and_progress_round_trip(postgres_user_id):
    from datetime import timedelta
    from commercial_storage import utc_now

    user_id = postgres_user_id
    payload = f"postgres-test:{abs(user_id)}"
    charge_id = f"postgres-charge:{abs(user_id)}"
    create_payment_intent(user_id, "helper", 300, payload)
    expires = utc_now() + timedelta(days=30)

    assert activate_subscription(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expires,
    )
    assert get_subscription(user_id)["plan"] == "helper"
    assert add_plan_tasks(user_id, ["Составить бюджет", "Проверить расходы"]) == 2
    tasks = list_tasks(user_id)
    assert len(tasks) == 2
    assert complete_task(user_id, tasks[0]["task_id"])
    assert task_progress(user_id) == (1, 2)
    from models import UserAnswers
    from types import SimpleNamespace
    record_financial_snapshot(
        user_id,
        UserAnswers(user_id=user_id, income=72000),
        SimpleNamespace(
            balance_kopecks=1200000,
            debt_ratio=None,
            reserve_months=None,
            level="medium",
        ),
    )
    snapshots = get_financial_snapshots(user_id)
    assert len(snapshots) == 1
    assert snapshots[0]["balance_kopecks"] == 1200000


def test_postgres_telegram_payment_event_inbox_is_idempotent(postgres_user_id):
    user_id = postgres_user_id
    charge = f"inbox-charge:{abs(user_id)}"
    event = {
        "charge_id": charge,
        "payload": f"inbox-payload:{abs(user_id)}",
        "user_id": user_id,
        "currency": "XTR",
        "amount": 300,
        "is_recurring": True,
        "is_first_recurring": True,
        "expires_at": utc_now() + timedelta(days=30),
    }

    assert record_telegram_payment_event(**event) is True
    assert record_telegram_payment_event(**event) is False
    assert get_telegram_payment_event_status(charge) == "received"
    assert mark_telegram_payment_event_review(charge, "integration review") is True
    assert get_telegram_payment_event_status(charge) == "needs_review"
    rows = list_pending_telegram_payment_events()
    assert any(row["charge_id"] == charge and row["status"] == "needs_review" for row in rows)
    assert mark_telegram_payment_event_processed(charge) is True
    assert mark_telegram_payment_event_processed(charge) is True
    assert not any(row["charge_id"] == charge for row in list_pending_telegram_payment_events())


def test_postgres_telegram_payment_event_rejects_charge_id_collision(postgres_user_id):
    charge = f"conflicting-inbox-charge:{abs(postgres_user_id)}"
    event = {
        "charge_id": charge,
        "payload": f"conflicting-inbox-payload:{abs(postgres_user_id)}",
        "user_id": postgres_user_id,
        "currency": "XTR",
        "amount": 300,
        "is_recurring": True,
        "is_first_recurring": True,
        "expires_at": utc_now() + timedelta(days=30),
    }

    assert record_telegram_payment_event(**event) is True
    conflicting = {**event, "amount": 500}
    with pytest.raises(ValueError, match="conflicts"):
        record_telegram_payment_event(**conflicting)
    assert get_telegram_payment_event_status(charge) == "received"


def test_postgres_confirmed_first_payment_recovery_is_atomic(postgres_user_id):
    user_id = postgres_user_id
    payload = f"manual-recovery:{abs(user_id)}"
    charge = f"manual-recovery-charge:{abs(user_id)}"
    expiry = utc_now() + timedelta(days=30)

    assert create_payment_intent(user_id, "helper", 300, payload)
    event = {
        "charge_id": charge,
        "payload": payload,
        "user_id": user_id,
        "currency": "XTR",
        "amount": 300,
        "is_recurring": True,
        "is_first_recurring": True,
        "expires_at": expiry,
    }
    assert record_telegram_payment_event(**event)
    assert mark_telegram_payment_event_review(charge, "simulated interrupted activation")
    assert record_confirmed_payment_for_review(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
        reason="Simulated interrupted activation",
    )

    assert prepare_payment_recovery_confirmation(charge, 9001) is not None
    pending = list_payment_recovery_confirmations()
    assert any(row["charge_id"] == charge and row["status"] == "pending" for row in pending)
    assert claim_payment_recovery_confirmation(charge, 9001, True)
    assert recover_confirmed_first_payment(charge, 9001)
    assert not any(row["charge_id"] == charge for row in list_payment_recovery_confirmations())
    assert get_subscription(user_id)["telegram_charge_id"] == charge
    assert get_telegram_payment_event_status(charge) == "processed"
    assert list_confirmed_payment_reviews(user_id) == []
    with pytest.raises(ValueError, match="not confirmed"):
        recover_confirmed_first_payment(charge, 9001)
    assert get_subscription(user_id)["expires_at"] == expiry.isoformat()


def test_postgres_orphaned_first_payment_recovery_creates_missing_ledger(postgres_user_id):
    user_id = postgres_user_id
    payload = f"orphan-recovery:{abs(user_id)}"
    charge = f"orphan-recovery-charge:{abs(user_id)}"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    assert mark_telegram_payment_event_review(charge, "interrupted before payment ledger write")
    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,expires_at,reason,status,created_at) "
            "VALUES (%s,%s,%s,'XTR',300,1,1,%s,'orphan event recovery','needs_review',%s)",
            (charge,user_id,payload,expiry.isoformat(),utc_now().isoformat()),
        )
        conn.commit()

    assert get_payment_by_charge_id(charge) is None
    candidate = prepare_payment_recovery_confirmation(charge, 9001)
    assert candidate is not None
    assert candidate["recovery_mode"] == "missing_payment_record"
    assert claim_payment_recovery_confirmation(charge, 9001, False)
    assert recover_confirmed_first_payment(charge, 9001) is True

    payment = get_payment_by_charge_id(charge)
    assert payment["status"] == "paid"
    with storage.get_db() as conn:
        intent = conn.execute(
            "SELECT status FROM payment_intents WHERE payload=%s",
            (payload,),
        ).fetchone()
        assert intent["status"] == "paid"
    subscription = get_subscription(user_id)
    assert subscription["telegram_charge_id"] == charge
    assert subscription["auto_renew"] == 0
    assert get_telegram_payment_event_status(charge) == "processed"
    assert list_confirmed_payment_reviews(user_id) == []
    chain = get_telegram_subscription_chain(charge)
    assert chain["state"] == "active"
    assert chain["auto_renew"] == "disabled"
    assert prepare_payment_recovery_confirmation(charge, 9001) is None


def test_postgres_confirmed_renewal_recovery_is_atomic(postgres_user_id):
    user_id = postgres_user_id
    payload = f"manual-renewal-recovery:{abs(user_id)}"
    first_charge = f"manual-renewal-first:{abs(user_id)}"
    renewal_charge = f"manual-renewal-next:{abs(user_id)}"
    first_expiry = utc_now() + timedelta(days=20)
    renewal_expiry = first_expiry + timedelta(days=30)

    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=first_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=first_expiry,
    )
    renewal_event = {
        "charge_id": renewal_charge,
        "payload": payload,
        "user_id": user_id,
        "currency": "XTR",
        "amount": 300,
        "is_recurring": True,
        "is_first_recurring": False,
        "expires_at": renewal_expiry,
    }
    assert record_telegram_payment_event(**renewal_event)
    assert mark_telegram_payment_event_review(
        renewal_charge, "simulated interrupted renewal activation"
    )
    assert record_confirmed_payment_for_review(
        charge_id=renewal_charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=False,
        expires_at=renewal_expiry,
        reason="Simulated interrupted renewal activation",
    )

    assert prepare_payment_renewal_recovery_confirmation(renewal_charge, 9001)
    assert claim_payment_recovery_confirmation(renewal_charge, 9001, False)
    assert recover_confirmed_renewal_payment(renewal_charge, 9001)
    subscription = get_subscription(user_id)
    assert subscription["telegram_charge_id"] == first_charge
    assert subscription["last_payment_charge_id"] == renewal_charge
    assert subscription["expires_at"] == renewal_expiry.isoformat()
    assert subscription["auto_renew"] == 0
    chain = get_telegram_subscription_chain(first_charge)
    assert chain["last_charge_id"] == renewal_charge
    assert chain["expires_at"] == renewal_expiry.isoformat()
    assert chain["auto_renew"] == "disabled"
    assert get_telegram_payment_event_status(renewal_charge) == "processed"
    assert list_confirmed_payment_reviews(user_id) == []
    with pytest.raises(ValueError, match="not confirmed"):
        recover_confirmed_renewal_payment(renewal_charge, 9001)
    assert get_subscription(user_id)["expires_at"] == renewal_expiry.isoformat()


def test_postgres_standard_renewal_rejects_non_extending_expiry(postgres_user_id):
    user_id = postgres_user_id
    payload = f"postgres-stale-renewal:{abs(user_id)}"
    first_charge = f"postgres-stale-first:{abs(user_id)}"
    stale_charge = f"postgres-stale-old:{abs(user_id)}"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=first_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )

    with pytest.raises(ValueError, match="does not extend"):
        activate_subscription(
            charge_id=stale_charge,
            payload=payload,
            user_id=user_id,
            plan="helper",
            currency="XTR",
            amount=300,
            expires_at=expiry,
            is_first_recurring=False,
        )
    assert get_payment_by_charge_id(stale_charge) is None
    current = get_subscription(user_id)
    assert current["telegram_charge_id"] == first_charge
    assert current["last_payment_charge_id"] == first_charge
    assert current["expires_at"] == expiry.isoformat()


def test_postgres_subscription_cancellation_requires_exact_atomic_chain_match(postgres_user_id):
    from datetime import timedelta
    user_id = postgres_user_id
    payload = f"postgres-cancel-atomic:{abs(user_id)}"
    charge_id = f"postgres-cancel-atomic-charge:{abs(user_id)}"
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=charge_id,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )

    assert mark_subscription_cancelled(user_id, "wrong-charge") is False
    assert get_subscription(user_id)["auto_renew"] == 1
    assert list_telegram_subscription_chains(user_id)[0]["auto_renew"] == "enabled"

    # A chain without its matching entitlement cannot be cancelled alone.
    with storage.get_db() as conn:
        storage._execute(
            conn, "DELETE FROM subscriptions WHERE user_id=?", (user_id,)
        )
        conn.commit()

    assert mark_subscription_cancelled(user_id, charge_id) is False
    assert list_telegram_subscription_chains(user_id)[0]["auto_renew"] == "enabled"


def test_postgres_delayed_renewal_preserves_disabled_auto_renew(postgres_user_id):
    user_id = postgres_user_id
    payload = f"postgres-cancelled-before-renewal:{abs(user_id)}"
    first_charge = f"postgres-cancelled-first:{abs(user_id)}"
    renewal_charge = f"postgres-cancelled-next:{abs(user_id)}"
    first_expiry = utc_now() + timedelta(days=20)
    renewal_expiry = first_expiry + timedelta(days=30)

    assert create_payment_intent(user_id, "helper", 300, payload)
    assert activate_subscription(
        charge_id=first_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=first_expiry,
    )
    mark_subscription_cancelled(user_id, first_charge)
    assert get_subscription(user_id)["auto_renew"] == 0

    assert activate_subscription(
        charge_id=renewal_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=renewal_expiry,
        is_first_recurring=False,
    )
    subscription = get_subscription(user_id)
    assert subscription["expires_at"] == renewal_expiry.isoformat()
    assert subscription["last_payment_charge_id"] == renewal_charge
    assert subscription["auto_renew"] == 0
    chain = get_telegram_subscription_chain(first_charge)
    assert chain["auto_renew"] == "disabled"
    assert chain["last_charge_id"] == renewal_charge


def test_postgres_unresolved_payment_activity_guard(postgres_user_id):
    charge = f"postgres-unresolved-payment:{abs(postgres_user_id)}"
    payload = f"postgres-unresolved-payload:{abs(postgres_user_id)}"
    assert record_telegram_payment_event(
        charge_id=charge,
        payload=payload,
        user_id=postgres_user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert has_unresolved_payment_activity(postgres_user_id)
    assert mark_telegram_payment_event_processed(charge)
    assert not has_unresolved_payment_activity(postgres_user_id)


def test_postgres_unmatched_stars_payment_remains_refundable(postgres_user_id):
    charge = f"postgres-unmatched-refund:{abs(postgres_user_id)}"
    payload = f"postgres-unmatched-payload:{abs(postgres_user_id)}"
    assert record_telegram_payment_event(
        charge_id=charge,
        payload=payload,
        user_id=postgres_user_id,
        currency="XTR",
        amount=777,
        is_recurring=True,
        is_first_recurring=None,
        expires_at=None,
    )
    assert mark_telegram_payment_event_review(charge, "No matching local invoice intent")
    assert record_confirmed_payment_for_review(
        charge_id=charge,
        payload=payload,
        user_id=postgres_user_id,
        currency="XTR",
        amount=777,
        is_recurring=True,
        is_first_recurring=None,
        expires_at=None,
        reason="No matching local invoice intent",
    )
    payment = get_payment_by_charge_id(charge)
    assert payment["plan"] == "unmatched"
    assert payment["status"] == "paid"
    assert mark_payment_refund_pending(charge)
    assert mark_payment_refunded(charge)
    assert get_payment_by_charge_id(charge)["status"] == "refunded"
    assert get_subscription(postgres_user_id) is None
    assert list_confirmed_payment_reviews(postgres_user_id) == []
    assert get_telegram_payment_event_status(charge) == "processed"
    assert not has_unresolved_payment_activity(postgres_user_id)


def test_postgres_orphan_stars_refund_marker_blocks_checkout_until_refunded(postgres_user_id):
    charge = f"postgres-orphan-refund:{abs(postgres_user_id)}"
    payload = f"postgres-orphan-payload:{abs(postgres_user_id)}"
    assert record_orphan_star_payment_for_refund(
        charge, postgres_user_id, payload, 777
    )
    payment = get_payment_by_charge_id(charge)
    assert payment["plan"] == "unmatched"
    assert payment["currency"] == "XTR"
    assert payment["amount"] == 777
    assert has_unresolved_payment_activity(postgres_user_id)

    assert mark_payment_refund_pending(charge)
    assert mark_payment_refunded(charge)
    assert get_payment_by_charge_id(charge)["status"] == "refunded"
    assert not has_unresolved_payment_activity(postgres_user_id)


def test_postgres_stale_payment_event_reconciles_exact_existing_entitlement(postgres_user_id):
    user_id = postgres_user_id
    payload = f"postgres-stale-inbox:{abs(user_id)}"
    charge = f"postgres-stale-inbox-charge:{abs(user_id)}"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    renewal_charge = f"postgres-stale-inbox-renewal:{abs(user_id)}"
    renewal_expiry = expiry + timedelta(days=30)
    assert activate_subscription(
        charge_id=renewal_charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=renewal_expiry,
        is_first_recurring=False,
    )
    before = get_subscription(user_id)
    assert reconcile_payment_event_as_processed(charge)
    assert get_telegram_payment_event_status(charge) == "processed"
    after = get_subscription(user_id)
    assert after["expires_at"] == before["expires_at"]
    assert after["last_payment_charge_id"] == before["last_payment_charge_id"]
    assert not reconcile_payment_event_as_processed(charge)


def test_postgres_diagnostic_finalization_is_atomic_and_idempotent(postgres_user_id):
    user_id = postgres_user_id
    previous = UserAnswers(user_id=user_id, income=40_000, current_step="complete")
    storage.save_user(previous)
    answers = UserAnswers(
        user_id=user_id,
        income=80_000,
        essential_expenses=25_000,
        discretionary_expenses=10_000,
        debt_payment=5_000,
        savings=50_000,
        current_step="complete",
    )
    storage.save_progress(answers, "stability")
    result = diagnose(answers)
    titles = list(result.plan)

    assert finalize_diagnostic(answers, result, titles, horizon_days=30) is True
    assert storage.get_user(user_id) == answers
    assert storage.get_progress(user_id) is None
    assert len(get_financial_snapshots(user_id, limit=20)) == 1
    assert len(list_tasks(user_id)) == len(titles)

    existing = list_tasks(user_id)
    if existing:
        assert complete_task(user_id, existing[0]["task_id"])
    after_completion = list_tasks(user_id)
    assert finalize_diagnostic(answers, result, titles, horizon_days=30) is False
    assert len(get_financial_snapshots(user_id, limit=20)) == 1
    assert list_tasks(user_id) == after_completion


def test_postgres_finalization_accepts_tenth_answer_and_deduplication_metadata(
    postgres_user_id,
):
    user_id = postgres_user_id
    previous = UserAnswers(user_id=user_id, income=40_000, current_step="complete")
    storage.save_user(previous)
    persisted_answers = UserAnswers(
        user_id=user_id,
        income=80_000,
        essential_expenses=25_000,
        discretionary_expenses=10_000,
        debt_payment=5_000,
        savings=50_000,
        income_stability="stable",
        current_step="complete",
    )
    storage.save_progress(persisted_answers, "stability", 987656)
    final_answers = UserAnswers(
        user_id=user_id,
        income_kopecks=persisted_answers.income_kopecks,
        essential_expenses_kopecks=persisted_answers.essential_expenses_kopecks,
        discretionary_expenses_kopecks=persisted_answers.discretionary_expenses_kopecks,
        debt_payment_kopecks=persisted_answers.debt_payment_kopecks,
        savings_kopecks=persisted_answers.savings_kopecks,
        income_stability="нестабильный",
        current_step="complete",
    )
    result = diagnose(final_answers)

    assert finalize_diagnostic(final_answers, result, list(result.plan)) is True
    assert storage.get_user(user_id) == final_answers
    assert storage.get_progress(user_id) is None
    assert len(get_financial_snapshots(user_id, limit=20)) == 1


def test_postgres_progress_rejects_invalid_last_message_id_without_deleting_row(postgres_user_id):
    import json

    user_id = postgres_user_id
    answers = UserAnswers(user_id=user_id, current_step="income")
    storage.save_progress(answers, "income", 123)

    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT answers_json FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()
        payload = json.loads(row["answers_json"])
        payload["last_message_id"] = True
        raw_json = json.dumps(payload)
        storage._execute(
            conn,
            "UPDATE diagnostic_progress SET answers_json=? WHERE user_id=?",
            (raw_json, user_id),
        )
        conn.commit()

    with pytest.raises(storage.ProgressDataError, match="invalid"):
        storage.get_progress(user_id)

    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT answers_json FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()
    assert row["answers_json"] == raw_json


def test_postgres_progress_persists_last_telegram_message_id(postgres_user_id):
    user_id = postgres_user_id
    answers = UserAnswers(user_id=user_id, income=50_000, current_step="essential")

    storage.save_progress(answers, "essential", 987655)
    restored = storage.get_progress(user_id)

    assert restored == answers
    assert restored.last_message_id == 987655
    assert "last_message_id" not in __import__("dataclasses").asdict(restored)


def test_postgres_progress_rejects_json_step_mismatch_without_deleting_row(postgres_user_id):
    import json

    user_id = postgres_user_id
    answers = UserAnswers(user_id=user_id, income=50_000)
    storage.save_progress(answers, "stability")

    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT answers_json FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()
        payload = json.loads(row["answers_json"])
        payload["current_step"] = "income"
        storage._execute(
            conn,
            "UPDATE diagnostic_progress SET answers_json=? WHERE user_id=?",
            (json.dumps(payload), user_id),
        )
        conn.commit()

    with pytest.raises(storage.ProgressDataError, match="does not match"):
        storage.get_progress(user_id)

    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT current_step, answers_json FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()
    assert row["current_step"] == "stability"
    assert json.loads(row["answers_json"])["current_step"] == "income"


def test_postgres_progress_rejects_unsupported_step_without_deleting_row(postgres_user_id):
    user_id = postgres_user_id
    answers = UserAnswers(user_id=user_id, income=50_000)
    storage.save_progress(answers, "stability")

    with storage.get_db() as conn:
        storage._execute(
            conn,
            "UPDATE diagnostic_progress SET current_step=? WHERE user_id=?",
            ("unknown-step", user_id),
        )
        conn.commit()

    with pytest.raises(storage.ProgressDataError, match="unsupported"):
        storage.get_progress(user_id)

    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT current_step FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()
    assert row["current_step"] == "unknown-step"


def test_postgres_finalization_rejects_stale_in_memory_answers(postgres_user_id):
    import json

    user_id = postgres_user_id
    previous = UserAnswers(user_id=user_id, income=40_000, current_step="complete")
    storage.save_user(previous)
    answers = UserAnswers(
        user_id=user_id,
        income=80_000,
        essential_expenses=25_000,
        current_step="complete",
    )
    storage.save_progress(answers, "stability")
    result = diagnose(answers)

    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT answers_json FROM diagnostic_progress WHERE user_id=?",
            (user_id,),
        ).fetchone()
        payload = json.loads(row["answers_json"])
        payload["income_kopecks"] += 100
        storage._execute(
            conn,
            "UPDATE diagnostic_progress SET answers_json=? WHERE user_id=?",
            (json.dumps(payload), user_id),
        )
        conn.commit()

    with pytest.raises(storage.StorageError, match="do not match persisted progress"):
        finalize_diagnostic(answers, result, list(result.plan))

    assert storage.get_user(user_id) == previous
    assert storage.get_progress(user_id).income_kopecks == answers.income_kopecks + 100
    assert get_financial_snapshots(user_id, limit=20) == []


def test_postgres_repeated_diagnostic_preserves_previous_profile_and_replaces_open_plan(
    postgres_user_id, monkeypatch
):
    from datetime import datetime, timezone
    import commercial_storage

    base = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = postgres_user_id
    first = UserAnswers(
        user_id=user_id,
        income=70_000,
        essential_expenses=28_000,
        discretionary_expenses=9_000,
        debt_payment=5_000,
        savings=35_000,
        income_stability="стабильный",
        current_step="complete",
    )
    storage.save_progress(first, "stability")
    first_titles = ["Первый план: задача A", "Первый план: задача B"]
    assert finalize_diagnostic(first, diagnose(first), first_titles) is True

    first_tasks = list_tasks(user_id)
    assert len(first_tasks) == 2
    assert all(len(task["task_id"]) == 32 for task in first_tasks)
    first_plan_id = get_plan_calendar(user_id)[0]["plan_id"]
    assert {task["plan_id"] for task in get_plan_calendar(user_id)} == {first_plan_id}
    completed_id = first_tasks[0]["task_id"]
    assert complete_task(user_id, completed_id)
    previous_profile = storage.get_user(user_id)

    second = UserAnswers(
        user_id=user_id,
        income=110_000,
        essential_expenses=40_000,
        discretionary_expenses=7_000,
        debt_payment=15_000,
        savings=80_000,
        has_overdue=True,
        income_stability="нестабильный",
        current_step="complete",
    )
    second_titles = ["Второй план: приоритет 1", "Второй план: приоритет 2"]
    storage.save_progress(second, "stability")

    assert storage.get_user(user_id) == previous_profile
    assert storage.get_progress(user_id).income_kopecks == second.income_kopecks

    assert finalize_diagnostic(second, diagnose(second), second_titles) is True
    second_plan_id = get_plan_calendar(user_id)[0]["plan_id"]
    assert first_plan_id != second_plan_id
    assert storage.get_user(user_id) == second
    assert storage.get_progress(user_id) is None
    assert len(get_financial_snapshots(user_id, limit=20)) == 2

    tasks = list_tasks(user_id)
    assert {task["title"] for task in tasks} == set(second_titles)
    assert all(task["status"] == "open" for task in tasks)
    assert task_progress(user_id) == (0, len(second_titles))
    with storage.get_db() as conn:
        archived = storage._execute(
            conn,
            "SELECT task_id,title,status FROM action_tasks WHERE user_id=? "
            "AND status IN ('archived','archived_done') ORDER BY title",
            (user_id,),
        ).fetchall()
    assert {task["title"] for task in archived} == set(first_titles)
    assert {task["task_id"] for task in archived} == {task["task_id"] for task in first_tasks}
    assert {task["status"] for task in archived} == {"archived", "archived_done"}
    assert sum(task["status"] == "archived_done" for task in archived) == 1
    history = get_plan_history(user_id)
    assert len(history) == 1
    assert history[0]["plan_id"] == first_plan_id
    assert history[0]["next_revision_source"] == "diagnostic_refresh"
    assert history[0]["previous_open_count"] == 1
    assert history[0]["previous_done_count"] == 1
    assert history[0]["new_task_count"] == 2
    assert not complete_task(user_id, completed_id)
    assert task_progress(user_id) == (0, len(second_titles))



def test_postgres_plan_calendar_and_history_preserve_completed_tasks_when_replanning(
    postgres_user_id, monkeypatch
):
    from datetime import datetime, timedelta, timezone
    import commercial_storage

    base = datetime(2026, 12, 1, tzinfo=timezone.utc)
    moments = iter([base, base + timedelta(days=1), base + timedelta(days=2)])
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: next(moments))
    user_id = postgres_user_id

    assert add_plan_tasks(user_id, ["Составить бюджет", "Проверить расходы"], 30) == 2
    first_plan = get_plan_calendar(user_id)
    assert len(first_plan) == 2
    assert complete_task(user_id, first_plan[0]["task_id"]) is True

    assert add_plan_tasks(user_id, ["Повторно оценить бюджет"], 90) == 1
    current = get_plan_calendar(user_id)
    assert len(current) == 1
    assert current[0]["title"] == "Повторно оценить бюджет"
    assert current[0]["status"] == "open"

    history = get_plan_history(user_id)
    assert len(history) == 1
    assert history[0]["total"] == 2
    assert history[0]["completed"] == 1


def test_postgres_user_confirmed_archived_task_carry_forward(
    postgres_user_id, monkeypatch
):
    from datetime import datetime, timezone, timedelta
    import commercial_storage

    base = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = postgres_user_id

    assert add_plan_tasks(user_id, ["Сверить расходы", "Проверить долги"], 30) == 2
    old_tasks = get_plan_calendar(user_id)
    carried_source = old_tasks[0]
    completed_source = old_tasks[1]
    assert complete_task(user_id, completed_source["task_id"]) is True

    assert add_plan_tasks(user_id, ["Новый приоритет"], 30) == 1
    archived = get_archived_open_tasks(user_id)
    assert [task["task_id"] for task in archived] == [carried_source["task_id"]]

    new_task_id = carry_forward_archived_task(user_id, carried_source["task_id"], 7)
    assert new_task_id
    current = get_plan_calendar(user_id)
    carried = next(task for task in current if task["task_id"] == new_task_id)
    assert carried["title"] == carried_source["title"]
    assert carried["status"] == "open"
    assert carried["due_at"] == (base + timedelta(days=7)).isoformat()
    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT schedule_locked,supersedes_task_id FROM action_tasks WHERE task_id=?",
            (new_task_id,),
        ).fetchone()
        old_row = storage._execute(
            conn, "SELECT status FROM action_tasks WHERE task_id=?",
            (carried_source["task_id"],),
        ).fetchone()
    assert row["schedule_locked"] == 1
    assert row["supersedes_task_id"] == carried_source["task_id"]
    assert old_row["status"] == "archived"
    assert get_archived_open_tasks(user_id) == []
    assert carry_forward_archived_task(user_id, carried_source["task_id"], 7) is None


def test_postgres_plan_revision_records_previous_and_new_task_counts(
    postgres_user_id, monkeypatch
):
    from datetime import datetime, timezone
    import commercial_storage

    base = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = postgres_user_id

    assert add_plan_tasks(user_id, ["Первая задача", "Вторая задача"], 30) == 2
    first = get_plan_calendar(user_id)
    assert complete_task(user_id, first[0]["task_id"]) is True

    assert add_plan_tasks(user_id, ["Новый приоритет"], 30) == 1
    history = get_plan_history(user_id)
    assert len(history) == 1
    revision = history[0]
    assert revision["next_revision_source"] == "manual_rebuild"
    assert revision["previous_open_count"] == 1
    assert revision["previous_done_count"] == 1
    assert revision["new_task_count"] == 1
    assert revision["total"] == 2
    assert revision["completed"] == 1


def test_postgres_plan_history_keeps_generations_with_identical_created_at(
    postgres_user_id, monkeypatch
):
    from datetime import datetime, timezone
    import commercial_storage

    same_moment = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: same_moment)
    user_id = postgres_user_id

    assert add_plan_tasks(user_id, ["Первый план — бюджет", "Первый план — расходы"], 30) == 2
    first_tasks = get_plan_calendar(user_id)
    first_plan_id = first_tasks[0]["plan_id"]
    assert {task["plan_id"] for task in first_tasks} == {first_plan_id}
    assert add_plan_tasks(user_id, ["Второй план — долги"], 30) == 1
    second_plan_id = get_plan_calendar(user_id)[0]["plan_id"]

    history = get_plan_history(user_id)
    assert first_plan_id != second_plan_id
    assert len(history) == 1
    assert history[0]["plan_id"] == first_plan_id
    assert history[0]["total"] == 2

    assert add_plan_tasks(user_id, ["Третий план — резерв"], 30) == 1
    history = get_plan_history(user_id)
    assert len(history) == 2
    assert {item["plan_id"] for item in history} == {first_plan_id, second_plan_id}


def test_postgres_plan_task_rescheduling_updates_only_open_task(postgres_user_id, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import commercial_storage

    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = postgres_user_id

    assert add_plan_tasks(user_id, ["Проверить бюджет"], 30) == 1
    task = get_plan_calendar(user_id)[0]
    assert reschedule_task(user_id, task["task_id"], 7) is True
    moved = get_plan_calendar(user_id)[0]
    assert moved["due_at"] == (base + timedelta(days=7)).isoformat()

    assert complete_task(user_id, task["task_id"]) is True
    assert reschedule_task(user_id, task["task_id"], 3) is False
    with pytest.raises(ValueError, match="between 1 and 30"):
        reschedule_task(user_id, task["task_id"], 0)


def test_postgres_task_reminders_follow_due_date_reschedule_and_completion(postgres_user_id, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import commercial_storage

    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = postgres_user_id
    assert add_plan_tasks(user_id, ["Проверить бюджет"], 30) == 1
    task = get_plan_calendar(user_id)[0]
    set_reminders(user_id, True)

    with storage.get_db() as conn:
        storage._execute(
            conn,
            "UPDATE task_reminders SET next_at=? WHERE task_id=? AND user_id=?",
            ("2000-01-01T00:00:00+00:00", task["task_id"], user_id),
        )
        conn.commit()

    due = get_due_task_reminders()
    assert any(row["task_id"] == task["task_id"] for row in due)
    assert is_task_reminder_due(user_id, task["task_id"]) is True
    advance_task_reminder(user_id, task["task_id"])
    assert is_task_reminder_due(user_id, task["task_id"]) is False

    assert reschedule_task(user_id, task["task_id"], 5) is True
    with storage.get_db() as conn:
        row = storage._execute(
            conn,
            "SELECT next_at,last_sent_at,enabled FROM task_reminders WHERE task_id=?",
            (task["task_id"],),
        ).fetchone()
    assert row["next_at"] == (base + timedelta(days=5)).isoformat()
    assert row["last_sent_at"] is None
    assert row["enabled"] == 1

    assert complete_task(user_id, task["task_id"]) is True
    assert is_task_reminder_due(user_id, task["task_id"]) is False


def test_postgres_reminder_enable_due_recheck_advance_and_disable(postgres_user_id):
    user_id = postgres_user_id

    set_reminders(user_id, True)
    assert not is_reminder_due(user_id)
    assert user_id not in get_due_reminders(limit=1000)

    with storage.get_db() as conn:
        storage._execute(
            conn,
            "UPDATE user_reminders SET next_at=? WHERE user_id=?",
            ("2000-01-01T00:00:00+00:00", user_id),
        )
        conn.commit()

    assert is_reminder_due(user_id)
    assert user_id in get_due_reminders(limit=1000)
    advance_reminder(user_id)
    assert not is_reminder_due(user_id)

    set_reminders(user_id, False)
    assert user_id not in get_due_reminders(limit=1000)
    assert not is_reminder_due(user_id)


def test_postgres_ai_settlement_keeps_ledger_reserved_when_usage_is_inconsistent(
    postgres_user_id, monkeypatch
):
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "10")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "2.00")
    short_period = "2099-01-short"
    missing_period = "2099-01-missing"

    short_id = begin_ai_request(postgres_user_id, 5, 80, short_period)
    missing_id = begin_ai_request(postgres_user_id, 5, 70, missing_period)
    assert short_id and missing_id

    with storage.get_db() as conn:
        conn.execute(
            "UPDATE ai_usage SET cost_kopecks=79 WHERE user_id=%s AND period=%s",
            (postgres_user_id, short_period),
        )
        conn.execute(
            "DELETE FROM ai_usage WHERE user_id=%s AND period=%s",
            (postgres_user_id, missing_period),
        )
        conn.commit()

    assert not settle_ai_request_by_id(short_id, 100, 20, 15)
    assert not settle_ai_request_by_id(missing_id, 100, 20, 15)

    with storage.get_db() as conn:
        short_ledger = conn.execute(
            "SELECT status,input_tokens,actual_cost_kopecks FROM ai_requests WHERE request_id=%s",
            (short_id,),
        ).fetchone()
        missing_ledger = conn.execute(
            "SELECT status,input_tokens,actual_cost_kopecks FROM ai_requests WHERE request_id=%s",
            (missing_id,),
        ).fetchone()
        short_usage = conn.execute(
            "SELECT cost_kopecks,input_tokens FROM ai_usage WHERE user_id=%s AND period=%s",
            (postgres_user_id, short_period),
        ).fetchone()

    assert short_ledger["status"] == "reserved"
    assert short_ledger["input_tokens"] == 0
    assert short_ledger["actual_cost_kopecks"] is None
    assert missing_ledger["status"] == "reserved"
    assert short_usage["cost_kopecks"] == 79
    assert short_usage["input_tokens"] == 0


def test_postgres_stale_payment_event_reconciliation_refuses_payment_in_refund_pending(postgres_db):
    user_id = 8831
    payload = "pg-stale-inbox-refund-pending"
    charge = "pg-stale-inbox-refund-pending-charge"
    expiry = utc_now() + timedelta(days=30)
    assert create_payment_intent(user_id, "helper", 300, payload)
    assert record_telegram_payment_event(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        currency="XTR",
        amount=300,
        is_recurring=True,
        is_first_recurring=True,
        expires_at=expiry,
    )
    assert activate_subscription(
        charge_id=charge,
        payload=payload,
        user_id=user_id,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert mark_payment_refund_pending(charge)
    assert not reconcile_payment_event_as_processed(charge)
    assert get_telegram_payment_event_status(charge) == "received"
    assert get_subscription(user_id)["status"] == "active"



def test_postgres_reminder_interval_is_persistent_and_controls_repeat(postgres_user_id):
    user_id = postgres_user_id
    assert get_reminder_interval_hours(user_id) == 24
    assert set_reminder_interval_hours(user_id, 48)
    assert get_reminder_interval_hours(user_id) == 48
    set_reminders(user_id, True)
    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT interval_hours,next_at FROM user_reminders WHERE user_id=?",
            (user_id,),
        ).fetchone()
    assert row["interval_hours"] == 48
    assert datetime.fromisoformat(row["next_at"]).astimezone(ZoneInfo("UTC")).strftime("%H:%M") == "09:00"
    advance_reminder(user_id)
    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT next_at FROM user_reminders WHERE user_id=?", (user_id,)
        ).fetchone()
    assert datetime.fromisoformat(row["next_at"]).astimezone(ZoneInfo("UTC")).strftime("%H:%M") == "09:00"
    with storage.get_db() as conn:
    with storage.get_db() as conn:
            conn.execute(
                "INSERT INTO action_tasks (task_id,user_id,title,due_at,status,created_at) "
                "VALUES (?,?,?,?,?,?)",
                ("pg-reminder-interval", user_id, "Проверить бюджет", utc_now().isoformat(), "open", utc_now().isoformat()),
            )
            conn.execute(
                "INSERT INTO task_reminders (task_id,user_id,enabled,next_at,last_sent_at) "
                "VALUES (?,?,1,?,?)",
                ("pg-reminder-interval", user_id, utc_now().isoformat(), (utc_now()-timedelta(hours=1)).isoformat()),
            )
            conn.commit()
    assert datetime.fromisoformat(row["next_at"]) - utc_now() > timedelta(hours=47)
    advance_task_reminder(user_id, "pg-reminder-interval")
    with storage.get_db() as conn:
        task = conn.execute(
            "SELECT next_at,last_sent_at FROM task_reminders WHERE task_id=?",
            ("pg-reminder-interval",),
        ).fetchone()
    assert datetime.fromisoformat(task["next_at"]) - datetime.fromisoformat(task["last_sent_at"]) == timedelta(hours=48)
    with pytest.raises(ValueError):
        set_reminder_interval_hours(user_id, 36)


def test_postgres_reminder_schedule_uses_selected_timezone_and_local_time(postgres_user_id):
    user_id = postgres_user_id
    assert set_reminder_timezone(user_id, "Europe/Moscow")
    assert set_reminder_daily_time(user_id, "09:15")
    set_reminders(user_id, True)
    with storage.get_db() as conn:
        row = conn.execute(
            "SELECT next_at,timezone_name,daily_time FROM user_reminders WHERE user_id=?",
            (user_id,),
        ).fetchone()
    local_next = datetime.fromisoformat(row["next_at"]).astimezone(ZoneInfo("Europe/Moscow"))
    assert row["timezone_name"] == "Europe/Moscow"
    assert row["daily_time"] == "09:15"
    assert local_next.strftime("%H:%M") == "09:15"




@pytest.mark.parametrize("invalid_titles", [[], [" "], [None], ["x" * 501]])
def test_postgres_invalid_replacement_plan_preserves_active_tasks(postgres_user_id, invalid_titles):
    user_id = postgres_user_id
    assert add_plan_tasks(user_id, ["Существующая задача"], 30) == 1
    before = get_plan_calendar(user_id)

    with pytest.raises(ValueError):
        add_plan_tasks(user_id, invalid_titles, 30)

    after = get_plan_calendar(user_id)
    assert len(after) == 1
    assert after[0]["task_id"] == before[0]["task_id"]
    assert after[0]["title"] == "Существующая задача"
    assert after[0]["status"] == "open"
    assert get_plan_history(user_id) == []


def test_postgres_finalize_keeps_all_tasks_and_exact_90_day_checkpoints(postgres_user_id, monkeypatch):
    import commercial_storage
    from datetime import datetime, timedelta, timezone

    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: base)
    user_id = postgres_user_id
    answers = UserAnswers(
        user_id=user_id,
        income=80_000,
        essential_expenses=25_000,
        discretionary_expenses=10_000,
        debt_payment=5_000,
        savings=50_000,
        income_stability="стабильный",
        current_step="complete",
    )
    storage.save_progress(answers, "stability")
    titles = [f"Приоритетное действие {index}" for index in range(1, 13)]
    titles.extend([
        "Контрольная точка 30 дней: пересмотри бюджет и отметь изменения.",
        "Контрольная точка 60 дней: проверь динамику долгов и резерва.",
        "Контрольная точка 90 дней: повтори диагностику и обнови план.",
    ])

    assert finalize_diagnostic(answers, diagnose(answers), titles, horizon_days=90) is True
    tasks = get_plan_calendar(user_id)
    assert len(tasks) == len(titles)
    by_title = {task["title"]: task for task in tasks}
    assert set(by_title) == set(titles)
    for day in (30, 60, 90):
        title = next(title for title in titles if f"Контрольная точка {day} дней:" in title)
        assert datetime.fromisoformat(by_title[title]["due_at"]) == base + timedelta(days=day)


def test_postgres_adaptive_calendar_preserves_milestones_and_manual_deadlines(postgres_user_id, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import commercial_storage

    base = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    clock = [base]
    monkeypatch.setattr(commercial_storage, "utc_now", lambda: clock[0])
    user_id = postgres_user_id
    titles = [
        "Составить бюджет",
        "Проверить расходы",
        "Сверить обязательные платежи",
        "Контрольная точка 30 дней: пересмотри бюджет",
        "Подготовить резерв",
    ]
    assert add_plan_tasks(user_id, titles, 30) == len(titles)
    original = {task["title"]: task for task in get_plan_calendar(user_id)}
    clock[0] = base + timedelta(days=25)

    assert rebalance_overdue_tasks(user_id) >= 2
    assert rebalance_overdue_tasks(user_id) == 0
    updated = {task["title"]: task for task in get_plan_calendar(user_id)}
    assert datetime.fromisoformat(updated["Составить бюджет"]["due_at"]) >= clock[0]
    assert datetime.fromisoformat(updated["Проверить расходы"]["due_at"]) > datetime.fromisoformat(updated["Составить бюджет"]["due_at"])
    assert updated["Контрольная точка 30 дней: пересмотри бюджет"]["due_at"] == original["Контрольная точка 30 дней: пересмотри бюджет"]["due_at"]

    manual = next(task for task in get_plan_calendar(user_id) if task["title"] == "Подготовить резерв")
    assert reschedule_task(user_id, manual["task_id"], 7) is True
    manual_due = next(
        task["due_at"] for task in get_plan_calendar(user_id)
        if task["task_id"] == manual["task_id"]
    )
    clock[0] += timedelta(days=10)
    rebalance_overdue_tasks(user_id)
    assert next(
        task["due_at"] for task in get_plan_calendar(user_id)
        if task["task_id"] == manual["task_id"]
    ) == manual_due


def test_postgres_operational_queue_summary_reads_all_queue_tables(postgres_user_id):
    summary = get_operational_queue_summary()
    assert {row["queue"] for row in summary} == {
        "payment_events",
        "payment_reviews",
        "refunds_pending",
        "payment_recovery",
        "subscription_cancellation",
        "ai_requests",
        "ai_reconciliation",
        "subscription_chains_review",
        "payment_intents",
        "expired_payment_intents",
    }
    assert all(type(row["count"]) is int and row["count"] >= 0 for row in summary)


def test_postgres_account_deletion_retains_payment_audit_records(postgres_user_id):
    user_id = postgres_user_id
    charge_id = f"delete-account-charge:{user_id}"
    payload = f"delete-account-payload:{user_id}"
    storage.save_user(UserAnswers(user_id=user_id, income=61000, current_step="complete"))
    storage.save_progress(UserAnswers(user_id=user_id, income=62000), "income")

    with storage.get_db() as conn:
        conn.execute(
            "INSERT INTO financial_snapshots "
            "(snapshot_id,user_id,recorded_at,income_kopecks,balance_kopecks,risk_level) "
            "VALUES (%s,%s,'2026-12-23',6100000,1000000,'medium')",
            (f"delete-account-snapshot:{user_id}",user_id),
        )
        conn.execute(
            "INSERT INTO action_plan_revisions (plan_id,user_id,source,created_at,new_task_count) "
            "VALUES (%s,%s,'diagnostic','2026-12-23',1)",
            (f"delete-account-plan:{user_id}",user_id),
        )
        conn.execute(
            "INSERT INTO plan_diagnostic_links "
            "(plan_id,user_id,snapshot_id,recorded_at,income_kopecks,balance_kopecks,risk_level) "
            "VALUES (%s,%s,%s,'2026-12-23',6100000,1000000,'medium')",
            (f"delete-account-plan:{user_id}",user_id,f"delete-account-snapshot:{user_id}"),
        )
        conn.execute(
            "INSERT INTO action_tasks (task_id,user_id,title,due_at,status,created_at) "
            "VALUES (%s,%s,'Delete test','2027-01-01','open','2026-12-23')",
            (f"delete-account-task:{user_id}",user_id),
        )
        conn.execute(
            "INSERT INTO task_schedule_events "
            "(event_id,task_id,user_id,old_due_at,new_due_at,source,created_at) "
            "VALUES (%s,%s,%s,'2026-12-30','2027-01-01','manual','2026-12-23')",
            (f"delete-account-event:{user_id}",f"delete-account-task:{user_id}",user_id),
        )
        conn.execute(
            "INSERT INTO user_reminders (user_id,enabled,next_at,updated_at) "
            "VALUES (%s,1,'2027-01-01','2026-12-23')",
            (user_id,),
        )
        conn.execute(
            "INSERT INTO task_reminders (task_id,user_id,enabled,next_at) "
            "VALUES (%s,%s,1,'2027-01-01')",
            (f"delete-account-task:{user_id}",user_id),
        )
        conn.execute("INSERT INTO ai_consents (user_id,consented_at) VALUES (%s,'2026-12-23')",(user_id,))
        conn.execute(
            "INSERT INTO ai_usage (user_id,period,request_count) VALUES (%s,'2026-12',1)",
            (user_id,),
        )
        ai_request_id = f"delete-account-ai:{user_id}"
        conn.execute(
            "INSERT INTO ai_requests (request_id,user_id,period,reserve_kopecks,status,created_at) "
            "VALUES (%s,%s,'2026-12',100,'reserved','2026-12-23')",
            (ai_request_id,user_id),
        )
        conn.execute(
            "INSERT INTO ai_request_reconciliation_confirmations "
            "(request_id,admin_id,created_at,status) VALUES (%s,9001,'2026-12-23','pending')",
            (ai_request_id,),
        )
        conn.execute(
            "INSERT INTO expense_breakdowns (user_id,data_json,updated_at,expires_at) "
            "VALUES (%s,'{}','2026-12-23','2027-01-22')",
            (user_id,),
        )
        conn.execute(
            "INSERT INTO payment_intents (payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (%s,%s,'helper','XTR',300,'pending','2026-12-23')",
            (f"delete-account-intent:{user_id}",user_id),
        )
        conn.execute(
            "INSERT INTO payment_recovery_confirmations "
            "(charge_id,user_id,admin_id,auto_renew,created_at,status) "
            "VALUES (%s,%s,9001,1,'2026-12-23','pending')",
            (f"delete-account-recovery:{user_id}",user_id),
        )
        conn.execute(
            "INSERT INTO terms_acceptances (user_id,accepted_at,version) VALUES (%s,'2026-12-23','test-v1')",
            (user_id,),
        )
        conn.execute(
            "INSERT INTO privacy_acceptances (user_id,accepted_at,version) VALUES (%s,'2026-12-23','test-v1')",
            (user_id,),
        )
        conn.execute(
            "INSERT INTO payments "
            "(charge_id,payload,user_id,plan,currency,amount,status,created_at) "
            "VALUES (%s,%s,%s,'helper','XTR',300,'paid','2026-12-23')",
            (charge_id,payload,user_id),
        )
        conn.execute(
            "INSERT INTO subscriptions "
            "(user_id,plan,status,starts_at,expires_at,telegram_charge_id,auto_renew,last_payment_charge_id,updated_at) "
            "VALUES (%s,'helper','active','2026-12-23','2027-01-22',%s,1,%s,'2026-12-23')",
            (user_id,charge_id,charge_id),
        )
        conn.execute(
            "INSERT INTO telegram_subscription_chains "
            "(initial_charge_id,user_id,invoice_payload,plan,currency,amount,last_charge_id,starts_at,expires_at,auto_renew,state,created_at,updated_at) "
            "VALUES (%s,%s,%s,'helper','XTR',300,%s,'2026-12-23','2027-01-22','enabled','active','2026-12-23','2026-12-23')",
            (charge_id,user_id,payload,charge_id),
        )
        conn.execute(
            "INSERT INTO telegram_payment_events "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,status,received_at) "
            "VALUES (%s,%s,%s,'XTR',300,0,0,'processed','2026-12-23')",
            (charge_id,user_id,payload),
        )
        conn.execute(
            "INSERT INTO confirmed_payment_reviews "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,reason,status,created_at) "
            "VALUES (%s,%s,%s,'XTR',300,0,0,'verified','resolved','2026-12-23')",
            (charge_id,user_id,payload),
        )
        conn.execute(
            "INSERT INTO subscription_cancel_confirmations "
            "(initial_charge_id,user_id,admin_id,created_at,status) "
            "VALUES (%s,%s,9001,'2026-12-23','completed')",
            (charge_id,user_id),
        )
        conn.execute(
            "INSERT INTO payment_user_locks (user_id) VALUES (%s) "
            "ON CONFLICT(user_id) DO NOTHING",
            (user_id,),
        )
        conn.commit()

    assert mark_subscription_cancelled(user_id, charge_id) is True
    delete_account_data(user_id)

    with storage.get_db() as conn:
        for table in (
            "user_answers", "diagnostic_progress", "financial_snapshots",
            "action_plan_revisions", "plan_diagnostic_links", "action_tasks",
            "task_schedule_events", "user_reminders", "task_reminders",
            "ai_consents", "ai_usage", "ai_requests", "ai_request_reconciliation_confirmations",
            "expense_breakdowns", "payment_intents", "payment_recovery_confirmations",
            "terms_acceptances", "privacy_acceptances",
        ):
            if table == "ai_request_reconciliation_confirmations":
                assert conn.execute(
                    "SELECT COUNT(*) FROM ai_request_reconciliation_confirmations WHERE request_id=%s",
                    (f"delete-account-ai:{user_id}",),
                ).fetchone()["count"] == 0
            else:
                assert conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE user_id=%s",
                    (user_id,),
                ).fetchone()["count"] == 0
        subscription = conn.execute(
            "SELECT status,auto_renew FROM subscriptions WHERE user_id=%s",
            (user_id,),
        ).fetchone()
        assert (subscription["status"], subscription["auto_renew"]) == ("cancelled", 0)
        for table in (
            "payments",
            "telegram_subscription_chains",
            "telegram_payment_events",
            "confirmed_payment_reviews",
            "subscription_cancel_confirmations",
            "payment_user_locks",
        ):
            assert conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id=%s",
                (user_id,),
            ).fetchone()["count"] == 1
        chain = conn.execute(
            "SELECT auto_renew FROM telegram_subscription_chains WHERE initial_charge_id=%s",
            (charge_id,),
        ).fetchone()
        assert chain["auto_renew"] == "disabled"

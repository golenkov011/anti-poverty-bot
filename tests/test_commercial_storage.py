from datetime import timedelta

import pytest

import storage
from commercial_storage import (
    accept_terms,
    activate_subscription,
    add_plan_tasks,
    complete_task,
    consume_ai_quota,
    create_payment_intent,
    get_payment_intent,
    get_subscription,
    get_payment_by_charge_id,
    mark_payment_refunded,
    get_financial_snapshots,
    record_financial_snapshot,
    has_accepted_terms,
    has_ai_consent,
    init_commercial_db,
    list_tasks,
    mark_subscription_cancelled,
    revoke_ai_consent,
    set_ai_consent,
    set_reminders,
    task_progress,
    utc_now,
)


@pytest.fixture
def commercial_db(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "commercial.sqlite3"))
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    init_commercial_db()


def test_payment_intent_and_subscription_activation_are_idempotent(commercial_db):
    create_payment_intent(123, "helper", 300, "payload-123")
    intent = get_payment_intent("payload-123")
    assert intent["status"] == "pending"
    assert intent["amount"] == 300

    expiry = utc_now() + timedelta(days=30)
    assert activate_subscription(
        charge_id="charge-1",
        payload="payload-123",
        user_id=123,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert not activate_subscription(
        charge_id="charge-1",
        payload="payload-123",
        user_id=123,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry,
    )
    assert get_subscription(123)["plan"] == "helper"

    # A recurring charge extends access but keeps the original charge ID,
    # which Telegram requires when the bot cancels auto-renewal.
    assert activate_subscription(
        charge_id="charge-2",
        payload="payload-123",
        user_id=123,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=expiry + timedelta(days=30),
    )
    renewed = get_subscription(123)
    assert renewed["telegram_charge_id"] == "charge-1"
    mark_subscription_cancelled(123)
    assert get_subscription(123)["auto_renew"] == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"user_id": 999},
        {"plan": "premium"},
        {"currency": "RUB"},
        {"amount": 301},
    ],
)
def test_subscription_rejects_mismatched_payment_intent(commercial_db, kwargs):
    create_payment_intent(123, "helper", 300, "payload-123")
    values = {
        "charge_id": "charge-2",
        "payload": "payload-123",
        "user_id": 123,
        "plan": "helper",
        "currency": "XTR",
        "amount": 300,
        "expires_at": utc_now() + timedelta(days=30),
    }
    values.update(kwargs)
    with pytest.raises(ValueError):
        activate_subscription(**values)
    assert get_subscription(123) is None


def test_refund_is_recorded_and_revokes_subscription(commercial_db):
    create_payment_intent(777, "helper", 300, "refund-payload")
    activate_subscription(
        charge_id="refund-charge",
        payload="refund-payload",
        user_id=777,
        plan="helper",
        currency="XTR",
        amount=300,
        expires_at=utc_now() + timedelta(days=30),
    )
    assert get_payment_by_charge_id("refund-charge")["status"] == "paid"
    assert mark_payment_refunded("refund-charge")
    assert get_payment_by_charge_id("refund-charge")["status"] == "refunded"
    assert get_subscription(777) is None


def test_action_plan_and_progress(commercial_db):
    assert add_plan_tasks(123, ["Составить бюджет", "Проверить расходы"]) == 2
    tasks = list_tasks(123)
    assert len(tasks) == 2
    assert task_progress(123) == (0, 2)
    assert complete_task(123, tasks[0]["task_id"])
    assert not complete_task(123, tasks[0]["task_id"])
    assert task_progress(123) == (1, 2)


def test_ai_consent_and_monthly_quota(commercial_db):
    assert not has_ai_consent(123)
    set_ai_consent(123)
    assert has_ai_consent(123)
    assert consume_ai_quota(123, 2)
    assert consume_ai_quota(123, 2)
    assert not consume_ai_quota(123, 2)
    revoke_ai_consent(123)
    assert not has_ai_consent(123)


def test_terms_acceptance(commercial_db):
    assert not has_accepted_terms(123)
    accept_terms(123)
    assert has_accepted_terms(123)
    assert not has_accepted_terms(123, "future-version")


def test_reminders_are_disabled_by_default_and_can_be_enabled(commercial_db):
    from commercial_storage import get_due_reminders, set_reminders
    assert get_due_reminders() == []
    set_reminders(123, True)
    # First reminder is scheduled 24 hours in the future.
    assert 123 not in get_due_reminders()
    set_reminders(123, False)
    assert 123 not in get_due_reminders()



def test_financial_snapshots_are_kept_as_history(commercial_db):
    from types import SimpleNamespace
    from models import UserAnswers

    answers = UserAnswers(user_id=123, income=50000)
    first = SimpleNamespace(
        balance_kopecks=1000000,
        debt_ratio=None,
        reserve_months=None,
        level="medium",
    )
    second = SimpleNamespace(
        balance_kopecks=1500000,
        debt_ratio="0.2",
        reserve_months="1.5",
        level="low",
    )
    record_financial_snapshot(123, answers, first)
    record_financial_snapshot(123, answers, second)
    snapshots = get_financial_snapshots(123)
    assert len(snapshots) == 2
    assert {row["balance_kopecks"] for row in snapshots} == {1000000, 1500000}



def test_premium_plan_supports_90_day_horizon(commercial_db):
    from datetime import datetime, timezone

    assert add_plan_tasks(321, ["Шаг 1", "Шаг 2", "Контрольная точка"], horizon_days=90) == 3
    tasks = list_tasks(321)
    latest_due = max(datetime.fromisoformat(row["due_at"]) for row in tasks)
    assert 85 <= (latest_due - datetime.now(timezone.utc)).days <= 91
    with pytest.raises(ValueError):
        add_plan_tasks(321, ["bad"], horizon_days=120)

from contextlib import nullcontext
from types import SimpleNamespace

import commercial


class FakeMessage:
    def __init__(self, text, user_id=123):
        self.text = text
        self.from_user = SimpleNamespace(id=user_id)
        self.answers = []

    async def answer(self, text):
        self.answers.append(text)


def test_ai_consent_cannot_be_granted_before_privacy_consent(monkeypatch):
    attempted = []

    def reject_without_privacy(**kwargs):
        attempted.append(kwargs)
        raise PermissionError("privacy consent required")

    uow = SimpleNamespace(
        authorization_fence=SimpleNamespace(
            lock_authorization_fence=lambda user_id: None,
        ),
        ai_consent=SimpleNamespace(set_ai_consent=reject_without_privacy),
    )
    manager = SimpleNamespace(user_data_unit_of_work=lambda: nullcontext(uow))
    monkeypatch.setattr(commercial, "_user_data_transaction_manager", lambda: manager)

    message = FakeMessage("/ai_consent")
    import asyncio
    asyncio.run(commercial.ai_consent(message))

    assert len(attempted) == 1
    assert "/privacy" in message.answers[-1]
    assert "/accept_privacy" in message.answers[-1]


def test_ai_question_is_not_processed_after_privacy_consent_is_withdrawn(monkeypatch):
    subscription_lookups = []
    ai_consent_reads = []
    uow = SimpleNamespace(
        authorization_fence=SimpleNamespace(
            lock_authorization_fence=lambda user_id: None,
        ),
        privacy_consent=SimpleNamespace(
            authorize_sensitive_data_delivery=lambda **kwargs: False,
        ),
        ai_consent=SimpleNamespace(
            has_ai_consent=lambda **kwargs: ai_consent_reads.append(kwargs) or False,
        ),
        paid_followup=SimpleNamespace(
            get_progress_snapshot=lambda **kwargs: subscription_lookups.append(kwargs),
        ),
    )
    manager = SimpleNamespace(user_data_unit_of_work=lambda: __import__("contextlib").nullcontext(uow))
    monkeypatch.setattr(commercial, "_user_data_transaction_manager", lambda: manager)

    message = FakeMessage("/ask Как сократить расходы?")
    import asyncio
    asyncio.run(commercial.ask_ai(message))

    assert ai_consent_reads
    assert subscription_lookups == []
    assert "не передаётся ИИ" in message.answers[-1]


def test_uncertain_ai_provider_failure_keeps_real_uow_reservation_for_reconciliation(
    monkeypatch,
):
    import asyncio
    import sqlite3
    import uuid
    from datetime import datetime, timedelta, timezone

    from sqlite_payment_capabilities import create_sqlite_transaction_manager

    class SharedMemoryDatabase:
        """Keep an isolated in-memory DB alive across fresh UoW connections."""

        def __init__(self):
            self.uri = f"file:ask-ai-{uuid.uuid4().hex}?mode=memory&cache=shared"
            self.anchor = self.connect()

        def connect(self):
            connection = sqlite3.connect(self.uri, uri=True)
            connection.row_factory = sqlite3.Row
            return connection

    database = SharedMemoryDatabase()
    now = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)
    privacy_version = commercial.PRIVACY_NOTICE_VERSION
    database.anchor.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY, authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL
        );
        CREATE TABLE privacy_acceptances (
            user_id INTEGER PRIMARY KEY, accepted_at TEXT NOT NULL, version TEXT NOT NULL
        );
        CREATE TABLE ai_consents (
            user_id INTEGER PRIMARY KEY, consented_at TEXT NOT NULL
        );
        CREATE TABLE subscriptions (
            user_id INTEGER PRIMARY KEY, status TEXT NOT NULL, plan TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE ai_usage (
            user_id INTEGER NOT NULL, period TEXT NOT NULL, request_count INTEGER NOT NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
            cost_kopecks INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user_id,period)
        );
        CREATE TABLE ai_requests (
            request_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, period TEXT NOT NULL,
            reserve_kopecks INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
            settled_at TEXT, input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0, actual_cost_kopecks INTEGER
        );
        CREATE TABLE user_answers (
            user_id INTEGER PRIMARY KEY, income_kopecks INTEGER NOT NULL,
            essential_expenses_kopecks INTEGER NOT NULL,
            discretionary_expenses_kopecks INTEGER NOT NULL,
            debt_payment_kopecks INTEGER NOT NULL, savings_kopecks INTEGER NOT NULL DEFAULT 0,
            has_overdue INTEGER NOT NULL, tracks_expenses INTEGER NOT NULL,
            has_budget INTEGER NOT NULL, impulse_spending INTEGER NOT NULL,
            income_stability TEXT NOT NULL, current_step TEXT NOT NULL
        );
        CREATE TABLE action_tasks (
            task_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL,
            due_at TEXT NOT NULL, status TEXT NOT NULL, completed_at TEXT
        );
        CREATE TABLE task_schedule_events (
            event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, user_id INTEGER NOT NULL,
            source TEXT NOT NULL
        );
        CREATE TABLE financial_snapshots (
            user_id INTEGER NOT NULL, recorded_at TEXT NOT NULL,
            income_kopecks INTEGER, balance_kopecks INTEGER NOT NULL,
            debt_ratio TEXT, reserve_months TEXT, risk_level TEXT NOT NULL
        );
        """
    )
    stamp = now.isoformat()
    database.anchor.execute(
        "INSERT INTO user_authorization_fences VALUES (7,1,0,'authorized_restore',?)",
        (stamp,),
    )
    database.anchor.execute(
        "INSERT INTO privacy_acceptances VALUES (7,?,?)", (stamp, privacy_version)
    )
    database.anchor.execute("INSERT INTO ai_consents VALUES (7,?)", (stamp,))
    database.anchor.execute(
        "INSERT INTO subscriptions VALUES (7,'active','helper',?)",
        ((now + timedelta(days=30)).isoformat(),),
    )
    database.anchor.execute(
        "INSERT INTO user_answers VALUES (7,10000000,3000000,1000000,500000,"
        "0,0,1,1,0,'stable','complete')"
    )
    database.anchor.commit()

    manager = create_sqlite_transaction_manager(database.connect)
    monkeypatch.setattr(commercial, "_user_data_transaction_manager", lambda: manager)
    monkeypatch.setattr(commercial, "utc_now", lambda: now)
    monkeypatch.setattr(commercial, "ai_is_configured", lambda: True)
    monkeypatch.setattr(
        commercial,
        "diagnose",
        lambda profile: SimpleNamespace(
            balance_kopecks=5_500_000,
            debt_ratio=None,
            reserve_months=None,
            level="low",
        ),
    )
    monkeypatch.setattr(
        commercial, "estimate_max_cost_kopecks", lambda question, summary: 25
    )

    provider_calls = []

    async def fail_provider(question, summary):
        provider_calls.append((question, summary))
        raise RuntimeError("provider failure with potentially sensitive details")

    monkeypatch.setattr(commercial, "answer_financial_question", fail_provider)
    settlements = []
    releases = []
    monkeypatch.setattr(
        commercial,
        "settle_ai_request_by_id",
        lambda *args: settlements.append(args) or True,
    )
    monkeypatch.setattr(
        commercial,
        "fail_ai_request_by_id",
        lambda *args: releases.append(args) or True,
    )
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "100")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "100")

    message = FakeMessage("/ask Как сократить расходы?", user_id=7)
    try:
        asyncio.run(commercial.ask_ai(message))

        request = database.anchor.execute(
            "SELECT request_id,reserve_kopecks,status FROM ai_requests"
        ).fetchone()
        usage = database.anchor.execute(
            "SELECT request_count,cost_kopecks FROM ai_usage "
            "WHERE user_id=7 AND period='2026-12'"
        ).fetchone()

        assert request is not None
        assert request["reserve_kopecks"] == 25
        assert request["status"] == "reserved"
        assert tuple(usage) == (1, 25)
        assert len(provider_calls) == 1
        assert settlements == []
        assert releases == []
        assert "зарезервированный лимит временно сохранён для сверки" in (
            message.answers[-1].lower()
        )
        assert request["request_id"] not in message.answers[-1]
    finally:
        database.anchor.close()


def test_paid_followup_requires_privacy_consent_before_entitlement_lookup(monkeypatch):
    import asyncio

    subscription_lookups = []
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: False)
    monkeypatch.setattr(
        commercial,
        "get_subscription",
        lambda user_id: subscription_lookups.append(user_id) or {"plan": "helper"},
    )

    message = FakeMessage("/calendar")
    allowed = asyncio.run(commercial._require_paid_followup(message, "Календарь"))

    assert allowed is False
    assert subscription_lookups == []
    assert "/privacy" in message.answers[-1]
    assert "/accept_privacy" in message.answers[-1]


def test_paid_followup_fails_closed_when_privacy_consent_cannot_be_checked(monkeypatch):
    import asyncio

    subscription_lookups = []

    def fail_consent_lookup(user_id):
        raise RuntimeError("private storage details")

    monkeypatch.setattr(commercial, "has_privacy_consent", fail_consent_lookup)
    monkeypatch.setattr(
        commercial,
        "get_subscription",
        lambda user_id: subscription_lookups.append(user_id) or {"plan": "helper"},
    )

    message = FakeMessage("/calendar")
    allowed = asyncio.run(commercial._require_paid_followup(message, "Календарь"))

    assert allowed is False
    assert subscription_lookups == []
    assert "согласие" in message.answers[-1].lower()

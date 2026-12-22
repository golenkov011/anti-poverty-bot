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
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: False)
    granted = []
    monkeypatch.setattr(commercial, "set_ai_consent", granted.append)

    message = FakeMessage("/ai_consent")
    import asyncio
    asyncio.run(commercial.ai_consent(message))

    assert granted == []
    assert "/privacy" in message.answers[-1]
    assert "/accept_privacy" in message.answers[-1]


def test_ai_question_is_not_processed_after_privacy_consent_is_withdrawn(monkeypatch):
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: False)
    subscription_lookups = []
    monkeypatch.setattr(
        commercial, "get_subscription",
        lambda user_id: subscription_lookups.append(user_id),
    )

    message = FakeMessage("/ask Как сократить расходы?")
    import asyncio
    asyncio.run(commercial.ask_ai(message))

    assert subscription_lookups == []
    assert "не передаётся ИИ" in message.answers[-1]


def test_failed_ai_provider_call_releases_reserved_money_budget(monkeypatch):
    import asyncio

    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: True)
    monkeypatch.setattr(commercial, "get_subscription", lambda user_id: {"plan": "helper"})
    monkeypatch.setattr(commercial, "has_ai_consent", lambda user_id: True)
    monkeypatch.setattr(commercial, "ai_is_configured", lambda: True)
    monkeypatch.setattr(commercial, "get_user", lambda user_id: SimpleNamespace(
        current_step="complete",
        income_kopecks=10_000_000,
        essential_expenses_kopecks=3_000_000,
        discretionary_expenses_kopecks=1_000_000,
        debt_payment_kopecks=500_000,
        has_overdue=False,
        income_stability="stable",
    ))
    monkeypatch.setattr(commercial, "diagnose", lambda profile: SimpleNamespace(
        balance_kopecks=5_500_000,
        debt_ratio=None,
        reserve_months=None,
        level="low",
    ))
    monkeypatch.setattr(commercial, "estimate_max_cost_kopecks", lambda question, summary: 25)
    monkeypatch.setattr(commercial, "reserve_ai_request", lambda user_id, limit, reserve: True)
    settlements = []
    monkeypatch.setattr(commercial, "settle_ai_request", lambda *args: settlements.append(args))

    async def fail_provider(question, summary):
        raise RuntimeError("provider failure with potentially sensitive details")

    monkeypatch.setattr(commercial, "answer_financial_question", fail_provider)
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "100")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "100")

    message = FakeMessage("/ask Как сократить расходы?")
    asyncio.run(commercial.ask_ai(message))

    assert settlements == [(123, 25, 0, 0, 0)]
    assert "ИИ временно недоступен" in message.answers[-1]

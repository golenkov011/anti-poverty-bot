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
        commercial,
        "get_subscription",
        lambda user_id: subscription_lookups.append(user_id),
    )

    message = FakeMessage("/ask Как сократить расходы?")
    import asyncio
    asyncio.run(commercial.ask_ai(message))

    assert subscription_lookups == []
    assert "не передаётся ИИ" in message.answers[-1]


def test_uncertain_ai_provider_failure_keeps_request_reservation_for_reconciliation(
    monkeypatch,
):
    import asyncio

    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: True)
    monkeypatch.setattr(
        commercial, "get_subscription", lambda user_id: {"plan": "helper"}
    )
    monkeypatch.setattr(commercial, "has_ai_consent", lambda user_id: True)
    monkeypatch.setattr(commercial, "ai_is_configured", lambda: True)
    monkeypatch.setattr(
        commercial,
        "get_user",
        lambda user_id: SimpleNamespace(
            current_step="complete",
            income_kopecks=10_000_000,
            essential_expenses_kopecks=3_000_000,
            discretionary_expenses_kopecks=1_000_000,
            debt_payment_kopecks=500_000,
            has_overdue=False,
            income_stability="stable",
        ),
    )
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

    reservations = []
    monkeypatch.setattr(
        commercial,
        "begin_ai_request",
        lambda user_id, limit, reserve, period: (
            reservations.append((user_id, limit, reserve, period)) or "request-123"
        ),
    )
    settlements = []
    monkeypatch.setattr(
        commercial,
        "settle_ai_request_by_id",
        lambda *args: settlements.append(args) or True,
    )

    async def fail_provider(question, summary):
        raise RuntimeError("provider failure with potentially sensitive details")

    monkeypatch.setattr(commercial, "answer_financial_question", fail_provider)
    monkeypatch.setenv("AI_MONTHLY_GLOBAL_LIMIT", "100")
    monkeypatch.setenv("AI_MONTHLY_BUDGET_RUB", "100")

    message = FakeMessage("/ask Как сократить расходы?")
    asyncio.run(commercial.ask_ai(message))

    assert len(reservations) == 1
    assert reservations[0][:3] == (123, 10, 25)
    assert settlements == []
    assert "зарезервированный лимит временно сохранён для сверки" in (
        message.answers[-1].lower()
    )
    assert "request-123" not in message.answers[-1]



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

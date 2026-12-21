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

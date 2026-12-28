"""Isolated aiogram successful_payment handler regression tests."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import commercial


USER_ID = 9001


class FakeMessage:
    def __init__(self, payment, *, answer_error=None):
        self.successful_payment = payment
        self.from_user = SimpleNamespace(id=USER_ID)
        self.answers = []
        self.answer_error = answer_error

    async def answer(self, text, **kwargs):
        if self.answer_error is not None:
            raise self.answer_error
        self.answers.append(text)


def make_payment(*, charge_id="handler-charge", expiry=1_800_000_000,
                 recurring=True, first_recurring=False):
    return SimpleNamespace(
        invoice_payload="handler-payload",
        telegram_payment_charge_id=charge_id,
        currency="XTR",
        total_amount=300,
        is_recurring=recurring,
        is_first_recurring=first_recurring,
        subscription_expiration_date=expiry,
    )


def test_successful_payment_t1_failure_never_runs_settlement(monkeypatch):
    calls = []

    def fail_receipt(**kwargs):
        calls.append(("t1", kwargs))
        raise RuntimeError("receipt storage unavailable")

    monkeypatch.setattr(commercial, "record_durable_telegram_payment_event", fail_receipt)
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **kwargs: calls.append(("t2", kwargs)),
    )
    message = FakeMessage(make_payment())

    asyncio.run(commercial.successful_payment(message))

    assert [name for name, _ in calls] == ["t1"]
    assert "не смогла надёжно сохранить" in message.answers[-1].lower()
    assert "не оплачивай повторно" in message.answers[-1].lower()


def test_successful_payment_without_provider_expiry_never_reports_activation(monkeypatch):
    calls = []
    monkeypatch.setattr(
        commercial, "record_durable_telegram_payment_event",
        lambda **kwargs: calls.append(("t1", kwargs)) or True,
    )
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **kwargs: calls.append(("t2", kwargs)) or SimpleNamespace(
            status=commercial.PaymentSettlementStatus.ACTIVATED,
            plan="helper",
        ),
    )
    message = FakeMessage(make_payment(expiry=None))

    asyncio.run(commercial.successful_payment(message))

    assert [name for name, _ in calls] == ["t1", "t2"]
    assert "подтверждения активации нет" in message.answers[-1].lower()
    assert "активен до" not in message.answers[-1].lower()


def test_successful_payment_renewal_confirms_only_settled_plan_and_expiry(monkeypatch):
    calls = []
    monkeypatch.setattr(
        commercial, "record_durable_telegram_payment_event",
        lambda **kwargs: calls.append(("t1", kwargs)) or True,
    )
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **kwargs: calls.append(("t2", kwargs)) or SimpleNamespace(
            status=commercial.PaymentSettlementStatus.ACTIVATED,
            plan="premium",
        ),
    )
    monkeypatch.setattr(commercial, "_ensure_premium_plan_for_payment", lambda *_: 0)
    message = FakeMessage(make_payment(
        charge_id="premium-renewal-charge",
        expiry=1_800_000_000,
        recurring=True,
        first_recurring=False,
    ))

    asyncio.run(commercial.successful_payment(message))

    assert [name for name, _ in calls] == ["t1", "t2"]
    receipt = calls[0][1]
    assert receipt["charge_id"] == "premium-renewal-charge"
    assert receipt["is_recurring"] is True
    assert receipt["is_first_recurring"] is False
    assert calls[1][1] == {
        "charge_id": "premium-renewal-charge",
        "user_id": USER_ID,
    }
    assert "тариф «premium» активен до" in message.answers[-1].lower()


def test_successful_payment_message_delivery_error_does_not_repeat_settlement(monkeypatch):
    calls = []
    monkeypatch.setattr(
        commercial, "record_durable_telegram_payment_event",
        lambda **kwargs: calls.append("t1") or True,
    )
    monkeypatch.setattr(
        commercial, "settle_telegram_payment_event",
        lambda **kwargs: calls.append("t2") or SimpleNamespace(
            status=commercial.PaymentSettlementStatus.ACTIVATED,
            plan="helper",
        ),
    )
    message = FakeMessage(make_payment(), answer_error=RuntimeError("Telegram send failed"))

    try:
        asyncio.run(commercial.successful_payment(message))
    except RuntimeError as exc:
        assert str(exc) == "Telegram send failed"
    else:
        raise AssertionError("Expected the simulated Telegram delivery failure")

    assert calls == ["t1", "t2"]

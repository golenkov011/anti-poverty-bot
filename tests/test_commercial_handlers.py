import asyncio
from types import SimpleNamespace

import commercial


class FakeBot:
    def __init__(self, *, cancellation_result=True, refund_result=True):
        self.cancellation_result = cancellation_result
        self.refund_result = refund_result
        self.cancellations = []
        self.refunds = []
        self.notifications = []

    async def edit_user_star_subscription(self, **kwargs):
        self.cancellations.append(kwargs)
        return self.cancellation_result

    async def refund_star_payment(self, **kwargs):
        self.refunds.append(kwargs)
        return self.refund_result

    async def send_message(self, *args, **kwargs):
        self.notifications.append((args, kwargs))


class FakeMessage:
    def __init__(self, text, bot, user_id=9001):
        self.text = text
        self.bot = bot
        self.from_user = SimpleNamespace(id=user_id)
        self.answers = []

    async def answer(self, text):
        self.answers.append(text)


def _payment(*, charge_id, last_charge, original_charge, auto_renew=True):
    return {
        "charge_id": charge_id,
        "user_id": 777,
        "plan": "helper",
        "status": "paid",
        "subscription_status": "active",
        "last_payment_charge_id": last_charge,
        "telegram_charge_id": original_charge,
        "auto_renew": int(auto_renew),
    }


def test_refunding_original_subscription_charge_disables_renewal_but_keeps_newer_period(
    monkeypatch,
):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="initial-charge",
        last_charge="renewal-charge",
        original_charge="initial-charge",
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    cancelled = []
    refunded = []
    monkeypatch.setattr(commercial, "mark_subscription_cancelled", cancelled.append)
    monkeypatch.setattr(commercial, "mark_payment_refunded", lambda charge: refunded.append(charge) or True)

    bot = FakeBot()
    message = FakeMessage("/refund 777 initial-charge", bot)
    asyncio.run(commercial.admin_refund(message))

    assert bot.cancellations == [{
        "user_id": 777,
        "telegram_payment_charge_id": "initial-charge",
        "is_canceled": True,
    }]
    assert bot.refunds == [{
        "user_id": 777,
        "telegram_payment_charge_id": "initial-charge",
    }]
    assert cancelled == [777]
    assert refunded == ["initial-charge"]


def test_refunding_unlinked_old_charge_does_not_cancel_current_subscription(
    monkeypatch,
):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="older-renewal",
        last_charge="latest-renewal",
        original_charge="initial-charge",
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    monkeypatch.setattr(commercial, "mark_subscription_cancelled", lambda _: None)
    monkeypatch.setattr(commercial, "mark_payment_refunded", lambda _: True)

    bot = FakeBot()
    message = FakeMessage("/refund 777 older-renewal", bot)
    asyncio.run(commercial.admin_refund(message))

    assert bot.cancellations == []
    assert bot.refunds == [{
        "user_id": 777,
        "telegram_payment_charge_id": "older-renewal",
    }]


def test_refund_stops_if_telegram_cannot_disable_auto_renewal(monkeypatch):
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "9001")
    payment = _payment(
        charge_id="initial-charge",
        last_charge="initial-charge",
        original_charge="initial-charge",
    )
    monkeypatch.setattr(commercial, "get_payment_by_charge_id", lambda _: payment)
    monkeypatch.setattr(commercial, "mark_subscription_cancelled", lambda _: None)
    monkeypatch.setattr(commercial, "mark_payment_refunded", lambda _: True)

    bot = FakeBot(cancellation_result=False)
    message = FakeMessage("/refund 777 initial-charge", bot)
    asyncio.run(commercial.admin_refund(message))

    assert len(bot.cancellations) == 1
    assert bot.refunds == []
    assert any("Возврат не выполнен" in answer for answer in message.answers)



def test_reminder_worker_skips_stale_due_item_after_consent_revoked(monkeypatch):
    import asyncio

    disabled = []
    monkeypatch.setattr(commercial, "get_due_reminders", lambda: [9001])
    monkeypatch.setattr(commercial, "has_privacy_consent", lambda user_id: False)
    monkeypatch.setattr(commercial, "is_reminder_due", lambda user_id: True)
    monkeypatch.setattr(commercial, "set_reminders", lambda user_id, enabled: disabled.append((user_id, enabled)))

    async def stop_worker(_):
        raise asyncio.CancelledError

    monkeypatch.setattr(commercial.asyncio, "sleep", stop_worker)
    bot = FakeBot()

    try:
        asyncio.run(commercial.reminder_worker(bot))
    except asyncio.CancelledError:
        pass

    assert bot.notifications == []
    assert disabled == [(9001, False)]

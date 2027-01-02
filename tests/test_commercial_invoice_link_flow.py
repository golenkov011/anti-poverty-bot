"""WP-B2 Telegram invoice handler boundary tests; all provider calls are mocked."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.methods import SendMessage
from uuid import uuid4

import commercial
from external_operation import ExternalOperationStatus


USER_ID = 731
AMOUNT = 250


def _buy_harness(monkeypatch, provider_error: Exception | None = None):
    events: list[str] = []
    operation_id = uuid4()
    lease_token = uuid4()

    monkeypatch.setenv("PAYMENTS_ENABLED", "1")
    monkeypatch.setenv("PAYMENTS_TERMS_APPROVED", "1")
    monkeypatch.setenv("SUPPORT_CONTACT", "support@example.invalid")
    monkeypatch.setenv("ADMIN_TELEGRAM_ID", "731")

    monkeypatch.setattr(commercial, "get_subscription", lambda _user_id: None)
    monkeypatch.setattr(
        commercial, "get_subscription_for_cancellation", lambda _user_id: None
    )
    monkeypatch.setattr(commercial, "has_accepted_terms", lambda *_args: True)
    monkeypatch.setattr(
        commercial, "has_unresolved_payment_activity", lambda _user_id: False
    )
    monkeypatch.setattr(
        commercial, "_has_unrecorded_paid_invoice", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(commercial, "_plan_price", lambda _plan: AMOUNT)
    monkeypatch.setattr(commercial, "log_exception_safely", lambda *_args: None)

    def reserve(**_kwargs):
        events.append("reserve")
        return operation_id

    def start(**_kwargs):
        events.append("start")
        return lease_token, 1

    def finish(**kwargs):
        events.append(f"finish:{kwargs['target'].value}")

    monkeypatch.setattr(
        commercial, "reserve_payment_invoice_operation", reserve
    )
    monkeypatch.setattr(
        commercial, "start_payment_invoice_operation", start
    )
    monkeypatch.setattr(
        commercial, "finish_payment_invoice_operation", finish
    )

    async def create_invoice_link(**_kwargs):
        assert events == ["reserve", "start"]
        events.append("telegram")
        if provider_error is not None:
            raise provider_error
        return "https://t.me/$mock-invoice"

    async def answer(*_args, **_kwargs):
        events.append("answer")

    bot = SimpleNamespace(create_invoice_link=AsyncMock(side_effect=create_invoice_link))
    message = SimpleNamespace(
        text=commercial._recurring_consent_disclosure("premium", AMOUNT),
        bot=bot,
        from_user=SimpleNamespace(id=USER_ID),
        answer=AsyncMock(side_effect=answer),
    )
    return events, bot, message


def test_telegram_invoice_link_is_requested_after_running_state_and_finalized_afterward(
    monkeypatch,
):
    events, bot, message = _buy_harness(monkeypatch)

    asyncio.run(commercial._buy(
        message, "premium", user_id=USER_ID,
        recurring_consent_action_id="callback-query-test",
    ))

    assert events == [
        "reserve",
        "start",
        "telegram",
        "finish:succeeded",
        "answer",
    ]
    bot.create_invoice_link.assert_awaited_once()


def test_uncertain_telegram_result_is_recorded_unknown_without_retry(monkeypatch):
    events, bot, message = _buy_harness(
        monkeypatch, provider_error=TimeoutError("simulated timeout")
    )

    asyncio.run(commercial._buy(
        message, "premium", user_id=USER_ID,
        recurring_consent_action_id="callback-query-test",
    ))

    assert events == [
        "reserve",
        "start",
        "telegram",
        "finish:unknown",
        "answer",
    ]
    bot.create_invoice_link.assert_awaited_once()

def test_definitive_telegram_rejection_closes_intent_without_retry(monkeypatch):
    rejection = commercial.TelegramBadRequest(
        method=SendMessage(chat_id=USER_ID, text="test"),
        message="simulated definitive rejection",
    )
    events, bot, message = _buy_harness(monkeypatch, provider_error=rejection)
    finish_calls = []

    def capture_finish(**kwargs):
        finish_calls.append(kwargs)
        events.append(f"finish:{kwargs['target'].value}")

    monkeypatch.setattr(
        commercial, "finish_payment_invoice_operation", capture_finish
    )

    asyncio.run(commercial._buy(
        message, "premium", user_id=USER_ID,
        recurring_consent_action_id="callback-query-test",
    ))

    assert events == [
        "reserve",
        "start",
        "telegram",
        "finish:retryable_failure",
        "answer",
    ]
    assert len(finish_calls) == 1
    assert finish_calls[0]["target"] is ExternalOperationStatus.RETRYABLE_FAILURE
    assert finish_calls[0]["payload"].startswith("ab:premium:731:")
    bot.create_invoice_link.assert_awaited_once()
    assert "отклонил создание счёта" in message.answer.await_args.args[0]


def test_successful_provider_result_is_not_delivered_when_persistence_fails(
    monkeypatch,
):
    events, bot, message = _buy_harness(monkeypatch)

    def fail_finish(**kwargs):
        events.append(f"finish:{kwargs['target'].value}")
        raise RuntimeError("simulated persistence failure")

    monkeypatch.setattr(
        commercial, "finish_payment_invoice_operation", fail_finish
    )

    asyncio.run(commercial._buy(
        message, "premium", user_id=USER_ID,
        recurring_consent_action_id="callback-query-test",
    ))

    assert events == [
        "reserve",
        "start",
        "telegram",
        "finish:succeeded",
        "answer",
    ]
    bot.create_invoice_link.assert_awaited_once()
    assert "мог создать счёт" in message.answer.await_args.args[0]

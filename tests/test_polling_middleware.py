import asyncio
import sys
from pathlib import Path

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import GetUpdates, SendMessage

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from polling import TelegramPollingRetryMiddleware


def test_get_updates_waits_for_exact_retry_after_and_retries():
    waits = []
    attempts = 0

    async def fake_sleep(seconds):
        waits.append(seconds)

    async def fake_request(bot, method):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TelegramRetryAfter(method, "flood control", retry_after=17)
        return "success"

    result = asyncio.run(
        TelegramPollingRetryMiddleware(sleep=fake_sleep)(
            fake_request, object(), GetUpdates()
        )
    )

    assert result == "success"
    assert attempts == 2
    assert waits == [17]


def test_repeated_get_updates_limits_are_handled_individually():
    waits = []
    attempts = 0

    async def fake_sleep(seconds):
        waits.append(seconds)

    async def fake_request(bot, method):
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            raise TelegramRetryAfter(method, "flood control", retry_after=attempts * 5)
        return "success"

    result = asyncio.run(
        TelegramPollingRetryMiddleware(sleep=fake_sleep)(
            fake_request, object(), GetUpdates()
        )
    )

    assert result == "success"
    assert attempts == 3
    assert waits == [5, 10]


def test_non_polling_retry_after_is_not_retried():
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    async def fake_request(bot, method):
        raise TelegramRetryAfter(method, "flood control", retry_after=9)

    with pytest.raises(TelegramRetryAfter):
        asyncio.run(
            TelegramPollingRetryMiddleware(sleep=fake_sleep)(
                fake_request, object(), SendMessage(chat_id=123, text="test")
            )
        )

    assert waits == []

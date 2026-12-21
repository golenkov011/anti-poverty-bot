"""Integration check against aiogram's real request middleware manager."""

import asyncio
import sys
from pathlib import Path

from aiogram.client.session.middlewares.manager import RequestMiddlewareManager
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import GetUpdates

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from polling import TelegramPollingRetryMiddleware


def test_aiogram_request_middleware_manager_executes_polling_retry():
    waits = []
    attempts = 0

    async def fake_sleep(seconds):
        waits.append(seconds)

    async def fake_request(bot, method):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TelegramRetryAfter(method, "flood control", retry_after=13)
        return "success"

    manager = RequestMiddlewareManager()
    manager.register(TelegramPollingRetryMiddleware(sleep=fake_sleep))
    wrapped_request = manager.wrap_middlewares(fake_request)

    result = asyncio.run(wrapped_request(object(), GetUpdates()))

    assert result == "success"
    assert attempts == 2
    assert waits == [13]

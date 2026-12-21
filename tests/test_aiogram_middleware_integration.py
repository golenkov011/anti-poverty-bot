"""Integration checks against aiogram 3.22's real session middleware."""

import asyncio
import sys
from pathlib import Path
from typing import Any, AsyncGenerator, Optional

from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import GetUpdates

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from polling import TelegramPollingRetryMiddleware


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.attempts = 0

    async def close(self) -> None:
        return None

    async def make_request(self, bot, method, timeout: Optional[int] = None):
        self.attempts += 1
        if self.attempts == 1:
            raise TelegramRetryAfter(method, "flood control", retry_after=13)
        return "success"

    async def stream_content(
        self,
        url: str,
        headers: Optional[dict[str, Any]] = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes, None]:
        yield b""


def test_base_session_call_executes_registered_polling_retry_middleware():
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    async def run():
        session = FakeSession()
        session.middleware.register(TelegramPollingRetryMiddleware(sleep=fake_sleep))
        return await session(object(), GetUpdates()), session.attempts

    result, attempts = asyncio.run(run())

    assert result == "success"
    assert attempts == 2
    assert waits == [13]

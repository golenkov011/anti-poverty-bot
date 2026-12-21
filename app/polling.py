"""Request middleware for Telegram polling flood-control responses."""

import asyncio
import logging
from typing import Any, Awaitable, Callable

from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import GetUpdates

logger = logging.getLogger(__name__)


class TelegramPollingRetryMiddleware:
    """Retry GetUpdates after the exact delay requested by Telegram."""

    def __init__(
        self,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        # Injectable sleep keeps the retry policy deterministic in unit tests.
        self._sleep = sleep

    async def __call__(
        self,
        make_request: Callable[..., Awaitable[Any]],
        bot: Any,
        method: Any,
    ) -> Any:
        while True:
            try:
                return await make_request(bot, method)
            except TelegramRetryAfter as error:
                # Do not silently retry user-facing methods; this policy is polling-only.
                if not isinstance(method, GetUpdates):
                    raise

                logger.warning(
                    "Telegram rate limit on GetUpdates; retrying in %s seconds",
                    error.retry_after,
                )
                await self._sleep(error.retry_after)

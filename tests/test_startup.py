"""Fail-fast startup tests: schema readiness must be read-only and precede Telegram."""

import asyncio

import pytest

import main as main_module
from sqlite_migrations import SQLiteSchemaReadinessError


def test_storage_readiness_failure_stops_before_telegram_client(monkeypatch):
    events = []

    def check_readiness():
        events.append("schema_readiness")
        raise SQLiteSchemaReadinessError("simulated unsupported schema")

    def create_bot(token):
        events.append("telegram_bot")
        raise AssertionError("Telegram client must not open before schema readiness")

    monkeypatch.setattr(main_module, "BOT_TOKEN", "test-token")
    monkeypatch.setattr(main_module, "check_storage_readiness", check_readiness)
    monkeypatch.setattr(main_module, "Bot", create_bot)

    with pytest.raises(SQLiteSchemaReadinessError):
        asyncio.run(main_module.main())

    assert events == ["schema_readiness"]


def test_missing_bot_token_fails_before_schema_readiness(monkeypatch):
    events = []
    monkeypatch.setattr(main_module, "BOT_TOKEN", "")
    monkeypatch.setattr(
        main_module, "check_storage_readiness", lambda: events.append("schema_readiness")
    )

    with pytest.raises(SystemExit) as exc:
        asyncio.run(main_module.main())

    assert exc.value.code == 1
    assert events == []


def test_reminder_worker_crash_stops_polling_and_surfaces_failure():
    async def scenario():
        polling_started = asyncio.Event()
        polling_cancelled = asyncio.Event()

        async def polling():
            polling_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                polling_cancelled.set()

        async def reminders():
            await polling_started.wait()
            raise RuntimeError("simulated reminder worker crash")

        with pytest.raises(RuntimeError, match="simulated reminder worker crash"):
            await main_module.run_workers(polling(), reminders())

        assert polling_cancelled.is_set()

    asyncio.run(scenario())


def test_polling_normal_exit_cancels_reminder_worker():
    async def scenario():
        reminder_cancelled = asyncio.Event()

        async def polling():
            await asyncio.sleep(0)

        async def reminders():
            try:
                await asyncio.Event().wait()
            finally:
                reminder_cancelled.set()

        await main_module.run_workers(polling(), reminders())
        assert reminder_cancelled.is_set()

    asyncio.run(scenario())



def test_subscription_update_recovery_worker_crash_stops_polling():
    async def scenario():
        polling_started = asyncio.Event()
        polling_cancelled = asyncio.Event()

        async def polling():
            polling_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                polling_cancelled.set()

        async def reminders():
            await asyncio.Event().wait()

        async def recovery():
            await polling_started.wait()
            raise RuntimeError("simulated subscription recovery worker crash")

        with pytest.raises(RuntimeError, match="simulated subscription recovery worker crash"):
            await main_module.run_workers(polling(), reminders(), recovery())
        assert polling_cancelled.is_set()

    asyncio.run(scenario())


def test_polling_normal_exit_cancels_all_workers():
    async def scenario():
        reminder_cancelled = asyncio.Event()
        recovery_cancelled = asyncio.Event()

        async def polling():
            await asyncio.sleep(0)

        async def reminders():
            try:
                await asyncio.Event().wait()
            finally:
                reminder_cancelled.set()

        async def recovery():
            try:
                await asyncio.Event().wait()
            finally:
                recovery_cancelled.set()

        await main_module.run_workers(polling(), reminders(), recovery())
        assert reminder_cancelled.is_set()
        assert recovery_cancelled.is_set()

    asyncio.run(scenario())

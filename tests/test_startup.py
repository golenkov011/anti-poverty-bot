"""Fail-fast startup tests: storage must initialize before Telegram polling."""

import asyncio

import pytest

import main as main_module
from storage import StorageError


@pytest.mark.parametrize(
    ("failing_initializer", "expected_events"),
    [
        ("init_db", ["init_db"]),
        ("init_commercial_db", ["init_db", "init_commercial_db"]),
    ],
)
def test_storage_initialization_failure_stops_before_telegram_client(
    monkeypatch, failing_initializer, expected_events
):
    events = []

    def init_db():
        events.append("init_db")
        if failing_initializer == "init_db":
            raise StorageError("simulated storage initialization failure")

    def init_commercial_db():
        events.append("init_commercial_db")
        if failing_initializer == "init_commercial_db":
            raise StorageError("simulated commercial schema failure")

    def create_bot(token):
        events.append("telegram_bot")
        raise AssertionError("Telegram client must not be opened before storage is ready")

    monkeypatch.setattr(main_module, "BOT_TOKEN", "test-token")
    monkeypatch.setattr(main_module, "init_db", init_db)
    monkeypatch.setattr(main_module, "init_commercial_db", init_commercial_db)
    monkeypatch.setattr(main_module, "Bot", create_bot)

    with pytest.raises(StorageError):
        asyncio.run(main_module.main())

    assert events == expected_events


def test_missing_bot_token_fails_before_storage_initialization(monkeypatch):
    events = []
    monkeypatch.setattr(main_module, "BOT_TOKEN", "")
    monkeypatch.setattr(main_module, "init_db", lambda: events.append("init_db"))

    with pytest.raises(SystemExit) as exc:
        asyncio.run(main_module.main())

    assert exc.value.code == 1
    assert events == []

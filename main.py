import os
import sys
import asyncio
import socket
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, __version__ as aiogram_version
from aiogram.fsm.storage.memory import MemoryStorage

# Добавляем папку app в путь
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'app'))

from bot import router
from polling import TelegramPollingRetryMiddleware
from sqlite_migrations import check_storage_readiness
from commercial import router as commercial_router, reminder_worker

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")


async def run_workers(polling_coro, reminder_coro):
    """Supervise polling and reminders as one process-level unit."""
    polling_task = asyncio.create_task(polling_coro, name="telegram-polling")
    reminder_task = asyncio.create_task(reminder_coro, name="reminder-worker")
    try:
        done, _ = await asyncio.wait(
            {polling_task, reminder_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if reminder_task in done:
            reminder_task.result()
            raise RuntimeError("Reminder worker terminated unexpectedly")
        await polling_task
    finally:
        for task in (polling_task, reminder_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(polling_task, reminder_task, return_exceptions=True)

async def main():
    if not BOT_TOKEN:
        print("ERROR: BOT_TOKEN not found")
        raise SystemExit(1)

    # Ordinary startup is read-only. Schema creation and migration belong to
    # the explicit bootstrap path, never to the Telegram worker process.
    check_storage_readiness()

    bot = Bot(token=BOT_TOKEN)
    # Обрабатываем RetryAfter только для GetUpdates, не замедляя остальные запросы.
    bot.session.middleware.register(TelegramPollingRetryMiddleware())

    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    dp.include_router(commercial_router)

    # Идентификаторы процесса помогают сопоставлять повторные старты и экземпляры.
    print(
        "Bot startup: "
        f"pid={os.getpid()} "
        f"host={socket.gethostname()} "
        f"python={sys.version.split()[0]} "
        f"aiogram={aiogram_version}"
    )
    print("Bot started")
    # Serialize updates in this low-volume financial workflow to prevent FSM races
    # (e.g. a rapid second answer or /delete_me overlapping an answer handler).
    try:
        await run_workers(
            dp.start_polling(
                bot,
                handle_as_tasks=False,
                allowed_updates=dp.resolve_used_update_types(),
            ),
            reminder_worker(bot),
        )
    finally:
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())

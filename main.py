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
from storage import init_db
from commercial_storage import init_commercial_db
from commercial import router as commercial_router, reminder_worker

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")

async def main():
    if not BOT_TOKEN:
        print("ERROR: BOT_TOKEN not found")
        raise SystemExit(1)

    # Fail before opening a Telegram HTTP session if the configured storage
    # cannot initialize or its schema is unavailable.
    init_db()
    init_commercial_db()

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
    reminder_task = asyncio.create_task(reminder_worker(bot))
    try:
        await dp.start_polling(
            bot,
            handle_as_tasks=False,
            allowed_updates=dp.resolve_used_update_types(),
        )
    finally:
        reminder_task.cancel()
        try:
            await reminder_task
        except asyncio.CancelledError:
            pass
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())

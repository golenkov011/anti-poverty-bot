import os
import sys
import asyncio
import socket
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, __version__ as aiogram_version
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.utils.backoff import BackoffConfig

# Добавляем папку app в путь
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'app'))

from bot import router
from storage import init_db

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")

if not BOT_TOKEN:
    print("ERROR: BOT_TOKEN not found")
    sys.exit(1)

async def main():
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    init_db()

    # Идентификатор процесса помогает отличать повторные старты и экземпляры.
    print(
        "Bot startup: "
        f"pid={os.getpid()} "
        f"host={socket.gethostname()} "
        f"python={sys.version.split()[0]} "
        f"aiogram={aiogram_version}"
    )
    print("Bot started")

    # aiogram использует общий backoff для сетевых ошибок и ошибок Telegram API.
    # Минимум 5 секунд убирает повторные GetUpdates через 1 секунду
    # после RetryAfter=5; экспоненциальный рост ограничивает частые повторы.
    polling_backoff = BackoffConfig(
        min_delay=5.0,
        max_delay=60.0,
        factor=2.0,
        jitter=0.0,
    )
    await dp.start_polling(bot, backoff_config=polling_backoff)

if __name__ == "__main__":
    asyncio.run(main())

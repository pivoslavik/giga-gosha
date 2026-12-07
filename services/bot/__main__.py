import asyncio
import os
import threading

from aiogram import Bot, Dispatcher
from dotenv import load_dotenv

from packages.runtime.health import health_server
from services.bot.backend.database import create_db_pool
from services.bot.backend.profile.repository import ProfileRepository
from services.bot.backend.profile.service import ProfileService
from services.bot.handlers.start import setup_start_handler
from services.bot.handlers.settings import setup_settings_handler
from aiogram.fsm.storage.memory import MemoryStorage

load_dotenv()


async def main():
    bot_token = os.getenv("BOT_TOKEN")

    if not bot_token:
        raise RuntimeError("В .env не задан BOT_TOKEN")

    # Запускаем HTTP healthcheck в отдельном потоке.
    http_server = health_server("bot", ("", 8080))
    health_thread = threading.Thread(
        target=http_server.serve_forever,
        daemon=True,
    )
    health_thread.start()

    pool = None
    bot = Bot(token=bot_token)

    try:
        # Подключаем PostgreSQL.
        pool = await create_db_pool()

        # Создаём сервис профилей.
        repository = ProfileRepository(pool)
        profile_service = ProfileService(repository)

        # Регистрируем обработчики.
        dispatcher = Dispatcher(storage=MemoryStorage())
        dispatcher.include_router(setup_start_handler(profile_service))
        dispatcher.include_router(setup_settings_handler(profile_service))

        print("Telegram-бот запущен", flush=True)

        await dispatcher.start_polling(bot)

    finally:
        if pool is not None:
            await pool.close()

        await bot.session.close()

        http_server.shutdown()
        http_server.server_close()


if __name__ == "__main__":
    asyncio.run(main())
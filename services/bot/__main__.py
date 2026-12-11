import asyncio
import threading

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from packages.runtime.health import health_server
from services.bot.backend.profile.repository import ProfileRepository
from services.bot.backend.profile.service import ProfileService
from services.bot.handlers.settings import setup_settings_handler
from services.bot.handlers.start import setup_start_handler


class BotConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BOT_")

    token: SecretStr
    health_port: int = 8080


async def main() -> None:
    config = BotConfig()
    repository = await ProfileRepository.connect()
    profile_service = ProfileService(repository)
    bot = Bot(token=config.token.get_secret_value())
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.include_router(setup_start_handler(profile_service))
    dispatcher.include_router(setup_settings_handler(profile_service))

    http_server = health_server("bot", ("", config.health_port))
    health_thread = threading.Thread(
        target=http_server.serve_forever,
        daemon=True,
    )
    health_thread.start()

    try:
        await dispatcher.start_polling(bot)
    finally:
        await repository.close()
        await bot.session.close()
        http_server.shutdown()
        http_server.server_close()


if __name__ == "__main__":
    asyncio.run(main())

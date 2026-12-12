import asyncio
import os

from aiohttp import ClientSession, web
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from packages.runtime.db.config import DatabaseConfig
from packages.runtime.db.db import add_new_connection
from services.bot.backend.profile.repository import ProfileRepository
from services.bot.backend.profile.service import ProfileService
from services.bot.features.external_sessions.client import IntegrationClient
from services.bot.features.external_sessions.notifications import Notifications
from services.bot.features.notifications.repository import NotificationsRepository
from services.bot.features.notifications.service import consume, deliver, supervise
from services.bot.handlers.external_sessions import router
from services.bot.handlers.settings import setup_settings_handler
from services.bot.handlers.start import setup_start_handler


async def run(config) -> None:
    bot = Bot(config.token.get_secret_value())
    dispatcher = Dispatcher(storage=MemoryStorage())
    tasks = []
    pool = None
    app = web.Application()

    async def health(request):
        return web.json_response({"service": "bot", "status": "ok"})

    app.router.add_get("/health", health)
    runner = web.AppRunner(app)

    try:
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", config.health_port).start()

        pool = await add_new_connection(DatabaseConfig())
        profile_service = ProfileService(ProfileRepository(pool))
        dispatcher.include_router(setup_start_handler(profile_service))
        dispatcher.include_router(setup_settings_handler(profile_service))
        dispatcher.include_router(router)

        async with ClientSession() as session:
            client = IntegrationClient(
                session,
                config.integration_url,
                config.integration_token.get_secret_value(),
            )
            tasks.append(asyncio.create_task(Notifications(bot, client).run()))

            if config.kafka_notifications_enabled:
                repository = NotificationsRepository(pool)
                tasks.extend(
                    [
                        asyncio.create_task(
                            supervise(
                                lambda: consume(
                                    repository,
                                    os.environ.get("KAFKA_BROKERS", "kafka:9092"),
                                    os.environ.get(
                                        "KAFKA_NOTIFICATIONS_TOPIC",
                                        "notifications.requested",
                                    ),
                                    config.notifications_group,
                                )
                            )
                        ),
                        asyncio.create_task(
                            supervise(lambda: deliver(repository, bot))
                        ),
                    ]
                )

            await dispatcher.start_polling(
                bot,
                integration_client=client,
                close_bot_session=False,
            )
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if pool is not None:
            await pool.close()
        await bot.session.close()
        await runner.cleanup()

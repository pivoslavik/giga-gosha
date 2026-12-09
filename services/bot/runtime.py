import asyncio
import os

from aiohttp import ClientSession, web
from aiogram import Bot, Dispatcher

from packages.runtime.db.config import DatabaseConfig
from packages.runtime.db.db import add_new_connection
from .features.external_sessions.client import IntegrationClient
from .features.external_sessions.notifications import Notifications
from .handlers.external_sessions import router
from .features.notifications.repository import NotificationsRepository
from .features.notifications.service import consume, deliver, supervise


async def run(config):
    bot = Bot(config.token.get_secret_value())
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    pool = None
    tasks = []
    app = web.Application()

    async def health(request):
        return web.json_response({"service": "bot", "status": "ok"})

    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    try:
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", config.health_port).start()
        async with ClientSession() as session:
            client = IntegrationClient(
                session,
                config.integration_url,
                config.integration_token.get_secret_value(),
            )
            tasks.append(asyncio.create_task(Notifications(bot, client).run()))
            if config.kafka_notifications_enabled:
                pool = await add_new_connection(DatabaseConfig())
                repo = NotificationsRepository(pool)
                tasks.extend(
                    [
                        asyncio.create_task(
                            supervise(
                                lambda: consume(
                                    repo,
                                    os.environ.get("KAFKA_BROKERS", "kafka:9092"),
                                    os.environ.get(
                                        "KAFKA_NOTIFICATIONS_TOPIC",
                                        "notifications.requested",
                                    ),
                                    config.notifications_group,
                                )
                            )
                        ),
                        asyncio.create_task(supervise(lambda: deliver(repo, bot))),
                    ]
                )
            await dispatcher.start_polling(
                bot, integration_client=client, close_bot_session=False
            )
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if pool is not None:
            await pool.close()
        await bot.session.close()
        await runner.cleanup()

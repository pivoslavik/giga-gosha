import asyncio
import os
from functools import partial

from aiohttp import ClientSession, web
from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation

from packages.runtime import kafka
from packages.runtime.db import DatabaseConfig, add_new_connection
from packages.matching.config import MatchingConfig
from services.bot.backend.applications.dispatch import ApplicationDispatchService
from services.bot.backend.applications.queue import DispatchRepository
from services.bot.backend.applications.repository import AutoApplicationsRepository
from services.bot.backend.applications.service import AutoApplicationsService
from services.bot.backend.matching.service import run_matching
from services.bot.backend.profile.repository import ProfileRepository
from services.bot.backend.profile.service import ProfileService
from services.bot.backend.resumes.repository import ResumeRepository
from services.bot.backend.resumes.service import ResumeService
from services.bot.features.applications.client import ApplicationsClient
from services.bot.features.applications.presentation import send_offer
from services.bot.features.external_sessions.client import IntegrationClient
from services.bot.features.external_sessions.notifications import Notifications
from services.bot.features.notifications.repository import NotificationsRepository
from services.bot.features.notifications.service import consume, deliver, supervise
from services.bot.features.resumes.client import ResumeParsingClient
from services.bot.handlers.applications import setup_applications_handler
from services.bot.handlers.auto_applications import setup_auto_applications_handler
from services.bot.handlers.external_sessions import router
from services.bot.handlers.notifications import setup_notifications_handler
from services.bot.handlers.resumes import setup_resumes_handler
from services.bot.handlers.settings import setup_settings_handler
from services.bot.handlers.start import setup_start_handler
from services.bot.middleware import AllowlistMiddleware, NavigationStateMiddleware


async def run(config) -> None:
    bot = Bot(config.token.get_secret_value())
    dispatcher = Dispatcher(
        storage=MemoryStorage(),
        events_isolation=SimpleEventIsolation(),
    )
    access = AllowlistMiddleware(config.allowed_user_ids)
    navigation = NavigationStateMiddleware()
    for observer in (dispatcher.message, dispatcher.callback_query):
        observer.outer_middleware(access)
        observer.outer_middleware(navigation)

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
        resume_repository = ResumeRepository(pool)
        notifications_repository = NotificationsRepository(pool)
        auto_applications_service = AutoApplicationsService(
            AutoApplicationsRepository(pool)
        )
        async with ClientSession() as session:
            client = IntegrationClient(
                session,
                config.integration_url,
                config.integration_token.get_secret_value(),
            )
            if config.applications_enabled:
                applications = ApplicationDispatchService(
                    DispatchRepository(
                        pool, junior_dev_qa_only=config.junior_dev_qa_only
                    ),
                    ApplicationsClient(
                        session,
                        config.integration_url,
                        config.integration_token.get_secret_value(),
                    ),
                    partial(send_offer, bot),
                )
                dispatcher.include_router(setup_applications_handler(applications))
                tasks.append(asyncio.create_task(kafka.supervise(applications.run)))
            dispatcher.include_router(setup_start_handler(profile_service))
            dispatcher.include_router(setup_settings_handler(profile_service))
            dispatcher.include_router(
                setup_notifications_handler(profile_service, notifications_repository)
            )
            dispatcher.include_router(
                setup_auto_applications_handler(auto_applications_service)
            )
            dispatcher.include_router(router)

            resume_parser = ResumeParsingClient(session, config.ml_url)
            resume_service = ResumeService(resume_repository, resume_parser)
            dispatcher.include_router(
                setup_resumes_handler(profile_service, resume_service)
            )
            tasks.append(asyncio.create_task(Notifications(bot, client).run()))

            if config.matching_enabled:
                matching_config = MatchingConfig()
                tasks.append(
                    asyncio.create_task(
                        kafka.supervise(lambda: run_matching(pool, matching_config))
                    )
                )

            if config.kafka_notifications_enabled:
                tasks.extend(
                    [
                        asyncio.create_task(
                            supervise(
                                lambda: consume(
                                    notifications_repository,
                                    os.environ.get("KAFKA_BROKERS", "kafka:9092"),
                                    os.environ.get(
                                        "KAFKA_NOTIFICATIONS_TOPIC",
                                        "notifications.requested",
                                    ),
                                    config.notifications_group,
                                    config.notifications_dlq_topic,
                                )
                            )
                        ),
                        asyncio.create_task(
                            supervise(
                                lambda: deliver(
                                    notifications_repository,
                                    bot,
                                    config.applications_enabled,
                                )
                            )
                        ),
                    ]
                )

            await dispatcher.start_polling(
                bot,
                integration_client=client,
                resume_service=resume_service,
                profile_service=profile_service,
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

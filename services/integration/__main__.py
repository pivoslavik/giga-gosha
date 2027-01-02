import asyncio

from aiohttp import ClientSession, web
from pydantic import ValidationError

from packages.applications.repository import ApplicationsRepository
from packages.browser_jobs.repository import JobsRepository
from packages.external_sessions.snapshots import SnapshotStore
from packages.platforms import PlatformSource
from packages.runtime.db import DatabaseConfig, add_new_connection
from .applications.api import ApplicationsApi
from .applications.config import DispatchConfig
from .applications.checks import ApplicationChecks
from .auth.api import AuthApi
from .auth.scheduler import Scheduler
from .config import IntegrationConfig


class PoolCleanup:
    def __init__(self, pool):
        self.pool = pool

    async def close(self, app):
        try:
            await asyncio.wait_for(self.pool.close(), 5)
        except TimeoutError:
            self.pool.terminate()


async def create_application():
    config = IntegrationConfig()
    dispatch_config = DispatchConfig()
    pool = await add_new_connection(DatabaseConfig())
    cleanup = PoolCleanup(pool)
    try:
        repository = JobsRepository(pool)
        api = AuthApi(
            repository,
            SnapshotStore(config.snapshot_dir),
            config.bot_api_token.get_secret_value(),
            viewer_url=config.viewer_url,
            browser_origin=config.browser_origin,
        )
        applications_repository = ApplicationsRepository(pool)
        applications_api = ApplicationsApi(
            applications_repository,
            api.authorize_bot,
            dispatch_enabled=dispatch_config.applications_enabled,
            checks=ApplicationChecks(
                applications_repository,
                repository,
                config.worker_url,
                config.worker_token.get_secret_value(),
                {
                    source
                    for source, enabled in (
                        (PlatformSource.HH, config.hh_browser_enabled),
                        (PlatformSource.HABR, config.habr_browser_enabled),
                    )
                    if enabled
                },
            ),
        )
        scheduler = Scheduler(repository, config)
        app = web.Application(middlewares=[api.errors], client_max_size=4 * 1024 * 1024)
        app.router.add_get("/health", api.health)
        app.router.add_post("/applications", applications_api.create)
        app.router.add_post(
            "/applications/{application_id}/dispatch", applications_api.dispatch
        )
        app.router.add_get("/applications/{application_id}", applications_api.state)
        app.router.add_post(
            "/applications/{application_id}/check", applications_api.check
        )
        app.router.add_post("/jobs", api.create)
        app.router.add_get("/jobs/notifications", api.notifications)
        app.router.add_get("/jobs/{id}", api.owned)
        app.router.add_post("/jobs/{id}/cancel", api.cancel)
        app.router.add_post("/jobs/{id}/save", api.save)
        app.router.add_post("/jobs/{id}/ack", api.acknowledge)
        app.router.add_get(
            "/worker/jobs/{id}/{attempt}/{resource:lease|snapshot}", api.snapshot
        )
        app.router.add_put("/worker/jobs/{id}/{attempt}/snapshot", api.snapshot)
        app.router.add_delete("/worker/jobs/{id}/{attempt}/snapshot", api.snapshot)
        app.on_startup.append(scheduler.start)
        app.on_shutdown.append(scheduler.stop)
        app.on_cleanup.append(cleanup.close)
        if dispatch_config.applications_enabled:
            from .applications.runtime import dispatch_runtime
            from .applications.habr import HabrPlatform
            from .applications.hh import HHPlatform
            from .applications.browser import (
                BrowserApplicationsClient,
                HHBrowserGateway,
                HabrBrowserGateway,
            )
            from .applications.preparation import ApplicationPreparation, MLCoverLetters

            async def applications_context(app):
                async with ClientSession() as session:
                    letters = (
                        MLCoverLetters(session, config.ml_url)
                        if config.ml_url
                        else None
                    )
                    preparation = ApplicationPreparation(
                        letters, enabled=config.cover_letters_enabled
                    )
                    browser_client = BrowserApplicationsClient(
                        session,
                        config.worker_url,
                        config.worker_token.get_secret_value(),
                    )
                    hh_gateway = (
                        HHBrowserGateway(
                            repository,
                            browser_client,
                            use_default_resume=config.hh_use_default_resume,
                        )
                        if config.hh_browser_enabled
                        else None
                    )
                    habr_gateway = (
                        HabrBrowserGateway(repository, browser_client)
                        if config.habr_browser_enabled
                        else None
                    )
                    platforms = {
                        PlatformSource.HH: HHPlatform(
                            preparation,
                            hh_gateway,
                            auto_apply_enabled=config.hh_browser_enabled,
                        ),
                        PlatformSource.HABR: HabrPlatform(preparation, habr_gateway),
                    }
                    async with dispatch_runtime(
                        applications_repository, platforms, dispatch_config
                    ):
                        yield

            app.cleanup_ctx.append(applications_context)
        return app
    except BaseException:
        await cleanup.close(None)
        raise


if __name__ == "__main__":
    try:
        web.run_app(
            create_application(),
            host="0.0.0.0",
            port=8080,
            access_log=None,
            print=None,
            shutdown_timeout=40,
        )
    except ValidationError:
        raise SystemExit("Invalid integration configuration") from None

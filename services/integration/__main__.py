import asyncio

from aiohttp import web
from pydantic import ValidationError

from packages.applications.repository import ApplicationsRepository
from packages.browser_jobs.repository import JobsRepository
from packages.external_sessions.snapshots import SnapshotStore
from packages.runtime.db.config import DatabaseConfig
from packages.runtime.db.db import add_new_connection
from .applications.api import ApplicationsApi
from .applications.config import DispatchConfig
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
        )
        scheduler = Scheduler(repository, config)
        app = web.Application(middlewares=[api.errors], client_max_size=4 * 1024 * 1024)
        app.router.add_get("/health", api.health)
        app.router.add_post("/applications", applications_api.create)
        app.router.add_post(
            "/applications/{application_id}/dispatch", applications_api.dispatch
        )
        app.router.add_get("/applications/{application_id}", applications_api.state)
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

            async def applications_context(app):
                async with dispatch_runtime(
                    applications_repository, {}, dispatch_config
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

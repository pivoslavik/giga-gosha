import logging

from aiohttp import ClientSession

from packages.applications.models import (
    ApplicationStatus,
    AttemptStatus,
    PlatformResult,
)

from .browser import BrowserApplicationsClient, BrowserGateway, BrowserUnavailable

logger = logging.getLogger(__name__)


class ApplicationChecks:
    def __init__(self, repository, jobs, worker_url, worker_token, enabled_sources):
        self.repository = repository
        self.jobs = jobs
        self.worker_url = worker_url
        self.worker_token = worker_token
        self.enabled_sources = enabled_sources

    async def confirm(self, application_id, telegram_id):
        state = await self.repository.get_owned(application_id, telegram_id)
        if state.status != ApplicationStatus.AWAITING_USER or state.dispatch_id is None:
            return state
        application = await self.repository.get_owned_application(
            application_id, telegram_id
        )
        if application.source not in self.enabled_sources:
            raise BrowserUnavailable("Browser confirmation is not configured")
        async with ClientSession() as session:
            client = BrowserApplicationsClient(
                session, self.worker_url, self.worker_token
            )
            gateway = BrowserGateway(self.jobs, client, application.source)
            lookup = await gateway.lookup(application)
            result = PlatformResult.model_validate(
                await client.request("status", lookup)
            )
            if result.status == AttemptStatus.SENT:
                saved = await self.repository.confirm_handoff(
                    application, state.dispatch_id, result
                )
                if saved:
                    try:
                        await client.request("close", lookup, timeout=5)
                    except Exception:
                        logger.warning(
                            "Confirmed application saved; browser cleanup deferred"
                        )
        return await self.repository.get_owned(application_id, telegram_id)

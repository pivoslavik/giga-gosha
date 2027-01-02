import asyncio
from uuid import uuid4

from aiohttp import ClientSession, ClientTimeout

from packages.applications.browser import (
    BrowserApplicationIdentity,
    BrowserApplicationLookup,
    BrowserApplicationRequest,
    BrowserPreparation,
)
from packages.applications.models import Application, ApplicationAction, PlatformResult
from packages.browser_jobs.repository import JobsRepository
from packages.platforms import PlatformSource

from .platform import PreparationNeedsUser
from .preparation import vacancy_url


class BrowserUnavailable(RuntimeError):
    def __init__(self, message, *, status=None):
        super().__init__(message)
        self.status = status


class BrowserApplicationsClient:
    def __init__(self, session: ClientSession, url: str, token: str):
        self.session = session
        self.url = url.rstrip("/")
        self.token = token

    async def request(self, operation, data, *, timeout=20):
        async with self.session.post(
            self.url + "/control/applications/" + operation,
            headers={"Authorization": "Bearer " + self.token},
            json=data.model_dump(mode="json"),
            timeout=ClientTimeout(total=timeout),
            allow_redirects=False,
        ) as response:
            if not 200 <= response.status < 300:
                raise BrowserUnavailable(
                    f"Browser application {operation}: HTTP {response.status}",
                    status=response.status,
                )
            return await response.json()


class PreparedBrowserApplication:
    def __init__(self, client, identity):
        self.client = client
        self.identity = identity

    async def send(self) -> PlatformResult:
        data = await self.client.request("send", self.identity, timeout=50)
        return PlatformResult.model_validate(data)

    async def close(self) -> None:
        lookup = BrowserApplicationLookup.model_validate(
            self.identity.model_dump(exclude={"command_id"})
        )
        await self.client.request("close", lookup, timeout=5)


class BrowserGateway:
    def __init__(
        self,
        jobs: JobsRepository,
        client: BrowserApplicationsClient,
        source: PlatformSource,
        *,
        use_default_resume=False,
    ):
        self.jobs = jobs
        self.client = client
        self.source = source
        self.use_default_resume = use_default_resume

    async def lookup(self, application, *, restore=False):
        if application.source != self.source:
            raise ValueError("Browser gateway received another source")
        job = await self.jobs.application_session(
            application.user_id, application.source
        )
        if job is None and restore:
            pending = await self.jobs.restore_for_application(
                application.user_id, application.source
            )
            if pending is not None:
                for _ in range(100):
                    await asyncio.sleep(0.2)
                    job = await self.jobs.application_session(
                        application.user_id, application.source
                    )
                    if job is not None:
                        break
        if job is None:
            raise BrowserUnavailable("No active account-scoped browser session")
        return BrowserApplicationLookup(
            job_id=job["id"],
            job_attempt=job["attempt"],
            user_id=application.user_id,
            application_id=application.application_id,
            source=application.source,
        )

    async def prepare(self, application: Application, cover_letter: str | None):
        if application.source != self.source:
            raise ValueError("Browser gateway received another source")
        url = vacancy_url(application)
        if self.source == PlatformSource.HH and not self.use_default_resume:
            raise PreparationNeedsUser(
                ApplicationAction(
                    reason="external_resume_not_selected",
                    vacancy_url=url,
                    cover_letter=cover_letter,
                    instructions="Выберите резюме hh. Для операторской проверки можно явно разрешить резюме, выбранное самой площадкой.",
                )
            )
        try:
            lookup = await self.lookup(application, restore=True)
        except BrowserUnavailable:
            raise PreparationNeedsUser(
                ApplicationAction(
                    reason=(
                        "browser_session_required"
                        if self.source == PlatformSource.HH
                        else "manual_submission_required"
                    ),
                    vacancy_url=url,
                    cover_letter=cover_letter,
                    instructions=(
                        "Восстановите подключённый аккаунт hh через меню бота, затем повторите подготовку отклика."
                        if self.source == PlatformSource.HH
                        else "Завершите отклик на Хабр Карьере по ссылке. Если нужен PDF, прикрепите свой файл."
                    ),
                )
            ) from None
        identity = BrowserApplicationIdentity(**lookup.model_dump(), command_id=uuid4())
        request = BrowserApplicationRequest(
            **identity.model_dump(),
            vacancy_id=application.vacancy_id.removeprefix(self.source.value + ":"),
            cover_letter=cover_letter,
            use_default_resume=self.use_default_resume,
        )
        try:
            result = BrowserPreparation.model_validate(
                await self.client.request("prepare", request)
            )
        except BrowserUnavailable as error:
            if error.status != 409:
                raise
            raise PreparationNeedsUser(
                ApplicationAction(
                    reason="browser_session_unavailable",
                    vacancy_url=url,
                    cover_letter=cover_letter,
                    instructions="Откройте подключённый аккаунт площадки и завершите предыдущую операцию.",
                )
            ) from None
        if result.action is not None:
            raise PreparationNeedsUser(result.action)
        return PreparedBrowserApplication(self.client, identity)

    async def confirm(self, application: Application):
        lookup = await self.lookup(application)
        return PlatformResult.model_validate(
            await self.client.request("status", lookup)
        )


class HHBrowserGateway(BrowserGateway):
    """Operator mode: HH's default resume requires an explicit opt-in."""

    def __init__(self, jobs, client, *, use_default_resume=False):
        super().__init__(
            jobs, client, PlatformSource.HH, use_default_resume=use_default_resume
        )


class HabrBrowserGateway(BrowserGateway):
    def __init__(self, jobs, client):
        super().__init__(jobs, client, PlatformSource.HABR)

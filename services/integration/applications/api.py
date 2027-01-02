from collections.abc import Callable
from uuid import UUID

from aiohttp import ClientError, web
from pydantic import BaseModel

from packages.applications.models import (
    CreateApplicationRequest,
    DispatchRequest,
    DispatchResponse,
)
from packages.applications.repository import (
    ApplicationNotFound,
    ApplicationsRepository,
    DispatchNotAllowed,
)
from .browser import BrowserUnavailable


def model_response(model: BaseModel, *, status: int = 200) -> web.Response:
    return web.json_response(model.model_dump(mode="json"), status=status)


class ApplicationsApi:
    def __init__(
        self,
        repository: ApplicationsRepository,
        authorize_bot: Callable[[web.Request], None],
        *,
        dispatch_enabled: bool,
        checks=None,
    ):
        self.repository = repository
        self.authorize_bot = authorize_bot
        self.dispatch_enabled = dispatch_enabled
        self.checks = checks

    async def create(self, request: web.Request) -> web.Response:
        self.authorize_bot(request)
        data = CreateApplicationRequest.model_validate(await request.json())
        result = await self.repository.create_from_match(data)
        return model_response(result, status=201 if result.created else 200)

    async def dispatch(self, request: web.Request) -> web.Response:
        self.authorize_bot(request)
        application_id = UUID(request.match_info["application_id"])
        data = DispatchRequest.model_validate(await request.json())
        if not self.dispatch_enabled:
            raise web.HTTPServiceUnavailable(text="Application dispatch is disabled")

        try:
            dispatch_id = await self.repository.enqueue(
                application_id,
                telegram_id=data.telegram_id,
                dispatch_id=data.dispatch_id,
                mode=data.mode,
                expected_matching_job_id=data.expected_matching_job_id,
                previous_dispatch_id=data.previous_dispatch_id,
            )
        except ApplicationNotFound:
            raise web.HTTPNotFound(text="Application not found") from None
        except DispatchNotAllowed:
            raise web.HTTPConflict(text="Application dispatch is not allowed") from None

        return model_response(
            DispatchResponse(
                application_id=application_id,
                dispatch_id=dispatch_id,
            ),
            status=202,
        )

    async def state(self, request: web.Request) -> web.Response:
        self.authorize_bot(request)
        application_id = UUID(request.match_info["application_id"])
        telegram_id = int(request.query["telegram_id"])
        if not 0 < telegram_id < 2**63:
            raise web.HTTPBadRequest(text="Invalid telegram_id")

        try:
            state = await self.repository.get_owned(application_id, telegram_id)
        except ApplicationNotFound:
            raise web.HTTPNotFound(text="Application not found") from None
        return model_response(state)

    async def check(self, request: web.Request) -> web.Response:
        self.authorize_bot(request)
        application_id = UUID(request.match_info["application_id"])
        telegram_id = int(request.query["telegram_id"])
        if not 0 < telegram_id < 2**63:
            raise web.HTTPBadRequest(text="Invalid telegram_id")
        if self.checks is None:
            raise web.HTTPServiceUnavailable(
                text="Browser confirmation is not configured"
            )
        try:
            state = await self.checks.confirm(application_id, telegram_id)
        except ApplicationNotFound:
            raise web.HTTPNotFound(text="Application not found") from None
        except (BrowserUnavailable, ClientError, TimeoutError):
            raise web.HTTPServiceUnavailable(
                text="Browser confirmation is unavailable"
            ) from None
        return model_response(state)

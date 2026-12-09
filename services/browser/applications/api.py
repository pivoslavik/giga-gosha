from aiohttp import web
from pydantic import ValidationError

from packages.applications.browser import (
    BrowserApplicationIdentity,
    BrowserApplicationLookup,
    BrowserApplicationRequest,
)
from .service import BrowserApplicationConflict, BrowserApplications


class ApplicationsApi:
    def __init__(self, control):
        self.control = control
        self.service = BrowserApplications(control)

    async def invoke(self, request, model, operation):
        self.control.authorize(request)
        try:
            data = model.model_validate(await request.json())
        except (ValidationError, ValueError):
            raise web.HTTPBadRequest(
                text="Invalid browser application request"
            ) from None
        try:
            result = await operation(data)
        except BrowserApplicationConflict as error:
            raise web.HTTPConflict(text=str(error)) from None
        return web.json_response(
            result.model_dump(mode="json", by_alias=True)
            if result is not None
            else {"ok": True}
        )

    async def prepare(self, request):
        return await self.invoke(
            request, BrowserApplicationRequest, self.service.prepare
        )

    async def send(self, request):
        return await self.invoke(request, BrowserApplicationIdentity, self.service.send)

    async def status(self, request):
        return await self.invoke(request, BrowserApplicationLookup, self.service.status)

    async def close(self, request):
        return await self.invoke(request, BrowserApplicationLookup, self.service.close)

    async def shutdown(self, app):
        await self.service.shutdown()

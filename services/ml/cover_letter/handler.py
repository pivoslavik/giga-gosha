from aiohttp import web
from pydantic import ValidationError

from packages.applications.letters import CoverLetterRequest
from packages.llm import ModelUnavailable

from .service import InvalidApplicationContext, LetterService


def handler(service: LetterService):
    async def generate(request: web.Request):
        try:
            body = CoverLetterRequest.model_validate_json(await request.read())
        except ValidationError:
            raise web.HTTPBadRequest()
        try:
            result = await service.generate(body)
        except InvalidApplicationContext:
            raise web.HTTPConflict()
        except ModelUnavailable:
            raise web.HTTPServiceUnavailable()
        return web.json_response(result.model_dump(by_alias=True))

    return generate

import asyncio

from aiohttp import BodyPartReader, web

from packages.contracts.resumes import MAX_RESUME_SIZE
from .service import InvalidPDF, parse


async def read_field(part: BodyPartReader, limit: int) -> bytes:
    data = bytearray()
    while chunk := await part.read_chunk():
        if len(data) + len(chunk) > limit:
            raise web.HTTPUnprocessableEntity()
        data.extend(chunk)
    return bytes(data)


def handler():
    slots = asyncio.Semaphore(2)

    async def upload(request: web.Request):
        if request.content_type != "multipart/form-data":
            raise web.HTTPUnsupportedMediaType()
        async with slots:
            fields = {}
            try:
                reader = await request.multipart()
                async for part in reader:
                    if (
                        not isinstance(part, BodyPartReader)
                        or part.name not in {"resumeId", "pdf"}
                        or part.name in fields
                    ):
                        raise web.HTTPBadRequest()
                    if (
                        part.name == "pdf"
                        and part.headers.get("Content-Type", "application/pdf")
                        != "application/pdf"
                    ):
                        raise web.HTTPUnsupportedMediaType()
                    fields[part.name] = await read_field(
                        part, MAX_RESUME_SIZE if part.name == "pdf" else 512
                    )
                identifier = fields["resumeId"].decode()
                if (
                    not identifier.strip()
                    or len(identifier) > 128
                    or "\x00" in identifier
                ):
                    raise web.HTTPBadRequest()
                parsed = await parse(identifier, fields["pdf"])
            except InvalidPDF:
                raise web.HTTPUnprocessableEntity()
            except (KeyError, ValueError, AssertionError):
                raise web.HTTPBadRequest()
            return web.json_response(parsed.model_dump(by_alias=True))

    return upload

from pathlib import Path

from aiohttp import web

STATIC = Path(__file__).resolve().parents[1] / "static"


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC / "index.html")


async def client_script(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC / "client.js")


async def health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})

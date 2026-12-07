from pathlib import Path

from aiohttp import web

from ...virtualization.vnc import VncServer
from .handlers import client_script, health, index
from .security import ConnectionSecurity
from .websocket import WebSocketHandler

NOVNC = Path("/opt/noVNC")


def create_app(
    vnc: VncServer,
    *,
    token: str,
    origin: str,
    ttl_seconds: int = 900,
    novnc_path: Path = NOVNC,
) -> web.Application:
    security = ConnectionSecurity(
        token=token,
        origin=origin,
        ttl_seconds=ttl_seconds,
    )
    websocket = WebSocketHandler(vnc, security)

    app = web.Application(middlewares=[security.check_host])

    app.on_response_prepare.append(security.add_response_headers)
    app.on_shutdown.append(websocket.shutdown)

    app.router.add_get("/", index)
    app.router.add_get("/client.js", client_script)
    app.router.add_get("/health", health)
    app.router.add_get("/ws", websocket.handle)
    app.router.add_static("/novnc/", novnc_path)

    return app

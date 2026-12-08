from pathlib import Path

from aiohttp import web

from ...session.manager import SessionManager
from ...virtualization.vnc import VncServer
from .handlers import client_script, health, index
from .security import ConnectionSecurity
from .sessions import SessionHandlers
from .websocket import WebSocketHandler

NOVNC = Path("/opt/noVNC")


def create_app(
    vnc: VncServer,
    session: SessionManager,
    *,
    token: str,
    origin: str,
    novnc_path: Path = NOVNC,
) -> web.Application:
    security = ConnectionSecurity(
        token=token,
        origin=origin,
        ttl_seconds=session.remaining_seconds,
    )
    websocket = WebSocketHandler(vnc, security, session)
    sessions = SessionHandlers(session, security)

    app = web.Application(middlewares=[security.check_host])

    app.on_response_prepare.append(security.add_response_headers)
    app.on_shutdown.append(sessions.shutdown)
    app.on_shutdown.append(websocket.shutdown)

    app.router.add_get("/", index)
    app.router.add_get("/client.js", client_script)
    app.router.add_get("/health", health)
    app.router.add_get("/ws", websocket.handle)
    app.router.add_get("/api/status", sessions.status)
    app.router.add_post("/api/save", sessions.save)
    app.router.add_post("/api/end", sessions.finish)
    app.router.add_post("/api/delete", sessions.delete)
    app.router.add_static("/novnc/", novnc_path)

    return app

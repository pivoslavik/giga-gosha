import asyncio

from aiohttp import web

from ...session.manager import SessionManager
from ...virtualization.exceptions import VncServerError
from ...virtualization.vnc import VncServer
from ..bridge import VncBridge
from .security import ConnectionSecurity


class WebSocketHandler:
    def __init__(
        self,
        vnc: VncServer,
        security: ConnectionSecurity,
        session: SessionManager,
    ) -> None:
        self._vnc = vnc
        self._security = security
        self._session = session
        self._connection: web.WebSocketResponse | None = None
        self._closing = False

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        if self._closing:
            raise web.HTTPServiceUnavailable()

        self._security.authorize_websocket(request)

        if not self._session.is_active:
            raise web.HTTPGone(text="Session ended")

        if self._connection is not None:
            raise web.HTTPConflict(text="A viewer is already connected")

        try:
            bridge = VncBridge(port=self._vnc.port)
        except VncServerError:
            raise web.HTTPServiceUnavailable(text="VNC server is not started") from None

        websocket = web.WebSocketResponse(
            protocols=("binary",),
            heartbeat=20,
            timeout=1,
            max_msg_size=8 * 1024 * 1024,
        )
        self._connection = websocket
        close_code = 1000
        close_message = b""

        try:
            await websocket.prepare(request)

            if self._closing:
                return websocket

            async with asyncio.timeout(self._security.remaining_seconds):
                await bridge.run(websocket)

        except TimeoutError:
            close_code = 1001
            close_message = b"Access expired"

        except OSError:
            close_code = 1011
            close_message = b"VNC connection failed"

        finally:
            try:
                if websocket.prepared:
                    await websocket.close(code=close_code, message=close_message)
            finally:
                self._connection = None

        return websocket

    async def shutdown(self, app: web.Application) -> None:
        self._closing = True

        if self._connection is not None and self._connection.prepared:
            await self._connection.close(code=1001, message=b"Server shutting down")

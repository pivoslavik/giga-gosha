from collections.abc import Awaitable, Callable

import asyncpg
from aiohttp import web
from playwright.async_api import Error as PlaywrightError

from ...session.exceptions import (
    AuthenticationRequiredError,
    SessionClosedError,
    SessionError,
)
from ...session.manager import SessionManager
from .security import ConnectionSecurity


class SessionHandlers:
    def __init__(self, session: SessionManager, security: ConnectionSecurity) -> None:
        self._session = session
        self._security = security
        self._closing = False

    async def status(self, request: web.Request) -> web.Response:
        self._security.authorize_http(request)
        return web.json_response(
            {
                "active": self._session.is_active,
                "can_save": self._session.can_save,
                "remaining_seconds": int(self._session.remaining_seconds),
                "reason": self._session.reason,
            }
        )

    async def save(self, request: web.Request) -> web.Response:
        return await self._run(request, self._session.save_and_finish)

    async def finish(self, request: web.Request) -> web.Response:
        return await self._run(request, self._session.close)

    async def delete(self, request: web.Request) -> web.Response:
        return await self._run(request, self._session.delete_saved)

    async def _run(
        self,
        request: web.Request,
        operation: Callable[[], Awaitable[None]],
    ) -> web.Response:
        self._security.authorize_http(request)
        if self._closing:
            raise web.HTTPServiceUnavailable(text="Server shutting down")
        try:
            await operation()
        except AuthenticationRequiredError:
            return web.json_response(
                {"error": "Вход на площадку не подтверждён"}, status=409
            )
        except SessionClosedError:
            return web.json_response({"error": "Сессия завершена"}, status=410)
        except (SessionError, asyncpg.PostgresError, PlaywrightError, OSError):
            return web.json_response(
                {"error": "Не удалось завершить операцию"}, status=503
            )
        return web.json_response({"ok": True})

    async def shutdown(self, app: web.Application) -> None:
        self._closing = True
        self._session.begin_shutdown()

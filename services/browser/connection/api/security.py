import re
import secrets
import time
from urllib.parse import urlsplit

from aiohttp import web


class ConnectionSecurity:
    def __init__(
        self,
        *,
        token: str,
        origin: str,
        ttl_seconds: float,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,}", token):
            raise ValueError(
                "Access token must contain at least 32 URL-safe characters"
            )

        if ttl_seconds <= 0:
            raise ValueError("Access TTL must be positive")

        parsed = urlsplit(origin)

        if (
            origin != origin.strip()
            or parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Origin must contain only scheme, host and port")

        parsed.port  # Validate the configured port before accepting requests.

        self._token = token
        self._origin = origin
        self._host = parsed.netloc
        self._deadline = time.monotonic() + ttl_seconds

    @property
    def remaining_seconds(self) -> float:
        return max(0, self._deadline - time.monotonic())

    @web.middleware
    async def check_host(self, request, handler):
        if request.host != self._host:
            raise web.HTTPForbidden()

        return await handler(request)

    def authorize_http(self, request: web.Request) -> None:
        origin = request.headers.get("Origin")
        if request.method not in {"GET", "HEAD"} or origin is not None:
            if origin != self._origin:
                raise web.HTTPForbidden()
        if self.remaining_seconds <= 0:
            raise web.HTTPGone(text="Access expired")

        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            raise web.HTTPUnauthorized()
        candidate = authorization.removeprefix("Bearer ")
        if not candidate.isascii() or not secrets.compare_digest(
            candidate, self._token
        ):
            raise web.HTTPUnauthorized()

    def authorize_websocket(self, request: web.Request) -> None:
        if request.headers.get("Origin") != self._origin:
            raise web.HTTPForbidden()

        if self.remaining_seconds <= 0:
            raise web.HTTPGone(text="Access expired")

        protocols = [
            value.strip()
            for value in request.headers.get("Sec-WebSocket-Protocol", "").split(",")
        ]

        for candidate in protocols:
            if candidate.isascii() and secrets.compare_digest(candidate, self._token):
                if "binary" not in protocols:
                    raise web.HTTPBadRequest(
                        text="Binary WebSocket subprotocol required"
                    )
                return

        raise web.HTTPUnauthorized()

    async def add_response_headers(self, request, response) -> None:
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": (
                    "default-src 'self'; "
                    "script-src 'self'; "
                    "style-src 'self' 'unsafe-inline'; "
                    "connect-src 'self'; "
                    "img-src 'self' data:; "
                    "frame-ancestors 'none'"
                ),
            }
        )

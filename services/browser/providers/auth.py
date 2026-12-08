import asyncio
from contextlib import suppress
from urllib.parse import urlsplit

from playwright.async_api import (
    BrowserContext,
    Error as PlaywrightError,
    TimeoutError as PlaywrightTimeoutError,
)

from ..session.exceptions import AuthenticationRequiredError, SessionError


class AccountPageVerifier:
    def __init__(self, url: str, selector: str) -> None:
        parsed_url = urlsplit(url)
        if (
            parsed_url.scheme not in {"http", "https"}
            or not parsed_url.hostname
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.query
            or parsed_url.fragment
            or url != url.strip()
        ):
            raise ValueError(
                "Authentication probe must be an HTTP(S) URL without secrets"
            )
        parsed_url.port
        if not selector.strip():
            raise ValueError("Authentication selector must not be empty")
        self._url = url
        self._selector = selector
        self._expected_location = (
            parsed_url.scheme,
            parsed_url.netloc,
            parsed_url.path,
        )

    async def require(self, context: BrowserContext) -> None:
        page = await context.new_page()
        try:
            response = await page.goto(
                self._url,
                wait_until="domcontentloaded",
                timeout=10_000,
            )
            if response is None or response.status >= 500:
                raise SessionError("Platform is unavailable")
            if response.status >= 400:
                raise AuthenticationRequiredError(
                    "Authentication has not been confirmed"
                )
            parsed = urlsplit(page.url)
            location = (parsed.scheme, parsed.netloc, parsed.path)
            if location != self._expected_location:
                raise AuthenticationRequiredError(
                    "The platform redirected away from the account page"
                )
            try:
                await page.locator(self._selector).wait_for(
                    state="visible",
                    timeout=5_000,
                )
            except PlaywrightTimeoutError:
                raise AuthenticationRequiredError(
                    "Authentication has not been confirmed"
                ) from None
        finally:
            with suppress(PlaywrightError, TimeoutError):
                await asyncio.wait_for(page.close(), timeout=3)

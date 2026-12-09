import asyncio
import os

from playwright.async_api import Browser, BrowserContext, Playwright, async_playwright

from .exceptions import BrowserNotStartedError


class BrowserManager:
    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._close_lock = asyncio.Lock()

    async def run(self, *, headless: bool = False, display: str | None = None) -> None:
        if self._browser is not None:
            return
        environment = os.environ.copy()
        if display is not None:
            environment["DISPLAY"] = display
        self._playwright = await async_playwright().start()
        try:
            self._browser = await self._playwright.chromium.launch(
                headless=headless,
                env=environment,
                chromium_sandbox=True,
                # The visible window is used for interactive account sign-in.
                # Keep the remaining Playwright defaults and sandbox enabled.
                ignore_default_args=["--enable-automation"] if not headless else None,
                args=(
                    ["--disable-blink-features=AutomationControlled"]
                    if not headless
                    else []
                ),
            )
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        async with self._close_lock:
            browser = self._browser
            playwright = self._playwright
            try:
                if browser is not None:
                    await asyncio.wait_for(browser.close(), timeout=5)
            finally:
                if playwright is not None:
                    await asyncio.wait_for(playwright.stop(), timeout=5)
                    self._playwright = None
                    self._browser = None
                elif browser is None or not browser.is_connected():
                    self._browser = None

    async def create_context(self, storage_state: dict | None = None) -> BrowserContext:
        if self._browser is None:
            raise BrowserNotStartedError("Browser is not started")

        return await self._browser.new_context(
            accept_downloads=False, storage_state=storage_state
        )

    @property
    def is_running(self) -> bool:
        return self._browser is not None and self._browser.is_connected()

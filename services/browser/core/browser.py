from playwright.async_api import Browser, BrowserContext, Playwright, async_playwright

from .exceptions import BrowserNotStartedError


class BrowserManager:
    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None

    async def run(self, *, headless: bool = False) -> None:
        if self._browser is not None:
            return
        self._playwright = await async_playwright().start()
        try:
            self._browser = await self._playwright.chromium.launch(
                headless=headless,
            )
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        browser = self._browser
        playwright = self._playwright
        self._browser = None
        self._playwright = None
        try:
            if browser is not None:
                await browser.close()
        finally:
            if playwright is not None:
                await playwright.stop()

    async def create_context(self) -> BrowserContext:
        if self._browser is None:
            raise BrowserNotStartedError("Browser is not started")

        return await self._browser.new_context(
            accept_downloads=False,
        )

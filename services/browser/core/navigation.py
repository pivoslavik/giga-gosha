from playwright.async_api import Page

from packages.platforms import PlatformSource

from .exceptions import UnsupportedPlatformError

PLATFORM_URLS: dict[PlatformSource, str] = {
    PlatformSource.HH: "https://hh.ru/account/login",
    PlatformSource.HABR: "https://career.habr.com",
}


async def go_to_platform(page: Page, platform: PlatformSource) -> None:
    try:
        url = PLATFORM_URLS[platform]
    except KeyError:
        raise UnsupportedPlatformError(f"Unsupported platform: {platform}") from None
    await page.goto(url, wait_until="domcontentloaded")

import asyncio

from packages.runtime.health import serve_health
from packages.platforms import PlatformSource
from .core.navigation import go_to_platform
from .core.browser import BrowserManager


async def main() -> None:
    manager = BrowserManager()
    try:
        await manager.run(headless=False)

        context = await manager.create_context()
        page = await context.new_page()
        await go_to_platform(page=page, platform=PlatformSource.HABR)
        await asyncio.Event().wait()
    finally:
        await manager.close()


if __name__ == "__main__":
    serve_health("browser")
    asyncio.run(main())

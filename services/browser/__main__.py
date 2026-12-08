import asyncio
import secrets
import signal
from contextlib import AsyncExitStack

import asyncpg
from aiohttp import web
from pydantic import ValidationError

from packages.runtime.db.config import DatabaseConfig
from packages.runtime.db.db import add_new_connection

from .config import BrowserConfig
from .connection.api.core import create_app
from .core.browser import BrowserManager
from .providers.auth import AccountPageVerifier
from .session.exceptions import SessionError
from .session.manager import SessionManager
from .session.models import Account
from .storage.snapshots import SnapshotStore
from .virtualization.display import VirtualDisplay
from .virtualization.vnc import VncServer


async def close_pool(pool: asyncpg.Pool) -> None:
    try:
        await asyncio.wait_for(pool.close(), timeout=5)
    except TimeoutError:
        pool.terminate()


async def run_session(config: BrowserConfig) -> None:
    verifier = None
    if config.mode != "delete":
        assert config.auth_probe_url is not None
        assert config.auth_selector is not None
        verifier = AccountPageVerifier(config.auth_probe_url, config.auth_selector)
        if not (config.novnc_path / "core/rfb.js").is_file():
            raise SessionError("noVNC assets are not installed at BROWSER_NOVNC_PATH")

    async with AsyncExitStack() as cleanup:
        pool = await asyncio.wait_for(add_new_connection(DatabaseConfig()), timeout=10)
        cleanup.push_async_callback(close_pool, pool)
        browser = BrowserManager()
        display = VirtualDisplay()
        vnc = VncServer()
        session = SessionManager(
            account=Account(user_id=config.user_id, source=config.platform),
            browser=browser,
            display=display,
            vnc=vnc,
            store=SnapshotStore(config.snapshot_dir),
            pool=pool,
            verifier=verifier,
            ttl_seconds=config.ttl_seconds,
        )
        cleanup.push_async_callback(session.close)

        if config.mode == "delete":
            await session.delete_saved()
            print("Saved authentication deleted", flush=True)
            return

        await session.start(restore=config.mode == "restore")
        token = secrets.token_urlsafe(32)
        app = create_app(
            vnc,
            session,
            token=token,
            origin=config.origin,
            novnc_path=config.novnc_path,
        )
        runner = web.AppRunner(app, access_log=None)
        cleanup.push_async_callback(runner.cleanup)
        await runner.setup()
        await web.TCPSite(runner, host=config.host, port=config.port).start()
        print(f"Откройте: {config.origin}/#{token}", flush=True)
        await session.watch()


async def main() -> None:
    config = BrowserConfig()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals = (signal.SIGINT, signal.SIGTERM)
    for sig in signals:
        loop.add_signal_handler(sig, stop.set)

    working = asyncio.create_task(run_session(config))
    stopping = asyncio.create_task(stop.wait())
    try:
        completed, _ = await asyncio.wait(
            (working, stopping), return_when=asyncio.FIRST_COMPLETED
        )
        if working in completed:
            await working
    finally:
        working.cancel()
        stopping.cancel()
        await asyncio.gather(working, stopping, return_exceptions=True)
        for sig in signals:
            loop.remove_signal_handler(sig)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ValidationError as error:
        fields = ", ".join(
            ".".join(str(part) for part in item["loc"]) or "configuration"
            for item in error.errors(include_input=False)
        )
        raise SystemExit(f"Invalid settings: {fields}") from None
    except SessionError as error:
        raise SystemExit(str(error)) from None

import asyncio
import time

import asyncpg
from playwright.async_api import BrowserContext

from packages.runtime.db.external_session.delete import (
    delete_external_session_from_db,
)
from packages.runtime.db.external_session.get import (
    get_external_session_by_user_id_and_source,
)
from packages.runtime.db.external_session.models import ExternalSession
from packages.runtime.db.external_session.upsert import (
    upsert_external_session_to_db,
)

from ..core.browser import BrowserManager
from ..core.navigation import go_to_platform
from ..providers.auth import AccountPageVerifier
from ..storage.snapshots import SnapshotStore
from ..virtualization.display import VirtualDisplay
from ..virtualization.vnc import VncServer
from .exceptions import NoSavedSessionError, SessionClosedError, SessionError
from .models import Account


class SessionManager:
    def __init__(
        self,
        *,
        account: Account,
        browser: BrowserManager,
        display: VirtualDisplay,
        vnc: VncServer,
        store: SnapshotStore,
        pool: asyncpg.Pool,
        verifier: AccountPageVerifier | None,
        ttl_seconds: float,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("Session TTL must be positive")

        self.account = account
        self.closed = asyncio.Event()
        self.reason: str | None = None
        self._browser = browser
        self._display = display
        self._vnc = vnc
        self._store = store
        self._pool = pool
        self._verifier = verifier
        self._ttl_seconds = ttl_seconds
        self._context: BrowserContext | None = None
        self._deadline: float | None = None
        self._started = False
        self._closing = False
        self._released = False
        self._lock = asyncio.Lock()

    @property
    def remaining_seconds(self) -> float:
        if self._deadline is None:
            return 0
        return max(0, self._deadline - time.monotonic())

    @property
    def is_active(self) -> bool:
        return (
            self._started
            and self._context is not None
            and not self._closing
            and not self.closed.is_set()
            and self.remaining_seconds > 0
            and self._browser.is_running
        )

    async def start(self, *, restore: bool = False) -> None:
        async with self._lock:
            if self._deadline is not None or self._closing or self.closed.is_set():
                raise SessionError("Session has already been started or closed")
            verifier = self._verifier
            if verifier is None:
                raise SessionError("Authentication verifier is not configured")

            self._deadline = time.monotonic() + self._ttl_seconds
            try:
                async with asyncio.timeout(min(30, self._ttl_seconds)):
                    state = await self._load_snapshot() if restore else None
                    await self._display.run()
                    await self._browser.run(headless=False, display=self._display.name)
                    self._context = await self._browser.create_context(
                        storage_state=state
                    )
                    page = await self._context.new_page()
                    await go_to_platform(page, self.account.source)
                    if restore:
                        await verifier.require(self._context)
                    if self._closing or self.remaining_seconds <= 0:
                        raise SessionClosedError("Session ended during startup")
                    await self._vnc.run(self._display.name)
                    self._started = True
                    self._require_active()
            except BaseException:
                self._closing = True
                self.reason = "startup_failed"
                try:
                    await self._release_safely()
                finally:
                    self.closed.set()
                raise

    async def save_and_finish(self) -> None:
        async with self._lock:
            context = self._require_active()
            verifier = self._verifier
            if verifier is None:
                raise SessionError("Authentication verifier is not configured")

            try:
                async with asyncio.timeout(min(30, self.remaining_seconds)):
                    await verifier.require(context)
                    state = await context.storage_state(indexed_db=True)
                    self._require_active()
                    reference = self._store.save(self.account, state)
                    self._require_active()
                    record = ExternalSession(
                        user_id=self.account.user_id,
                        source=self.account.source,
                        credential_ref=reference,
                    )
                    # Keep the new file if commit fails: its outcome may be unknown.
                    async with self._pool.acquire() as conn:
                        async with conn.transaction():
                            await upsert_external_session_to_db(conn, record)
            except TimeoutError:
                if self.remaining_seconds <= 0:
                    raise SessionClosedError("Session expired") from None
                raise SessionError("Saving timed out") from None

            # Do not let another close change the result after a successful commit.
            self._closing = True
            await self._finish_locked(reason="saved", delete_saved=False)

    async def close(self, reason: str = "cancelled") -> None:
        self.begin_shutdown()
        async with self._lock:
            await self._finish_locked(reason=reason, delete_saved=False)

    async def delete_saved(self) -> None:
        self.begin_shutdown()
        async with self._lock:
            await self._finish_locked(reason="deleted", delete_saved=True)

    def begin_shutdown(self) -> None:
        self._closing = True

    async def watch(self) -> None:
        while not self.closed.is_set():
            if self.remaining_seconds <= 0:
                await self.close(reason="expired")
                return
            if not (
                self._browser.is_running
                and self._display.is_running
                and self._vnc.is_running
                and self._context is not None
                and self._context.pages
            ):
                await self.close(reason="environment_failed")
                return
            try:
                await asyncio.wait_for(self.closed.wait(), timeout=0.25)
            except TimeoutError:
                pass

    async def _load_snapshot(self) -> dict:
        async with self._pool.acquire() as conn:
            record = await get_external_session_by_user_id_and_source(
                conn, self.account.user_id, self.account.source
            )
        if record is None:
            raise NoSavedSessionError("Saved authentication not found")
        return self._store.load(self.account, record.credential_ref)

    async def _finish_locked(self, *, reason: str, delete_saved: bool) -> None:
        if self.closed.is_set() and self._released and not delete_saved:
            return
        if not self.closed.is_set():
            self.reason = reason if not delete_saved else "deleting"
        try:
            if not self._released:
                await self._release_safely()
            if delete_saved:
                async with asyncio.timeout(30):
                    async with self._pool.acquire() as conn:
                        async with conn.transaction():
                            await delete_external_session_from_db(
                                conn, self.account.user_id, self.account.source
                            )
                    self._store.delete_all(self.account)
                self.reason = "deleted"
        except BaseException:
            if delete_saved:
                self.reason = "delete_failed"
            elif not self._released:
                self.reason = "cleanup_failed"
            raise
        finally:
            self.closed.set()

    async def _release_safely(self) -> None:
        cleanup = asyncio.create_task(self._release_resources())
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            await cleanup
            raise

    async def _release_resources(self) -> None:
        results = await asyncio.gather(
            self._vnc.close(), self._browser.close(), return_exceptions=True
        )
        results.extend(
            await asyncio.gather(self._display.close(), return_exceptions=True)
        )
        self._context = None
        self._started = False
        for result in results:
            if isinstance(result, BaseException):
                raise SessionError(
                    "Failed to release the browser environment"
                ) from result
        self._released = True

    def _require_active(self) -> BrowserContext:
        if not self.is_active or self._context is None:
            raise SessionClosedError("Session is not active")
        return self._context

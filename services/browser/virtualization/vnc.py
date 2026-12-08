import asyncio
from contextlib import suppress

from .exceptions import VncServerError
from .commands import create_x11vnc_process


class VncServer:
    def __init__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self._port: int | None = None
        self._lock = asyncio.Lock()

    @property
    def port(self) -> int:
        if self._port is None:
            raise VncServerError("VNC server is not started")
        return self._port

    async def run(self, display: str) -> None:
        async with self._lock:
            if self._process is not None and self._process.returncode is None:
                return
            await self._close()
            try:
                self._process = await create_x11vnc_process(display=display)
                # TODO: move port read from run func
                assert self._process.stdout is not None
                async with asyncio.timeout(10):
                    while line := await self._process.stdout.readline():
                        if line.startswith(b"PORT="):
                            self._port = int(line.partition(b"=")[2])
                            return
                raise VncServerError("x11vnc exited without reporting a port")
            except TimeoutError:
                await self._close()
                raise VncServerError("VNC server startup timed out") from None
            except BaseException:
                await self._close()
                raise

    async def close(self) -> None:
        async with self._lock:
            await self._close()

    async def _close(self) -> None:
        process = self._process
        if process is None:
            return
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=3)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        else:
            await process.wait()
        self._process = None
        self._port = None

    @property
    def is_running(self) -> bool:
        return (
            self._process is not None
            and self._process.returncode is None
            and self._port is not None
        )

import asyncio
from contextlib import suppress
from pathlib import Path

from .commands import create_xvfb_process
from .exceptions import VirtualDisplayError


class VirtualDisplay:
    def __init__(self) -> None:
        self._name: str | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()

    @property
    def name(self) -> str:
        if self._name is None:
            raise VirtualDisplayError("Virtual display is not started")
        return self._name

    async def run(self) -> None:
        async with self._lock:
            if self._process is not None and self._process.returncode is None:
                return
            await self._close()
            try:
                self._process = await create_xvfb_process()
                # TODO: move number read from run func
                assert self._process.stdout is not None
                line = await asyncio.wait_for(
                    self._process.stdout.readline(), timeout=10
                )
                number = line.strip()
                if not number.isdigit():
                    raise VirtualDisplayError("Xvfb did not report a display number")
                if self._process.returncode is not None:
                    raise VirtualDisplayError("Xvfb exited during startup")
                self._name = f":{int(number)}"
                await self._configure_keyboard()
            except TimeoutError:
                await self._close()
                raise VirtualDisplayError("Xvfb startup timed out") from None
            except BaseException:
                await self._close()
                raise

    async def _configure_keyboard(self) -> None:
        keymap = Path(__file__).with_name("keyboard.xkb").read_bytes()
        process = await asyncio.create_subprocess_exec(
            "xkbcomp",
            "-w",
            "0",
            "-",
            self.name,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await asyncio.wait_for(process.communicate(keymap), timeout=5)
            if process.returncode != 0:
                raise VirtualDisplayError("Failed to configure keyboard layouts")
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()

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
        self._name = None

    @property
    def is_running(self) -> bool:
        return (
            self._process is not None
            and self._process.returncode is None
            and self._name is not None
        )

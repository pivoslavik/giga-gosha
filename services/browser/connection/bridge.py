import asyncio
from contextlib import suppress

from aiohttp import WSMsgType, web


class VncBridge:
    def __init__(self, port: int) -> None:
        self._port = port

    async def run(self, websocket: web.WebSocketResponse) -> None:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", self._port),
                timeout=3,
            )
        except TimeoutError:
            raise ConnectionError("VNC connection timed out") from None

        tasks = []

        try:
            tasks = [
                asyncio.create_task(self._screen_to_web(reader, websocket)),
                asyncio.create_task(self._web_to_screen(websocket, writer)),
            ]

            completed, _ = await asyncio.wait(
                tasks,
                return_when=asyncio.FIRST_COMPLETED,
            )

            for task in completed:
                task.result()
        finally:
            try:
                for task in tasks:
                    task.cancel()

                await asyncio.gather(*tasks, return_exceptions=True)
            finally:
                writer.close()

                with suppress(ConnectionError, TimeoutError):
                    await asyncio.wait_for(writer.wait_closed(), timeout=3)

    async def _screen_to_web(
        self,
        reader: asyncio.StreamReader,
        websocket: web.WebSocketResponse,
    ) -> None:
        while data := await reader.read(64 * 1024):
            await websocket.send_bytes(data)

    async def _web_to_screen(
        self,
        websocket: web.WebSocketResponse,
        writer: asyncio.StreamWriter,
    ) -> None:
        async for message in websocket:
            if message.type != WSMsgType.BINARY:
                raise ConnectionError("Expected binary WebSocket data")

            writer.write(message.data)
            await writer.drain()

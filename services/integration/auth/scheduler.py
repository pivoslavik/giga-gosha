import asyncio
import re
import secrets

import asyncpg
from aiohttp import ClientError, ClientSession, ClientTimeout


class Scheduler:
    def __init__(self, repository, config):
        self.repo = repository
        self.config = config
        self.client = ClientSession(timeout=ClientTimeout(total=3))
        self.task = None

    async def rpc(self, method, path, data=None):
        headers = {
            "Authorization": "Bearer " + self.config.worker_token.get_secret_value()
        }
        async with self.client.request(
            method, self.config.worker_url + path, headers=headers, json=data
        ) as response:
            response.raise_for_status()
            return await response.json() if response.status != 204 else {}

    async def tick(self):
        await self.repo.reap()
        state = await self.rpc("GET", "/control/state")
        job = await self.repo.active(self.config.worker_id)
        phase = state["phase"]
        if phase == "idle":
            if job:
                await self.repo.finish(job, "interrupted")
                return
            capability = secrets.token_urlsafe(32)
            job = await self.repo.claim(self.config.worker_id, capability)
            if job:
                await self.rpc(
                    "POST",
                    "/control/start",
                    {
                        "id": str(job["id"]),
                        "attempt": str(job["attempt"]),
                        "user_id": job["user_id"],
                        "source": job["source"],
                        "kind": job["kind"],
                        "capability": capability,
                        "viewer_token": secrets.token_urlsafe(32),
                    },
                )
            return
        same = (
            job
            and str(job["id"]) == state.get("id")
            and str(job["attempt"]) == state.get("attempt")
        )
        identity = {"id": state.get("id"), "attempt": state.get("attempt")}
        if phase == "finished":
            if same:
                result = state.get("result", "failed")
                terminal = {
                    "saved",
                    "checked",
                    "deleted",
                    "cancelled",
                    "expired",
                    "interrupted",
                }
                await self.repo.finish(
                    job,
                    result if result in terminal else "failed",
                    None if result in terminal else result,
                )
            await self.rpc("POST", "/control/release", identity)
        elif phase == "broken":
            if same:
                await self.repo.finish(job, "interrupted")
        elif phase in {"starting", "ready"}:
            if not same or job["cancel_requested"] or not await self.repo.renew(job):
                await self.rpc("POST", "/control/cancel", identity)
                return
            await self.rpc("POST", "/control/heartbeat", identity)
            if phase == "ready":
                url = state.get("access_url", "")
                prefix = self.config.browser_origin + "/#"
                if not url.startswith(prefix) or not re.fullmatch(
                    r"[A-Za-z0-9_-]{32,}", url[len(prefix) :]
                ):
                    await self.rpc("POST", "/control/cancel", identity)
                    return
                await self.repo.ready(job, url, state.get("can_save", False))

    async def run(self):
        while True:
            try:
                await self.tick()
            except (ClientError, TimeoutError, asyncpg.PostgresError, OSError):
                # No replay of a start request with unknown outcome: next tick reads worker state.
                pass
            await asyncio.sleep(1)

    async def start(self, app):
        self.task = asyncio.create_task(self.run())

    async def stop(self, app):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.client.close()

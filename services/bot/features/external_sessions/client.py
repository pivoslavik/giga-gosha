from aiohttp import ClientSession, ClientError, ClientTimeout
from packages.platforms import PlatformSource


class IntegrationUnavailable(RuntimeError):
    pass


class JobConflict(RuntimeError):
    pass


class IntegrationClient:
    def __init__(self, session: ClientSession, url: str, token: str):
        self.session = session
        self.url = url.rstrip("/")
        self.token = token

    async def request(self, method, path, data=None, *, timeout=5):
        try:
            async with self.session.request(
                method,
                self.url + path,
                headers={"Authorization": "Bearer " + self.token},
                json=data,
                timeout=ClientTimeout(total=timeout),
            ) as response:
                if response.status == 409:
                    raise JobConflict("Для аккаунта уже выполняется другая операция")
                if response.status >= 400:
                    raise IntegrationUnavailable("Сервис авторизации недоступен")
                return await response.json()
        except (ClientError, TimeoutError) as error:
            raise IntegrationUnavailable("Сервис авторизации недоступен") from error

    async def create(
        self, telegram_id, message_id, source: PlatformSource, kind="login"
    ):
        return await self.request(
            "POST",
            "/jobs",
            {
                "telegram_id": telegram_id,
                "message_id": message_id,
                "source": source.value,
                "kind": kind,
            },
        )

    async def cancel(self, telegram_id, job_id):
        return await self.request(
            "POST", f"/jobs/{job_id}/cancel", {"telegram_id": telegram_id}
        )

    async def save(self, telegram_id, job_id):
        try:
            return await self.request(
                "POST", f"/jobs/{job_id}/save", {"telegram_id": telegram_id}, timeout=40
            )
        except JobConflict:
            raise IntegrationUnavailable(
                "Сохранение пока недоступно: сессия закрыта или вход не подтверждён"
            ) from None

    async def notifications(self):
        return await self.request("GET", "/jobs/notifications")

    async def acknowledge(self, job_id, revision):
        await self.request("POST", f"/jobs/{job_id}/ack", {"revision": revision})

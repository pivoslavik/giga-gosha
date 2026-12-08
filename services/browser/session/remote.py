from aiohttp import ClientSession, ClientError
from packages.browser_jobs.models import Assignment
from packages.external_sessions.models import Account
from .exceptions import LeaseLostError, NoSavedSessionError, SessionError


class RemoteSessionPersistence:
    def __init__(self, client: ClientSession, base_url: str, assignment: Assignment):
        self.client = client
        self.job = assignment
        self.base = f"{base_url}/worker/jobs/{assignment.id}/{assignment.attempt}"
        self.account = Account(user_id=assignment.user_id, source=assignment.source)

    async def request(self, method, resource, data=None):
        headers = {"Authorization": "Bearer " + self.job.capability.get_secret_value()}
        try:
            async with self.client.request(
                method, self.base + "/" + resource, headers=headers, json=data
            ) as response:
                if response.status == 410:
                    raise LeaseLostError("Job lease expired")
                if response.status == 404:
                    raise NoSavedSessionError("Saved authentication not found")
                if response.status >= 400:
                    raise SessionError("Authentication storage rejected the operation")
                return await response.json()
        except (ClientError, TimeoutError) as error:
            raise SessionError("Authentication storage is unavailable") from error

    async def validate(self):
        data = await self.request("GET", "lease")
        if (data["user_id"], data["source"], data["kind"]) != (
            self.job.user_id,
            self.job.source.value,
            self.job.kind,
        ):
            raise LeaseLostError("Assignment mismatch")
        return float(data["seconds"])

    def check_account(self, account):
        if account != self.account:
            raise SessionError("Account does not match the assignment")

    async def load(self, account):
        self.check_account(account)
        return await self.request("GET", "snapshot")

    async def save(self, account, state):
        self.check_account(account)
        await self.request("PUT", "snapshot", {"state": state})

    async def delete(self, account):
        self.check_account(account)
        await self.request("DELETE", "snapshot")

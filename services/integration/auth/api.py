import json
import re
from urllib.parse import urlsplit
import secrets
from uuid import UUID

import asyncpg
from aiohttp import web, ClientSession, ClientTimeout, ClientError
from pydantic import ValidationError

from packages.browser_jobs.models import JobRequest
from packages.browser_jobs.repository import JobsRepository
from packages.external_sessions.exceptions import NoSavedSessionError, SessionError
from packages.external_sessions.models import Account
from packages.external_sessions.snapshots import SnapshotStore
from packages.runtime.db.external_session import (
    ExternalSession,
    delete_external_session_from_db,
    get_external_session_by_user_id_and_source,
    upsert_external_session_to_db,
)


def response(data, status=200):
    return web.json_response(
        data, status=status, dumps=lambda value: json.dumps(value, default=str)
    )


def bearer(request):
    value = request.headers.get("Authorization", "")
    if not value.startswith("Bearer "):
        raise web.HTTPUnauthorized()
    return value[7:]


def public_job(job):
    keys = (
        "id",
        "source",
        "kind",
        "status",
        "message_id",
        "telegram_id",
        "revision",
        "ready_url",
        "error_code",
        "cancel_requested",
    )
    return {key: job[key] for key in keys if key in job}


class AuthApi:
    def __init__(
        self,
        repository: JobsRepository,
        store: SnapshotStore,
        token: str,
        *,
        viewer_url="http://browser:8080",
        browser_origin="http://127.0.0.1:8090"
    ):
        self.repo = repository
        self.store = store
        self.token = token
        self.viewer_url = viewer_url
        self.browser_origin = browser_origin

    def authorize_bot(self, request):
        value = bearer(request)
        if not value.isascii() or not secrets.compare_digest(value, self.token):
            raise web.HTTPUnauthorized()

    @web.middleware
    async def errors(self, request, handler):
        try:
            return await handler(request)
        except (ValidationError, ValueError, UnicodeDecodeError, KeyError, TypeError):
            raise web.HTTPBadRequest(text="Invalid request") from None
        except NoSavedSessionError:
            raise web.HTTPNotFound(text="Saved authentication not found") from None
        except (SessionError, asyncpg.PostgresError, OSError):
            raise web.HTTPServiceUnavailable(text="Storage unavailable") from None

    async def health(self, request):
        async with self.repo.pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        return response({"status": "ok"})

    async def create(self, request):
        self.authorize_bot(request)
        data = JobRequest.model_validate(await request.json())
        try:
            job = await self.repo.create(data)
        except asyncpg.UniqueViolationError:
            job = await self.repo.active_for_menu(data.telegram_id, data.message_id)
            if job is None:
                raise web.HTTPConflict(text="A job already owns this menu") from None
        # Return the existing operation so the user can see and cancel it.
        # Requesting another kind never starts it concurrently for this account.
        return response(public_job(job), status=202)

    async def notifications(self, request):
        self.authorize_bot(request)
        return response([public_job(job) for job in await self.repo.notifications()])

    async def owned(self, request):
        self.authorize_bot(request)
        job = await self.repo.owned(
            UUID(request.match_info["id"]), int(request.query["telegram_id"])
        )
        if job is None:
            raise web.HTTPNotFound()
        return response(public_job(job))

    async def cancel(self, request):
        self.authorize_bot(request)
        data = await request.json()
        job = await self.repo.cancel(
            UUID(request.match_info["id"]), int(data["telegram_id"])
        )
        if job is None:
            raise web.HTTPNotFound()
        return response(public_job(job))

    async def save(self, request):
        self.authorize_bot(request)
        data = await request.json()
        job = await self.repo.owned(
            UUID(request.match_info["id"]), int(data["telegram_id"])
        )
        if job is None:
            raise web.HTTPNotFound()
        if job["status"] == "saved":
            return response({"ok": True})
        if job["status"] != "ready" or job["cancel_requested"]:
            raise web.HTTPConflict(text="Session is not ready")
        prefix = self.browser_origin + "/#"
        url = job.get("ready_url") or ""
        token = url.removeprefix(prefix)
        if not url.startswith(prefix) or not re.fullmatch(r"[A-Za-z0-9_-]{32,}", token):
            raise web.HTTPConflict(text="Viewer access unavailable")
        headers = {
            "Host": urlsplit(self.browser_origin).netloc,
            "Origin": self.browser_origin,
            "Authorization": "Bearer " + token,
        }
        try:
            async with ClientSession(timeout=ClientTimeout(total=35)) as client:
                async with client.post(
                    self.viewer_url + "/api/save",
                    headers=headers,
                    allow_redirects=False,
                ) as result:
                    if result.status == 409:
                        raise web.HTTPConflict(text="Authentication was not confirmed")
                    if result.status != 200:
                        raise web.HTTPServiceUnavailable(
                            text="Browser save unavailable"
                        )
        except (ClientError, TimeoutError):
            raise web.HTTPServiceUnavailable(text="Browser save unavailable") from None
        return response({"ok": True})

    async def acknowledge(self, request):
        self.authorize_bot(request)
        data = await request.json()
        await self.repo.acknowledge(
            UUID(request.match_info["id"]), int(data["revision"])
        )
        return response({"ok": True})

    async def snapshot(self, request):
        job_id = UUID(request.match_info["id"])
        attempt = UUID(request.match_info["attempt"])
        token = bearer(request)
        names = None
        account = None
        async with self.repo.pool.acquire() as conn:
            async with conn.transaction():
                job = await self.repo.fence(conn, job_id, attempt, token)
                if job is None:
                    raise web.HTTPGone(text="Job lease expired")
                account = Account(user_id=job["user_id"], source=job["source"])
                if request.match_info.get("resource") == "lease":
                    return response(
                        {
                            "seconds": float(job["remaining"]),
                            "user_id": job["user_id"],
                            "source": job["source"],
                            "kind": job["kind"],
                        }
                    )
                if request.method == "GET":
                    record = await get_external_session_by_user_id_and_source(
                        conn, account.user_id, account.source
                    )
                    if record is None:
                        raise NoSavedSessionError()
                    return response(self.store.load(account, record.credential_ref))
                if request.method == "PUT":
                    if (
                        job["kind"] not in {"login", "restore"}
                        or job["status"] != "ready"
                    ):
                        raise web.HTTPConflict()
                    data = await request.json()
                    if not isinstance(data, dict) or not isinstance(
                        data.get("state"), dict
                    ):
                        raise web.HTTPBadRequest()
                    reference = self.store.save(account, data["state"])
                    await upsert_external_session_to_db(
                        conn,
                        ExternalSession(
                            user_id=account.user_id,
                            source=account.source,
                            credential_ref=reference,
                        ),
                    )
                elif request.method == "DELETE":
                    if job["kind"] == "check_auth":
                        raise web.HTTPForbidden()
                    names = self.store.list_files(account)
                    await delete_external_session_from_db(
                        conn, account.user_id, account.source
                    )
        if names is not None:
            # Delete only the versions captured before commit, never a later job's files.
            self.store.delete_files(account, names)
        return response({"ok": True})

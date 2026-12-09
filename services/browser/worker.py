import asyncio
import hashlib
import logging
import secrets
import signal
import time

from aiohttp import ClientSession, ClientTimeout, web
from pydantic import ValidationError

from packages.browser_jobs.models import Assignment
from packages.external_sessions.models import Account
from .connection.api.core import create_app
from .core.browser import BrowserManager
from .providers.auth import AccountPageVerifier
from .session.exceptions import (
    AuthenticationRequiredError,
    LeaseLostError,
    NoSavedSessionError,
    SessionError,
)
from .session.manager import SessionManager
from .session.remote import RemoteSessionPersistence
from .virtualization.display import VirtualDisplay
from .virtualization.vnc import VncServer
from .worker_config import WorkerConfig
from .applications.api import ApplicationsApi


class WorkerControl:
    def __init__(self, config, client):
        self.config = config
        self.client = client
        self.phase = "idle"
        self.assignment = None
        self.session = None
        self.task = None
        self.monitor = None
        self.deadline = 0
        self.result = None
        self.stop_reason = "interrupted"
        self.stop_sent = False
        self.recycling = asyncio.Event()
        self.fatal = asyncio.Event()

    def authorize(self, request):
        value = request.headers.get("Authorization", "")
        if not value.startswith("Bearer "):
            raise web.HTTPUnauthorized()
        digest = hashlib.sha256(value[7:].encode()).hexdigest()
        if not secrets.compare_digest(digest, self.config.control_token_sha256):
            raise web.HTTPUnauthorized()

    def match(self, data):
        return (
            self.assignment is not None
            and str(self.assignment.id) == str(data.get("id"))
            and str(self.assignment.attempt) == str(data.get("attempt"))
        )

    async def health(self, request):
        return web.json_response(
            {"status": "ok", "phase": self.phase},
            status=503 if self.fatal.is_set() else 200,
        )

    async def state(self, request):
        self.authorize(request)
        data = {"phase": self.phase}
        if self.assignment:
            data.update(
                id=str(self.assignment.id),
                attempt=str(self.assignment.attempt),
                result=self.result,
            )
            if self.phase == "ready" and self.session.is_active:
                data["access_url"] = (
                    self.config.public_origin
                    + "/#"
                    + self.assignment.viewer_token.get_secret_value()
                )
                data["can_save"] = self.session.can_save
        return web.json_response(data)

    async def start(self, request):
        self.authorize(request)
        try:
            data = Assignment.model_validate(await request.json())
        except (ValidationError, ValueError):
            raise web.HTTPBadRequest(text="Invalid assignment") from None
        if self.phase != "idle":
            if (
                self.assignment
                and self.assignment.id == data.id
                and self.assignment.attempt == data.attempt
            ):
                return web.json_response({"accepted": True}, status=202)
            raise web.HTTPConflict(text="Worker is busy")
        self.assignment = data
        self.phase = "starting"
        self.deadline = time.monotonic() + 15
        self.task = asyncio.create_task(self.execute(data))
        self.monitor = asyncio.create_task(self.watch_lease())
        return web.json_response({"accepted": True}, status=202)

    async def heartbeat(self, request):
        self.authorize(request)
        if not self.match(await request.json()):
            raise web.HTTPConflict()
        self.deadline = time.monotonic() + 15
        return web.json_response({"ok": True})

    def stop_current(self, reason):
        if self.stop_sent:
            return
        self.stop_sent = True
        self.stop_reason = reason
        if self.session:
            self.session.begin_shutdown()
        if self.task and not self.task.done():
            self.task.cancel()

    async def cancel(self, request):
        self.authorize(request)
        if not self.match(await request.json()):
            raise web.HTTPConflict()
        self.stop_current("cancelled")
        return web.json_response({"ok": True})

    async def release(self, request):
        self.authorize(request)
        if not self.match(await request.json()) or self.phase != "finished":
            raise web.HTTPConflict()
        self.phase = "recycling"
        self.recycling.set()
        return web.json_response({"ok": True})

    async def watch_lease(self):
        while self.phase in {"starting", "ready"}:
            if time.monotonic() >= self.deadline:
                self.stop_current("interrupted")
                return
            await asyncio.sleep(0.25)

    async def execute(self, job):
        runner = None
        session = None
        result = "failed"
        try:
            persistence = RemoteSessionPersistence(
                self.client, self.config.integration_url, job
            )
            await persistence.validate()
            probe = self.config.probes.get(job.source)
            if not probe and job.kind == "check_auth":
                result = "auth_probe_missing"
                return
            verifier = AccountPageVerifier(probe.url, probe.selector) if probe else None
            browser, display, vnc = BrowserManager(), VirtualDisplay(), VncServer()
            session = SessionManager(
                account=Account(user_id=job.user_id, source=job.source),
                browser=browser,
                display=display,
                vnc=vnc,
                persistence=persistence,
                verifier=verifier,
                ttl_seconds=self.config.ttl_seconds,
            )
            self.session = session
            if job.kind == "delete":
                await session.delete_saved()
            else:
                await session.start(
                    restore=job.kind in {"restore", "check_auth"},
                    interactive=job.kind != "check_auth",
                )
                if job.kind == "check_auth":
                    await session.close(reason="checked")
                else:
                    runner = web.AppRunner(
                        create_app(
                            vnc,
                            session,
                            token=job.viewer_token.get_secret_value(),
                            origin=self.config.public_origin,
                            novnc_path=self.config.novnc_path,
                        ),
                        access_log=None,
                    )
                    await runner.setup()
                    await web.TCPSite(runner, "0.0.0.0", 8080).start()
                    self.phase = "ready"
                    await session.watch()
            result = session.reason or "failed"
        except asyncio.CancelledError:
            result = self.stop_reason
        except (AuthenticationRequiredError, NoSavedSessionError):
            result = "needs_login"
        except LeaseLostError:
            result = "interrupted"
        except Exception as error:
            logging.getLogger(__name__).warning(
                "Browser assignment failed (%s)", type(error).__name__
            )
            result = "failed"
        finally:
            try:
                if runner:
                    await runner.cleanup()
            finally:
                try:
                    if session:
                        await session.close()
                except Exception:
                    result = "failed"
                self.result = result
                if session and not session.resources_released:
                    self.phase = "broken"
                    self.fatal.set()
                else:
                    self.phase = "finished"

    async def shutdown(self, app):
        self.stop_current("interrupted")
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)
        if self.monitor:
            self.monitor.cancel()
            await asyncio.gather(self.monitor, return_exceptions=True)


async def main():
    config = WorkerConfig()
    client = ClientSession(timeout=ClientTimeout(total=10))
    control = WorkerControl(config, client)
    applications = ApplicationsApi(control)
    app = web.Application(client_max_size=128 * 1024)
    app.router.add_get("/health", control.health)
    app.router.add_post("/control/applications/prepare", applications.prepare)
    app.router.add_post("/control/applications/send", applications.send)
    app.router.add_post("/control/applications/close", applications.close)
    app.router.add_post("/control/applications/status", applications.status)
    app.router.add_get("/control/state", control.state)
    app.router.add_post("/control/start", control.start)
    app.router.add_post("/control/heartbeat", control.heartbeat)
    app.router.add_post("/control/cancel", control.cancel)
    app.router.add_post("/control/release", control.release)
    app.on_shutdown.append(control.shutdown)
    app.on_shutdown.append(applications.shutdown)
    runner = web.AppRunner(app, access_log=None)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    waiters = []
    try:
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", 8081).start()
        waiters = [
            asyncio.create_task(event.wait())
            for event in (stop, control.recycling, control.fatal)
        ]
        await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in waiters:
            task.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)
        try:
            await runner.cleanup()
        finally:
            await client.close()
    if control.fatal.is_set():
        raise RuntimeError("Worker must be restarted after cleanup failure")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ValidationError:
        raise SystemExit("Invalid browser worker configuration") from None

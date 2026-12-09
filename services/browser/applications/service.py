import asyncio

from packages.applications.browser import (
    BrowserApplicationIdentity,
    BrowserApplicationLookup,
)
from packages.applications.models import AttemptStatus, PlatformResult
from packages.platforms import PlatformSource

from .habr import HabrBrowserApplication
from .hh import HHBrowserApplication


class BrowserApplicationConflict(Exception):
    pass


class BrowserApplications:
    def __init__(self, control, *, engines=None):
        self.control = control
        self.engines = (
            engines
            if engines is not None
            else {
                PlatformSource.HH: HHBrowserApplication,
                PlatformSource.HABR: HabrBrowserApplication,
            }
        )
        self.request = None
        self.engine = None
        self.preparation = None
        self.task = None
        self.lock = asyncio.Lock()
        self.closed = False

    def authorize_account(self, identity):
        job = self.control.assignment
        if (
            job is None
            or self.control.phase != "ready"
            or self.control.session is None
            or not self.control.session.is_active
            or job.id != identity.job_id
            or job.attempt != identity.job_attempt
            or job.user_id != identity.user_id
            or job.source != identity.source
            or self.closed
        ):
            raise BrowserApplicationConflict(
                "Browser account or assignment is not active"
            )

    def match_application(self, identity, *, command=False):
        self.authorize_account(identity)
        fields = (
            BrowserApplicationIdentity.model_fields
            if command
            else BrowserApplicationLookup.model_fields
        )
        if self.request is None or any(
            getattr(self.request, field) != getattr(identity, field) for field in fields
        ):
            raise BrowserApplicationConflict("Prepared application mismatch")

    async def prepare(self, data):
        async with self.lock:
            self.authorize_account(data)
            if self.request is not None:
                if self.request != data:
                    raise BrowserApplicationConflict(
                        "A browser application is already prepared"
                    )
                return self.preparation
            page = await self.control.session.application_page()
            engine = self.engines[data.source](page, data)
            try:
                result = await engine.prepare()
                self.authorize_account(data)
            except BaseException:
                await page.close()
                raise
            self.request, self.engine, self.preparation = data, engine, result
            return result

    async def send(self, data):
        async with self.lock:
            self.match_application(data, command=True)
            if self.preparation.status != "ready":
                raise BrowserApplicationConflict("Application requires user action")
            if self.task is None:
                self.task = asyncio.create_task(self.send_once())
        return await asyncio.shield(self.task)

    async def send_once(self):
        try:
            async with asyncio.timeout(35):
                self.authorize_account(self.request)
                return await self.engine.send()
        except Exception:
            return PlatformResult(
                status=AttemptStatus.UNKNOWN, reason="browser_platform_outcome_unknown"
            )

    async def status(self, data):
        self.match_application(data)
        if self.task is not None and not self.task.done():
            raise BrowserApplicationConflict("Platform call is still running")
        result = await self.engine.confirmation()
        if result is not None:
            return result
        if self.task is not None:
            return self.task.result()
        if self.preparation.action is not None:
            action = self.preparation.action
            return PlatformResult(
                status=AttemptStatus.AWAITING_USER, reason=action.reason, action=action
            )
        return PlatformResult(
            status=AttemptStatus.UNKNOWN, reason="platform_submission_not_confirmed"
        )

    async def close(self, data):
        async with self.lock:
            self.match_application(data)
            if self.task is not None and not self.task.done():
                raise BrowserApplicationConflict("Platform call is still running")
            if await self.engine.confirmation() is not None:
                self.closed = True
                self.control.stop_current("cancelled")
                return
            if self.preparation.action is not None:
                return
            result = self.task.result() if self.task else None
            if result is not None and result.status in {
                AttemptStatus.AWAITING_USER,
                AttemptStatus.UNKNOWN,
            }:
                return
            self.closed = True
            self.control.stop_current("cancelled")

    async def shutdown(self):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

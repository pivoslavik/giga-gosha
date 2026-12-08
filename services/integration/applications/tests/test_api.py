from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestClient, TestServer

from packages.applications.models import (
    ApplicationCandidate,
    CreateApplicationRequest,
    DispatchRequest,
    PlatformResult,
)
from packages.applications.tests.test_repository import DatabaseTestCase
from packages.browser_jobs.repository import JobsRepository
from packages.external_sessions.snapshots import SnapshotStore
from services.bot.features.applications.client import (
    ApplicationNotFound,
    ApplicationsClient,
    ApplicationsUnavailable,
    DispatchConflict,
)
from services.integration.applications.api import ApplicationsApi
from services.integration.auth.api import AuthApi


class ApplicationsApiTests(DatabaseTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.directory = TemporaryDirectory(prefix="giga-gosha-applications-api-")
        self.token = "test-bot-token"
        auth = AuthApi(
            JobsRepository(self.pool),
            SnapshotStore(Path(self.directory.name)),
            self.token,
        )
        self.api = ApplicationsApi(
            self.repository,
            auth.authorize_bot,
            dispatch_enabled=True,
        )
        app = web.Application(middlewares=[auth.errors])
        app.router.add_post("/applications", self.api.create)
        app.router.add_post(
            "/applications/{application_id}/dispatch", self.api.dispatch
        )
        app.router.add_get("/applications/{application_id}", self.api.state)
        self.server = TestServer(app)
        self.http = TestClient(self.server)
        await self.http.start_server()
        self.session = ClientSession()
        self.client = ApplicationsClient(
            self.session, str(self.server.make_url("/")), self.token
        )
        self.path = f"/applications/{self.application_id}"
        self.headers = {"Authorization": f"Bearer {self.token}"}

    async def asyncTearDown(self):
        await self.session.close()
        await self.http.close()
        self.directory.cleanup()
        await super().asyncTearDown()

    async def test_client_dispatch_and_state_round_trip(self):
        request = DispatchRequest(telegram_id=123, dispatch_id=uuid4())
        response = await self.client.dispatch(self.application_id, request)
        self.assertEqual(response.application_id, self.application_id)
        self.assertEqual(response.dispatch_id, request.dispatch_id)
        state = await self.client.state(self.application_id, 123)
        self.assertEqual(state.status, "queued")
        self.assertEqual(state.dispatch_id, request.dispatch_id)
        self.assertIsNone(state.sent_at)

    async def test_repeated_http_request_returns_same_dispatch(self):
        request = DispatchRequest(telegram_id=123, dispatch_id=uuid4())
        first = await self.client.dispatch(self.application_id, request)
        second = await self.client.dispatch(self.application_id, request)
        self.assertEqual(first, second)
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 1
        )

    async def test_ready_state_without_attempt(self):
        state = await self.client.state(self.application_id, 123)
        self.assertEqual(state.status, "ready")
        self.assertIsNone(state.dispatch_id)

    async def test_state_exposes_latest_attempt_reason(self):
        await self.enqueue_and_accept()
        attempt = await self.repository.claim_next()
        await self.repository.finish(
            attempt,
            PlatformResult(status="awaiting_user", reason="authorization_required"),
        )
        state = await self.client.state(self.application_id, 123)
        self.assertEqual(state.status, "awaiting_user")
        self.assertEqual(state.reason, "authorization_required")

    async def test_missing_and_wrong_tokens_cannot_enqueue_or_read(self):
        for token in (None, "wrong-token"):
            headers = {} if token is None else {"Authorization": f"Bearer {token}"}
            response = await self.http.get(
                self.path, params={"telegram_id": "123"}, headers=headers
            )
            self.assertEqual(response.status, 401)
            response = await self.http.post(
                self.path + "/dispatch",
                json={"telegram_id": 123, "dispatch_id": str(uuid4())},
                headers=headers,
            )
            self.assertEqual(response.status, 401)
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 0
        )

    async def test_wrong_owner_is_not_found_for_read_and_dispatch(self):
        with self.assertRaises(ApplicationNotFound):
            await self.client.state(self.application_id, 999)
        with self.assertRaises(ApplicationNotFound):
            await self.client.dispatch(
                self.application_id,
                DispatchRequest(telegram_id=999, dispatch_id=uuid4()),
            )

    async def test_missing_application_is_not_found(self):
        with self.assertRaises(ApplicationNotFound):
            await self.client.state(uuid4(), 123)

    async def test_new_dispatch_conflicts_with_active_attempt(self):
        await self.client.dispatch(
            self.application_id,
            DispatchRequest(telegram_id=123, dispatch_id=uuid4()),
        )
        with self.assertRaises(DispatchConflict):
            await self.client.dispatch(
                self.application_id,
                DispatchRequest(telegram_id=123, dispatch_id=uuid4()),
            )

    async def test_disabled_dispatch_returns_unavailable_without_enqueue(self):
        self.api.dispatch_enabled = False
        with self.assertRaises(ApplicationsUnavailable):
            await self.client.dispatch(
                self.application_id,
                DispatchRequest(telegram_id=123, dispatch_id=uuid4()),
            )
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 0
        )
        state = await self.client.state(self.application_id, 123)
        self.assertEqual(state.status, "ready")

    async def test_invalid_dispatch_body_returns_bad_request(self):
        bodies = (
            {},
            {"telegram_id": 0, "dispatch_id": str(uuid4())},
            {"telegram_id": 2**63, "dispatch_id": str(uuid4())},
            {"telegram_id": 123, "dispatch_id": "invalid"},
            {"telegram_id": 123, "dispatch_id": str(uuid4()), "extra": True},
        )
        for body in bodies:
            response = await self.http.post(
                self.path + "/dispatch", json=body, headers=self.headers
            )
            self.assertEqual(response.status, 400)

    async def test_invalid_owner_query_returns_bad_request(self):
        for params in (
            {},
            {"telegram_id": "0"},
            {"telegram_id": "invalid"},
            {"telegram_id": str(2**63)},
        ):
            response = await self.http.get(
                self.path, params=params, headers=self.headers
            )
            self.assertEqual(response.status, 400)

    async def test_invalid_application_id_returns_bad_request(self):
        response = await self.http.get(
            "/applications/invalid",
            params={"telegram_id": "123"},
            headers=self.headers,
        )
        self.assertEqual(response.status, 400)

    async def test_client_maps_network_failure_to_unavailable(self):
        await self.server.close()
        with self.assertRaises(ApplicationsUnavailable):
            await self.client.state(self.application_id, 123)

    def create_request(self):
        return CreateApplicationRequest(
            telegram_id=123,
            candidate=ApplicationCandidate(
                source="hh",
                vacancy_id="vacancy-new",
                resume_id="selected-resume",
                score=0.87,
                cover_letter="Письмо для вакансии",
            ),
        )

    async def test_creation_returns_created_then_existing_status(self):
        request = self.create_request()
        first = await self.http.post(
            "/applications",
            json=request.model_dump(mode="json"),
            headers=self.headers,
        )
        self.assertEqual(first.status, 201)
        first_data = await first.json()
        self.assertTrue(first_data["created"])
        self.assertEqual(first_data["status"], "ready")
        repeated = await self.http.post(
            "/applications",
            json=request.model_dump(mode="json"),
            headers=self.headers,
        )
        self.assertEqual(repeated.status, 200)
        repeated_data = await repeated.json()
        self.assertFalse(repeated_data["created"])
        self.assertEqual(first_data["application_id"], repeated_data["application_id"])

    async def test_client_create_then_explicit_dispatch(self):
        created = await self.client.create(self.create_request())
        self.assertTrue(created.created)
        self.assertEqual(created.status, "ready")
        state = await self.client.state(created.application_id, 123)
        self.assertIsNone(state.dispatch_id)
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_outbox"), 0
        )
        dispatch = await self.client.dispatch(
            created.application_id,
            DispatchRequest(telegram_id=123, dispatch_id=uuid4()),
        )
        repeated = await self.client.create(self.create_request())
        self.assertFalse(repeated.created)
        self.assertEqual(repeated.status, "queued")
        self.assertEqual(repeated.application_id, created.application_id)
        state = await self.client.state(created.application_id, 123)
        self.assertEqual(state.status, "queued")
        self.assertEqual(state.dispatch_id, dispatch.dispatch_id)
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 1
        )

    async def test_creation_works_with_dispatch_disabled(self):
        self.api.dispatch_enabled = False
        result = await self.client.create(self.create_request())
        self.assertTrue(result.created)
        self.assertEqual(result.status, "ready")
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 0
        )
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_outbox"), 0
        )

    async def test_creation_requires_bot_token(self):
        payload = self.create_request().model_dump(mode="json")
        for headers in ({}, {"Authorization": "Bearer wrong-token"}):
            response = await self.http.post(
                "/applications", json=payload, headers=headers
            )
            self.assertEqual(response.status, 401)
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM applications"), 1
        )

    async def test_invalid_creation_body_returns_bad_request(self):
        valid = self.create_request().model_dump(mode="json")
        candidate = valid["candidate"]
        payloads = [
            {},
            {**valid, "telegram_id": 0},
            {**valid, "telegram_id": 2**63},
            {**valid, "candidate": {**candidate, "source": "unsupported"}},
            {**valid, "candidate": {**candidate, "vacancy_id": ""}},
            {**valid, "candidate": {**candidate, "resume_id": ""}},
            {**valid, "candidate": {**candidate, "score": "NaN"}},
            {**valid, "candidate": {**candidate, "unexpected": True}},
        ]
        for payload in payloads:
            response = await self.http.post(
                "/applications", json=payload, headers=self.headers
            )
            self.assertEqual(response.status, 400)
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM applications"), 1
        )

    async def test_repeated_creation_after_sent_preserves_confirmation(self):
        await self.enqueue_and_accept()
        attempt = await self.repository.claim_next()
        await self.repository.mark_call_started(attempt)
        sent_at = datetime.now(timezone.utc)
        await self.repository.finish(
            attempt,
            PlatformResult(
                status="sent",
                external_application_id="external-1",
                sent_at=sent_at,
            ),
        )
        request = self.create_request()
        request = request.model_copy(
            update={
                "candidate": request.candidate.model_copy(
                    update={"vacancy_id": "vacancy-1"}
                )
            }
        )
        result = await self.client.create(request)
        self.assertFalse(result.created)
        self.assertEqual(result.application_id, self.application_id)
        self.assertEqual(result.status, "sent")
        state = await self.client.state(self.application_id, 123)
        self.assertEqual(state.sent_at, sent_at)
        self.assertEqual(state.external_application_id, "external-1")

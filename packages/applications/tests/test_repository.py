import asyncio
import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import asyncpg
from pydantic import ValidationError

from packages.applications.models import (
    ApplicationCandidate,
    ApplicationStatus,
    AttemptStatus,
    CreateApplicationRequest,
    DispatchCommand,
    PlatformResult,
)
from packages.applications.repository import (
    ApplicationNotFound,
    ApplicationsRepository,
    DispatchNotAllowed,
)

MIGRATIONS = Path(__file__).resolve().parents[3] / "infra" / "migrations"
TEST_DSN = os.environ.get("GIGA_GOSHA_TEST_POSTGRES_DSN")


class ModelTests(unittest.TestCase):
    def test_candidate_score_must_be_finite(self):
        for score in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(score=score), self.assertRaises(ValidationError):
                ApplicationCandidate(
                    source="hh",
                    vacancy_id="vacancy-1",
                    resume_id="resume-1",
                    score=score,
                )

    def test_sent_requires_timezone_aware_confirmation_time(self):
        for sent_at in (None, datetime(2026, 12, 8)):
            with self.subTest(sent_at=sent_at), self.assertRaises(ValidationError):
                PlatformResult(status=AttemptStatus.SENT, sent_at=sent_at)

    def test_non_sent_cannot_contain_confirmation(self):
        with self.assertRaises(ValidationError):
            PlatformResult(
                status=AttemptStatus.UNKNOWN,
                external_application_id="external-id",
            )

    def test_intermediate_status_is_not_a_platform_result(self):
        for status in (AttemptStatus.QUEUED, AttemptStatus.SENDING):
            with self.subTest(status=status), self.assertRaises(ValidationError):
                PlatformResult(status=status)


@unittest.skipUnless(TEST_DSN, "GIGA_GOSHA_TEST_POSTGRES_DSN is not configured")
class DatabaseTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.schema = f"applications_test_{uuid4().hex}"
        self.admin = await asyncpg.connect(TEST_DSN)
        await self.admin.execute(f'CREATE SCHEMA "{self.schema}"')
        self.pool = await asyncpg.create_pool(
            TEST_DSN,
            min_size=1,
            max_size=5,
            server_settings={"search_path": self.schema},
        )
        async with self.pool.acquire() as conn:
            for name in (
                "000000_create_users.up.sql",
                "000001_create_external_sessions.up.sql",
                "000003_create_applications.up.sql",
            ):
                await conn.execute((MIGRATIONS / name).read_text())
            self.user_id = await conn.fetchval(
                "INSERT INTO users (telegram_id) VALUES (123) RETURNING id"
            )
        self.repository = ApplicationsRepository(self.pool)
        self.application_id = uuid4()
        await self.pool.execute(
            """INSERT INTO applications (
                application_id, user_id, source, vacancy_id, resume_id
            ) VALUES ($1, $2, 'hh', 'vacancy-1', 'resume-1')""",
            self.application_id,
            self.user_id,
        )

    async def asyncTearDown(self):
        await self.pool.close()
        await self.admin.execute(f'DROP SCHEMA "{self.schema}" CASCADE')
        await self.admin.close()

    async def enqueue_and_accept(self):
        dispatch_id = await self.repository.enqueue(self.application_id)
        command = DispatchCommand(
            type="application.dispatch",
            dispatch_id=dispatch_id,
            application_id=self.application_id,
        )
        self.assertTrue(await self.repository.accept(command))
        return command

    async def expire(self, dispatch_id):
        await self.pool.execute(
            """UPDATE application_attempts
            SET lease_until = clock_timestamp() - INTERVAL '1 second'
            WHERE dispatch_id = $1""",
            dispatch_id,
        )


class RepositoryTests(DatabaseTestCase):
    async def test_enqueue_is_atomic_and_rejects_concurrent_duplicate(self):
        results = await asyncio.gather(
            self.repository.enqueue(self.application_id),
            self.repository.enqueue(self.application_id),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(r, DispatchNotAllowed) for r in results), 1)
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 1
        )
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_outbox"), 1
        )
        self.assertEqual(
            await self.pool.fetchval("SELECT status FROM applications"), "queued"
        )

    async def test_unreceived_command_is_not_claimed(self):
        await self.repository.enqueue(self.application_id)
        self.assertIsNone(await self.repository.claim_next())

    async def test_duplicate_delivery_and_competing_workers(self):
        command = await self.enqueue_and_accept()
        received_at = await self.pool.fetchval(
            "SELECT received_at FROM application_attempts"
        )
        self.assertTrue(await self.repository.accept(command))
        self.assertEqual(
            await self.pool.fetchval("SELECT received_at FROM application_attempts"),
            received_at,
        )
        attempts = await asyncio.gather(
            self.repository.claim_next(), self.repository.claim_next()
        )
        self.assertEqual(sum(a is not None for a in attempts), 1)
        self.assertEqual(
            await self.pool.fetchval("SELECT status FROM application_attempts"),
            "sending",
        )

    async def test_wrong_application_does_not_accept_command(self):
        dispatch_id = await self.repository.enqueue(self.application_id)
        accepted = await self.repository.accept(
            DispatchCommand(
                type="application.dispatch",
                dispatch_id=dispatch_id,
                application_id=uuid4(),
            )
        )
        self.assertFalse(accepted)
        self.assertIsNone(
            await self.pool.fetchval("SELECT received_at FROM application_attempts")
        )

    async def test_expired_preparation_reuses_dispatch_and_fences_old_worker(self):
        await self.enqueue_and_accept()
        old = await self.repository.claim_next()
        await self.expire(old.dispatch_id)
        self.assertFalse(await self.repository.renew(old))
        await self.repository.recover_expired()
        new = await self.repository.claim_next()
        self.assertEqual(old.dispatch_id, new.dispatch_id)
        self.assertNotEqual(old.claim_token, new.claim_token)
        self.assertFalse(await self.repository.mark_call_started(old))
        self.assertFalse(
            await self.repository.finish(old, PlatformResult(status="failed"))
        )
        self.assertTrue(await self.repository.mark_call_started(new))
        self.assertFalse(await self.repository.mark_call_started(new))

    async def test_expired_platform_call_becomes_unknown_and_blocks_retry(self):
        await self.enqueue_and_accept()
        attempt = await self.repository.claim_next()
        self.assertTrue(await self.repository.mark_call_started(attempt))
        await self.expire(attempt.dispatch_id)
        await self.repository.recover_expired()
        self.assertEqual(
            await self.pool.fetchval("SELECT status FROM applications"), "unknown"
        )
        self.assertIsNone(await self.repository.claim_next())
        with self.assertRaises(DispatchNotAllowed):
            await self.repository.enqueue(self.application_id)

    async def test_sent_requires_call_and_updates_both_records(self):
        await self.enqueue_and_accept()
        attempt = await self.repository.claim_next()
        sent_at = datetime.now(timezone.utc)
        result = PlatformResult(
            status="sent",
            external_application_id="external-1",
            sent_at=sent_at,
        )
        self.assertFalse(await self.repository.finish(attempt, result))
        self.assertTrue(await self.repository.mark_call_started(attempt))
        self.assertTrue(await self.repository.finish(attempt, result))
        row = await self.pool.fetchrow("SELECT * FROM applications")
        self.assertEqual(row["status"], "sent")
        self.assertEqual(row["external_application_id"], "external-1")
        self.assertEqual(row["sent_at"], sent_at)
        self.assertEqual(
            await self.pool.fetchval("SELECT status FROM application_attempts"), "sent"
        )
        with self.assertRaises(DispatchNotAllowed):
            await self.repository.enqueue(self.application_id)

    async def test_failed_preparation_allows_new_dispatch(self):
        await self.enqueue_and_accept()
        attempt = await self.repository.claim_next()
        self.assertTrue(
            await self.repository.finish(attempt, PlatformResult(status="failed"))
        )
        new_dispatch_id = await self.repository.enqueue(self.application_id)
        self.assertNotEqual(new_dispatch_id, attempt.dispatch_id)

    async def test_failure_after_call_cannot_reset_application(self):
        await self.enqueue_and_accept()
        attempt = await self.repository.claim_next()
        await self.repository.mark_call_started(attempt)
        self.assertFalse(
            await self.repository.finish(attempt, PlatformResult(status="failed"))
        )
        self.assertEqual(
            await self.pool.fetchval("SELECT status FROM applications"), "sending"
        )

    async def test_user_handoff_after_call_requires_reconciliation(self):
        await self.enqueue_and_accept()
        attempt = await self.repository.claim_next()
        await self.repository.mark_call_started(attempt)
        self.assertTrue(
            await self.repository.finish(
                attempt, PlatformResult(status="awaiting_user")
            )
        )
        with self.assertRaises(DispatchNotAllowed):
            await self.repository.enqueue(self.application_id)

    async def test_outbox_stays_pending_until_marked(self):
        dispatch_id = await self.repository.enqueue(self.application_id)
        first = await self.repository.pending_outbox()
        self.assertEqual(await self.repository.pending_outbox(), first)
        self.assertEqual(first[0].dispatch_id, dispatch_id)
        await self.repository.mark_published(dispatch_id)
        await self.repository.mark_published(dispatch_id)
        self.assertEqual(await self.repository.pending_outbox(), [])

    async def test_application_migration_is_reversible(self):
        async with self.pool.acquire() as conn:
            await conn.execute(
                (MIGRATIONS / "000003_create_applications.down.sql").read_text()
            )
            await conn.execute(
                (MIGRATIONS / "000003_create_applications.up.sql").read_text()
            )

    async def test_same_dispatch_request_is_idempotent_under_concurrency(self):
        dispatch_id = uuid4()
        results = await asyncio.gather(
            self.repository.enqueue(
                self.application_id, telegram_id=123, dispatch_id=dispatch_id
            ),
            self.repository.enqueue(
                self.application_id, telegram_id=123, dispatch_id=dispatch_id
            ),
        )
        self.assertEqual(results, [dispatch_id, dispatch_id])
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 1
        )
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_outbox"), 1
        )

    async def test_same_dispatch_request_after_sent_does_not_create_attempt(self):
        command = await self.enqueue_and_accept()
        attempt = await self.repository.claim_next()
        await self.repository.mark_call_started(attempt)
        await self.repository.finish(
            attempt,
            PlatformResult(status="sent", sent_at=datetime.now(timezone.utc)),
        )
        returned = await self.repository.enqueue(
            self.application_id, telegram_id=123, dispatch_id=command.dispatch_id
        )
        self.assertEqual(returned, command.dispatch_id)
        state = await self.repository.get_owned(self.application_id, 123)
        self.assertEqual(state.status, "sent")
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 1
        )

    async def test_old_request_does_not_replace_new_attempt(self):
        old_command = await self.enqueue_and_accept()
        attempt = await self.repository.claim_next()
        await self.repository.finish(attempt, PlatformResult(status="failed"))
        new_dispatch_id = await self.repository.enqueue(
            self.application_id, telegram_id=123
        )
        returned = await self.repository.enqueue(
            self.application_id,
            telegram_id=123,
            dispatch_id=old_command.dispatch_id,
        )
        self.assertEqual(returned, old_command.dispatch_id)
        state = await self.repository.get_owned(self.application_id, 123)
        self.assertEqual(state.dispatch_id, new_dispatch_id)
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 2
        )

    async def test_owner_is_checked_before_idempotent_response(self):
        dispatch_id = await self.repository.enqueue(self.application_id)
        with self.assertRaises(ApplicationNotFound):
            await self.repository.enqueue(
                self.application_id, telegram_id=999, dispatch_id=dispatch_id
            )
        with self.assertRaises(ApplicationNotFound):
            await self.repository.get_owned(self.application_id, 999)

    async def test_wrong_owner_does_not_create_attempt(self):
        with self.assertRaises(ApplicationNotFound):
            await self.repository.enqueue(self.application_id, telegram_id=999)
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 0
        )
        self.assertEqual(
            await self.pool.fetchval("SELECT status FROM applications"), "ready"
        )

    async def test_dispatch_collision_on_different_applications_rolls_back(self):
        other_id = uuid4()
        await self.pool.execute(
            """INSERT INTO applications (
                application_id, user_id, source, vacancy_id, resume_id
            ) VALUES ($1, $2, 'hh', 'vacancy-2', 'resume-1')""",
            other_id,
            self.user_id,
        )
        dispatch_id = uuid4()
        results = await asyncio.gather(
            self.repository.enqueue(
                self.application_id, telegram_id=123, dispatch_id=dispatch_id
            ),
            self.repository.enqueue(other_id, telegram_id=123, dispatch_id=dispatch_id),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(r, DispatchNotAllowed) for r in results), 1)
        statuses = await self.pool.fetch("SELECT status FROM applications")
        self.assertEqual(sorted(row["status"] for row in statuses), ["queued", "ready"])
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_outbox"), 1
        )


class ApplicationCreationTests(DatabaseTestCase):
    def make_request(self, *, telegram_id=123, source="hh", vacancy_id="vacancy-new"):
        return CreateApplicationRequest(
            telegram_id=telegram_id,
            candidate=ApplicationCandidate(
                source=source,
                vacancy_id=vacancy_id,
                resume_id="selected-resume",
                score=12.5,
                cover_letter="Письмо для вакансии",
                questions=[{"id": "schedule", "text": "График?"}],
                answers={"schedule": "Полный день"},
            ),
        )

    async def test_creation_preserves_selected_data_without_dispatching(self):
        request = self.make_request()
        result = await self.repository.create_from_match(request)
        self.assertTrue(result.created)
        self.assertEqual(result.status, "ready")
        row = await self.pool.fetchrow(
            "SELECT * FROM applications WHERE application_id = $1",
            result.application_id,
        )
        self.assertEqual(row["user_id"], self.user_id)
        self.assertEqual(row["source"], request.candidate.source.value)
        self.assertEqual(row["vacancy_id"], request.candidate.vacancy_id)
        self.assertEqual(row["resume_id"], request.candidate.resume_id)
        self.assertEqual(row["score"], request.candidate.score)
        self.assertEqual(row["cover_letter"], request.candidate.cover_letter)
        self.assertEqual(json.loads(row["questions"]), request.candidate.questions)
        self.assertEqual(json.loads(row["answers"]), request.candidate.answers)
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_attempts"), 0
        )
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM application_outbox"), 0
        )

    async def test_concurrent_creation_registers_one_owner_and_application(self):
        request = self.make_request(telegram_id=456)
        results = await asyncio.gather(
            *(self.repository.create_from_match(request) for _ in range(4))
        )
        self.assertEqual(sum(r.created for r in results), 1)
        self.assertEqual(len({r.application_id for r in results}), 1)
        user_id = await self.pool.fetchval(
            "SELECT id FROM users WHERE telegram_id = 456"
        )
        self.assertIsNotNone(user_id)
        self.assertEqual(
            await self.pool.fetchval(
                "SELECT COUNT(*) FROM applications WHERE user_id = $1", user_id
            ),
            1,
        )

    async def test_repeat_preserves_existing_data_and_current_status(self):
        request = self.make_request(vacancy_id="vacancy-1")
        for status in ApplicationStatus:
            with self.subTest(status=status):
                await self.pool.execute(
                    """UPDATE applications SET status = $2::application_status,
                        external_application_id = $3, sent_at = $4
                    WHERE application_id = $1""",
                    self.application_id,
                    status.value,
                    "external-1" if status == ApplicationStatus.SENT else None,
                    (
                        datetime.now(timezone.utc)
                        if status == ApplicationStatus.SENT
                        else None
                    ),
                )
                before = await self.pool.fetchrow(
                    "SELECT * FROM applications WHERE application_id = $1",
                    self.application_id,
                )
                result = await self.repository.create_from_match(request)
                after = await self.pool.fetchrow(
                    "SELECT * FROM applications WHERE application_id = $1",
                    self.application_id,
                )
                self.assertFalse(result.created)
                self.assertEqual(result.application_id, self.application_id)
                self.assertEqual(result.status, status)
                self.assertEqual(before, after)

    async def test_creation_keeps_users_and_platforms_separate(self):
        requests = (
            self.make_request(),
            self.make_request(source="habr"),
            self.make_request(telegram_id=456),
        )
        results = [await self.repository.create_from_match(r) for r in requests]
        self.assertTrue(all(result.created for result in results))
        self.assertEqual(len({r.application_id for r in results}), 3)

    async def test_invalid_json_does_not_create_owner_or_application(self):
        request = self.make_request(telegram_id=456)
        request.candidate.answers["invalid"] = float("nan")
        with self.assertRaises(ValueError):
            await self.repository.create_from_match(request)
        self.assertIsNone(
            await self.pool.fetchval("SELECT id FROM users WHERE telegram_id = 456")
        )
        self.assertEqual(
            await self.pool.fetchval("SELECT COUNT(*) FROM applications"), 1
        )

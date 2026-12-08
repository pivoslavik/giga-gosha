import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from packages.applications.models import (
    Application,
    ClaimedAttempt,
    DispatchCommand,
    PlatformResult,
)
from services.integration.applications.broker import (
    consume_commands,
    publish_outbox_once,
)
from services.integration.applications.config import DispatchConfig
from services.integration.applications.platform import PreparationNeedsUser
from services.integration.applications.worker import (
    LeaseLost,
    execute_attempt,
    run_claimed_attempt,
)


class BrokerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = DispatchConfig(_env_file=None)
        self.command = DispatchCommand(
            type="application.dispatch",
            dispatch_id=uuid4(),
            application_id=uuid4(),
        )
        self.message = SimpleNamespace(
            topic=self.config.applications_topic,
            partition=0,
            offset=7,
            key=str(self.command.application_id).encode(),
            value=self.command.model_dump_json().encode(),
        )
        self.repository = SimpleNamespace(
            accept=AsyncMock(return_value=True),
            pending_outbox=AsyncMock(return_value=[self.command]),
            mark_published=AsyncMock(),
        )
        self.producer = SimpleNamespace(send_and_wait=AsyncMock())
        self.consumer = MagicMock()
        self.consumer.start = AsyncMock()
        self.consumer.stop = AsyncMock()
        self.consumer.commit = AsyncMock()
        self.consumer.__aiter__.return_value = [self.message]

    async def consume(self):
        with patch(
            "services.integration.applications.broker.AIOKafkaConsumer",
            return_value=self.consumer,
        ):
            await consume_commands(self.repository, self.producer, self.config)

    async def test_database_write_happens_before_offset_commit(self):
        events = []

        async def accept(command):
            events.append("persisted")
            return True

        async def commit(offsets):
            events.append("committed")
            self.assertEqual(list(offsets.values()), [8])

        self.repository.accept.side_effect = accept
        self.consumer.commit.side_effect = commit
        await self.consume()
        self.assertEqual(events, ["persisted", "committed"])
        self.producer.send_and_wait.assert_not_awaited()

    async def test_database_failure_stops_consumer_without_skipping_message(self):
        self.consumer.__aiter__.return_value = [self.message, self.message]
        self.repository.accept.side_effect = RuntimeError("database unavailable")
        with self.assertRaises(RuntimeError):
            await self.consume()
        self.repository.accept.assert_awaited_once()
        self.consumer.commit.assert_not_awaited()
        self.consumer.stop.assert_awaited_once()

    async def test_invalid_message_is_published_to_dlq_before_commit(self):
        self.message.value = b"invalid-json"
        events = []

        async def publish(*args, **kwargs):
            self.assertEqual(args[0], self.config.applications_dlq_topic)
            events.append("dlq")

        async def commit(offsets):
            events.append("commit")

        self.producer.send_and_wait.side_effect = publish
        self.consumer.commit.side_effect = commit
        with self.assertLogs("services.integration.applications.broker", "WARNING"):
            await self.consume()
        self.assertEqual(events, ["dlq", "commit"])
        self.repository.accept.assert_not_awaited()

    async def test_dlq_failure_does_not_commit_invalid_message(self):
        self.message.value = b"invalid-json"
        self.producer.send_and_wait.side_effect = RuntimeError("broker unavailable")
        with self.assertRaises(RuntimeError):
            await self.consume()
        self.consumer.commit.assert_not_awaited()

    async def test_unmatched_attempt_goes_to_dlq(self):
        self.repository.accept.return_value = False
        with self.assertLogs("services.integration.applications.broker", "WARNING"):
            await self.consume()
        headers = self.producer.send_and_wait.await_args.kwargs["headers"]
        self.assertIn(("reason", b"attempt_not_found_or_application_mismatch"), headers)
        self.consumer.commit.assert_awaited_once()

    async def test_failed_publication_keeps_outbox_pending(self):
        self.producer.send_and_wait.side_effect = RuntimeError("broker unavailable")
        with self.assertRaises(RuntimeError):
            await publish_outbox_once(self.repository, self.producer, self.config)
        self.repository.mark_published.assert_not_awaited()

    async def test_database_failure_after_publication_repeats_same_dispatch(self):
        self.repository.mark_published.side_effect = [
            RuntimeError("database unavailable"),
            None,
        ]
        with self.assertRaises(RuntimeError):
            await publish_outbox_once(self.repository, self.producer, self.config)
        await publish_outbox_once(self.repository, self.producer, self.config)
        first, second = self.producer.send_and_wait.await_args_list
        self.assertEqual(first, second)


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.attempt = ClaimedAttempt(
            dispatch_id=uuid4(),
            claim_token=uuid4(),
            application=Application(
                application_id=uuid4(),
                user_id=1,
                source="hh",
                vacancy_id="vacancy-1",
                resume_id="resume-1",
            ),
        )
        self.repository = SimpleNamespace(
            mark_call_started=AsyncMock(return_value=True),
            finish=AsyncMock(return_value=True),
        )
        self.prepared = SimpleNamespace(
            send=AsyncMock(
                return_value=PlatformResult(
                    status="sent",
                    sent_at=datetime.now(timezone.utc),
                )
            ),
            close=AsyncMock(),
        )
        self.platform = SimpleNamespace(prepare=AsyncMock(return_value=self.prepared))

    async def test_user_input_before_call_does_not_send(self):
        self.platform.prepare.side_effect = PreparationNeedsUser()
        await execute_attempt(self.repository, self.platform, self.attempt)
        result = self.repository.finish.await_args.args[1]
        self.assertEqual(result.status, "awaiting_user")
        self.repository.mark_call_started.assert_not_awaited()
        self.prepared.send.assert_not_awaited()

    async def test_preparation_failure_is_failed_without_external_call(self):
        self.platform.prepare.side_effect = RuntimeError("browser unavailable")
        with self.assertLogs("services.integration.applications.worker", "ERROR"):
            await execute_attempt(self.repository, self.platform, self.attempt)
        result = self.repository.finish.await_args.args[1]
        self.assertEqual(result.status, "failed")
        self.prepared.send.assert_not_awaited()

    async def test_lost_claim_does_not_send_and_releases_resources(self):
        self.repository.mark_call_started.return_value = False
        with self.assertRaises(LeaseLost):
            await execute_attempt(self.repository, self.platform, self.attempt)
        self.prepared.send.assert_not_awaited()
        self.prepared.close.assert_awaited_once()

    async def test_lost_platform_response_becomes_unknown_without_retry(self):
        self.prepared.send.side_effect = TimeoutError()
        with self.assertLogs("services.integration.applications.worker", "ERROR"):
            await execute_attempt(self.repository, self.platform, self.attempt)
        self.prepared.send.assert_awaited_once()
        result = self.repository.finish.await_args.args[1]
        self.assertEqual(result.status, "unknown")
        self.prepared.close.assert_awaited_once()

    async def test_call_marker_is_saved_before_send(self):
        events = []

        async def mark(attempt):
            events.append("marked")
            return True

        async def send():
            events.append("sent")
            return PlatformResult(status="sent", sent_at=datetime.now(timezone.utc))

        self.repository.mark_call_started.side_effect = mark
        self.prepared.send.side_effect = send
        await execute_attempt(self.repository, self.platform, self.attempt)
        self.assertEqual(events, ["marked", "sent"])

    async def test_lost_heartbeat_cancels_execution_and_releases_resources(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def send():
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async def lose_lease(*args):
            await started.wait()
            raise LeaseLost()

        self.prepared.send.side_effect = send
        with patch(
            "services.integration.applications.worker.keep_lease",
            side_effect=lose_lease,
        ):
            with self.assertRaises(LeaseLost):
                await run_claimed_attempt(self.repository, self.platform, self.attempt)
        self.assertTrue(cancelled.is_set())
        self.prepared.close.assert_awaited_once()
        self.repository.finish.assert_not_awaited()

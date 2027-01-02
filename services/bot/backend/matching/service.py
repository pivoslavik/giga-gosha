import asyncio
import json
from datetime import datetime, timedelta
from uuid import uuid4

from packages.runtime.timezone import APP_TIMEZONE, in_working_hours
from packages.runtime import kafka
from packages.matching import Completed, Incremental, Initial, Job, Requested
from packages.matching.config import MatchingConfig
from .repository import MatchingRepository


class MatchingService:
    def __init__(self, repository: MatchingRepository):
        self.repository = repository

    async def prepare(self, user_id: int, now: datetime) -> Requested | None:
        if not in_working_hours(now):
            return None
        async with self.repository.locked(user_id) as snapshot:
            if not snapshot:
                return None
            db, revision, slots, state = snapshot
            if not any(slots.values()):
                return None
            if state and state["pending_job_id"]:
                pending = Requested.model_validate_json(state["pending_job_payload"])
                if (
                    pending.payload.settings_revision == revision
                    and pending.payload.resume_ids_by_source == slots
                ):
                    return (
                        pending if state["pending_job_published_at"] is None else None
                    )
            unchanged = (
                state
                and state["settings_revision"] == revision
                and json.loads(state["resume_ids_by_source"] or "{}") == slots
            )
            if (
                unchanged
                and state["last_requested_at"]
                and now - state["last_requested_at"] < timedelta(minutes=10)
            ):
                return None
            search = (
                Incremental(after_index_cursor=state["index_cursor"])
                if unchanged
                else Initial(published_from=now - timedelta(days=7))
            )
            event = Requested(
                type="matching.requested",
                version=1,
                event_id=str(uuid4()),
                occurred_at=now,
                payload=Job(
                    job_id=str(uuid4()),
                    user_id=str(user_id),
                    settings_revision=revision,
                    resume_ids_by_source=slots,
                    search=search,
                ),
            )
            await self.repository.reserve(db, event)
            return event

    async def handle(self, event: Completed):
        result = event.payload
        if (
            not result.user_id.isascii()
            or not result.user_id.isdecimal()
            or len(result.user_id) > 19
            or int(result.user_id) > 2**63 - 1
        ):
            return
        async with self.repository.locked(int(result.user_id)) as snapshot:
            if not snapshot:
                return
            db, revision, slots, state = snapshot
            if not state or state["pending_job_id"] != result.job_id:
                return
            job = Requested.model_validate_json(state["pending_job_payload"]).payload
            if job.settings_revision != revision or job.resume_ids_by_source != slots:
                await self.repository.clear(db, result.job_id)
                return
            if (
                job.user_id != result.user_id
                or result.settings_revision != revision
                or isinstance(job.search, Incremental)
                and result.index_cursor < job.search.after_index_cursor
                or any(
                    slots.get(item.source) != item.resume_id for item in result.items
                )
            ):
                return
            await self.repository.accept(db, result)

    async def schedule(self, producer, topic: str):
        while True:
            now = datetime.now(APP_TIMEZONE)
            if in_working_hours(now):
                for row in await self.repository.users():
                    event = await self.prepare(
                        row["user_id"], datetime.now(APP_TIMEZONE)
                    )
                    if event:
                        await kafka.publish(
                            producer, topic, event, event.payload.user_id
                        )
                        await self.repository.mark_published(event.payload.job_id)
            await asyncio.sleep(10)


async def run_matching(pool, config: MatchingConfig):
    service = MatchingService(MatchingRepository(pool))
    await config.ensure_topics()
    async with kafka.publishing(
        config.brokers
    ) as producer, asyncio.TaskGroup() as group:
        group.create_task(service.schedule(producer, config.matching_topic))
        group.create_task(
            kafka.consume(
                kafka.consumer(
                    config.brokers,
                    config.matching_results_topic,
                    config.matching_results_group,
                ),
                producer,
                config.matching_dlq_topic,
                Completed,
                lambda e: e.payload.user_id,
                service.handle,
            )
        )

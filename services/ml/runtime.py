import asyncio

from aiohttp import web

from packages.contracts.resumes import MAX_RESUME_SIZE
from packages.llm import LLMClient
from packages.matching import Requested
from packages.runtime import kafka
from packages.runtime.db import DatabaseConfig, add_new_connection

from .config import BrokerConfig, MLConfig
from .cover_letter import handler as letters
from .cover_letter.repository import LetterRepository
from .cover_letter.service import LetterService
from .embeddings import Embeddings
from .indexing.repository import IndexRepository
from .indexing.service import IndexService, Upserted
from .matching.publisher import publish_results
from .matching.repository import MatchingRepository
from .matching.service import MatchingService
from .resume_parsing import handler as resumes


def http_app(service: LetterService) -> web.Application:
    async def health(request):
        return web.json_response({"service": "ml", "status": "ok"})

    app = web.Application(client_max_size=MAX_RESUME_SIZE + 65536)
    app.router.add_get("/health", health)
    app.router.add_post("/resumes/parse", resumes.handler())
    app.router.add_post("/cover-letters/generate", letters.handler(service))
    return app


async def workers(pool, config: BrokerConfig, embeddings: Embeddings):
    await config.ensure_topics()
    await kafka.ensure_topics(
        config.brokers,
        [config.vacancies_topic, config.vacancies_dlq_topic],
        config.vacancies_partitions,
        config.vacancies_replication_factor,
    )
    index = IndexService(IndexRepository(pool), embeddings)
    repository = MatchingRepository(pool)
    matching = MatchingService(repository, embeddings)
    async with kafka.publishing(
        config.brokers
    ) as producer, asyncio.TaskGroup() as group:
        group.create_task(
            kafka.consume(
                kafka.consumer(
                    config.brokers, config.vacancies_topic, config.vacancies_group
                ),
                producer,
                config.vacancies_dlq_topic,
                Upserted,
                lambda e: e.payload.vacancy_id,
                index.handle,
            )
        )
        group.create_task(
            kafka.consume(
                kafka.consumer(
                    config.brokers, config.matching_topic, config.matching_jobs_group
                ),
                producer,
                config.matching_dlq_topic,
                Requested,
                lambda e: e.payload.user_id,
                matching.handle,
            )
        )
        group.create_task(
            publish_results(repository, producer, config.matching_results_topic)
        )


async def create_app():
    config = MLConfig()
    broker = BrokerConfig()
    embeddings = await asyncio.to_thread(
        Embeddings.load, config.embedding_model, config.embedding_revision
    )
    client = LLMClient(
        base_url=config.llm_base_url,
        model=config.llm_model,
        api_key=config.llm_api_key.get_secret_value(),
    )
    try:
        pool = await add_new_connection(DatabaseConfig())
    except BaseException:
        await client.close()
        raise
    app = http_app(LetterService(LetterRepository(pool), client))

    async def lifecycle(app):
        task = asyncio.create_task(
            kafka.supervise(lambda: workers(pool, broker, embeddings))
        )
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await client.close()
            await pool.close()

    app.cleanup_ctx.append(lifecycle)
    return app

import asyncpg

from packages.contracts.profile import Specialization
from packages.vacancies import Vacancy


class IndexRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def current(self, vacancy_id: str):
        return await self.pool.fetchrow(
            """
            SELECT vacancy_revision, responsibilities_hash, embedding_model, embedding
            FROM vacancy_index WHERE vacancy_id=$1
        """,
            vacancy_id,
        )

    async def save(
        self,
        vacancy: Vacancy,
        labels: list[Specialization],
        digest: str,
        embedding: list[float],
        model: str,
    ):
        async with self.pool.acquire() as db, db.transaction():
            # Serialize cursor assignment and recheck revision after acquiring the lock.
            cursor = await db.fetchval(
                "SELECT cursor FROM index_counter WHERE id FOR UPDATE"
            )
            changed = await db.fetchval(
                """
                INSERT INTO vacancy_index (vacancy_id, vacancy_revision, source, title,
                    published_at, city, work_format, schedule, specializations,
                    responsibilities_hash, embedding, embedding_model, index_cursor)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
                ON CONFLICT (vacancy_id) DO UPDATE SET
                    vacancy_revision=excluded.vacancy_revision, source=excluded.source,
                    title=excluded.title, published_at=excluded.published_at, city=excluded.city,
                    work_format=excluded.work_format, schedule=excluded.schedule,
                    specializations=excluded.specializations, responsibilities_hash=excluded.responsibilities_hash,
                    embedding=excluded.embedding, embedding_model=excluded.embedding_model,
                    index_cursor=excluded.index_cursor, indexed_at=clock_timestamp()
                WHERE vacancy_index.vacancy_revision < excluded.vacancy_revision
                RETURNING index_cursor
            """,
                vacancy.vacancy_id,
                vacancy.revision,
                vacancy.source,
                vacancy.title,
                vacancy.published_at,
                vacancy.city,
                vacancy.work_format,
                vacancy.schedule,
                [label.value for label in labels],
                digest,
                embedding,
                model,
                cursor + 1,
            )
            if changed is not None:
                await db.execute("UPDATE index_counter SET cursor=$1 WHERE id", changed)

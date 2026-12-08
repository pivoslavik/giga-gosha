from datetime import datetime, timezone
from typing import Optional
import asyncpg
from .models import VacancyIndexRecord

class VacancyIndexRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def get_current_revision(self, vacancy_id: str) -> Optional[int]:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT vacancy_revision FROM vacancy_index WHERE vacancy_id = $1",
                vacancy_id,
            )
            return row["vacancy_revision"] if row else None

    async def upsert(self, record: VacancyIndexRecord) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                # Блокируем строку и увеличиваем курсор (чтобы не было гонок данных)
                cursor = await conn.fetchval(
                    "UPDATE index_counter SET cursor = cursor + 1 RETURNING cursor"
                )
                await conn.execute(
                    """
                    INSERT INTO vacancy_index (
                        vacancy_id, vacancy_revision, source, title, published_at,
                        city, work_format, schedule, specializations,
                        responsibilities_hash, embedding, embedding_model,
                        index_cursor, indexed_at
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14)
                    ON CONFLICT (vacancy_id) DO UPDATE SET
                        vacancy_revision = EXCLUDED.vacancy_revision,
                        source = EXCLUDED.source,
                        title = EXCLUDED.title,
                        published_at = EXCLUDED.published_at,
                        city = EXCLUDED.city,
                        work_format = EXCLUDED.work_format,
                        schedule = EXCLUDED.schedule,
                        specializations = EXCLUDED.specializations,
                        responsibilities_hash = EXCLUDED.responsibilities_hash,
                        embedding = EXCLUDED.embedding,
                        embedding_model = EXCLUDED.embedding_model,
                        index_cursor = EXCLUDED.index_cursor,
                        indexed_at = EXCLUDED.indexed_at
                    """,
                    record.vacancy_id,
                    record.vacancy_revision,
                    record.source,
                    record.title,
                    record.published_at,
                    record.city,
                    record.work_format,
                    record.schedule,
                    record.specializations,
                    record.responsibilities_hash,
                    record.embedding,
                    record.embedding_model,
                    cursor,
                    datetime.now(timezone.utc),
                )

async def ensure_schema(pool: asyncpg.Pool) -> None:
    """Создает таблицы, если их еще нет"""
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS index_counter (
                id INT PRIMARY KEY DEFAULT 1,
                cursor BIGINT NOT NULL DEFAULT 0,
                CHECK (id = 1)
            );
            INSERT INTO index_counter (id, cursor) VALUES (1, 0) ON CONFLICT DO NOTHING;

            CREATE TABLE IF NOT EXISTS vacancy_index (
                vacancy_id TEXT PRIMARY KEY,
                vacancy_revision INT NOT NULL,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                published_at TIMESTAMPTZ NOT NULL,
                city TEXT,
                work_format TEXT,
                schedule TEXT,
                specializations TEXT[] NOT NULL DEFAULT '{}',
                responsibilities_hash TEXT NOT NULL,
                embedding DOUBLE PRECISION[] NOT NULL,
                embedding_model TEXT NOT NULL,
                index_cursor BIGINT NOT NULL,
                indexed_at TIMESTAMPTZ NOT NULL
            );
        """)
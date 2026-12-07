import os

import asyncpg
from dotenv import load_dotenv


load_dotenv()


async def create_db_pool() -> asyncpg.Pool:
    """Создаёт пул асинхронных подключений к PostgreSQL."""

    required_variables = [
        "PGHOST",
        "PGPORT",
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
    ]

    missing = [
        name for name in required_variables
        if not os.getenv(name)
    ]

    if missing:
        raise RuntimeError(
            f"В .env отсутствуют настройки: {', '.join(missing)}"
        )

    pool = await asyncpg.create_pool(
        host=os.getenv("PGHOST"),
        port=int(os.getenv("PGPORT")),
        database=os.getenv("POSTGRES_DB"),
        user=os.getenv("POSTGRES_USER"),
        password=os.getenv("POSTGRES_PASSWORD"),
        min_size=1,
        max_size=5,
    )

    return pool

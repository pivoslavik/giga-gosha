import asyncpg

from .config import DatabaseConfig


async def add_new_connection(config: DatabaseConfig) -> asyncpg.Pool:
    return await asyncpg.create_pool(
        dsn=config.dsn,
        min_size=config.min_size,
        max_size=config.max_size,
        command_timeout=config.command_timeout,
    )

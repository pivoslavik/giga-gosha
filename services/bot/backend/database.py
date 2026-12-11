from packages.runtime.db.config import DatabaseConfig
from packages.runtime.db.db import add_new_connection


async def create_db_pool():
    return await add_new_connection(DatabaseConfig())

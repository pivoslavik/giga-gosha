from typing import Protocol

import asyncpg

from packages.external_sessions.models import Account
from packages.external_sessions.snapshots import SnapshotStore
from packages.runtime.db.external_session import (
    ExternalSession,
    delete_external_session_from_db,
    get_external_session_by_user_id_and_source,
    upsert_external_session_to_db,
)
from .exceptions import NoSavedSessionError


class SessionPersistence(Protocol):
    async def load(self, account: Account) -> dict: ...
    async def save(self, account: Account, state: dict) -> None: ...
    async def delete(self, account: Account) -> None: ...


class LocalSessionPersistence:
    """Standalone trusted-operator mode; production workers use remote storage."""

    def __init__(self, pool: asyncpg.Pool, store: SnapshotStore):
        self._pool = pool
        self._store = store

    async def load(self, account: Account) -> dict:
        async with self._pool.acquire() as conn:
            record = await get_external_session_by_user_id_and_source(
                conn, account.user_id, account.source
            )
        if record is None:
            raise NoSavedSessionError("Saved authentication not found")
        return self._store.load(account, record.credential_ref)

    async def save(self, account: Account, state: dict) -> None:
        reference = self._store.save(account, state)
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await upsert_external_session_to_db(
                    conn,
                    ExternalSession(
                        user_id=account.user_id,
                        source=account.source,
                        credential_ref=reference,
                    ),
                )

    async def delete(self, account: Account) -> None:
        names = self._store.list_files(account)
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await delete_external_session_from_db(
                    conn, account.user_id, account.source
                )
        self._store.delete_files(account, names)

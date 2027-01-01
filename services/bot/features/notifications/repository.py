import json
from datetime import time
from uuid import uuid4

from services.bot.features.notifications.models import (
    NotificationEvent,
    NotificationKind,
)


class InvalidNotification(ValueError):
    """A permanent contract or ownership error; send the event to the DLQ."""


class NotificationsRepository:
    def __init__(self, pool):
        self.pool = pool

    async def accept(self, event: NotificationEvent, raw_event: dict) -> None:
        user_id = int(event.payload.user_id)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                user = await conn.fetchval(
                    "SELECT id FROM users WHERE id = $1",
                    user_id,
                )
                if user is None:
                    raise InvalidNotification("Notification recipient does not exist")

                if (
                    event.payload.kind == NotificationKind.APPLICATION_ACTION_REQUIRED
                    and event.payload.application_id is not None
                ):
                    application = await conn.fetchrow(
                        """
                        SELECT user_id, status, duplicate_of
                        FROM applications
                        WHERE application_id = $1
                        """,
                        event.payload.application_id,
                    )
                    if application is None or application["user_id"] != user_id:
                        raise InvalidNotification(
                            "Notification application owner does not match"
                        )
                    if (
                        application["duplicate_of"] is not None
                        or application["status"] != "awaiting_user"
                    ):
                        return

                await conn.execute(
                    """
                    INSERT INTO notifications (
                        event_id, user_id, kind, application_id, data
                    )
                    VALUES ($1, $2, $3::notification_kind, $4, $5::jsonb)
                    ON CONFLICT (event_id) DO NOTHING
                    """,
                    event.event_id,
                    user_id,
                    event.payload.kind.value,
                    event.payload.application_id,
                    json.dumps(raw_event),
                )

    async def get_settings(self, user_id: int):
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT window_start, window_end
                FROM notification_settings
                WHERE user_id = $1
                """,
                user_id,
            )
        if row is None:
            return time(9, 0), time(19, 0)
        return row["window_start"], row["window_end"]

    async def update_settings(self, user_id: int, window_start, window_end) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO notification_settings (user_id, window_start, window_end)
                VALUES ($1, $2, $3)
                ON CONFLICT (user_id) DO UPDATE
                SET window_start = EXCLUDED.window_start,
                    window_end = EXCLUDED.window_end
                """,
                user_id,
                window_start,
                window_end,
            )

    async def pending_candidates(self, limit: int = 100, *, after=None):
        created_at, event_id = after or (None, None)
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT
                    n.event_id, n.created_at, n.kind, n.application_id,
                    s.window_start,
                    s.window_end,
                    a.status AS application_status, a.duplicate_of
                FROM notifications AS n
                LEFT JOIN notification_settings AS s ON s.user_id = n.user_id
                LEFT JOIN applications AS a ON a.application_id = n.application_id AND a.user_id = n.user_id
                WHERE n.sent_at IS NULL AND n.cancelled_at IS NULL
                  AND ($2::timestamptz IS NULL OR (n.created_at, n.event_id) > ($2, $3::uuid))
                  AND n.retry_at <= clock_timestamp()
                  AND (n.lease_until IS NULL OR n.lease_until <= clock_timestamp())
                ORDER BY n.created_at, n.event_id
                LIMIT $1
                """,
                limit,
                created_at,
                event_id,
            )
        return rows

    async def claim(self, event_id):
        token = uuid4()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    SELECT
                        n.*,
                        u.telegram_id,
                        s.window_start,
                        s.window_end,
                        a.status AS application_status, a.duplicate_of
                    FROM notifications AS n
                    JOIN users AS u ON u.id = n.user_id
                    LEFT JOIN notification_settings AS s ON s.user_id = n.user_id
                    LEFT JOIN applications AS a ON a.application_id = n.application_id AND a.user_id = n.user_id
                    WHERE n.event_id = $1
                      AND n.sent_at IS NULL AND n.cancelled_at IS NULL
                      AND n.retry_at <= clock_timestamp()
                      AND (n.lease_until IS NULL OR n.lease_until <= clock_timestamp())
                    FOR UPDATE OF n SKIP LOCKED
                    """,
                    event_id,
                )
                if row is None:
                    return None
                await conn.execute(
                    """
                    UPDATE notifications
                    SET claim_token = $2,
                        lease_until = clock_timestamp() + INTERVAL '30 seconds'
                    WHERE event_id = $1
                    """,
                    event_id,
                    token,
                )
        result = dict(row)
        result["claim_token"] = token
        result["data"] = json.loads(row["data"])
        return result

    async def cancel(self, row) -> None:
        await self.pool.execute(
            """
            UPDATE notifications
            SET cancelled_at = clock_timestamp(), lease_until = NULL, claim_token = NULL
            WHERE event_id = $1 AND claim_token = $2
            """,
            row["event_id"],
            row["claim_token"],
        )

    async def release(self, row) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE notifications
                SET lease_until = NULL, claim_token = NULL
                WHERE event_id = $1 AND claim_token = $2
                """,
                row["event_id"],
                row["claim_token"],
            )

    async def delivered(self, row, last: bool) -> bool:
        async with self.pool.acquire() as conn:
            result = await conn.fetchval(
                """
                UPDATE notifications
                SET next_part = next_part + 1,
                    sent_at = CASE WHEN $3 THEN clock_timestamp() ELSE NULL END,
                    lease_until = NULL,
                    claim_token = NULL
                WHERE event_id = $1
                  AND claim_token = $2
                  AND lease_until > clock_timestamp()
                RETURNING event_id
                """,
                row["event_id"],
                row["claim_token"],
                last,
            )
        return result is not None

    async def retry(self, row, delay: float = 30) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE notifications
                SET retry_at = clock_timestamp() + $3 * INTERVAL '1 second',
                    lease_until = NULL,
                    claim_token = NULL
                WHERE event_id = $1 AND claim_token = $2
                """,
                row["event_id"],
                row["claim_token"],
                float(delay),
            )

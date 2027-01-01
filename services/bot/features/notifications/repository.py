import json
from uuid import uuid4


class NotificationsRepository:
    def __init__(self, pool):
        self.pool = pool

    async def accept(self, event):
        async with self.pool.acquire() as conn:
            # Resolving the recipient here also rejects unknown application owners.
            async with conn.transaction():
                application = await conn.fetchrow(
                    "SELECT user_id, status, duplicate_of FROM applications WHERE application_id=$1",
                    event.payload.application_id,
                )
                if (
                    application is None
                    or str(application["user_id"]) != event.payload.user_id
                ):
                    raise ValueError("Notification application owner does not match")
                if (
                    application["duplicate_of"] is not None
                    or application["status"] != "awaiting_user"
                ):
                    return
                await conn.execute(
                    """INSERT INTO application_notifications(event_id,user_id,data)
                    VALUES($1,$2,$3::jsonb) ON CONFLICT(event_id) DO NOTHING""",
                    event.event_id,
                    application["user_id"],
                    event.model_dump_json(by_alias=True),
                )

    async def claim(self):
        token = uuid4()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow("""SELECT n.*,u.telegram_id
                    FROM application_notifications n
                    JOIN users u ON u.id=n.user_id
                    JOIN applications a ON a.application_id=(n.data #>> '{payload,applicationId}')::uuid
                    LEFT JOIN notification_settings s ON s.user_id=n.user_id
                    WHERE a.duplicate_of IS NULL AND a.status='awaiting_user' AND n.sent_at IS NULL AND n.retry_at<=clock_timestamp()
                    AND (n.lease_until IS NULL OR n.lease_until<=clock_timestamp())
                    AND CASE
                        WHEN COALESCE(s.window_start,'09:00'::time) <= COALESCE(s.window_end,'19:00'::time)
                        THEN (clock_timestamp() AT TIME ZONE 'Europe/Moscow')::time >= COALESCE(s.window_start,'09:00'::time)
                         AND (clock_timestamp() AT TIME ZONE 'Europe/Moscow')::time < COALESCE(s.window_end,'19:00'::time)
                        ELSE (clock_timestamp() AT TIME ZONE 'Europe/Moscow')::time >= s.window_start
                          OR (clock_timestamp() AT TIME ZONE 'Europe/Moscow')::time < s.window_end
                    END
                    ORDER BY n.created_at LIMIT 1 FOR UPDATE OF n SKIP LOCKED""")
                if row is None:
                    return None
                await conn.execute(
                    """UPDATE application_notifications SET claim_token=$2,
                    lease_until=clock_timestamp()+INTERVAL '30 seconds' WHERE event_id=$1""",
                    row["event_id"],
                    token,
                )
        result = dict(row)
        result["claim_token"] = token
        result["data"] = json.loads(row["data"])
        return result

    async def delivered(self, row, last):
        async with self.pool.acquire() as conn:
            return await conn.fetchval(
                """UPDATE application_notifications
                SET next_part=next_part+1, sent_at=CASE WHEN $3 THEN clock_timestamp() ELSE NULL END,
                    lease_until=NULL,claim_token=NULL
                WHERE event_id=$1 AND claim_token=$2 AND lease_until>clock_timestamp()
                RETURNING event_id""",
                row["event_id"],
                row["claim_token"],
                last,
            )

    async def retry(self, row, delay=30):
        async with self.pool.acquire() as conn:
            await conn.execute(
                """UPDATE application_notifications
                SET retry_at=clock_timestamp()+$3 * INTERVAL '1 second',lease_until=NULL,claim_token=NULL
                WHERE event_id=$1 AND claim_token=$2""",
                row["event_id"],
                row["claim_token"],
                float(delay),
            )

from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg

from packages.runtime.timezone import APP_TIMEZONE, in_working_hours
from .models import DispatchTask


class DispatchRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def schedule(self, now):
        if not in_working_hours(now):
            return
        hour = now.astimezone(APP_TIMEZONE).replace(minute=0, second=0, microsecond=0)
        async with self.pool.acquire() as db, db.transaction():
            # The entire hour is reserved atomically, before any network calls.
            reserved = await db.fetchval(
                """INSERT INTO bot_dispatch_hours VALUES ($1)
                ON CONFLICT DO NOTHING RETURNING hour_start""",
                hour,
            )
            if reserved:
                await db.execute("""
                    INSERT INTO bot_application_dispatches
                        (application_id,matching_job_id,previous_dispatch_id,mode,state)
                    SELECT application_id,matching_job_id,previous_dispatch_id,
                        (CASE WHEN auto_apply_enabled THEN 'auto' ELSE 'manual' END)::application_mode,
                        CASE WHEN auto_apply_enabled THEN 'pending' ELSE 'offer' END
                    FROM dispatch_candidates WHERE status='ready' AND matching_job_id IS NOT NULL
                    ON CONFLICT DO NOTHING
                """)

    async def claim(self, now) -> DispatchTask | None:
        row = await self.pool.fetchrow(
            """
            WITH acknowledged AS (
                -- Integration may have committed even if the HTTP response was lost.
                UPDATE bot_application_dispatches d SET state='accepted', claim_token=NULL
                FROM application_attempts t WHERE d.dispatch_id=t.dispatch_id AND d.state='pending'
            ), candidate AS (
                SELECT d.dispatch_id, c.telegram_id, c.source, c.title, c.url, c.resume_title, c.score
                FROM bot_application_dispatches d
                JOIN dispatch_candidates c ON c.application_id=d.application_id
                    AND c.matching_job_id IS NOT DISTINCT FROM d.matching_job_id
                LEFT JOIN notification_settings n ON n.user_id=c.user_id
                WHERE d.state IN ('offer','pending') AND d.retry_at <= clock_timestamp()
                  AND c.previous_dispatch_id IS NOT DISTINCT FROM d.previous_dispatch_id
                  AND c.status IN ('ready','awaiting_user')
                  AND c.auto_apply_enabled = (d.mode='auto')
                  AND (d.mode='manual' OR $1)
                  AND (d.state='pending' OR CASE
                    WHEN n.window_start IS NULL THEN $1
                    WHEN n.window_start = n.window_end THEN FALSE
                    WHEN n.window_start < n.window_end
                        THEN $2::time >= n.window_start AND $2 < n.window_end
                    ELSE $2 >= n.window_start OR $2 < n.window_end END)
                ORDER BY c.score DESC NULLS LAST, c.published_at DESC NULLS LAST, c.application_id
                LIMIT 1 FOR UPDATE OF d SKIP LOCKED
            )
            UPDATE bot_application_dispatches d SET claim_token=$3,
                retry_at=clock_timestamp()+interval '60 seconds'
            FROM candidate c WHERE d.dispatch_id=c.dispatch_id
            RETURNING d.*, c.telegram_id, c.source, c.title, c.url, c.resume_title, c.score
        """,
            in_working_hours(now),
            now.astimezone(APP_TIMEZONE).time(),
            uuid4(),
        )
        return DispatchTask.model_validate(dict(row)) if row else None

    async def finish(self, task, state, delay=0):
        await self.pool.execute(
            """
            UPDATE bot_application_dispatches SET state=$3,claim_token=NULL,
                retry_at=clock_timestamp()+$4*interval '1 second'
            WHERE dispatch_id=$1 AND claim_token=$2
        """,
            task.dispatch_id,
            task.claim_token,
            state,
            delay,
        )

    async def decide(self, telegram_id, offer_id, confirm):
        return await self.pool.fetchval(
            """
            UPDATE bot_application_dispatches d
            SET state=$3, retry_at=clock_timestamp(), claim_token=NULL
            FROM dispatch_candidates c
            WHERE d.dispatch_id=$1 AND c.telegram_id=$2 AND d.mode='manual'
              AND d.application_id=c.application_id AND d.matching_job_id=c.matching_job_id
              AND d.previous_dispatch_id IS NOT DISTINCT FROM c.previous_dispatch_id
              AND d.state IN ('offer','offered') AND c.status='ready' AND NOT c.auto_apply_enabled
            RETURNING d.dispatch_id
        """,
            offer_id,
            telegram_id,
            "pending" if confirm else "skipped",
        )

    @asynccontextmanager
    async def transaction(self):
        async with self.pool.acquire() as db, db.transaction():
            yield db

    async def action(self, db, telegram_id, *, event_id=None, message_id=None):
        return await db.fetchrow(
            """
            SELECT a.application_id, a.user_id, a.action, a.answers, c.matching_job_id, c.application_id IS NOT NULL AS eligible,
                   t.dispatch_id, t.platform_call_started_at, t.requested_mode, p.question_id
            FROM applications a JOIN users u ON u.id=a.user_id
            JOIN LATERAL (
                SELECT * FROM application_attempts WHERE application_id=a.application_id
                ORDER BY created_at DESC, dispatch_id DESC LIMIT 1
            ) t ON TRUE
            LEFT JOIN dispatch_candidates c ON c.application_id=a.application_id
                AND c.auto_apply_enabled=(t.requested_mode='auto')
            LEFT JOIN application_question_prompts p ON p.user_id=u.id AND p.dispatch_id=t.dispatch_id
                AND p.message_id=$3
            WHERE u.telegram_id=$1 AND a.status='awaiting_user' AND a.duplicate_of IS NULL
              AND t.status='awaiting_user' AND a.action IS NOT NULL
              AND (p.message_id IS NOT NULL OR EXISTS (
                SELECT 1 FROM notifications n WHERE n.event_id=$2 AND n.user_id=u.id
                  AND n.application_id=a.application_id))
              AND NOT EXISTS (SELECT 1 FROM bot_application_dispatches d
                  WHERE d.previous_dispatch_id=t.dispatch_id AND d.state='pending')
            FOR UPDATE OF a
        """,
            telegram_id,
            event_id,
            message_id,
        )

    async def remember_prompt(self, telegram_id, message_id, prompt):
        await self.pool.execute(
            """
            INSERT INTO application_question_prompts (user_id,message_id,dispatch_id,question_id)
            SELECT id,$2,$3,$4 FROM users WHERE telegram_id=$1
            ON CONFLICT (dispatch_id,question_id) DO UPDATE SET message_id=excluded.message_id
        """,
            telegram_id,
            message_id,
            prompt.dispatch_id,
            prompt.question.question_id,
        )

    async def save_answer(self, db, row, answer):
        await db.execute(
            """
            UPDATE applications SET answers=answers || jsonb_build_object($2::text,$3::text)
            WHERE application_id=$1
        """,
            row["application_id"],
            row["question_id"],
            answer,
        )
        await db.execute(
            """
            DELETE FROM application_question_prompts WHERE dispatch_id=$1 AND question_id=$2
        """,
            row["dispatch_id"],
            row["question_id"],
        )

    async def resume(self, db, row):
        await db.execute(
            """
            INSERT INTO bot_application_dispatches
                (application_id,matching_job_id,previous_dispatch_id,mode,state)
            VALUES ($1,$2,$3,$4,'pending') ON CONFLICT DO NOTHING
        """,
            row["application_id"],
            row["matching_job_id"],
            row["dispatch_id"],
            row["requested_mode"],
        )

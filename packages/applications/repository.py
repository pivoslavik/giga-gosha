import json
from uuid import UUID, uuid4

import asyncpg

from packages.platforms import PlatformSource
from packages.runtime.timezone import APP_TIMEZONE

from .config import AutoApplyConfig
from .notifications import Notification, action_notification

from .models import (
    Application,
    ApplicationMode,
    ApplicationState,
    ApplicationStatus,
    AttemptStatus,
    ClaimedAttempt,
    CreateApplicationRequest,
    CreateApplicationResponse,
    DispatchCommand,
    PlatformResult,
)


class DispatchNotAllowed(Exception):
    pass


class ApplicationNotFound(Exception):
    pass


class ApplicationsRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool
        self.hourly_limit = AutoApplyConfig().hourly_limit

    async def create_from_match(
        self, request: CreateApplicationRequest
    ) -> CreateApplicationResponse:
        candidate = request.candidate
        questions = json.dumps(candidate.questions, allow_nan=False)
        answers = json.dumps(candidate.answers, allow_nan=False)

        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """INSERT INTO users (telegram_id) VALUES ($1)
                    ON CONFLICT (telegram_id) DO NOTHING""",
                    request.telegram_id,
                )
                user_id = await conn.fetchval(
                    """SELECT id FROM users WHERE telegram_id = $1
                    FOR KEY SHARE""",
                    request.telegram_id,
                )
                if user_id is None:
                    raise RuntimeError("Application owner disappeared")

                row = await conn.fetchrow(
                    """INSERT INTO applications (
                        application_id, user_id, source, vacancy_id, resume_id,
                        score, cover_letter, questions, answers, vacancy_revision
                    ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9::jsonb, $10)
                    ON CONFLICT (user_id, vacancy_id) DO NOTHING
                    RETURNING application_id, status""",
                    uuid4(),
                    user_id,
                    candidate.source.value,
                    candidate.vacancy_id,
                    candidate.resume_id,
                    candidate.score,
                    candidate.cover_letter,
                    questions,
                    answers,
                    candidate.vacancy_revision,
                )
                created = row is not None
                if row is None:
                    row = await conn.fetchrow(
                        """SELECT application_id, status FROM applications
                        WHERE user_id = $1 AND vacancy_id = $2""",
                        user_id,
                        candidate.vacancy_id,
                    )
                if row is None:
                    raise RuntimeError("Application disappeared after registration")

                return CreateApplicationResponse(
                    application_id=row["application_id"],
                    status=row["status"],
                    created=created,
                )

    async def enqueue(
        self,
        application_id: UUID,
        *,
        telegram_id: int | None = None,
        dispatch_id: UUID | None = None,
        mode: ApplicationMode | None = None,
        expected_matching_job_id: str | None = None,
        previous_dispatch_id: UUID | None = None,
    ) -> UUID:
        dispatch_id = dispatch_id or uuid4()
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                if expected_matching_job_id is not None:
                    # Follow matching's lock order (settings, resume slots, application).
                    user_id = await conn.fetchval(
                        """SELECT s.user_id FROM user_settings s
                        JOIN applications a ON a.user_id=s.user_id
                        JOIN users u ON u.id=s.user_id
                        WHERE a.application_id=$1 AND ($2::bigint IS NULL OR u.telegram_id=$2)
                        FOR SHARE OF s""",
                        application_id,
                        telegram_id,
                    )
                    if user_id is not None:
                        for source in PlatformSource:
                            await conn.execute(
                                "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                                f"{user_id}:{source.value}",
                            )
                application = await conn.fetchrow(
                    """SELECT a.status, a.duplicate_of, a.user_id FROM applications a
                    JOIN users u ON u.id = a.user_id
                    WHERE a.application_id = $1
                        AND ($2::bigint IS NULL OR u.telegram_id = $2)
                    FOR UPDATE OF a""",
                    application_id,
                    telegram_id,
                )
                if application is None:
                    raise ApplicationNotFound()

                existing_application_id = await conn.fetchval(
                    """SELECT application_id FROM application_attempts
                    WHERE dispatch_id = $1""",
                    dispatch_id,
                )
                if existing_application_id is not None:
                    if existing_application_id != application_id:
                        raise DispatchNotAllowed(
                            "Dispatch identifier is already in use"
                        )
                    return dispatch_id

                if application["duplicate_of"] is not None:
                    raise DispatchNotAllowed("Duplicate application is archived")

                if application["status"] not in {
                    ApplicationStatus.READY,
                    ApplicationStatus.AWAITING_USER,
                }:
                    raise DispatchNotAllowed("Application is not ready for dispatch")

                if (
                    expected_matching_job_id is not None
                    or previous_dispatch_id is not None
                ):
                    # Re-read the approval after locking mutable inputs. An HTTP
                    # retry for an already inserted dispatch returned above.
                    await conn.fetchrow(
                        """SELECT a.application_id FROM applications a
                        JOIN resume_to_user l ON l.resume_id=a.resume_id
                        JOIN vacancies v ON v.vacancy_id=a.vacancy_id
                        WHERE a.application_id=$1 FOR SHARE OF l,v""",
                        application_id,
                    )
                    current = await conn.fetchrow(
                        """SELECT * FROM dispatch_candidates
                        WHERE application_id=$1 AND matching_job_id IS NOT DISTINCT FROM $2""",
                        application_id,
                        expected_matching_job_id,
                    )
                    if (
                        not current
                        or mode is None
                        or current["previous_dispatch_id"] != previous_dispatch_id
                        or current["auto_apply_enabled"]
                        != (mode == ApplicationMode.AUTO)
                        or (
                            current["status"] == ApplicationStatus.AWAITING_USER
                            and (
                                previous_dispatch_id is None
                                or current["requested_mode"] != mode
                            )
                        )
                    ):
                        raise DispatchNotAllowed("Stale application approval")

                if mode == ApplicationMode.AUTO:
                    # Serialize the last slot across both platforms and API replicas.
                    # Existing dispatch IDs already returned above.
                    await conn.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended('auto:' || $1::text, 0))",
                        str(application["user_id"]),
                    )
                    used = await conn.fetchval(
                        """
                        SELECT count(*) FROM application_attempts t
                        JOIN applications a USING (application_id)
                        WHERE a.user_id=$1 AND t.requested_mode='auto'
                          AND (t.status IN ('queued','sending') OR
                            GREATEST(t.created_at,t.platform_call_started_at) >=
                            date_trunc('hour',clock_timestamp(),$2))
                        """,
                        application["user_id"],
                        APP_TIMEZONE.key,
                    )
                    if used >= self.hourly_limit:
                        raise DispatchNotAllowed("Hourly auto-apply limit reached")

                blocked = await conn.fetchval(
                    """SELECT EXISTS (
                        SELECT 1 FROM application_attempts
                        WHERE application_id = $1 AND (
                            status IN ('queued', 'sending', 'unknown')
                            OR (status = 'awaiting_user'
                                AND platform_call_started_at IS NOT NULL)
                        )
                    )""",
                    application_id,
                )
                if blocked:
                    raise DispatchNotAllowed("Previous attempt must be resolved first")

                try:
                    async with conn.transaction():
                        await conn.execute(
                            """INSERT INTO application_attempts (dispatch_id, application_id, requested_mode)
                            VALUES ($1, $2, $3)""",
                            dispatch_id,
                            application_id,
                            mode,
                        )
                except asyncpg.UniqueViolationError:
                    raise DispatchNotAllowed(
                        "Dispatch identifier is already in use"
                    ) from None
                await conn.execute(
                    "INSERT INTO application_outbox (dispatch_id) VALUES ($1)",
                    dispatch_id,
                )
                await conn.execute(
                    """UPDATE applications SET status = 'queued'
                    WHERE application_id = $1""",
                    application_id,
                )
                return dispatch_id

    async def get_owned(
        self, application_id: UUID, telegram_id: int
    ) -> ApplicationState:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT a.application_id, a.status,
                    a.external_application_id, a.sent_at, a.action, t.dispatch_id, t.reason
                FROM applications a
                JOIN users u ON u.id = a.user_id
                LEFT JOIN LATERAL (
                    SELECT dispatch_id, reason FROM application_attempts
                    WHERE application_id = a.application_id
                    ORDER BY created_at DESC, dispatch_id DESC LIMIT 1
                ) t ON TRUE
                WHERE a.application_id = $1 AND u.telegram_id = $2""",
                application_id,
                telegram_id,
            )
        if row is None:
            raise ApplicationNotFound()
        data = dict(row)
        if data["action"] is not None:
            data["action"] = json.loads(data["action"])
        return ApplicationState.model_validate(data)

    async def get_owned_application(
        self, application_id: UUID, telegram_id: int
    ) -> Application:
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                """SELECT a.* FROM applications a JOIN users u ON u.id = a.user_id
                WHERE a.application_id = $1 AND u.telegram_id = $2
                    AND a.duplicate_of IS NULL""",
                application_id,
                telegram_id,
            )
        if row is None:
            raise ApplicationNotFound()
        return Application(
            application_id=row["application_id"],
            user_id=row["user_id"],
            source=row["source"],
            vacancy_id=row["vacancy_id"],
            resume_id=row["resume_id"],
            vacancy_revision=row["vacancy_revision"],
            cover_letter=row["cover_letter"],
            questions=json.loads(row["questions"]),
            answers=json.loads(row["answers"]),
        )

    async def confirm_handoff(
        self, application: Application, dispatch_id: UUID, result: PlatformResult
    ) -> bool:
        if result.status != AttemptStatus.SENT:
            raise ValueError("Handoff requires platform confirmation")
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                status = await conn.fetchval(
                    """SELECT status FROM applications WHERE application_id = $1
                    AND user_id = $2 FOR UPDATE""",
                    application.application_id,
                    application.user_id,
                )
                if status != ApplicationStatus.AWAITING_USER:
                    return False
                confirmed = await conn.fetchval(
                    """UPDATE application_attempts SET status = 'sent', reason = $3
                    WHERE dispatch_id = $1 AND application_id = $2 AND status = 'awaiting_user'
                        AND dispatch_id = (SELECT dispatch_id FROM application_attempts
                            WHERE application_id = $2 ORDER BY created_at DESC, dispatch_id DESC LIMIT 1)
                    RETURNING dispatch_id""",
                    dispatch_id,
                    application.application_id,
                    result.reason,
                )
                if confirmed is None:
                    return False
                await conn.execute(
                    """UPDATE applications SET status = 'sent', mode = 'manual', sent_at = $2,
                    external_application_id = $3, action = NULL WHERE application_id = $1""",
                    application.application_id,
                    result.sent_at,
                    result.external_application_id,
                )
                await conn.execute(
                    """DELETE FROM application_notification_outbox
                    WHERE application_id = $1 AND published_at IS NULL""",
                    application.application_id,
                )
        return True

    async def pending_outbox(self, limit: int = 100) -> list[DispatchCommand]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT o.dispatch_id, a.application_id
                FROM application_outbox o
                JOIN application_attempts a USING (dispatch_id)
                JOIN applications app ON app.application_id = a.application_id
                WHERE o.published_at IS NULL AND app.duplicate_of IS NULL
                ORDER BY o.created_at LIMIT $1""",
                limit,
            )
        return [
            DispatchCommand(type="application.dispatch", **dict(row)) for row in rows
        ]

    async def mark_published(self, dispatch_id: UUID) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """UPDATE application_outbox SET published_at = clock_timestamp()
                WHERE dispatch_id = $1 AND published_at IS NULL""",
                dispatch_id,
            )

    async def accept(self, command: DispatchCommand) -> bool:
        async with self.pool.acquire() as conn:
            found = await conn.fetchval(
                """UPDATE application_attempts
                SET received_at = COALESCE(received_at, clock_timestamp())
                WHERE dispatch_id = $1 AND application_id = $2
                RETURNING dispatch_id""",
                command.dispatch_id,
                command.application_id,
            )
        return found is not None

    async def claim_next(self) -> ClaimedAttempt | None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                application = await conn.fetchrow("""SELECT a.* FROM applications a
                    WHERE a.duplicate_of IS NULL AND a.status = 'queued' AND EXISTS (
                        SELECT 1 FROM application_attempts t
                        WHERE t.application_id = a.application_id
                            AND t.status = 'queued' AND t.received_at IS NOT NULL
                    )
                    ORDER BY (
                        SELECT MIN(t.created_at) FROM application_attempts t
                        WHERE t.application_id = a.application_id
                            AND t.status = 'queued' AND t.received_at IS NOT NULL
                    )
                    LIMIT 1 FOR UPDATE OF a SKIP LOCKED""")
                if application is None:
                    return None

                claim_token = uuid4()
                attempt = await conn.fetchrow(
                    """UPDATE application_attempts SET status = 'sending',
                        claim_token = $2,
                        lease_until = clock_timestamp() + INTERVAL '30 seconds'
                    WHERE application_id = $1 AND status = 'queued'
                        AND received_at IS NOT NULL
                    RETURNING dispatch_id""",
                    application["application_id"],
                    claim_token,
                )
                if attempt is None:
                    raise RuntimeError("Queued attempt disappeared")

                await conn.execute(
                    """UPDATE applications SET status = 'sending'
                    WHERE application_id = $1""",
                    application["application_id"],
                )
                return ClaimedAttempt(
                    dispatch_id=attempt["dispatch_id"],
                    claim_token=claim_token,
                    application=Application(
                        application_id=application["application_id"],
                        user_id=application["user_id"],
                        source=application["source"],
                        vacancy_id=application["vacancy_id"],
                        resume_id=application["resume_id"],
                        vacancy_revision=application["vacancy_revision"],
                        cover_letter=application["cover_letter"],
                        questions=json.loads(application["questions"]),
                        answers=json.loads(application["answers"]),
                    ),
                )

    async def renew(self, attempt: ClaimedAttempt) -> bool:
        async with self.pool.acquire() as conn:
            renewed = await conn.fetchval(
                """UPDATE application_attempts
                SET lease_until = clock_timestamp() + INTERVAL '30 seconds'
                WHERE dispatch_id = $1 AND claim_token = $2 AND status = 'sending'
                    AND lease_until > clock_timestamp()
                RETURNING dispatch_id""",
                attempt.dispatch_id,
                attempt.claim_token,
            )
        return renewed is not None

    async def mark_call_started(self, attempt: ClaimedAttempt) -> bool:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                status = await conn.fetchval(
                    """SELECT status FROM applications
                    WHERE application_id = $1 FOR UPDATE""",
                    attempt.application.application_id,
                )
                if status != ApplicationStatus.SENDING:
                    return False
                started = await conn.fetchval(
                    """UPDATE application_attempts
                    SET platform_call_started_at = clock_timestamp()
                    WHERE dispatch_id = $1 AND application_id = $3
                        AND claim_token = $2 AND status = 'sending'
                        AND lease_until > clock_timestamp()
                        AND platform_call_started_at IS NULL
                    RETURNING dispatch_id""",
                    attempt.dispatch_id,
                    attempt.claim_token,
                    attempt.application.application_id,
                )
                return started is not None

    async def save_cover_letter(self, attempt: ClaimedAttempt, letter: str) -> bool:
        async with self.pool.acquire() as conn:
            saved = await conn.fetchval(
                """UPDATE applications a SET cover_letter = $3
                WHERE a.application_id = $1 AND a.status = 'sending'
                    AND EXISTS (
                        SELECT 1 FROM application_attempts t
                        WHERE t.application_id = a.application_id
                            AND t.dispatch_id = $2 AND t.claim_token = $4
                            AND t.status = 'sending'
                            AND t.lease_until > clock_timestamp()
                            AND t.platform_call_started_at IS NULL
                    ) RETURNING a.application_id""",
                attempt.application.application_id,
                attempt.dispatch_id,
                letter,
                attempt.claim_token,
            )
        return saved is not None

    async def finish(self, attempt: ClaimedAttempt, result: PlatformResult) -> bool:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                status = await conn.fetchval(
                    """SELECT status FROM applications
                    WHERE application_id = $1 FOR UPDATE""",
                    attempt.application.application_id,
                )
                if status != ApplicationStatus.SENDING:
                    return False

                finished = await conn.fetchrow(
                    """UPDATE application_attempts
                    SET status = $3::application_attempt_status,
                        reason = $4, lease_until = NULL
                    WHERE dispatch_id = $1 AND claim_token = $2
                        AND application_id = $5 AND status = 'sending'
                        AND lease_until > clock_timestamp()
                        AND (
                            ($3::application_attempt_status = 'failed'
                                AND platform_call_started_at IS NULL)
                            OR $3::application_attempt_status = 'awaiting_user'
                            OR ($3::application_attempt_status IN ('sent', 'rejected', 'unknown')
                                AND platform_call_started_at IS NOT NULL)
                        )
                    RETURNING requested_mode""",
                    attempt.dispatch_id,
                    attempt.claim_token,
                    result.status.value,
                    result.reason,
                    attempt.application.application_id,
                )
                if finished is None:
                    return False

                application_status = (
                    ApplicationStatus.READY.value
                    if result.status == AttemptStatus.FAILED
                    else result.status.value
                )
                await conn.execute(
                    """UPDATE applications
                    SET status = $2::application_status,
                        external_application_id = $3, sent_at = $4,
                        action = $5::jsonb,
                        cover_letter = COALESCE($6, cover_letter), mode = $7
                    WHERE application_id = $1""",
                    attempt.application.application_id,
                    application_status,
                    result.external_application_id,
                    result.sent_at,
                    (
                        result.action.model_dump_json(by_alias=True)
                        if result.action
                        else None
                    ),
                    result.action.cover_letter if result.action else None,
                    finished["requested_mode"] if result.submitted_by_worker else None,
                )
                if result.action is not None:
                    event = action_notification(attempt, result.action)
                    await conn.execute(
                        """INSERT INTO application_notification_outbox
                        (event_id, application_id, payload) VALUES ($1, $2, $3::jsonb)
                        ON CONFLICT (event_id) DO NOTHING""",
                        event.event_id,
                        attempt.application.application_id,
                        event.model_dump_json(by_alias=True),
                    )
                return True

    async def pending_notifications(self, limit: int = 100) -> list[Notification]:
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(
                """SELECT payload FROM application_notification_outbox o
                LEFT JOIN applications a USING (application_id)
                WHERE o.published_at IS NULL AND a.duplicate_of IS NULL ORDER BY o.created_at, o.event_id LIMIT $1""",
                limit,
            )
        return [Notification.model_validate_json(row["payload"]) for row in rows]

    async def mark_notification_published(self, event_id: UUID) -> None:
        async with self.pool.acquire() as conn:
            await conn.execute(
                """UPDATE application_notification_outbox
                SET published_at = clock_timestamp()
                WHERE event_id = $1 AND published_at IS NULL""",
                event_id,
            )

    async def recover_expired(self) -> None:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                applications = await conn.fetch(
                    """SELECT a.application_id FROM applications a
                    WHERE a.duplicate_of IS NULL AND a.status = 'sending' AND EXISTS (
                        SELECT 1 FROM application_attempts t
                        WHERE t.application_id = a.application_id
                            AND t.status = 'sending'
                            AND t.lease_until <= clock_timestamp()
                    )
                    ORDER BY a.application_id
                    LIMIT 100 FOR UPDATE OF a SKIP LOCKED"""
                )
                for application in applications:
                    status = await conn.fetchval(
                        """UPDATE application_attempts
                        SET status = CASE
                                WHEN platform_call_started_at IS NULL
                                    THEN 'queued'::application_attempt_status
                                ELSE 'unknown'::application_attempt_status
                            END,
                            reason = 'lease_expired',
                            claim_token = NULL, lease_until = NULL
                        WHERE application_id = $1 AND status = 'sending'
                            AND lease_until <= clock_timestamp()
                        RETURNING status""",
                        application["application_id"],
                    )
                    if status is not None:
                        await conn.execute(
                            """UPDATE applications SET status = $2::application_status
                            WHERE application_id = $1""",
                            application["application_id"],
                            status,
                        )

import asyncpg

from packages.applications.letters import CoverLetterRequest


class LetterRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def context(self, request: CoverLetterRequest):
        return await self.pool.fetchrow(
            """
            SELECT v.title, v.responsibilities, r.text AS resume, r.last_position_title,
                   s.city, s.willing_to_relocate, s.preferred_schedules, s.specializations
            FROM applications a
            JOIN vacancies v ON v.vacancy_id=a.vacancy_id AND v.source=a.source
                            AND v.revision=a.vacancy_revision
            JOIN resume_to_user link ON link.user_id=a.user_id AND link.source=a.source
                                    AND link.resume_id=a.resume_id
            JOIN resume r ON r.resume_id=link.resume_id
            LEFT JOIN user_settings s ON s.user_id=a.user_id
            WHERE a.application_id=$1 AND a.user_id::text=$2 AND a.vacancy_id=$3
              AND a.vacancy_revision=$4 AND a.resume_id=$5 AND a.duplicate_of IS NULL
        """,
            request.application_id,
            request.user_id,
            request.vacancy_id,
            request.vacancy_revision,
            request.resume_id,
        )

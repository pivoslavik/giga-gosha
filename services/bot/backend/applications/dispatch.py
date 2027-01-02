import asyncio
import json
import logging
from datetime import datetime

from packages.applications.models import (
    ApplicationAction,
    ApplicationStatus,
    DispatchRequest,
)
from packages.applications.notifications import action_event_id
from packages.runtime.timezone import APP_TIMEZONE
from .models import QuestionPrompt
from .queue import DispatchRepository

logger = logging.getLogger(__name__)

RETRY_REASONS = {
    "refresh_auth",
    "browser_session_required",
    "browser_session_unavailable",
    "external_resume_not_selected",
}
STALE = "Это действие уже недоступно. Проверьте актуальные уведомления."
QUEUED = "Отклик поставлен в очередь на отправку."


class ApplicationDispatchService:
    def __init__(self, repository: DispatchRepository, client, offer):
        self.repository = repository
        self.client = client
        self.offer = offer

    async def process_one(self, now):
        task = await self.repository.claim(now)
        if not task:
            return False
        try:
            if task.state == "offer":
                await self.offer(task)
                state = "offered"
            else:
                await self.client.dispatch(
                    task.application_id,
                    DispatchRequest(
                        telegram_id=task.telegram_id,
                        dispatch_id=task.dispatch_id,
                        mode=task.mode,
                        expected_matching_job_id=task.matching_job_id,
                        previous_dispatch_id=task.previous_dispatch_id,
                    ),
                )
                state = "accepted"
        except DispatchRejected:
            state = "cancelled"
        except Exception as error:
            logger.warning(
                "Dispatch postponed: %s (%s)", task.dispatch_id, type(error).__name__
            )
            await self.repository.finish(
                task, task.state, max(30, getattr(error, "retry_after", 0))
            )
            return True
        await self.repository.finish(task, state)
        return True

    async def run(self):
        last_hour = None
        while True:
            now = datetime.now(APP_TIMEZONE)
            hour = now.replace(minute=0, second=0, microsecond=0)
            if hour != last_hour:
                await self.repository.schedule(now)
                last_hour = hour
            if not await self.process_one(now):
                await asyncio.sleep(2)

    async def decide(self, telegram_id, offer_id, confirm):
        if not await self.repository.decide(telegram_id, offer_id, confirm):
            return STALE
        return QUEUED if confirm else "Вакансия пропущена."

    async def remember_prompt(self, telegram_id, message_id, prompt):
        await self.repository.remember_prompt(telegram_id, message_id, prompt)

    async def act(self, telegram_id, *, event_id=None, message_id=None, answer=None):
        async with self.repository.transaction() as db:
            row = await self.repository.action(
                db, telegram_id, event_id=event_id, message_id=message_id
            )
            if not row or (
                event_id and action_event_id(row["dispatch_id"]) != event_id
            ):
                return STALE
            action = ApplicationAction.model_validate_json(row["action"])
            questions = action.reason == "employer_questions_required"
            if row["platform_call_started_at"] is None and (
                questions or action.reason in RETRY_REASONS
            ):
                if not row["eligible"] or not row["requested_mode"]:
                    return STALE
                if questions:
                    answers = json.loads(row["answers"])
                    remaining = [
                        q for q in action.questions if q.question_id not in answers
                    ]
                    if answer is not None:
                        if (
                            not remaining
                            or remaining[0].question_id != row["question_id"]
                        ):
                            return STALE
                        if not answer.strip():
                            return "Введите непустой ответ."
                        await self.repository.save_answer(db, row, answer.strip())
                        remaining.pop(0)
                    if remaining:
                        return QuestionPrompt(
                            dispatch_id=row["dispatch_id"],
                            question=remaining[0],
                            number=len(action.questions) - len(remaining) + 1,
                            total=len(action.questions),
                        )
                await self.repository.resume(db, row)
                return "Подготовка отклика поставлена в очередь."
        # A check never starts a new platform call to submit the application.
        result = await self.client.check(row["application_id"], telegram_id)
        if result.status == ApplicationStatus.SENT:
            return "Отправка отклика подтверждена."
        return "Площадка пока не подтвердила отправку. Повторите проверку позже."


class DispatchRejected(RuntimeError):
    """Integration rejected the command permanently."""

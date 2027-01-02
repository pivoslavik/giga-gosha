import asyncio
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from packages.applications.browser import BrowserPreparation
from packages.applications.models import (
    ApplicationAction,
    AttemptStatus,
    PlatformResult,
)


class HabrResponseState(BaseModel):
    model_config = ConfigDict(extra="ignore")
    has_response: StrictBool = Field(alias="hasResponse")


class HabrConfirmation(BaseModel):
    model_config = ConfigDict(extra="ignore")
    success: StrictBool
    response: HabrResponseState


class HabrBrowserApplication:
    """Submit from an authenticated profile; hand off actual platform obstacles."""

    def __init__(self, page, request):
        self.page = page
        self.request = request
        self.url = "https://career.habr.com/vacancies/" + request.vacancy_id
        self.confirmed_at = None
        self.letter_sent = False
        self.was_confirmed = False
        self.submitted_by_worker = False
        self.page.on("response", self.observe_response)

    def action(self, reason="manual_submission_required", instructions=None):
        return ApplicationAction(
            reason=reason,
            vacancy_url=self.url,
            cover_letter=self.request.cover_letter,
            instructions=instructions
            or (
                "Завершите отклик на Хабр Карьере. Если площадка запросит "
                "CAPTCHA или PDF, пройдите проверку и прикрепите свой файл. "
                "После отправки запросите проверку отклика в приложении."
            ),
        )

    async def observe_response(self, response):
        location = urlsplit(response.url)
        segments = location.path.strip("/").split("/")
        vacancy_path = any(
            segments[index : index + 2] == ["vacancies", self.request.vacancy_id]
            for index in range(len(segments) - 1)
        )
        if (
            location.scheme != "https"
            or location.hostname != "career.habr.com"
            or not vacancy_path
            or response.request.method != "POST"
            or not 200 <= response.status < 300
        ):
            return
        try:
            if response.request.frame != self.page.main_frame:
                return
            data = HabrConfirmation.model_validate(await response.json())
        except Exception:
            # Responses may disappear when a manual session closes; never infer
            # a successful submission from an unreadable or malformed body.
            return
        if data.success is True and data.response.has_response is True:
            self.confirmed_at = datetime.now(timezone.utc)

    async def confirmation(self):
        location = urlsplit(self.page.url)
        if (
            location.scheme == "https"
            and location.hostname == "career.habr.com"
            and location.path.rstrip("/") == "/vacancies/" + self.request.vacancy_id
        ):
            if (
                self.confirmed_at is None
                and await self.page.get_by_role(
                    "heading", name="Отклик отправлен", exact=True
                ).first.is_visible()
            ):
                self.confirmed_at = datetime.now(timezone.utc)
            if self.confirmed_at is not None:
                return PlatformResult(
                    status=AttemptStatus.SENT,
                    submitted_by_worker=self.submitted_by_worker,
                    sent_at=self.confirmed_at,
                    reason=(
                        None
                        if self.request.cover_letter is None or self.letter_sent
                        else "cover_letter_requires_manual_attachment"
                    ),
                )
        return None

    async def obstacle(self):
        # Inspect visible widgets only: an unused, hidden CAPTCHA script is not
        # evidence that this application requires a challenge.
        captcha = self.page.locator(
            'iframe[title*="reCAPTCHA"], iframe[src*="smartcaptcha"]'
        )
        for index in range(await captcha.count()):
            if await captcha.nth(index).is_visible():
                return self.action(
                    "captcha_required",
                    "Пройдите CAPTCHA в открытом браузере Хабр Карьеры и завершите отклик.",
                )
        upload = self.page.locator('input[type="file"]')
        for index in range(await upload.count()):
            if await upload.nth(index).is_visible():
                return self.action(
                    "resume_file_required",
                    "Хабр Карьера запросила файл резюме. Прикрепите свой PDF и завершите отклик.",
                )
        missing = self.page.locator(
            'input[required]:invalid:not([type="file"]), '
            'select[required]:invalid, textarea[required]:invalid:not([name="body"])'
        )
        for index in range(await missing.count()):
            if await missing.nth(index).is_visible():
                return self.action(
                    "additional_information_required",
                    "Заполните обязательные поля Хабр Карьеры и завершите отклик.",
                )
        return None

    async def prepare(self):
        response = await self.page.goto(
            self.url, wait_until="domcontentloaded", timeout=15000
        )
        if response is None or response.status >= 500:
            raise RuntimeError("Habr vacancy is unavailable")
        await self.page.bring_to_front()
        for _ in range(40):
            if await self.confirmation() is not None:
                self.was_confirmed = True
                return BrowserPreparation(status="ready")
            action = await self.obstacle()
            if action is not None:
                return BrowserPreparation(status="awaiting_user", action=action)
            if await self.page.get_by_role(
                "button", name="Войти", exact=True
            ).first.is_visible():
                return BrowserPreparation(
                    status="awaiting_user",
                    action=self.action(
                        "refresh_auth",
                        "Войдите в аккаунт Хабр Карьеры и завершите отклик.",
                    ),
                )
            authenticated = await self.page.get_by_role(
                "button", name=re.compile(r"^Ваш аватар")
            ).first.is_visible()
            if (
                authenticated
                and await self.page.get_by_role(
                    "button", name="Откликнуться", exact=True
                ).first.is_visible()
            ):
                return BrowserPreparation(status="ready")
            await asyncio.sleep(0.2)
        return BrowserPreparation(status="awaiting_user", action=self.action())

    async def send(self):
        confirmed = await self.confirmation()
        if self.was_confirmed:
            return confirmed
        action = await self.obstacle()
        if confirmed is None and action is None:
            # Habr submits the profile immediately; the letter is a second step.
            await self.page.get_by_role(
                "button", name="Откликнуться", exact=True
            ).first.click(timeout=10000)
            self.submitted_by_worker = True
        for _ in range(80):
            confirmed = await self.confirmation()
            if confirmed is not None:
                if self.request.cover_letter is None:
                    return await self.confirmation()
                try:
                    self.letter_sent = await self.attach_letter()
                except Exception:
                    self.letter_sent = False
                return await self.confirmation()
            action = await self.obstacle()
            if action is not None:
                return PlatformResult(
                    status=AttemptStatus.AWAITING_USER,
                    reason=action.reason,
                    action=action,
                )
            await asyncio.sleep(0.2)
        # A click alone cannot prove delivery. Never automatically resend.
        return PlatformResult(
            status=AttemptStatus.UNKNOWN, reason="habr_confirmation_not_observed"
        )

    async def attach_letter(self):
        text = self.page.locator('textarea[name="body"]')
        submit = self.page.get_by_role("button", name="Дополнить отклик", exact=True)
        if await text.count() != 1 or await submit.count() != 1:
            return False
        if not await text.is_visible() or await self.obstacle() is not None:
            return False
        await text.fill(self.request.cover_letter)
        await submit.click(timeout=5000)
        for _ in range(20):
            if await self.page.get_by_text(
                self.request.cover_letter, exact=True
            ).first.is_visible():
                return True
            if await self.obstacle() is not None:
                return False
            await asyncio.sleep(0.2)
        return False

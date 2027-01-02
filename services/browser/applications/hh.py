import asyncio
from datetime import datetime, timezone
from urllib.parse import urlsplit

from packages.applications.browser import BrowserApplicationRequest, BrowserPreparation
from packages.applications.models import (
    ApplicationAction,
    AttemptStatus,
    PlatformResult,
)


class HHBrowserApplication:
    """Prepare without submitting; the first click belongs exclusively to send()."""

    def __init__(self, page, request: BrowserApplicationRequest):
        self.page = page
        self.request = request
        self.url = "https://hh.ru/vacancy/" + request.vacancy_id
        self.letter_sent = False
        self.was_confirmed = False
        self.submitted_by_worker = False

    def action(self, reason, instructions):
        return ApplicationAction(
            reason=reason,
            vacancy_url=self.url,
            cover_letter=self.request.cover_letter,
            instructions=instructions,
        )

    async def visible(self, text):
        return await self.page.get_by_text(text, exact=True).first.is_visible()

    async def confirmed(self):
        location = urlsplit(self.page.url)
        return (
            location.scheme == "https"
            and location.hostname == "hh.ru"
            and location.path == "/vacancy/" + self.request.vacancy_id
            and await self.visible("Резюме доставлено")
        )

    async def prepare(self) -> BrowserPreparation:
        if not self.request.use_default_resume:
            return BrowserPreparation(
                status="awaiting_user",
                action=self.action(
                    "external_resume_not_selected",
                    "Выберите резюме hh для отправки отклика.",
                ),
            )
        response = await self.page.goto(
            self.url, wait_until="domcontentloaded", timeout=15000
        )
        if response is None or response.status >= 500:
            raise RuntimeError("HH vacancy is unavailable")
        await self.page.bring_to_front()
        for _ in range(40):
            if await self.confirmed():
                self.was_confirmed = True
                return BrowserPreparation(status="ready")
            if await self.visible("Пройдите капчу"):
                return BrowserPreparation(
                    status="awaiting_user",
                    action=self.action(
                        "captcha_required",
                        "Пройдите CAPTCHA в открытом браузере hh и завершите отклик.",
                    ),
                )
            if await self.page.get_by_role(
                "link", name="Войти", exact=True
            ).first.is_visible():
                return BrowserPreparation(
                    status="awaiting_user",
                    action=self.action(
                        "refresh_auth", "Восстановите вход в аккаунт hh."
                    ),
                )
            if await self.page.get_by_role(
                "button", name="Откликнуться", exact=True
            ).first.is_visible():
                return BrowserPreparation(status="ready")
            await asyncio.sleep(0.2)
        raise RuntimeError("HH application control was not found")

    async def confirmation(self):
        if await self.confirmed():
            return PlatformResult(
                status=AttemptStatus.SENT,
                submitted_by_worker=self.submitted_by_worker,
                sent_at=datetime.now(timezone.utc),
                reason=(
                    None
                    if self.request.cover_letter is None or self.letter_sent
                    else "cover_letter_requires_manual_attachment"
                ),
            )
        return None

    async def send(self) -> PlatformResult:
        if self.was_confirmed:
            return await self.confirmation()
        if not await self.confirmed():
            # A single click can submit HH's selected default resume immediately.
            await self.page.get_by_role(
                "button", name="Откликнуться", exact=True
            ).first.click(timeout=10000)
            self.submitted_by_worker = True
        for _ in range(80):
            if await self.confirmed():
                # Resume delivery is confirmed; attaching the letter is a separate step.
                if self.request.cover_letter is None:
                    return await self.confirmation()
                try:
                    self.letter_sent = await self.attach_letter()
                except Exception:
                    self.letter_sent = False
                return await self.confirmation()
            if await self.visible("Пройдите капчу"):
                action = self.action(
                    "captcha_required",
                    "Пройдите CAPTCHA в открытом браузере hh, завершите отклик и при необходимости приложите письмо.",
                )
                return PlatformResult(
                    status=AttemptStatus.AWAITING_USER,
                    reason=action.reason,
                    action=action,
                )
            await asyncio.sleep(0.2)
        return PlatformResult(
            status=AttemptStatus.UNKNOWN, reason="hh_confirmation_not_observed"
        )

    async def attach_letter(self):
        button = self.page.get_by_role(
            "button", name="Приложить сопроводительное", exact=True
        ).first
        if not await button.is_visible():
            return False
        await button.click(timeout=5000)
        if await self.visible("Пройдите капчу"):
            return False
        dialog = self.page.get_by_role("dialog")
        if await dialog.count() != 1:
            return False
        text = dialog.locator("textarea")
        submit = dialog.get_by_role("button", name="Отправить", exact=True)
        if await text.count() != 1 or await submit.count() != 1:
            return False
        await text.fill(self.request.cover_letter)
        await submit.click(timeout=5000)
        for _ in range(10):
            if await self.visible(self.request.cover_letter):
                return True
            await asyncio.sleep(0.2)
        return False

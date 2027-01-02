from html import escape
from io import BytesIO
from uuid import uuid4

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from packages.platforms import PlatformSource
from services.bot.backend.profile.service import ProfileService
from services.bot.backend.resumes.service import (
    InvalidResume,
    MAX_RESUME_SIZE,
    ResumeParseFailed,
    ResumeService,
    ResumeServiceUnavailable,
)
from services.bot.features.resumes.presentation import (
    PLATFORM_NAMES,
    resumes_keyboard,
)


class ResumeUploadStates(StatesGroup):
    waiting_for_title = State()
    waiting_for_pdf = State()


class LimitedBytesIO(BytesIO):
    def write(self, data: bytes) -> int:
        if self.tell() + len(data) > MAX_RESUME_SIZE:
            raise InvalidResume("Resume file exceeds the 10 MB limit")
        return super().write(data)


def upload_session_matches(
    expected_state: str | None,
    expected_data: dict,
    current_state: str | None,
    current_data: dict,
) -> bool:
    if expected_state != ResumeUploadStates.waiting_for_pdf.state:
        return False
    if current_state != expected_state:
        return False
    keys = ("user_id", "source", "title", "upload_token")
    return all(expected_data.get(key) == current_data.get(key) for key in keys)


def cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Отменить",
                    callback_data="resumes:cancel",
                )
            ]
        ]
    )


def setup_resumes_handler(
    profile_service: ProfileService,
    resume_service: ResumeService,
) -> Router:
    router = Router(name="resumes")

    async def show_resumes(message: Message, telegram_id: int) -> None:
        if message.chat.type != "private":
            await message.answer("Откройте бота в личном чате.")
            return
        user_id = await profile_service.get_user_id(telegram_id)
        if user_id is None:
            await message.answer("Сначала запусти бота командой /start.")
            return
        resumes = await resume_service.list_for_user(user_id)
        by_source = {resume.source: resume for resume in resumes}
        lines = [
            "<b>Мои резюме</b>",
            "Бот использует текст PDF для подбора и сопроводительных писем. "
            "При отправке используется резюме или профиль самой площадки.",
            "",
        ]
        for source in PlatformSource:
            resume = by_source.get(source)
            if resume is None:
                lines.append(f"• {PLATFORM_NAMES[source]}: не загружено")
            else:
                position = (
                    f" ({escape(resume.last_position_title)})"
                    if resume.last_position_title
                    else ""
                )
                lines.append(
                    f"• {PLATFORM_NAMES[source]}: {escape(resume.title)}{position}"
                )
        await message.answer(
            "\n".join(lines),
            reply_markup=resumes_keyboard(resumes),
            parse_mode="HTML",
        )

    @router.message(F.text == "Мои резюме")
    @router.message(Command("resumes"))
    async def open_resumes(
        message: Message,
        state: FSMContext,
    ) -> None:
        await state.clear()
        await show_resumes(message, message.from_user.id)

    @router.callback_query(F.data.startswith("resumes:reuse:"))
    async def reuse_resume(callback: CallbackQuery) -> None:
        if (
            not isinstance(callback.message, Message)
            or callback.message.chat.type != "private"
        ):
            await callback.answer("Откройте бота в личном чате.", show_alert=True)
            return
        try:
            _, _, source, resume_id = callback.data.split(":")
            target = PlatformSource(source)
        except ValueError:
            await callback.answer("Некорректная кнопка.", show_alert=True)
            return
        telegram_id = callback.from_user.id
        user_id = await profile_service.get_user_id(telegram_id)
        if user_id is None or not await resume_service.reuse(
            user_id, resume_id, target
        ):
            await callback.answer(
                "Данные изменились. Откройте «Мои резюме».", show_alert=True
            )
            return
        await callback.answer("Резюме скопировано.")
        await show_resumes(callback.message, telegram_id)

    @router.callback_query(F.data.startswith("resumes:upload:"))
    async def choose_platform(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        if callback.message is None or callback.message.chat.type != "private":
            await callback.answer("Откройте бота в личном чате.", show_alert=True)
            return
        user_id = await profile_service.get_user_id(callback.from_user.id)
        if user_id is None:
            await callback.answer(
                "Сначала запустите бота командой /start.",
                show_alert=True,
            )
            return
        source_value = callback.data.rsplit(":", 1)[1]
        try:
            source = PlatformSource(source_value)
        except ValueError:
            await callback.answer("Неизвестная площадка.", show_alert=True)
            return
        await state.clear()
        await state.update_data(
            user_id=user_id,
            source=source.value,
            upload_token=uuid4().hex,
        )
        await state.set_state(ResumeUploadStates.waiting_for_title)
        await callback.message.answer(
            f"Напишите название резюме для площадки {PLATFORM_NAMES[source]} "
            "(до 120 символов).",
            reply_markup=cancel_keyboard(),
        )
        await callback.answer()

    @router.message(ResumeUploadStates.waiting_for_title)
    async def receive_title(message: Message, state: FSMContext) -> None:
        title = (message.text or "").strip()
        if not title or len(title) > 120:
            await message.answer("Название должно содержать от 1 до 120 символов.")
            return
        await state.update_data(title=title)
        await state.set_state(ResumeUploadStates.waiting_for_pdf)
        await message.answer(
            "Теперь отправьте PDF-файл резюме. Максимальный размер — 10 МБ.",
            reply_markup=cancel_keyboard(),
        )

    @router.message(ResumeUploadStates.waiting_for_pdf, F.document)
    async def receive_pdf(
        message: Message,
        state: FSMContext,
    ) -> None:
        expected_state = await state.get_state()
        expected_data = await state.get_data()
        if expected_state != ResumeUploadStates.waiting_for_pdf.state or not all(
            expected_data.get(key)
            for key in ("user_id", "source", "title", "upload_token")
        ):
            await message.answer(
                "Сессия загрузки устарела. Начните заново через «Мои резюме»."
            )
            return

        # Freeze all upload settings before any network await.
        upload_user_id = int(expected_data["user_id"])
        upload_source = PlatformSource(expected_data["source"])
        upload_title = expected_data["title"]
        upload_token = expected_data["upload_token"]

        document = message.document
        filename = document.file_name or ""
        if not filename.lower().endswith(".pdf") or document.mime_type not in (
            None,
            "application/pdf",
        ):
            await message.answer("Подходит только файл PDF. Отправьте другой файл.")
            return
        if document.file_size is not None and document.file_size > MAX_RESUME_SIZE:
            await message.answer("Файл больше 10 МБ. Отправьте PDF меньшего размера.")
            return

        try:
            telegram_file = await message.bot.get_file(document.file_id)
            if not telegram_file.file_path:
                raise InvalidResume("Telegram did not return a file path")
            buffer = LimitedBytesIO()
            await message.bot.download_file(
                telegram_file.file_path,
                destination=buffer,
                timeout=60,
                chunk_size=64 * 1024,
            )
            content = buffer.getvalue()
        except InvalidResume:
            await message.answer("Файл больше 10 МБ. Отправьте PDF меньшего размера.")
            return
        except (TelegramAPIError, OSError, TimeoutError):
            await message.answer(
                "Не удалось скачать файл из Telegram. Отправьте PDF ещё раз."
            )
            return

        if not upload_session_matches(
            expected_state,
            expected_data,
            await state.get_state(),
            await state.get_data(),
        ):
            await message.answer(
                "Загрузка была отменена или выбран другой слот. "
                "Проверьте «Мои резюме» и начните нужную загрузку заново."
            )
            return

        try:
            clean_title, parsed = await resume_service.parse(
                upload_title,
                filename,
                document.mime_type,
                content,
            )
        except InvalidResume:
            await message.answer(
                "Файл не прошёл проверку. Отправьте другой PDF размером до 10 МБ."
            )
            return
        except ResumeParseFailed:
            await message.answer(
                "Не удалось разобрать это резюме. "
                "Проверьте PDF и отправьте другой файл."
            )
            return
        except ResumeServiceUnavailable:
            await message.answer(
                "Сервис разбора временно недоступен. Попробуйте ещё раз: "
                "отправьте этот же PDF повторно."
            )
            return

        # ML may take time. Re-check the same upload token immediately before
        # committing so a cancelled or replaced FSM session cannot save the PDF.
        if not upload_session_matches(
            expected_state,
            expected_data,
            await state.get_state(),
            await state.get_data(),
        ):
            await message.answer(
                "Загрузка была отменена или выбран другой слот. " "Резюме не сохранено."
            )
            return

        summary = await resume_service.save_parsed(
            upload_user_id,
            upload_source,
            clean_title,
            parsed,
        )
        await state.clear()
        await message.answer(
            f"Резюме «{summary.title}» для {PLATFORM_NAMES[summary.source]} сохранено."
        )
        await show_resumes(message, message.from_user.id)

    @router.message(ResumeUploadStates.waiting_for_pdf)
    async def ask_for_pdf(message: Message) -> None:
        await message.answer("Отправьте резюме именно документом в формате PDF.")

    @router.callback_query(F.data == "resumes:cancel")
    async def cancel_upload(callback: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        if callback.message:
            await callback.message.answer("Загрузка отменена.")
        await callback.answer()

    return router

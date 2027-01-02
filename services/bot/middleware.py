from aiogram import BaseMiddleware


class NavigationStateMiddleware(BaseMiddleware):
    """Clear an in-progress text input before routing a navigation action."""

    MESSAGE_TEXTS = {
        "Мои резюме",
        "Автоотклики",
        "Уведомления",
        "Подключить аккаунт",
    }
    CALLBACK_PREFIXES = (
        "app:",
        "settings:",
        "spec:",
        "schedule:",
        "resumes:",
        "auto_applications:",
        "notification_settings:",
        "external_session:",
        "browser_job:",
    )
    COMMANDS = {
        "/start",
        "/settings",
        "/notifications",
        "/resumes",
        "/auto_applications",
        "/menu",
    }

    async def __call__(self, handler, event, data):
        text = getattr(event, "text", None)
        callback_data = getattr(event, "data", None)
        parts = text.split(maxsplit=1) if isinstance(text, str) else []
        command = parts[0].partition("@")[0] if parts else None
        is_navigation = (
            text in self.MESSAGE_TEXTS
            or command in self.COMMANDS
            or (
                isinstance(callback_data, str)
                and callback_data.startswith(self.CALLBACK_PREFIXES)
            )
        )
        state = data.get("state")
        if is_navigation and state is not None:
            await state.clear()
            # StateFilter reads the snapshot loaded before routing this update.
            data["raw_state"] = None

        return await handler(event, data)

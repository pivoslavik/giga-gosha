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
        "settings:",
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
        callback_query = getattr(event, "callback_query", None)
        if callback_query is not None:
            message = callback_query.message
            callback_data = callback_query.data
        else:
            message = (
                event
                if hasattr(event, "text")
                else getattr(event, "message", None)
            )
            callback_data = getattr(event, "data", None)

        text = getattr(message, "text", None)
        command = None
        if isinstance(text, str) and text:
            command = text.split(maxsplit=1)[0].split("@", 1)[0]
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
        return await handler(event, data)

from aiogram import BaseMiddleware


class NavigationStateMiddleware(BaseMiddleware):
    """Clear an in-progress text input before routing a navigation action."""

    MESSAGE_TEXTS = {
        "Мои резюме",
        "Уведомления",
        "Подключить аккаунт",
    }
    CALLBACK_PREFIXES = (
        "settings:",
        "resumes:",
        "notification_settings:",
        "external_session:",
        "browser_job:",
    )
    COMMANDS = {"/start", "/settings", "/notifications", "/resumes", "/menu"}

    async def __call__(self, handler, event, data):
        message = event if hasattr(event, "text") else getattr(event, "message", None)
        text = getattr(message, "text", None)
        callback_data = getattr(event, "data", None)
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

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

    def __init__(self, fsm=None) -> None:
        self.fsm = fsm

    async def __call__(self, handler, event, data):
        callback_query = getattr(event, "callback_query", None)
        if callback_query is not None:
            message = callback_query.message
            callback_data = callback_query.data
            user = callback_query.from_user
        elif hasattr(event, "text"):
            message = event
            callback_data = getattr(event, "data", None)
            user = getattr(event, "from_user", None)
        else:
            message = getattr(event, "message", None)
            callback_data = getattr(event, "data", None)
            user = getattr(event, "from_user", None)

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

        if is_navigation:
            bot = data.get("bot") or getattr(event, "bot", None)
            if (
                self.fsm is not None
                and bot is not None
                and message is not None
                and user is not None
            ):
                state = self.fsm.get_context(
                    bot=bot,
                    chat_id=message.chat.id,
                    user_id=user.id,
                )
                await state.clear()
                data["raw_state"] = None
            else:
                state = data.get("state")
                if state is not None:
                    await state.clear()
                    data["raw_state"] = None

        return await handler(event, data)


def install_navigation_state_middleware(router, fsm) -> None:
    """Attach middleware to every router observer before its state filters run."""
    middleware = NavigationStateMiddleware(fsm)
    router.message.outer_middleware(middleware)
    router.callback_query.outer_middleware(middleware)
    for child_router in router.sub_routers:
        install_navigation_state_middleware(child_router, fsm)

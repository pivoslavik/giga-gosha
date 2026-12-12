from aiogram import Router

from services.bot.backend.profile.service import ProfileService
from services.bot.handlers.settings.city import create_city_router
from services.bot.handlers.settings.menu import create_menu_router
from services.bot.handlers.settings.selections import create_selections_router
from services.bot.handlers.settings.toggles import create_toggles_router


def setup_settings_handler(profile_service: ProfileService) -> Router:
    router = Router()
    router.include_router(create_menu_router(profile_service))
    router.include_router(create_selections_router(profile_service))
    router.include_router(create_city_router(profile_service))
    router.include_router(create_toggles_router(profile_service))
    return router

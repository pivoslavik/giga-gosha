from aiogram import Router

from .menu import router as menu_router
from .hh import router as hh_router
from .habr import router as habr_router
from .jobs import router as jobs_router

router = Router(name="external_sessions")

router.include_routers(
    menu_router,
    hh_router,
    habr_router,
    jobs_router,
)

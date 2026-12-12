def test_start_handler_factory_builds_router():
    from services.bot.handlers.start import setup_start_handler

    router = setup_start_handler(None)

    assert router is not None


def test_settings_handler_factory_includes_all_modules():
    from services.bot.handlers.settings import setup_settings_handler

    router = setup_settings_handler(None)

    assert len(router.sub_routers) == 4


def test_bot_runtime_imports():
    from services.bot import runtime

    assert callable(runtime.run)

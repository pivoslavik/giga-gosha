def test_resume_handler_factory_builds_router():
    from services.bot.handlers.resumes import setup_resumes_handler

    router = setup_resumes_handler(None, None)

    assert router.name == "resumes"
    assert router.message.handlers
    assert router.callback_query.handlers

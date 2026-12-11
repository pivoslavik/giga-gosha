import pytest

from services.bot.backend.resumes.service import InvalidResume, MAX_RESUME_SIZE
from services.bot.handlers.resumes import LimitedBytesIO


def test_resume_handler_factory_builds_router():
    from services.bot.handlers.resumes import setup_resumes_handler

    router = setup_resumes_handler(None, None)

    assert router.name == "resumes"
    assert router.message.handlers
    assert router.callback_query.handlers


def test_resume_download_buffer_rejects_data_over_10_mb():
    buffer = LimitedBytesIO()
    buffer.write(b"x" * MAX_RESUME_SIZE)

    with pytest.raises(InvalidResume):
        buffer.write(b"x")

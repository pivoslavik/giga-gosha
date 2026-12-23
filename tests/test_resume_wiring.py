import pytest

from packages.platforms import PlatformSource
from services.bot.backend.resumes.service import InvalidResume, MAX_RESUME_SIZE
from services.bot.handlers.resumes import (
    LimitedBytesIO,
    ResumeUploadStates,
    upload_session_matches,
)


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


def test_resume_upload_snapshot_rejects_a_switched_platform():
    expected = {
        "user_id": 42,
        "source": PlatformSource.HH.value,
        "title": "Backend",
        "upload_token": "upload-1",
    }
    switched = {
        **expected,
        "source": PlatformSource.HABR.value,
        "upload_token": "upload-2",
    }

    assert not upload_session_matches(
        ResumeUploadStates.waiting_for_pdf.state,
        expected,
        ResumeUploadStates.waiting_for_pdf.state,
        switched,
    )


def test_resume_upload_snapshot_rejects_cancellation():
    expected = {
        "user_id": 42,
        "source": PlatformSource.HH.value,
        "title": "Backend",
        "upload_token": "upload-1",
    }

    assert not upload_session_matches(
        ResumeUploadStates.waiting_for_pdf.state,
        expected,
        None,
        {},
    )

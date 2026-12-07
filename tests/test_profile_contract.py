import pytest

from packages.contracts.profile import (
    SPECIALIZATIONS,
    SCHEDULES,
    is_valid_specialization,
    is_valid_schedule,
    validate_specializations,
    validate_schedules,
)


def test_specializations_count():
    assert len(SPECIALIZATIONS) == 9


def test_schedules_count():
    assert len(SCHEDULES) == 4


def test_valid_specialization():
    assert is_valid_specialization("backend")
    assert is_valid_specialization("frontend")


def test_invalid_specialization():
    assert not is_valid_specialization("unknown")


def test_valid_schedule():
    assert is_valid_schedule("fullDay")
    assert is_valid_schedule("flexible")


def test_invalid_schedule():
    assert not is_valid_schedule("unknown")


def test_validate_specializations():
    validate_specializations(["backend", "qa"])


def test_empty_specializations():
    with pytest.raises(ValueError):
        validate_specializations([])


def test_unknown_specialization():
    with pytest.raises(ValueError):
        validate_specializations(["unknown"])


def test_validate_schedules():
    validate_schedules(["fullDay", "flexible"])


def test_unknown_schedule():
    with pytest.raises(ValueError):
        validate_schedules(["unknown"])


def test_empty_schedules_allowed():
    validate_schedules([])
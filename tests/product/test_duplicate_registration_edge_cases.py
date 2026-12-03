import pytest

from campusflow.errors import DuplicateRegistrationError, EventNotFoundError
from campusflow.repository import SQLiteCampusFlowRepository
from campusflow.service import CampusFlowService


@pytest.fixture
def service():
    return CampusFlowService(SQLiteCampusFlowRepository())


def test_duplicate_registration_error_message(service):
    event = service.create_event("Seminar", 2, "owner-1")
    service.register(event.id, "student-1")
    with pytest.raises(DuplicateRegistrationError) as exc_info:
        service.register(event.id, "student-1")
    assert "student-1" in str(exc_info.value)
    assert str(event.id) in str(exc_info.value)


def test_duplicate_registration_different_events(service):
    event_1 = service.create_event("Event A", 2, "owner-1")
    event_2 = service.create_event("Event B", 2, "owner-1")
    service.register(event_1.id, "student-1")
    # Same user registering for a different event should succeed
    reg2 = service.register(event_2.id, "student-1")
    assert reg2.user_id == "student-1"
    assert reg2.event_id == event_2.id


def test_duplicate_registration_after_cancellation_re_registration(service):
    event = service.create_event("Workshop", 2, "owner-1")
    service.register(event.id, "student-1")
    service.cancel(event.id, "student-1")
    # Re-registering after cancellation should be allowed
    reg = service.register(event.id, "student-1")
    assert reg.user_id == "student-1"
    with pytest.raises(DuplicateRegistrationError):
        service.register(event.id, "student-1")


def test_duplicate_registration_unknown_event_takes_precedence(service):
    with pytest.raises(EventNotFoundError):
        service.register(999, "student-1")

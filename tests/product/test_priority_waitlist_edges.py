import pytest

from campusflow.domain import RegistrationStatus
from campusflow.repository import SQLiteCampusFlowRepository
from campusflow.service import CampusFlowService


@pytest.fixture
def service():
    return CampusFlowService(SQLiteCampusFlowRepository())


def test_priority_user_front_of_waitlist_on_popular_event_multiple_existing(service):
    event = service.create_event("Popular Event Edge", 1, "owner-1", is_popular=True)
    service.register(event.id, "student-regular-1")
    service.register(event.id, "student-regular-2")
    service.register(event.id, "student-priority-1", is_priority_user=True)

    regs = service.repository.list_registrations(event.id)
    waitlisted = [r for r in regs if r.status == RegistrationStatus.WAITLISTED]

    assert len(waitlisted) == 2
    assert waitlisted[0].user_id == "student-priority-1"
    assert waitlisted[1].user_id == "student-regular-2"


def test_multiple_priority_and_regular_interleaved(service):
    event = service.create_event("Popular Interleaved", 1, "owner-1", is_popular=True)
    service.register(event.id, "student-regular-1")
    service.register(event.id, "student-priority-1", is_priority_user=True)
    service.register(event.id, "student-regular-2")
    service.register(event.id, "student-priority-2", is_priority_user=True)

    regs = service.repository.list_registrations(event.id)
    waitlisted = [r for r in regs if r.status == RegistrationStatus.WAITLISTED]

    assert len(waitlisted) == 3
    assert waitlisted[0].user_id == "student-priority-1"
    assert waitlisted[1].user_id == "student-priority-2"
    assert waitlisted[2].user_id == "student-regular-2"

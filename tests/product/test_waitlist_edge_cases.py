import pytest

from campusflow.domain import RegistrationStatus
from campusflow.errors import InvalidEventError
from campusflow.repository import SQLiteCampusFlowRepository
from campusflow.service import CampusFlowService


@pytest.fixture
def service():
    return CampusFlowService(SQLiteCampusFlowRepository())


def test_waitlist_handles_zero_capacity_event(service):
    # Requirement AC-01.2 says capacity <= 0 is rejected, so this is expected behavior
    with pytest.raises(InvalidEventError):
        service.create_event("Zero Capacity Event", 0, "owner-1")


def test_promote_waits_in_exact_order(service):
    event = service.create_event("FIFO Order", 1, "owner-1")
    service.register(event.id, "student-1")
    service.register(event.id, "student-2")  # W1
    service.register(event.id, "student-3")  # W2
    service.register(event.id, "student-4")  # W3

    service.cancel(event.id, "student-1")

    # student-2 promoted
    assert service.repository.get_oldest_waitlisted(event.id).user_id == "student-3"

    # Verify student-2 is now ACTIVE
    regs = service.repository.list_registrations(event.id)
    assert next(r for r in regs if r.user_id == "student-2").status == RegistrationStatus.ACTIVE

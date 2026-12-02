import pytest

from campusflow.domain import RegistrationStatus
from campusflow.repository import SQLiteCampusFlowRepository
from campusflow.service import CampusFlowService


@pytest.fixture
def service():
    return CampusFlowService(SQLiteCampusFlowRepository())


def test_waitlist_when_full(service):
    event = service.create_event("Full Event", 1, "owner-1")
    service.register(event.id, "student-1")

    # This should now be WAITLISTED instead of raising CapacityReachedError
    reg = service.register(event.id, "student-2")
    assert reg.status == RegistrationStatus.WAITLISTED


def test_waitlist_fifo_promotion(service):
    event = service.create_event("FIFO Event", 1, "owner-1")
    service.register(event.id, "student-1")
    service.register(event.id, "student-2")  # Waitlisted
    service.register(event.id, "student-3")  # Waitlisted

    # Cancel student-1
    service.cancel(event.id, "student-1")

    # student-2 should be promoted
    regs = service.repository.list_registrations(event.id)
    student_2_reg = next(r for r in regs if r.user_id == "student-2")
    assert student_2_reg.status == RegistrationStatus.ACTIVE

    # student-3 should still be waitlisted
    student_3_reg = next(r for r in regs if r.user_id == "student-3")
    assert student_3_reg.status == RegistrationStatus.WAITLISTED


def test_multiple_cancellations_promote_multiple_waitlisted(service):
    event = service.create_event("Multi Event", 1, "owner-1")
    service.register(event.id, "student-1")
    service.register(event.id, "student-2")
    service.register(event.id, "student-3")

    service.cancel(event.id, "student-1")

    # student-2 promoted
    regs = service.repository.list_registrations(event.id)
    assert next(r for r in regs if r.user_id == "student-2").status == RegistrationStatus.ACTIVE

    service.cancel(event.id, "student-2")

    # student-3 promoted
    regs = service.repository.list_registrations(event.id)
    assert next(r for r in regs if r.user_id == "student-3").status == RegistrationStatus.ACTIVE

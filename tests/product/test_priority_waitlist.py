import pytest

from campusflow.domain import RegistrationStatus
from campusflow.repository import SQLiteCampusFlowRepository
from campusflow.service import CampusFlowService


@pytest.fixture
def service():
    return CampusFlowService(SQLiteCampusFlowRepository())


def test_priority_user_front_of_waitlist_on_popular_event(service):
    # Event is popular, capacity 1
    event = service.create_event("Popular Event", 1, "owner-1", is_popular=True)
    
    # Fill event
    service.register(event.id, "student-regular-1")
    
    # Non-priority waitlist registration
    service.register(event.id, "student-regular-2", is_priority_user=False)
    
    # Priority user registers on full popular event -> should jump to front of waitlist
    service.register(event.id, "student-priority-1", is_priority_user=True)
    
    # Check waitlist order
    regs = service.repository.list_registrations(event.id)
    waitlisted = [r for r in regs if r.status == RegistrationStatus.WAITLISTED]
    
    assert len(waitlisted) == 2
    assert waitlisted[0].user_id == "student-priority-1"
    assert waitlisted[1].user_id == "student-regular-2"


def test_priority_user_fifo_among_priority_users(service):
    event = service.create_event("Popular Event 2", 1, "owner-1", is_popular=True)
    service.register(event.id, "student-regular-1")
    
    # Multiple priority users register when full
    service.register(event.id, "student-priority-1", is_priority_user=True)
    service.register(event.id, "student-priority-2", is_priority_user=True)
    
    regs = service.repository.list_registrations(event.id)
    waitlisted = [r for r in regs if r.status == RegistrationStatus.WAITLISTED]
    
    assert len(waitlisted) == 2
    # First priority user should be at the absolute front, followed by second priority user
    assert waitlisted[0].user_id == "student-priority-1"
    assert waitlisted[1].user_id == "student-priority-2"


def test_priority_user_on_non_popular_event_appends_to_back(service):
    # Event is NOT popular
    event = service.create_event("Normal Event", 1, "owner-1", is_popular=False)
    service.register(event.id, "student-regular-1")
    service.register(event.id, "student-regular-2")
    
    # Priority user registers on full NON-POPULAR event -> standard FIFO (back of waitlist)
    service.register(event.id, "student-priority-1", is_priority_user=True)
    
    regs = service.repository.list_registrations(event.id)
    waitlisted = [r for r in regs if r.status == RegistrationStatus.WAITLISTED]
    
    assert len(waitlisted) == 2
    assert waitlisted[0].user_id == "student-regular-2"
    assert waitlisted[1].user_id == "student-priority-1"


def test_cancellation_promotes_front_waitlisted_priority_user(service):
    event = service.create_event("Popular Event 3", 1, "owner-1", is_popular=True)
    service.register(event.id, "student-active-1")
    service.register(event.id, "student-regular-1", is_priority_user=False)
    service.register(event.id, "student-priority-1", is_priority_user=True)
    
    # Cancel active registration
    service.cancel(event.id, "student-active-1")
    
    # student-priority-1 was at the front of the waitlist and should be promoted to ACTIVE
    regs = service.repository.list_registrations(event.id)
    
    priority_reg = next(r for r in regs if r.user_id == "student-priority-1")
    regular_reg = next(r for r in regs if r.user_id == "student-regular-1")
    
    assert priority_reg.status == RegistrationStatus.ACTIVE
    assert regular_reg.status == RegistrationStatus.WAITLISTED

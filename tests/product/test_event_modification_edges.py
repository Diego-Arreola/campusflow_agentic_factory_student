import pytest

from campusflow.errors import UnauthorizedError
from campusflow.repository import SQLiteCampusFlowRepository
from campusflow.service import CampusFlowService


@pytest.fixture
def service():
    return CampusFlowService(
        SQLiteCampusFlowRepository(),
        admin_ids={"admin1"},
    )


def test_service_update_event_case_insensitive_or_whitespace_handling(service):
    event = service.create_event("Event", 10, "alice")
    # Exact owner match works
    updated = service.update_event(event.id, "alice", "Alice Updated", 5)
    assert updated.title == "Alice Updated"

    # Whitespace in actor_id should be stripped/normalized
    updated2 = service.update_event(event.id, "  alice  ", "Alice Updated 2", 5)
    assert updated2.title == "Alice Updated 2"


def test_service_update_event_empty_admin_list(service):
    # Service without admins
    service_no_admin = CampusFlowService(SQLiteCampusFlowRepository())
    event = service_no_admin.create_event("Event", 10, "alice")
    
    # admin1 is not an admin here
    with pytest.raises(UnauthorizedError):
        service_no_admin.update_event(event.id, "admin1", "New Title", 5)

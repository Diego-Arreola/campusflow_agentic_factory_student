import pytest
from fastapi.testclient import TestClient

from campusflow.api import app
from campusflow.errors import (
    EventNotFoundError,
    InvalidEventError,
    UnauthorizedError,
)
from campusflow.repository import SQLiteCampusFlowRepository
from campusflow.service import CampusFlowService


@pytest.fixture
def service():
    return CampusFlowService(
        SQLiteCampusFlowRepository(),
        admin_ids={"admin_user", "super_admin"},
    )


def test_owner_can_modify_own_event(service):
    event = service.create_event("Original Title", 10, "owner-alice")
    updated = service.update_event(event.id, "owner-alice", "Updated Title", 20)
    assert updated.title == "Updated Title"
    assert updated.capacity == 20
    assert updated.owner_id == "owner-alice"


def test_admin_can_modify_any_event(service):
    event = service.create_event("Original Title", 10, "owner-alice")
    updated = service.update_event(
        event.id, "admin_user", "Admin Updated Title", 30
    )
    assert updated.title == "Admin Updated Title"
    assert updated.capacity == 30
    assert updated.owner_id == "owner-alice"


def test_normal_user_receives_unauthorized_error(service):
    event = service.create_event("Original Title", 10, "owner-alice")
    with pytest.raises(UnauthorizedError):
        service.update_event(event.id, "bob-mallory", "Hacked Title", 50)


def test_missing_or_blank_actor_id_unauthorized(service):
    event = service.create_event("Original Title", 10, "owner-alice")
    with pytest.raises(UnauthorizedError):
        service.update_event(event.id, None, "Hacked Title", 50)
    with pytest.raises(UnauthorizedError):
        service.update_event(event.id, "   ", "Hacked Title", 50)


def test_update_nonexistent_event_raises_not_found(service):
    with pytest.raises(EventNotFoundError):
        service.update_event(999, "owner-alice", "New Title", 10)


def test_update_with_invalid_attributes_raises_invalid_event(service):
    event = service.create_event("Original Title", 10, "owner-alice")
    with pytest.raises(InvalidEventError):
        service.update_event(event.id, "owner-alice", "", 10)
    with pytest.raises(InvalidEventError):
        service.update_event(event.id, "owner-alice", "Valid Title", 0)


def test_api_event_update_authorization_and_status_codes():
    client = TestClient(app)
    # Create event as alice
    res = client.post(
        "/events",
        json={"title": "API Event", "capacity": 5, "owner_id": "alice"},
    )
    assert res.status_code == 201
    event_id = res.json()["id"]

    # Bob tries to update (403)
    res_bob = client.patch(
        f"/events/{event_id}",
        json={"title": "Bob Hijack", "capacity": 10},
        headers={"X-User-Id": "bob"},
    )
    assert res_bob.status_code == 403

    # Alice updates own event (200)
    res_alice = client.patch(
        f"/events/{event_id}",
        json={"title": "Alice Updated", "capacity": 15},
        headers={"X-User-Id": "alice"},
    )
    assert res_alice.status_code == 200
    assert res_alice.json()["title"] == "Alice Updated"
    assert res_alice.json()["capacity"] == 15

    # Admin updates event (200) - app configured with admin_root and admin_super
    res_admin = client.patch(
        f"/events/{event_id}",
        json={"title": "Admin Updated", "capacity": 25},
        headers={"X-User-Id": "admin_root"},
    )
    assert res_admin.status_code == 200
    assert res_admin.json()["title"] == "Admin Updated"

    # Non-existent event (404)
    res_404 = client.patch(
        "/events/99999",
        json={"title": "Ghost", "capacity": 5},
        headers={"X-User-Id": "alice"},
    )
    assert res_404.status_code == 404

    # Invalid title or capacity (400)
    res_400 = client.patch(
        f"/events/{event_id}",
        json={"title": "", "capacity": 5},
        headers={"X-User-Id": "alice"},
    )
    assert res_400.status_code == 400

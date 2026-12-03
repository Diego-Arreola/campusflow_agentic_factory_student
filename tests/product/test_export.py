import csv
import io

import pytest
from fastapi.testclient import TestClient

from campusflow.api import app
from campusflow.errors import EventNotFoundError, UnauthorizedError
from campusflow.repository import SQLiteCampusFlowRepository
from campusflow.service import CampusFlowService


@pytest.fixture
def service():
    return CampusFlowService(SQLiteCampusFlowRepository(":memory:"))


@pytest.fixture
def client():
    return TestClient(app)


def test_export_registrations_success_and_order(service):
    event = service.create_event("CSV Event", 5, "organizer-99")
    service.register(event.id, "alice")
    service.register(event.id, "bob")

    csv_data = service.export_registrations(event.id, "organizer-99")
    lines = csv_data.splitlines()
    assert lines[0] == "event_id,user_id"
    assert lines[1] == f"{event.id},alice"
    assert lines[2] == f"{event.id},bob"


def test_export_registrations_zero_registrations(service):
    event = service.create_event("Empty Event", 5, "organizer-99")
    csv_data = service.export_registrations(event.id, "organizer-99")
    assert csv_data == "event_id,user_id\n"


def test_export_registrations_unknown_event(service):
    with pytest.raises(EventNotFoundError):
        service.export_registrations(9999, "organizer-99")


def test_export_registrations_unauthorized_cases(service):
    event = service.create_event("Private Event", 5, "organizer-99")

    # Missing/blank actor_id
    with pytest.raises(UnauthorizedError):
        service.export_registrations(event.id, None)
    with pytest.raises(UnauthorizedError):
        service.export_registrations(event.id, "   ")

    # Wrong owner_id
    with pytest.raises(UnauthorizedError):
        service.export_registrations(event.id, "intruder")


def test_export_registrations_csv_escaping_and_formula_injection(service):
    event = service.create_event("Injection Event", 10, "organizer-99")
    service.register(event.id, "=SUM(A1:A2)")
    service.register(event.id, "+cmd")
    service.register(event.id, "-malicious")
    service.register(event.id, "@mention")
    service.register(event.id, "\ttabbed")
    service.register(event.id, "\rreturned")
    service.register(event.id, "normal,user")
    service.register(event.id, 'user"with"quotes')
    service.register(event.id, "user\nnewline")

    csv_data = service.export_registrations(event.id, "organizer-99")

    reader = csv.reader(io.StringIO(csv_data))
    rows = list(reader)

    assert rows[0] == ["event_id", "user_id"]
    assert rows[1] == [str(event.id), "'=SUM(A1:A2)"]
    assert rows[2] == [str(event.id), "'+cmd"]
    assert rows[3] == [str(event.id), "'-malicious"]
    assert rows[4] == [str(event.id), "'@mention"]
    assert rows[5] == [str(event.id), "'\ttabbed"]
    assert rows[6] == [str(event.id), "'\rreturned"]
    assert rows[7] == [str(event.id), "normal,user"]
    assert rows[8] == [str(event.id), 'user"with"quotes']
    assert rows[9] == [str(event.id), "user\nnewline"]


def test_api_export_endpoint(client):
    # Setup test event and registration via service or API
    event_res = client.post(
        "/events",
        json={"title": "API Export", "capacity": 5, "owner_id": "org-1"},
    ).json()
    event_id = event_res["id"]
    client.post(
        f"/events/{event_id}/registrations",
        json={"user_id": "user-a"},
    )

    # Success export with header
    res = client.get(
        f"/events/{event_id}/registrations/export",
        headers={"X-User-Id": "org-1"},
    )
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert "event_id,user_id" in res.text
    assert "user-a" in res.text

    # 404 for unknown event
    res_404 = client.get(
        "/events/99999/registrations/export",
        headers={"X-User-Id": "org-1"},
    )
    assert res_404.status_code == 404

    # 403 for unauthorized / missing header
    res_403_missing = client.get(
        f"/events/{event_id}/registrations/export",
    )
    assert res_403_missing.status_code == 403

    res_403_wrong = client.get(
        f"/events/{event_id}/registrations/export",
        headers={"X-User-Id": "intruder"},
    )
    assert res_403_wrong.status_code == 403


def test_export_registrations_whitespace_owner_matching(service):
    event = service.create_event("Whitespace Owner", 5, "org-123")
    service.register(event.id, "user-1")

    csv_data = service.export_registrations(event.id, "org-123")
    assert "user-1" in csv_data

    # Whitespace-padded owner ID should be normalized/accepted
    csv_data_padded = service.export_registrations(
        event.id, "  org-123  "
    )
    assert "user-1" in csv_data_padded

from __future__ import annotations

import csv
import io

from .errors import (
    CapacityReachedError,
    EventNotFoundError,
    InvalidEventError,
    RegistrationNotFoundError,
    UnauthorizedError,
)
from .repository import SQLiteCampusFlowRepository


class CampusFlowService:
    def __init__(self, repository: SQLiteCampusFlowRepository) -> None:
        self.repository = repository

    def create_event(self, title: str, capacity: int, owner_id: str):
        if not title.strip():
            raise InvalidEventError("title is required")
        if capacity <= 0:
            raise InvalidEventError("capacity must be greater than zero")
        if not owner_id.strip():
            raise InvalidEventError("owner_id is required")
        return self.repository.create_event(title.strip(), capacity, owner_id.strip())

    def list_events(self):
        return self.repository.list_events()

    def register(self, event_id: int, user_id: str):
        event = self.repository.get_event(event_id)
        if event is None:
            raise EventNotFoundError(f"event {event_id} not found")
        if self.repository.count_registrations(event_id) >= event.capacity:
            raise CapacityReachedError(f"event {event_id} is full")
        # Deliberate gap for CR-003: no duplicate check yet.
        return self.repository.add_registration(event_id, user_id)

    def cancel(self, event_id: int, user_id: str) -> None:
        if self.repository.get_event(event_id) is None:
            raise EventNotFoundError(f"event {event_id} not found")
        if not self.repository.remove_registration(event_id, user_id):
            raise RegistrationNotFoundError(
                f"user {user_id!r} is not registered for event {event_id}"
            )

    def export_registrations(self, event_id: int, actor_id: str | None) -> str:
        event = self.repository.get_event(event_id)
        if event is None:
            raise EventNotFoundError(f"event {event_id} not found")

        if not actor_id or not actor_id.strip() or actor_id.strip() != event.owner_id:
            raise UnauthorizedError("Unauthorized exporter")

        registrations = self.repository.list_registrations(event_id)

        output = io.StringIO()
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(["event_id", "user_id"])

        for reg in registrations:
            uid_str = str(reg.user_id)
            if uid_str and uid_str[0] in ("=", "+", "-", "@", "\t", "\r"):
                uid_str = "'" + uid_str
            writer.writerow([reg.event_id, uid_str])

        return output.getvalue()

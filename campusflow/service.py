from __future__ import annotations

from .errors import (
    CapacityReachedError,
    EventNotFoundError,
    InvalidEventError,
    RegistrationNotFoundError,
    UnauthorizedError,
)
from .repository import SQLiteCampusFlowRepository


class CampusFlowService:
    def __init__(
        self,
        repository: SQLiteCampusFlowRepository,
        admin_ids: set[str] | None = None,
    ) -> None:
        self.repository = repository
        self.admin_ids = set(admin_ids) if admin_ids is not None else set()

    def create_event(self, title: str, capacity: int, owner_id: str):
        if not title.strip():
            raise InvalidEventError("title is required")
        if capacity <= 0:
            raise InvalidEventError("capacity must be greater than zero")
        if not owner_id.strip():
            raise InvalidEventError("owner_id is required")
        return self.repository.create_event(title.strip(), capacity, owner_id.strip())

    def update_event(
        self,
        event_id: int,
        actor_id: str | None,
        title: str,
        capacity: int,
    ):
        event = self.repository.get_event(event_id)
        if event is None:
            raise EventNotFoundError(f"event {event_id} not found")

        normalized_actor = (
            actor_id.strip()
            if actor_id is not None and isinstance(actor_id, str)
            else None
        )
        is_owner = (
            normalized_actor is not None
            and normalized_actor == event.owner_id
        )
        is_admin = (
            normalized_actor is not None
            and normalized_actor in self.admin_ids
        )

        if not is_owner and not is_admin:
            raise UnauthorizedError(
                "unauthorized: only event owner or administrator can modify event"
            )

        if not title.strip():
            raise InvalidEventError("title is required")
        if capacity <= 0:
            raise InvalidEventError("capacity must be greater than zero")

        return self.repository.update_event(event_id, title.strip(), capacity)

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

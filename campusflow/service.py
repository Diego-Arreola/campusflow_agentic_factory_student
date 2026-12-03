from .domain import RegistrationStatus
from .errors import (
    EventNotFoundError,
    InvalidEventError,
    RegistrationNotFoundError,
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

        active_count = self.repository.count_registrations(
            event_id, status=RegistrationStatus.ACTIVE
        )
        if active_count < event.capacity:
            return self.repository.add_registration(
                event_id, user_id, RegistrationStatus.ACTIVE
            )
        else:
            return self.repository.add_registration(
                event_id, user_id, RegistrationStatus.WAITLISTED
            )

    def cancel(self, event_id: int, user_id: str) -> None:
        if self.repository.get_event(event_id) is None:
            raise EventNotFoundError(f"event {event_id} not found")

        # Check if the user was actually registered
        if not self.repository.has_registration(event_id, user_id):
            raise RegistrationNotFoundError(
                f"user {user_id!r} is not registered for event {event_id}"
            )

        self.repository.remove_registration(event_id, user_id)

        # Promote if there is someone on the waitlist
        next_in_line = self.repository.get_oldest_waitlisted(event_id)
        if next_in_line:
            self.repository.promote_waitlisted(event_id, next_in_line.user_id)

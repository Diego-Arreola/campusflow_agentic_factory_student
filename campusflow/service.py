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

    def create_event(
        self, title: str, capacity: int, owner_id: str, is_popular: bool = False
    ):
        if not title.strip():
            raise InvalidEventError("title is required")
        if capacity <= 0:
            raise InvalidEventError("capacity must be greater than zero")
        if not owner_id.strip():
            raise InvalidEventError("owner_id is required")
        return self.repository.create_event(
            title.strip(), capacity, owner_id.strip(), is_popular
        )

    def list_events(self):
        return self.repository.list_events()

    def register(self, event_id: int, user_id: str, is_priority_user: bool = False):
        event = self.repository.get_event(event_id)
        if event is None:
            raise EventNotFoundError(f"event {event_id} not found")

        active_count = self.repository.count_registrations(
            event_id, status=RegistrationStatus.ACTIVE
        )
        if active_count < event.capacity:
            return self.repository.add_registration(
                event_id, user_id, RegistrationStatus.ACTIVE, is_priority=is_priority_user
            )
        else:
            at_front = bool(event.is_popular and is_priority_user)
            return self.repository.add_registration(
                event_id,
                user_id,
                RegistrationStatus.WAITLISTED,
                at_front_of_waitlist=at_front,
                is_priority=is_priority_user,
            )

    def cancel(self, event_id: int, user_id: str) -> None:
        if self.repository.get_event(event_id) is None:
            raise EventNotFoundError(f"event {event_id} not found")

        if not self.repository.has_registration(event_id, user_id):
            raise RegistrationNotFoundError(
                f"user {user_id!r} is not registered for event {event_id}"
            )

        self.repository.remove_registration(event_id, user_id)

        next_in_line = self.repository.get_oldest_waitlisted(event_id)
        if next_in_line:
            self.repository.promote_waitlisted(event_id, next_in_line.user_id)

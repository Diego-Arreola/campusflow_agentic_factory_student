from dataclasses import dataclass
from enum import Enum


class RegistrationStatus(Enum):
    ACTIVE = "ACTIVE"
    WAITLISTED = "WAITLISTED"


@dataclass(frozen=True)
class Event:
    id: int
    title: str
    capacity: int
    owner_id: str
    is_popular: bool = False


@dataclass(frozen=True)
class Registration:
    event_id: int
    user_id: str
    status: RegistrationStatus = RegistrationStatus.ACTIVE

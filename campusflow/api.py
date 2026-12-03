from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from .errors import (
    CampusFlowError,
    CapacityReachedError,
    EventNotFoundError,
    RegistrationNotFoundError,
    UnauthorizedError,
)
from .repository import SQLiteCampusFlowRepository
from .service import CampusFlowService

app = FastAPI(title="CampusFlow", version="0.1.0")
repo = SQLiteCampusFlowRepository("campusflow.db")
service = CampusFlowService(repo, admin_ids={"admin_root", "admin_super"})


class EventCreate(BaseModel):
    title: str
    capacity: int = Field(gt=0)
    owner_id: str


class EventUpdate(BaseModel):
    title: str
    capacity: int = Field(gt=0)


class RegistrationCreate(BaseModel):
    user_id: str


@app.get("/events")
def list_events():
    return service.list_events()


@app.post("/events", status_code=201)
def create_event(payload: EventCreate):
    return service.create_event(payload.title, payload.capacity, payload.owner_id)


@app.patch("/events/{event_id}")
def update_event(
    event_id: int,
    payload: EventUpdate,
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
):
    try:
        return service.update_event(event_id, x_user_id, payload.title, payload.capacity)
    except UnauthorizedError as exc:
        raise HTTPException(403, str(exc)) from exc
    except EventNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except CampusFlowError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/events/{event_id}/registrations", status_code=201)
def register(event_id: int, payload: RegistrationCreate):
    try:
        return service.register(event_id, payload.user_id)
    except EventNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except CapacityReachedError as exc:
        raise HTTPException(409, str(exc)) from exc
    except CampusFlowError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/events/{event_id}/registrations/{user_id}", status_code=204)
def cancel(event_id: int, user_id: str):
    try:
        service.cancel(event_id, user_id)
    except (EventNotFoundError, RegistrationNotFoundError) as exc:
        raise HTTPException(404, str(exc)) from exc

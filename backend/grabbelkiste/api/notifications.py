"""Where to send messages, and about what."""

import secrets
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy.orm import Session

from grabbelkiste.db import get_db
from grabbelkiste.models import Option
from grabbelkiste.notify import OPTION, BadTarget, Notifier, check_target, describe, settings

router = APIRouter(prefix="/settings/notifications", tags=["notifications"])

Event = Literal["inbox", "problem", "task"]


class TargetOut(BaseModel):
    """The address is never handed out again, since it contains passwords."""

    id: str
    service: str
    address: str


class NotificationSettings(BaseModel):
    targets: list[TargetOut]
    events: list[Event]


class TargetCreate(BaseModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    language: Literal["de", "en"] = "de"


class EventsUpdate(BaseModel):
    events: list[Event]
    language: Literal["de", "en"] = "de"


def _save(db: Session, **changes) -> None:
    db.merge(Option(key=OPTION, value=settings(db) | changes))
    db.commit()


def get_notifier(request: Request) -> Notifier:
    return request.app.state.notifier


@router.get("")
def get_settings(db: Session = Depends(get_db)) -> NotificationSettings:
    found = settings(db)
    targets = []
    for target in found["targets"]:
        service, address = describe(target["url"])
        targets.append(TargetOut(id=target["id"], service=service, address=address))
    return NotificationSettings(targets=targets, events=found["events"])


@router.put("", status_code=204)
def set_events(body: EventsUpdate, db: Session = Depends(get_db)) -> None:
    _save(db, events=sorted(set(body.events)), language=body.language)


@router.post("/targets", status_code=204)
def add_target(body: TargetCreate, db: Session = Depends(get_db)) -> None:
    try:
        check_target(body.url)
    except BadTarget:
        raise HTTPException(422, "notify_address") from None
    target = {"id": secrets.token_hex(8), "url": body.url}
    _save(db, targets=[*settings(db)["targets"], target], language=body.language)


@router.delete("/targets/{target_id}", status_code=204)
def remove_target(
    target_id: str, db: Session = Depends(get_db), notifier: Notifier = Depends(get_notifier)
) -> None:
    notifier.failed = False  # it may have been this one
    _save(db, targets=[t for t in settings(db)["targets"] if t["id"] != target_id])


@router.post("/targets/{target_id}/test", status_code=204)
def test_target(
    target_id: str,
    db: Session = Depends(get_db),
    notifier: Notifier = Depends(get_notifier),
) -> None:
    url = next((t["url"] for t in settings(db)["targets"] if t["id"] == target_id), None)
    if url is None:
        raise HTTPException(404, "notify_target_not_found")
    if not notifier.test(url):
        raise HTTPException(502, "notify_failed")
    notifier.failed = False

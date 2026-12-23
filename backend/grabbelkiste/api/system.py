"""How the app is doing, and the key for other programs."""

import secrets
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from grabbelkiste import backup, health
from grabbelkiste.backup import folder_of
from grabbelkiste.db import get_db
from grabbelkiste.library import library_lock, refresh
from grabbelkiste.models import Option, RootFolder
from grabbelkiste.security import hash_token

router = APIRouter(prefix="/system", tags=["system"])

API_KEY = "api_key"


class Problem(BaseModel):
    code: str
    subject: str


class SystemStatus(BaseModel):
    version: str
    problems: list[Problem]
    api_key: bool


class ApiKey(BaseModel):
    key: str


def find_all(db: Session, app: FastAPI) -> list[health.Problem]:
    """Also what the parts of the app report that run by themselves."""
    config_dir = app.state.settings.config_dir
    problems = []
    if app.state.backups.failed:
        problems.append(health.Problem("backup_failed", str(folder_of(config_dir / "_"))))
    if app.state.notifier.failed:
        problems.append(health.Problem("notify_failed", ""))
    return problems + health.find_problems(db, config_dir)


@router.get("")
def get_status(request: Request, db: Session = Depends(get_db)) -> SystemStatus:
    return SystemStatus(
        version=request.app.version,
        problems=[Problem(code=p.code, subject=p.subject) for p in find_all(db, request.app)],
        api_key=db.get(Option, API_KEY) is not None,
    )


@router.post("/api-key")
def create_key(db: Session = Depends(get_db)) -> ApiKey:
    """Make a new key; the old one stops working. It is only shown this once."""
    key = secrets.token_hex(32)
    db.merge(Option(key=API_KEY, value={"hash": hash_token(key)}))
    db.commit()
    return ApiKey(key=key)


@router.delete("/api-key", status_code=204)
def delete_key(db: Session = Depends(get_db)) -> None:
    if option := db.get(Option, API_KEY):
        db.delete(option)
        db.commit()


class BackupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    kind: Literal["daily", "manual", "update", "restore"] | None
    created_at: datetime
    size: int


def _database(request: Request) -> Path:
    return request.app.state.settings.database


def _backup_file(name: str, database: Path = Depends(_database)) -> Path:
    # Only what the list shows, so no path can lead elsewhere.
    if name not in {b.name for b in backup.list_backups(database)}:
        raise HTTPException(404, "backup_not_found")
    return folder_of(database) / name


@router.get("/backups")
def list_backups(database: Path = Depends(_database)) -> list[BackupOut]:
    return [BackupOut.model_validate(b) for b in backup.list_backups(database)]


@router.post("/backups", status_code=204)
def create_backup(database: Path = Depends(_database)) -> None:
    try:
        backup.create_backup(database, "manual")
    except OSError:
        raise HTTPException(500, "backup_failed") from None


@router.get("/backups/{name}")
def download_backup(path: Path = Depends(_backup_file)) -> FileResponse:
    return FileResponse(
        path,
        filename=path.name,
        media_type="application/zip",
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/backups/{name}", status_code=204)
def delete_backup(path: Path = Depends(_backup_file)) -> None:
    path.unlink(missing_ok=True)


@router.post("/backups/{name}/restore", status_code=204)
def restore_backup(
    request: Request,
    path: Path = Depends(_backup_file),
    db: Session = Depends(get_db),
) -> None:
    """Go back to a backup, then scan, since the files may have changed in the meantime."""
    db.rollback()  # do not hold on to the old state
    state = request.app.state
    with library_lock:
        with state.tasks.paused() as idle:
            if not idle:
                raise HTTPException(409, "tasks_active")
            try:
                backup.restore(state.settings.database, path.name, state.settings.covers_dir)
            except backup.BadBackup as error:
                raise HTTPException(422, str(error)) from None
            except OSError:
                raise HTTPException(500, "backup_failed") from None
        refresh(db)
        db.commit()
    for folder in db.scalars(select(RootFolder)).all():
        state.tasks.enqueue("scan", {"root_folder_id": folder.id}, folder.path)

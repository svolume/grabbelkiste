import os
import shutil
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grabbelkiste.api.tasks import enqueue_scan, get_runner
from grabbelkiste.db import get_db
from grabbelkiste.files import is_writable
from grabbelkiste.library import library_lock, refresh, remove_empty
from grabbelkiste.models import Platform, RootFolder, Unit
from grabbelkiste.tasks import TaskRunner

router = APIRouter(tags=["root folders"])


class RootFolderCreate(BaseModel):
    path: str
    platform_id: int | None = None


class RootFolderOut(BaseModel):
    id: int
    path: str
    platform_id: int | None
    accessible: bool
    writable: bool
    free_bytes: int | None
    total_bytes: int | None
    last_scanned_at: datetime | None
    unit_count: int
    inbox: str | None
    inbox_sort: bool
    inbox_mode: str


class DirectoryListing(BaseModel):
    path: str
    parent: str | None
    directories: list[str]


def _is_readable(path: Path) -> bool:
    return path.is_dir() and os.access(path, os.R_OK | os.X_OK)


def _out(folder: RootFolder, unit_count: int = 0) -> RootFolderOut:
    path = Path(folder.path)
    usage = None
    accessible = False
    try:
        accessible = _is_readable(path)
        if accessible:
            usage = shutil.disk_usage(path)
    except OSError:  # e.g. a network share that went away
        accessible = False
    return RootFolderOut(
        id=folder.id,
        path=folder.path,
        platform_id=folder.platform_id,
        accessible=accessible,
        writable=accessible and is_writable(path),
        free_bytes=usage.free if usage else None,
        total_bytes=usage.total if usage else None,
        last_scanned_at=folder.last_scanned_at,
        unit_count=unit_count,
        inbox=folder.inbox,
        inbox_sort=folder.inbox_sort,
        inbox_mode=folder.inbox_mode,
    )


def _resolve_directory(raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute() or "\0" in raw:
        raise HTTPException(422, "path_not_absolute")
    try:
        path = path.resolve()
        if not path.is_dir():
            raise HTTPException(422, "path_not_found")
        if not _is_readable(path):
            raise HTTPException(422, "path_not_readable")
    except (OSError, RuntimeError):
        raise HTTPException(422, "path_not_readable") from None
    return path


@router.get("/root-folders")
def list_root_folders(db: Session = Depends(get_db)) -> list[RootFolderOut]:
    counts = dict(
        db.execute(select(Unit.root_folder_id, func.count()).group_by(Unit.root_folder_id)).all()
    )
    folders = db.scalars(select(RootFolder).order_by(RootFolder.path))
    return [_out(folder, counts.get(folder.id, 0)) for folder in folders]


@router.post("/root-folders", status_code=201)
def create_root_folder(
    body: RootFolderCreate,
    db: Session = Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> RootFolderOut:
    """Add the folder and scan it right away."""
    path = _resolve_directory(body.path)
    if body.platform_id is not None and db.get(Platform, body.platform_id) is None:
        raise HTTPException(404, "platform_not_found")
    for existing in db.scalars(select(RootFolder.path)):
        other = Path(existing)
        # Nested root folders would list the same files twice.
        if path.is_relative_to(other) or other.is_relative_to(path):
            raise HTTPException(409, "path_overlaps")
    folder = RootFolder(path=str(path), platform_id=body.platform_id)
    db.add(folder)
    db.commit()
    enqueue_scan(runner, folder)
    return _out(folder)


@router.delete("/root-folders/{folder_id}", status_code=204)
def delete_root_folder(folder_id: int, db: Session = Depends(get_db)) -> None:
    """Forget the folder and what was imported from it. Files on disk are never touched."""
    with library_lock:
        folder = db.get(RootFolder, folder_id)
        if folder is None:
            raise HTTPException(404, "root_folder_not_found")
        db.delete(folder)
        db.flush()
        remove_empty(db)
        refresh(db)
        db.commit()


@router.get("/filesystem")
def browse(path: str = "/") -> DirectoryListing:
    """List subdirectories, for the folder picker."""
    directory = _resolve_directory(path)
    names = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                try:
                    if entry.is_dir() and not entry.name.startswith("."):
                        names.append(entry.name)
                except OSError:
                    continue
    except OSError:
        raise HTTPException(422, "path_not_readable") from None
    return DirectoryListing(
        path=str(directory),
        parent=None if directory == directory.parent else str(directory.parent),
        directories=sorted(names, key=str.lower),
    )

"""Folders where new files arrive, and sorting in what was imported from there."""

import os
import posixpath
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grabbelkiste.api.files import _check_idle, _draft
from grabbelkiste.api.tasks import TaskOut, get_runner
from grabbelkiste.db import get_db
from grabbelkiste.files import below, in_inbox, is_writable
from grabbelkiste.inbox import InboxState
from grabbelkiste.library import library_lock
from grabbelkiste.models import KeptFile, RootFolder, Unit
from grabbelkiste.scanner.scan import SKIPPED_FOLDERS
from grabbelkiste.tasks import TaskRunner
from grabbelkiste.transfer import can_link

router = APIRouter(tags=["inbox"])


class InboxSettings(BaseModel):
    # Relative to the root folder. None: no inbox.
    path: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None
    sort: bool = False  # right after importing, without a preview
    # With "link" and "copy" the files stay in the inbox too, for a torrent client for example.
    mode: Literal["move", "link", "copy"] = "move"


class InboxOut(BaseModel):
    root_folder_id: int
    path: str
    accessible: bool
    writable: bool
    sort: bool
    mode: str
    kept: int  # files that stay although they are sorted in
    waiting: list[str]  # still being copied
    pending: int  # in the import list
    unsorted: int  # in the library, but still in the inbox


def _clean_path(raw: str) -> str:
    parts = [part for part in raw.split("/") if part]
    bad = any(p in (".", "..") or p.startswith(".") or p.lower() in SKIPPED_FOLDERS for p in parts)
    if not parts or bad or "\0" in raw or "\\" in raw:
        raise HTTPException(422, "inbox_path")
    return "/".join(parts)


@router.put("/root-folders/{folder_id}/inbox", status_code=204)
def set_inbox(
    folder_id: int, body: InboxSettings, request: Request, db: Session = Depends(get_db)
) -> None:
    """Choose the inbox of a root folder. Creates it if it does not exist."""
    with library_lock:
        folder = db.get(RootFolder, folder_id)
        if folder is None:
            raise HTTPException(404, "root_folder_not_found")
        if body.path is None:
            folder.inbox, folder.inbox_sort, folder.inbox_mode = None, False, "move"
        else:
            root, path = Path(folder.path), _clean_path(body.path)
            if body.sort and not is_writable(root):
                raise HTTPException(409, "root_not_writable")
            _prepare(root, path)
            if path != folder.inbox:
                used = select(func.count(Unit.id)).where(
                    Unit.root_folder_id == folder_id,
                    Unit.release_id.is_not(None),
                    in_inbox(path),
                )
                if db.scalar(used):
                    raise HTTPException(409, "inbox_in_use")
            changed = (path, body.mode) != (folder.inbox, folder.inbox_mode)
            if changed and body.mode == "link" and is_writable(root) and not can_link(root, path):
                raise HTTPException(409, "no_hard_links")
            if changed and (draft := _draft(db)):
                db.delete(draft)  # it shows what would have been done before
            folder.inbox, folder.inbox_sort, folder.inbox_mode = path, body.sort, body.mode
        db.commit()
    request.app.state.inbox_timer.wake()


def _prepare(root: Path, path: str) -> None:
    target = root / path
    try:
        if not target.exists():
            if not is_writable(root):
                raise HTTPException(409, "inbox_not_there")
            target.mkdir(parents=True)
        # A link could lead to another disk, where a rename is no longer enough.
        if target.resolve() != root.resolve() / path or not target.is_dir():
            raise HTTPException(422, "inbox_path")
        if not os.access(target, os.R_OK | os.X_OK):
            raise HTTPException(422, "path_not_readable")
    except OSError:
        raise HTTPException(422, "inbox_path") from None


@router.get("/inbox")
def list_inboxes(request: Request, db: Session = Depends(get_db)) -> list[InboxOut]:
    states = request.app.state.inbox.states
    result = []
    folders = select(RootFolder).where(RootFolder.inbox.is_not(None)).order_by(RootFolder.path)
    for folder in db.scalars(folders):
        state = states.get(folder.id, InboxState())
        here = select(func.count(Unit.id)).where(
            Unit.root_folder_id == folder.id, Unit.missing.is_(False), in_inbox(folder.inbox)
        )
        result.append(
            InboxOut(
                root_folder_id=folder.id,
                path=posixpath.join(folder.path, folder.inbox),
                accessible=state.accessible,
                writable=is_writable(Path(folder.path)),
                sort=folder.inbox_sort,
                mode=folder.inbox_mode,
                kept=db.scalar(
                    select(func.count(KeptFile.id)).where(
                        KeptFile.root_folder_id == folder.id, below(KeptFile.path, folder.inbox)
                    )
                ),
                waiting=state.waiting,
                pending=db.scalar(
                    here.where(Unit.release_id.is_(None), Unit.ignored.is_(False))
                ),
                unsorted=db.scalar(here.where(Unit.release_id.is_not(None))),
            )
        )  # fmt: skip
    return result


@router.post("/inbox/sort", status_code=202)
def plan_sorting(
    db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)
) -> TaskOut:
    """Draft where the imported files in the inboxes go. The draft is applied as usual."""
    _check_idle(db)
    return runner.enqueue("plan", {"inbox": True}, "")

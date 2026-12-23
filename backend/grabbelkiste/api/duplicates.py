"""Units with the same content, and which of them to keep."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from grabbelkiste.api.files import _check_idle, _check_writable
from grabbelkiste.api.tasks import TaskOut, get_runner
from grabbelkiste.db import get_db
from grabbelkiste.duplicates import count_open, find, folders_of
from grabbelkiste.files import start, trash_operation
from grabbelkiste.library import library_lock
from grabbelkiste.tasks import TaskRunner

router = APIRouter(prefix="/duplicates", tags=["duplicates"])


class CopyOut(BaseModel):
    unit_id: int
    root_folder: str
    path: str
    game_title: str
    platform_id: int | None
    role: str
    in_library: bool


class GroupOut(BaseModel):
    key: str
    size: int
    differs: bool  # filed as different things, so not chosen unless asked for
    copies: list[CopyOut]  # the one to keep comes first


class FolderOut(BaseModel):
    root_folder_id: int
    path: str
    count: int


class DuplicatesOut(BaseModel):
    open: int  # files not compared yet
    total: int
    differing: int
    size: int  # freed by removing all but one copy, without the differing groups
    folders: list[FolderOut]
    items: list[GroupOut]


class Prefer(BaseModel):
    root_folder_id: int
    path: str


class TrashRequest(BaseModel):
    prefer: Prefer | None = None
    keep: dict[str, int] = {}  # group -> the copy to keep, where not the suggested one
    without: list[str] = []
    also: list[str] = []  # differing groups to include
    only: list[str] | None = None


@router.get("")
def list_duplicates(
    db: Session = Depends(get_db),
    prefer_root: int | None = None,
    prefer_path: str = "",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> DuplicatesOut:
    groups = find(db, None if prefer_root is None else (prefer_root, prefer_path))
    groups.sort(key=lambda g: g.differs)  # stable: the clear cases first, largest first
    same = [g for g in groups if not g.differs]
    return DuplicatesOut(
        open=count_open(db),
        total=len(groups),
        differing=len(groups) - len(same),
        size=sum(g.size * (len(g.copies) - 1) for g in same),
        folders=[
            FolderOut(root_folder_id=root_id, path=path, count=count)
            for root_id, path, count in folders_of(groups)
        ],
        items=[
            GroupOut(
                key=g.key,
                size=g.size,
                differs=g.differs,
                copies=[
                    CopyOut(
                        unit_id=c.unit.id,
                        root_folder=c.folder,
                        path=c.unit.path,
                        game_title=c.unit.game_title,
                        platform_id=c.unit.platform_id,
                        role=c.unit.role,
                        in_library=c.unit.release_id is not None,
                    )
                    for c in g.copies
                ],
            )
            for g in groups[offset : offset + limit]
        ],
    )


@router.post("/search", status_code=202)
def search(db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)) -> TaskOut:
    _check_idle(db)
    return runner.enqueue("duplicates", {}, "")


@router.post("/trash", status_code=202)
def trash_copies(
    body: TrashRequest, db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)
) -> None:
    """Move all copies but one of each group to the trash."""
    with library_lock:
        _check_idle(db)
        prefer = (body.prefer.root_folder_id, body.prefer.path) if body.prefer else None
        without, also = set(body.without), set(body.also)
        twins: dict[int, int] = {}
        units = []
        for group in find(db, prefer):
            if group.key in without or (body.only is not None and group.key not in body.only):
                continue
            if group.differs and group.key not in also:
                continue
            ids = [copy.unit.id for copy in group.copies]
            keep = body.keep.get(group.key, ids[0])
            if keep not in ids:
                raise HTTPException(409, "duplicates_changed")
            for copy in group.copies:
                if copy.unit.id != keep:
                    units.append(copy.unit)
                    twins[copy.unit.id] = keep
        if not units:
            raise HTTPException(422, "nothing_selected")
        _check_writable(db, {unit.root_folder_id for unit in units})
        start(db, runner, trash_operation(db, units, twins))

"""Rename and move files, the trash, and the record of what was done."""

from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import Text, func, select
from sqlalchemy.orm import Session

from grabbelkiste.api.tasks import TaskOut, get_runner
from grabbelkiste.api.units import Selection, _select
from grabbelkiste.db import get_db
from grabbelkiste.files import (
    is_writable,
    reverse_operation,
    running,
    start,
    trash_operation,
    trashed,
)
from grabbelkiste.library import library_lock
from grabbelkiste.models import Move, Operation, Option, RootFolder, Unit
from grabbelkiste.organize import (
    DEFAULTS,
    FIELDS,
    GROUPS,
    OPTION,
    ORDERS,
    BadTemplate,
    check_template,
    example,
    naming,
)
from grabbelkiste.tasks import TaskRunner

router = APIRouter(tags=["files"])

Group = Literal["pc", "console", "disc", "retro"]
TemplateText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]


class Template(BaseModel):
    folder: TemplateText
    file: TemplateText


class Naming(BaseModel):
    fields: list[str]
    orders: dict[Literal["game", "platform"], dict[Group, str]]
    defaults: dict[Group, Template]
    templates: dict[Group, Template]
    examples: dict[Group, str]


class Example(BaseModel):
    group: Group
    template: Template


class ExampleOut(BaseModel):
    example: str | None
    error: str | None  # an error code, so that typing does not raise alarms


class MoveOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    size: int
    root_folder_id: int
    files: list[list[str]]
    companions: list[list[str]]
    mode: str  # move, link or copy
    state: str
    problem: str | None


class OperationOut(BaseModel):
    id: int
    kind: str
    state: str
    created_at: datetime
    finished_at: datetime | None
    counts: dict[str, int]  # moves by state
    size: int


class Draft(BaseModel):
    operation: OperationOut | None
    total: int
    items: list[MoveOut]


class Apply(BaseModel):
    """`only` or everything planned except `without`."""

    without: list[int] = []
    only: list[int] | None = None


class TrashItem(MoveOut):
    operation_id: int
    trashed_at: datetime | None


class TrashPage(BaseModel):
    total: int
    size: int
    items: list[TrashItem]


class TrashSelection(BaseModel):
    ids: list[int] | None = None  # None: all of it


def _naming_out(db: Session) -> Naming:
    templates = naming(db)
    return Naming(
        fields=list(FIELDS),
        orders=ORDERS,
        defaults=DEFAULTS,
        templates=templates,
        examples={g: example(g, templates[g]["folder"], templates[g]["file"]) for g in GROUPS},
    )


@router.get("/settings/naming")
def get_naming(db: Session = Depends(get_db)) -> Naming:
    return _naming_out(db)


@router.put("/settings/naming")
def set_naming(body: dict[Group, Template], db: Session = Depends(get_db)) -> Naming:
    for template in body.values():
        try:
            check_template(template.folder, template.file)
        except BadTemplate as error:
            raise HTTPException(422, str(error)) from None
    stored = naming(db) | {group: t.model_dump() for group, t in body.items()}
    changed = {group: value for group, value in stored.items() if value != DEFAULTS[group]}
    if stored != naming(db) and (draft := _draft(db)):
        db.delete(draft)  # it shows the old names
    db.merge(Option(key=OPTION, value=changed))
    db.commit()
    return _naming_out(db)


@router.post("/settings/naming/example")
def show_example(body: Example) -> ExampleOut:
    try:
        check_template(body.template.folder, body.template.file)
    except BadTemplate as error:
        return ExampleOut(example=None, error=str(error))
    return ExampleOut(
        example=example(body.group, body.template.folder, body.template.file), error=None
    )


# --- operations ---


def _operations_out(db: Session, operations: list[Operation]) -> list[OperationOut]:
    ids = [operation.id for operation in operations]
    counts: dict[int, dict[str, int]] = {i: {} for i in ids}
    sizes = dict.fromkeys(ids, 0)
    rows = db.execute(
        select(Move.operation_id, Move.state, func.count(), func.sum(Move.size))
        .where(Move.operation_id.in_(ids))
        .group_by(Move.operation_id, Move.state)
    )
    for operation_id, state, count, size in rows:
        counts[operation_id][state] = count
        sizes[operation_id] += size
    return [
        OperationOut(
            id=o.id,
            kind=o.kind,
            state=o.state,
            created_at=o.created_at,
            finished_at=o.finished_at,
            counts=counts[o.id],
            size=sizes[o.id],
        )
        for o in operations
    ]


def _draft(db: Session) -> Operation | None:
    return db.scalar(
        select(Operation)
        .where(Operation.kind == "organize", Operation.state == "draft")
        .order_by(Operation.id.desc())
        .limit(1)
    )


def _moves_query(operation_id: int, state: str | None, search: str):
    query = select(Move).where(Move.operation_id == operation_id)
    if state:
        query = query.where(Move.state == state)
    if text := search.strip():
        paths = Move.files.cast(Text)
        query = query.where(
            Move.title.icontains(text, autoescape=True) | paths.icontains(text, autoescape=True)
        )
    return query


def _page(db: Session, query, offset: int, limit: int) -> tuple[int, list[Move]]:
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    ordered = query.order_by(Move.title, Move.id).offset(offset).limit(limit)
    return total, list(db.scalars(ordered))


def _check_writable(db: Session, root_ids: set[int]) -> None:
    for path in db.scalars(select(RootFolder.path).where(RootFolder.id.in_(root_ids))):
        if not is_writable(Path(path)):
            raise HTTPException(409, "root_not_writable")


def _check_idle(db: Session) -> None:
    if running(db):
        raise HTTPException(409, "files_busy")


@router.post("/organize/plan", status_code=202)
def make_plan(db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)) -> TaskOut:
    _check_idle(db)
    return runner.enqueue("plan", {}, "")


@router.get("/organize/draft")
def get_draft(
    db: Session = Depends(get_db),
    state: Literal["planned", "blocked"] = "planned",
    search: str = "",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Draft:
    operation = _draft(db)
    if operation is None:
        return Draft(operation=None, total=0, items=[])
    total, moves = _page(db, _moves_query(operation.id, state, search), offset, limit)
    [out] = _operations_out(db, [operation])
    return Draft(operation=out, total=total, items=moves)


@router.post("/organize/{operation_id}/apply", status_code=202)
def apply_draft(
    operation_id: int,
    body: Apply,
    db: Session = Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> None:
    with library_lock:
        _check_idle(db)
        operation = _draft(db)
        if operation is None or operation.id != operation_id:
            raise HTTPException(409, "draft_outdated")
        without = set(body.without)
        planned = [
            move
            for move in operation.moves
            if move.state == "planned"
            and move.id not in without
            and (body.only is None or move.id in body.only)
        ]
        if not planned:
            raise HTTPException(422, "nothing_selected")
        _check_writable(db, {move.root_folder_id for move in planned})
        chosen = {move.id for move in planned}
        for move in operation.moves:
            if move.id not in chosen:
                db.delete(move)  # the record is about what was done
        start(db, runner, operation)


@router.get("/operations")
def list_operations(db: Session = Depends(get_db)) -> list[OperationOut]:
    operations = db.scalars(
        select(Operation).where(Operation.state != "draft").order_by(Operation.id.desc()).limit(100)
    ).all()
    return _operations_out(db, operations)


@router.get("/operations/{operation_id}/moves")
def list_moves(
    operation_id: int,
    db: Session = Depends(get_db),
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Draft:
    operation = db.get(Operation, operation_id)
    if operation is None:
        raise HTTPException(404, "operation_not_found")
    total, moves = _page(db, _moves_query(operation.id, None, ""), offset, limit)
    [out] = _operations_out(db, [operation])
    return Draft(operation=out, total=total, items=moves)


@router.post("/operations/{operation_id}/undo", status_code=202)
def undo(
    operation_id: int, db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)
) -> None:
    with library_lock:
        _check_idle(db)
        operation = db.get(Operation, operation_id)
        if operation is None or operation.kind != "organize":
            raise HTTPException(404, "operation_not_found")
        moves = [move for move in operation.moves if move.state == "done"]
        if not moves:
            raise HTTPException(409, "nothing_to_undo")
        _check_writable(db, {move.root_folder_id for move in moves})
        start(db, runner, reverse_operation(db, "undo", moves))


# --- trash ---


@router.get("/trash")
def list_trash(
    db: Session = Depends(get_db),
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> TrashPage:
    total, size = db.execute(
        trashed().with_only_columns(func.count(Move.id), func.coalesce(func.sum(Move.size), 0))
    ).one()
    rows = db.execute(
        trashed()
        .add_columns(Operation.created_at)
        .order_by(Move.operation_id.desc(), Move.title, Move.id)
        .offset(offset)
        .limit(limit)
    ).all()
    items = [
        TrashItem(
            **MoveOut.model_validate(move).model_dump(),
            operation_id=move.operation_id,
            trashed_at=created,
        )
        for move, created in rows
    ]
    return TrashPage(total=total, size=size, items=items)


@router.post("/trash", status_code=202)
def move_to_trash(
    selection: Selection,
    db: Session = Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> None:
    """Files from the import list, or files in the library that a newer version replaced."""
    with library_lock:
        _check_idle(db)
        if selection.filter:
            units = _select(db, selection, selection.filter.state)
        else:
            units = list(db.scalars(select(Unit).where(Unit.id.in_(selection.ids))))
        units = [u for u in units if not u.missing and (u.release_id is None or u.outdated)]
        if not units:
            raise HTTPException(422, "nothing_selected")
        _check_writable(db, {unit.root_folder_id for unit in units})
        start(db, runner, trash_operation(db, units))


@router.post("/trash/restore", status_code=202)
def restore(
    body: TrashSelection, db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)
) -> None:
    with library_lock:
        _check_idle(db)
        moves = [m for m in db.scalars(trashed()) if body.ids is None or m.id in body.ids]
        if not moves:
            raise HTTPException(422, "nothing_selected")
        _check_writable(db, {move.root_folder_id for move in moves})
        start(db, runner, reverse_operation(db, "restore", moves))


@router.post("/trash/empty", status_code=202)
def empty(
    body: TrashSelection, db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)
) -> TaskOut:
    """Delete for good."""
    _check_idle(db)
    latest = db.scalar(trashed().with_only_columns(func.max(Move.id)))
    if latest is None:
        raise HTTPException(422, "nothing_selected")
    return runner.enqueue("empty_trash", {"ids": body.ids, "up_to": latest}, "")

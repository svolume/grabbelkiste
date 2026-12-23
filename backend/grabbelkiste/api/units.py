from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from pydantic import model_validator as validate_model
from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.orm import Session

from grabbelkiste.api.tasks import get_runner
from grabbelkiste.covers import covers_waiting
from grabbelkiste.db import get_db
from grabbelkiste.library import (
    ROLE_ORDER,
    import_units,
    library_lock,
    refresh,
    release_status,
    title_key,
    unassign_units,
)
from grabbelkiste.metadata import look_up_new
from grabbelkiste.models import Game, Platform, Release, RootFolder, Unit
from grabbelkiste.tasks import TaskRunner

router = APIRouter(prefix="/units", tags=["units"])

State = Literal["pending", "imported", "ignored"]


class UnitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    root_folder_id: int
    path: str
    kind: str
    platform_id: int | None
    title: str
    game_title: str
    role: str
    extra_kind: str | None
    version: str | None
    from_version: str | None
    year: int | None
    regions: list[str]
    languages: list[str]
    edition: str | None
    external_id: str | None
    tags: list[str]
    issues: list[str]
    review: list[str]
    ignored: bool
    missing: bool
    outdated: bool
    keep: bool
    chain_position: int | None
    release_id: int | None
    file_count: int
    size: int
    dump: str | None  # how it compares to the DAT files


class ListedUnit(UnitOut):
    in_library: bool  # the library already has a game with this title
    on_wishlist: bool  # and it is wanted for this very platform


class FileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    path: str
    size: int


class UnitDetail(UnitOut):
    files: list[FileOut]
    dump_names: list[str]


class UnitPage(BaseModel):
    total: int
    ready: int  # how many of them can be imported without a look
    items: list[ListedUnit]


class UnitFilter(BaseModel):
    state: State = "pending"
    search: str = ""
    platform: int | Literal["none"] | None = None
    root_folder_id: int | None = None
    needs_review: bool = False
    inbox: bool = False
    outdated: bool = False


class Selection(BaseModel):
    """Either single units, or everything a filter matches."""

    ids: list[int] | None = Field(default=None, max_length=5000)
    filter: UnitFilter | None = None

    @validate_model(mode="after")
    def _exactly_one(self) -> "Selection":
        if (self.ids is None) == (self.filter is None):
            raise ValueError("give either ids or filter")
        return self


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(v.strip() for v in values if v.strip()))


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class VersionChanges(BaseModel):
    """Only the fields that are sent are changed."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["base", "update", "patch", "dlc", "extra"] = "base"
    # What sort of extra; only for role "extra".
    extra_kind: Literal["manual", "soundtrack", "artbook", "wallpaper", "video", "other"] = "other"
    version: ShortText | None = None
    from_version: ShortText | None = None


class UnitChanges(VersionChanges):
    game_title: Text = ""
    platform_id: int = 0
    year: Annotated[int, Field(ge=1950, le=2100)] | None = None
    regions: Annotated[list[ShortText], AfterValidator(_unique)] = []
    languages: Annotated[list[ShortText], AfterValidator(_unique)] = []
    edition: ShortText | None = None


class ImportedChanges(VersionChanges):
    """What can still be corrected once a unit is in the library."""

    keep: bool = False


class EditRequest(BaseModel):
    selection: Selection
    changes: UnitChanges


class ImportRequest(BaseModel):
    selection: Selection
    only_ready: bool = False


class ImportResult(BaseModel):
    imported: int
    skipped: dict[str, int]
    unsorted: int = 0  # of those, how many lie in an inbox
    sorting: bool = False  # and are being sorted in now


class IgnoreRequest(BaseModel):
    selection: Selection
    ignored: bool


class Changed(BaseModel):
    count: int


_READY = and_(func.json_array_length(Unit.review) == 0, func.json_array_length(Unit.issues) == 0)
_STATES = {
    "pending": and_(Unit.release_id.is_(None), Unit.ignored.is_(False)),
    "imported": Unit.release_id.is_not(None),
    "ignored": and_(Unit.release_id.is_(None), Unit.ignored.is_(True)),
}


def _apply_filter(query: Select, wanted: UnitFilter) -> Select:
    query = query.where(_STATES[wanted.state])
    if text := wanted.search.strip():
        columns = (Unit.game_title, Unit.title, Unit.path)
        query = query.where(or_(*(c.icontains(text, autoescape=True) for c in columns)))
    if wanted.platform is not None:
        query = query.where(
            Unit.platform_id.is_(None)
            if wanted.platform == "none"
            else Unit.platform_id == wanted.platform
        )
    if wanted.root_folder_id is not None:
        query = query.where(Unit.root_folder_id == wanted.root_folder_id)
    if wanted.inbox:
        prefix = RootFolder.inbox + "/"
        here = select(RootFolder.id).where(
            RootFolder.id == Unit.root_folder_id,
            RootFolder.inbox.is_not(None),
            func.substr(Unit.path, 1, func.length(prefix)) == prefix,
        )
        query = query.where(here.exists())
    if wanted.needs_review:
        query = query.where(~_READY)
    if wanted.outdated:
        query = query.where(Unit.outdated.is_(True))
    return query


def _select(db: Session, selection: Selection, state: State) -> list[Unit]:
    """Load the selected units, leaving out those that are not in `state` (any more)."""
    query = select(Unit).where(_STATES[state])
    if selection.filter:
        query = _apply_filter(query, selection.filter.model_copy(update={"state": state}))
    else:
        query = query.where(Unit.id.in_(selection.ids))
    return list(db.scalars(query))


@router.get("")
def list_units(
    wanted: Annotated[UnitFilter, Depends()],
    db: Session = Depends(get_db),
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> UnitPage:
    total = db.scalar(_apply_filter(select(func.count(Unit.id)), wanted))
    ready = db.scalar(_apply_filter(select(func.count(Unit.id)), wanted).where(_READY))
    # What belongs to one game stands together, the game itself first.
    order = (Unit.title_key, Unit.platform_id, case(ROLE_ORDER, value=Unit.role), Unit.path)
    page = _apply_filter(select(Unit), wanted).order_by(*order, Unit.id)
    units = db.scalars(page.offset(offset).limit(limit)).all()
    keys = {u.title_key for u in units}
    known = set(db.scalars(select(Game.title_key).where(Game.title_key.in_(keys))))
    open_wishes = (
        select(Game.title_key, Release.platform_id)
        .join(Release.game)
        .where(Game.title_key.in_(keys), release_status() == "wanted")
    )
    wishes = {tuple(row) for row in db.execute(open_wishes)}
    items = [
        ListedUnit(
            **UnitOut.model_validate(u).model_dump(),
            in_library=u.title_key in known,
            on_wishlist=(u.title_key, u.platform_id) in wishes,
        )
        for u in units
    ]
    return UnitPage(total=total, ready=ready, items=items)


@router.get("/{unit_id}")
def get_unit(unit_id: int, db: Session = Depends(get_db)) -> UnitDetail:
    unit = db.get(Unit, unit_id)
    if unit is None:
        raise HTTPException(404, "unit_not_found")
    return unit


def _with_kind(unit: Unit, changes: dict[str, Any]) -> dict[str, Any]:
    """Only extras have a kind. One that becomes an extra is "other" until told."""
    if changes.get("role", unit.role) != "extra":
        return {k: v for k, v in changes.items() if k != "extra_kind"} | (
            {"extra_kind": None} if unit.extra_kind is not None or "role" in changes else {}
        )
    if "extra_kind" not in changes and unit.extra_kind is None:
        return changes | {"extra_kind": "other"}
    return changes


@router.patch("/{unit_id}", status_code=204)
def update_imported(unit_id: int, body: ImportedChanges, db: Session = Depends(get_db)) -> None:
    changes = body.model_dump(exclude_unset=True)
    with library_lock:
        unit = db.get(Unit, unit_id)
        if unit is None or unit.release_id is None:
            raise HTTPException(404, "unit_not_found")
        changes = _with_kind(unit, changes)
        for field, value in changes.items():
            setattr(unit, field, value)
        changes.pop("keep", None)
        unit.overrides = unit.overrides | changes
        refresh(db)
        db.commit()


@router.post("/edit")
def edit_units(body: EditRequest, db: Session = Depends(get_db)) -> Changed:
    """Correct what was recognised. Giving several units the same title groups them."""
    changes = body.changes.model_dump(exclude_unset=True)
    with library_lock:
        if "platform_id" in changes and db.get(Platform, changes["platform_id"]) is None:
            raise HTTPException(404, "platform_not_found")
        units = _select(db, body.selection, "pending")
        for unit in units:
            own = _with_kind(unit, changes)
            unit.overrides = unit.overrides | own
            for field, value in own.items():
                setattr(unit, field, value)
            if "game_title" in changes:
                unit.title_key = title_key(changes["game_title"])
        db.flush()
        refresh(db)
        db.commit()
    return Changed(count=len(units))


@router.post("/import")
def import_selected(
    body: ImportRequest,
    db: Session = Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> ImportResult:
    with library_lock:
        units = _select(db, body.selection, "pending")
        if body.only_ready:
            units = [u for u in units if not u.review and not u.issues]
        imported, skipped = import_units(db, units)
        refresh(db)
        db.commit()
        folders = {f.id: f for f in db.scalars(select(RootFolder))}
        arrived = [
            folders[u.root_folder_id]
            for u in units
            if u.release_id is not None
            and (inbox := folders[u.root_folder_id].inbox)
            and u.path.startswith(inbox + "/")
        ]
    if roots := sorted({folder.id for folder in arrived if folder.inbox_sort}):
        runner.enqueue("plan", {"inbox": True, "apply": True, "roots": roots}, "")
    if covers_waiting(db):
        runner.enqueue("covers", {}, "")
    look_up_new(runner, db)
    return ImportResult(
        imported=imported, skipped=dict(skipped), unsorted=len(arrived), sorting=bool(roots)
    )


@router.post("/ignore")
def ignore_units(body: IgnoreRequest, db: Session = Depends(get_db)) -> Changed:
    with library_lock:
        units = _select(db, body.selection, "pending" if body.ignored else "ignored")
        for unit in units:
            unit.ignored = body.ignored
        db.flush()
        refresh(db)
        db.commit()
    return Changed(count=len(units))


@router.post("/unassign")
def unassign(selection: Selection, db: Session = Depends(get_db)) -> Changed:
    """Undo an import: back to the import list. Files stay as they are."""
    with library_lock:
        units = _select(db, selection, "imported")
        unassign_units(db, units)
        db.commit()
    return Changed(count=len(units))

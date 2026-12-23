"""Files compared with the known good dumps of No-Intro and Redump."""

import tempfile
from collections import Counter, defaultdict
from collections.abc import AsyncIterator
from datetime import datetime
from typing import IO, Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grabbelkiste.api.files import _check_idle
from grabbelkiste.api.tasks import TaskOut, get_runner
from grabbelkiste.dats import MAX_BYTES, BadDat, add_file
from grabbelkiste.db import get_db
from grabbelkiste.library import library_lock, release_status
from grabbelkiste.models import Dat, DatGame, Game, Platform, Release, RootFolder, Unit
from grabbelkiste.tasks import TaskRunner
from grabbelkiste.verify import covered_platforms, is_misnamed, judge_platforms, titles

router = APIRouter(tags=["verify"])

Dump = Literal["good", "bad", "partial", "unknown", "damaged", "unsupported"]


class DatOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    version: str | None
    platform_id: int | None
    imported_at: datetime
    games: int


class AddedOut(BaseModel):
    added: list[str]
    skipped: int  # in a pack, for platforms the collection has nothing for
    without_platform: int


class DatChange(BaseModel):
    platform_id: int


class PlatformSummary(BaseModel):
    platform_id: int
    counts: dict[str, int]  # by Dump, plus "open" for those not checked yet
    misnamed: int
    titles: int  # games known for the platform
    present: int  # and how many of them are there


class UnitOut(BaseModel):
    id: int
    root_folder: str
    path: str
    game_title: str
    role: str
    dump: Dump
    dump_names: list[str]
    misnamed: bool


class UnitPage(BaseModel):
    total: int
    items: list[UnitOut]


class TitleOut(BaseModel):
    title: str
    regions: list[str]
    dumps: list[str]
    wanted: bool


class TitlePage(BaseModel):
    total: int
    regions: list[str]  # that occur among all missing ones, for the filter
    items: list[TitleOut]


async def _upload(request: Request) -> AsyncIterator[IO[bytes]]:
    with tempfile.TemporaryFile() as file:
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_BYTES:
                raise HTTPException(413, "dat_too_large")
            file.write(chunk)
        file.seek(0)
        yield file


def _get(db: Session, dat_id: int) -> Dat:
    dat = db.get(Dat, dat_id)
    if dat is None:
        raise HTTPException(404, "dat_not_found")
    return dat


@router.get("/dats")
def list_dats(db: Session = Depends(get_db)) -> list[DatOut]:
    counts = dict(
        db.execute(select(DatGame.dat_id, func.count(DatGame.id)).group_by(DatGame.dat_id)).all()
    )
    return [
        DatOut(
            id=d.id, name=d.name, version=d.version, platform_id=d.platform_id,
            imported_at=d.imported_at, games=counts.get(d.id, 0),
        )
        for d in db.scalars(select(Dat).order_by(Dat.name))
    ]  # fmt: skip


@router.post("/dats", status_code=201)
def add_dat(
    name: Annotated[str, Query(max_length=512)] = "",
    file: IO[bytes] = Depends(_upload),
    db: Session = Depends(get_db),
) -> AddedOut:
    """Add a DAT file, or a ZIP archive with some. `name` is the file's name."""
    with library_lock:
        _check_idle(db)
        present = set(db.scalars(select(Unit.platform_id).where(Unit.missing.is_(False))))
        try:
            result = add_file(db, file, name, present - {None})
        except BadDat as error:
            raise HTTPException(422, str(error)) from error
        judge_platforms(db, {d.platform_id for d in result.dats if d.platform_id})
        db.commit()
    return AddedOut(
        added=[d.name for d in result.dats],
        skipped=len(result.skipped),
        without_platform=sum(d.platform_id is None for d in result.dats),
    )


@router.patch("/dats/{dat_id}", status_code=204)
def change_dat(dat_id: int, body: DatChange, db: Session = Depends(get_db)) -> None:
    with library_lock:
        dat = _get(db, dat_id)
        if db.get(Platform, body.platform_id) is None:
            raise HTTPException(404, "platform_not_found")
        before, dat.platform_id = dat.platform_id, body.platform_id
        db.flush()
        judge_platforms(db, {before, body.platform_id} - {None})
        db.commit()


@router.delete("/dats/{dat_id}", status_code=204)
def delete_dat(dat_id: int, db: Session = Depends(get_db)) -> None:
    with library_lock:
        dat = _get(db, dat_id)
        platform_id = dat.platform_id
        db.delete(dat)
        db.flush()
        if platform_id:
            judge_platforms(db, [platform_id])
        db.commit()


@router.post("/verify", status_code=202)
def start(db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)) -> TaskOut:
    _check_idle(db)
    return runner.enqueue("verify", {}, "")


def _checked(db: Session, platform_ids: set[int]) -> list[Unit]:
    return list(
        db.scalars(
            select(Unit)
            .where(
                Unit.platform_id.in_(platform_ids),
                Unit.missing.is_(False),
                Unit.ignored.is_(False),
            )
            .order_by(Unit.title_key, Unit.path, Unit.id)
        )
    )


@router.get("/verify")
def summary(db: Session = Depends(get_db)) -> list[PlatformSummary]:
    platform_ids = covered_platforms(db)
    counts: dict[int, Counter] = defaultdict(Counter)
    misnamed: Counter[int] = Counter()
    for unit in _checked(db, platform_ids):
        counts[unit.platform_id][unit.dump or "open"] += 1
        misnamed[unit.platform_id] += is_misnamed(unit)
    result = []
    names = select(Platform.id).where(Platform.id.in_(platform_ids)).order_by(Platform.name)
    for platform_id in db.scalars(names):
        known, here = titles(db, platform_id)
        result.append(
            PlatformSummary(
                platform_id=platform_id,
                counts=dict(counts[platform_id]),
                misnamed=misnamed[platform_id],
                titles=len(known),
                present=len(here),
            )
        )
    return result


@router.get("/verify/units")
def list_units(
    platform: int,
    dump: Dump | Literal["misnamed"],
    db: Session = Depends(get_db),
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> UnitPage:
    units = [
        u
        for u in _checked(db, {platform})
        if (is_misnamed(u) if dump == "misnamed" else u.dump == dump)
    ]
    roots = dict(db.execute(select(RootFolder.id, RootFolder.path)).all())
    return UnitPage(
        total=len(units),
        items=[
            UnitOut(
                id=u.id, root_folder=roots[u.root_folder_id], path=u.path,
                game_title=u.game_title, role=u.role, dump=u.dump, dump_names=u.dump_names,
                misnamed=is_misnamed(u),
            )
            for u in units[offset : offset + limit]
        ],
    )  # fmt: skip


@router.get("/verify/missing")
def list_missing(
    platform: int,
    region: str = "",
    search: str = "",
    db: Session = Depends(get_db),
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> TitlePage:
    """Games in the DAT files that the collection has in no version."""
    known, here = titles(db, platform)
    missing = [t for t in known if t.key not in here]
    regions = sorted({r for t in missing for r in t.regions})
    text = search.strip().casefold()
    found = [
        t
        for t in missing
        if (not region or region in t.regions)
        and (not text or any(text in name.casefold() for name in (t.title, *t.dumps)))
    ]
    wishes = select(Game.title_key).join(Release.game).where(
        Release.platform_id == platform, release_status() == "wanted"
    )  # fmt: skip
    wanted = set(db.scalars(wishes))
    return TitlePage(
        total=len(found),
        regions=regions,
        items=[
            TitleOut(title=t.title, regions=t.regions, dumps=t.dumps, wanted=t.key in wanted)
            for t in found[offset : offset + limit]
        ],
    )

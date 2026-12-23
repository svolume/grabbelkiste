from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import String, exists, func, literal_column, or_, select, union
from sqlalchemy.orm import Session, selectinload

from grabbelkiste.api.tasks import get_runner
from grabbelkiste.api.units import UnitOut
from grabbelkiste.covers import FILE_NAME, MAX_BYTES, BadImage, store_cover
from grabbelkiste.db import get_db
from grabbelkiste.library import (
    add_wish,
    delete_game,
    find_game,
    library_lock,
    merge_games,
    refresh,
    release_status,
    remove_empty,
    rename_game,
    title_key,
    title_taken,
)
from grabbelkiste.metadata import look_up_new
from grabbelkiste.models import Game, Platform, Release, Unit
from grabbelkiste.tasks import TaskRunner
from grabbelkiste.thegamesdb import page_url
from grabbelkiste.versions import default_rule

router = APIRouter(tags=["games"])

Status = Literal["available", "incomplete", "wanted"]
VersionRule = Literal["latest", "chain"]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
Year = Annotated[int, Field(ge=1950, le=2100)]


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(v.strip() for v in values if v.strip()))


Names = Annotated[list[Annotated[str, Field(max_length=512)]], AfterValidator(_unique)]


class ReleaseSummary(BaseModel):
    platform_id: int
    status: Status


class GameListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    year: int | None
    cover: str | None
    releases: list[ReleaseSummary]


class GamePage(BaseModel):
    total: int
    items: list[GameListItem]


class ReleaseOut(BaseModel):
    id: int
    platform_id: int
    regions: list[str]
    edition: str | None
    wanted: bool
    status: Status
    version_rule: VersionRule | None  # as chosen; None decides by the files
    automatic_rule: VersionRule  # what the files would decide
    version: str | None
    gaps: list[str]
    units: list[UnitOut]


class GameDetail(BaseModel):
    id: int
    title: str
    year: int | None
    cover: str | None
    description: str | None
    genres: list[str]
    alt_titles: list[str]
    collections: list[str]
    match: str | None
    igdb_name: str | None
    igdb_url: str | None
    tgdb_name: str | None
    tgdb_url: str | None
    releases: list[ReleaseOut]


class GameFilter(BaseModel):
    search: str = ""
    platform: int | None = None
    status: Status | None = None
    genre: str | None = None
    region: str | None = None
    language: str | None = None
    collection: str | None = None
    outdated: bool = False


class Facets(BaseModel):
    collections: list[str]
    genres: list[str]
    regions: list[str]
    languages: list[str]


class GameCreate(BaseModel):
    title: Title
    year: Year | None = None
    platform_ids: Annotated[list[int], Field(min_length=1, max_length=100)]


class GameUpdate(BaseModel):
    """Only the fields that are sent are changed."""

    model_config = ConfigDict(extra="forbid")

    title: Title = ""
    year: Year | None = None
    description: Annotated[str, Field(max_length=20000)] | None = None
    genres: Names = []
    alt_titles: Names = []


class Created(BaseModel):
    id: int
    added: int  # wishes that were new


class Merge(BaseModel):
    target_id: int


class ReleaseUpdate(BaseModel):
    version_rule: VersionRule | None


class WishCreate(BaseModel):
    platform_id: int


class WishOut(BaseModel):
    release_id: int
    game_id: int
    title: str
    year: int | None
    cover: str | None
    platform_id: int
    created_at: datetime


class WishPage(BaseModel):
    total: int
    items: list[WishOut]


def _get(db: Session, game_id: int) -> Game:
    game = db.get(Game, game_id)
    if game is None:
        raise HTTPException(404, "game_not_found")
    return game


def _title_exists(db: Session, title: str) -> bool:
    return db.scalar(select(exists().where(Game.title_key == title_key(title))))


def _check_platform(db: Session, platform_id: int) -> None:
    if db.get(Platform, platform_id) is None:
        raise HTTPException(404, "platform_not_found")


def _matches_title(text: str):
    """Match the title as typed, its normalized form ("pebble", "3" for "III"), or another name."""
    other = func.json_each(Game.alt_titles).table_valued("value").alias("other")
    names = select(other.c.value).where(
        func.lower(other.c.value, type_=String).contains(text.lower(), autoescape=True)
    )
    return or_(
        Game.title.icontains(text, autoescape=True),
        Game.title_key.contains(title_key(text), autoescape=True),
        exists(names),
    )


def _contains(column, value: str):
    each = func.json_each(column).table_valued("value")
    return exists(select(each.c.value).where(each.c.value == value))


def _filtered(query, wanted: GameFilter):
    if text := wanted.search.strip():
        query = query.where(_matches_title(text))
    if wanted.genre:
        query = query.where(_contains(Game.genres, wanted.genre))
    if wanted.collection:
        query = query.where(_contains(Game.collections, wanted.collection))
    # One and the same release has to meet all of these.
    conditions = []
    if wanted.platform is not None:
        conditions.append(Release.platform_id == wanted.platform)
    if wanted.status:
        conditions.append(release_status() == wanted.status)
    if wanted.region:
        conditions.append(_contains(Release.regions, wanted.region))
    if wanted.language:
        units = select(Unit.id).where(
            Unit.release_id == Release.id, _contains(Unit.languages, wanted.language)
        )
        conditions.append(exists(units.correlate(Release)))
    if wanted.outdated:
        units = select(Unit.id).where(Unit.release_id == Release.id, Unit.outdated.is_(True))
        conditions.append(exists(units.correlate(Release)))
    if conditions:
        releases = select(Release.id).where(Release.game_id == Game.id, *conditions)
        query = query.where(exists(releases.correlate(Game)))
    return query


@router.get("/games")
def list_games(
    wanted: Annotated[GameFilter, Depends()],
    sort: Literal["title", "year", "added"] = "title",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
    db: Session = Depends(get_db),
) -> GamePage:
    total = db.scalar(_filtered(select(func.count(Game.id)), wanted))
    order = {
        "title": [Game.title_key],
        "year": [Game.year.desc().nulls_last(), Game.title_key],
        "added": [Game.created_at.desc()],
    }[sort]
    page = _filtered(select(Game), wanted).order_by(*order, Game.id).offset(offset).limit(limit)
    games = db.scalars(page).all()
    releases: dict[int, list[ReleaseSummary]] = {game.id: [] for game in games}
    rows = select(Release.game_id, Release.platform_id, release_status()).join(Platform)
    for game_id, platform_id, status in db.execute(
        rows.where(Release.game_id.in_(releases)).order_by(Platform.name, Release.id)
    ):
        releases[game_id].append(ReleaseSummary(platform_id=platform_id, status=status))
    return GamePage(
        total=total,
        items=[
            GameListItem(
                id=g.id, title=g.title, year=g.year, cover=g.cover, releases=releases[g.id]
            )
            for g in games
        ],
    )


@router.get("/games/facets")
def facets(db: Session = Depends(get_db)) -> Facets:
    """The values that occur in the library, for the filter menus."""

    def values(column, *where) -> list[str]:
        each = func.json_each(column).table_valued("value")
        query = select(each.c.value).select_from(column.class_).join(each, literal_column("1=1"))
        return sorted(db.scalars(query.where(*where).distinct()), key=str.lower)

    return Facets(
        collections=values(Game.collections),
        genres=values(Game.genres),
        regions=values(Release.regions),
        languages=values(Unit.languages, Unit.release_id.is_not(None)),
    )


@router.get("/games/titles")
def suggest_titles(search: str = "", db: Session = Depends(get_db)) -> list[str]:
    """Titles in the library and in the import list, to file something under an existing one."""
    if not search.strip():
        return []
    key = title_key(search)
    titles = union(
        select(Game.title.label("title")).where(Game.title_key.contains(key, autoescape=True)),
        select(Unit.game_title.label("title")).where(
            Unit.title_key.contains(key, autoescape=True),
            Unit.role == "base",
            Unit.release_id.is_(None),
            Unit.ignored.is_(False),
        ),
    ).subquery()
    query = select(titles.c.title).order_by(func.length(titles.c.title), titles.c.title).limit(10)
    return list(db.scalars(query))


@router.get("/games/{game_id}")
def get_game(game_id: int, db: Session = Depends(get_db)) -> GameDetail:
    game = _get(db, game_id)
    rows = db.execute(
        select(Release, release_status())
        .join(Platform)
        .where(Release.game_id == game_id)
        .options(selectinload(Release.units))
        .order_by(Platform.name, Release.id)
    )
    order = {"base": 0, "update": 1, "patch": 2, "dlc": 3, "extra": 4}
    return GameDetail(
        id=game.id,
        title=game.title,
        year=game.year,
        cover=game.cover,
        description=game.description,
        genres=game.genres,
        alt_titles=game.alt_titles,
        collections=game.collections,
        match=game.match,
        igdb_name=game.igdb_name,
        igdb_url=game.igdb_url,
        tgdb_name=game.tgdb_name,
        tgdb_url=page_url(game.tgdb_id) if game.tgdb_id else None,
        releases=[
            ReleaseOut(
                id=release.id,
                platform_id=release.platform_id,
                regions=release.regions,
                edition=release.edition,
                wanted=release.wanted,
                status=status,
                version_rule=release.version_rule,
                automatic_rule=default_rule(u.role for u in release.units),
                version=release.version,
                gaps=release.gaps,
                units=sorted(
                    release.units,
                    key=lambda u: (u.outdated, order[u.role], u.chain_position or 0, u.path),
                ),
            )
            for release, status in rows
        ],
    )


@router.post("/games", status_code=201)
def create_game(
    body: GameCreate,
    db: Session = Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> Created:
    """Put a game on the wishlist for some platforms, adding it to the library if it is new."""
    with library_lock:
        for platform_id in body.platform_ids:
            _check_platform(db, platform_id)
        game = find_game(db, body.title, body.year)
        if game is None and body.year is None and _title_exists(db, body.title):
            raise HTTPException(409, "game_year_needed")
        if game is None:
            game = Game(title=body.title, title_key=title_key(body.title), year=body.year)
            db.add(game)
        game.year = game.year or body.year
        added = sum(add_wish(db, game, p) for p in dict.fromkeys(body.platform_ids))
        refresh(db)
        db.commit()
    look_up_new(runner, db)
    return Created(id=game.id, added=added)


@router.patch("/games/{game_id}", status_code=204)
def update_game(
    game_id: int,
    body: GameUpdate,
    db: Session = Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> None:
    changes = body.model_dump(exclude_unset=True)
    changed = set(changes)
    with library_lock:
        game = _get(db, game_id)
        title, year = changes.get("title", game.title), changes.get("year", game.year)
        if ("title" in changes or "year" in changes) and title_taken(db, game, title, year):
            raise HTTPException(409, "game_title_taken")
        game.locked_fields = sorted({*game.locked_fields, *changes})
        new_title = changes.pop("title", None)
        for field, value in changes.items():
            setattr(game, field, value or None if field == "description" else value)
        if new_title is not None:
            rename_game(db, game, new_title)
        if ("title" in changed or "year" in changed) and game.match in ("unsure", "none"):
            game.match, game.candidates = None, []  # worth another try
        refresh(db)
        db.commit()
    look_up_new(runner, db)


@router.delete("/games/{game_id}", status_code=204)
def remove_game(game_id: int, db: Session = Depends(get_db)) -> None:
    """Remove a game from the library. Its files stay, and go back to the import list."""
    with library_lock:
        delete_game(db, _get(db, game_id))
        db.commit()


@router.post("/games/{game_id}/merge", status_code=204)
def merge(game_id: int, body: Merge, db: Session = Depends(get_db)) -> None:
    """Move everything into another game and remove this one."""
    with library_lock:
        source, target = _get(db, game_id), _get(db, body.target_id)
        if source is target:
            raise HTTPException(422, "invalid_input")
        merge_games(db, source, target)
        refresh(db)
        db.commit()


def _covers(request: Request) -> Path:
    return request.app.state.settings.covers_dir


async def _body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "image_too_large")
    return bytes(data)


@router.put("/games/{game_id}/cover", status_code=204)
def upload_cover(
    game_id: int,
    data: bytes = Depends(_body),
    folder: Path = Depends(_covers),
    db: Session = Depends(get_db),
) -> None:
    """The picture itself is the request body (JPEG, PNG or WebP)."""
    _get(db, game_id)
    try:
        name = store_cover(folder, data)
    except BadImage:
        raise HTTPException(422, "image_invalid") from None
    _set_cover(db, game_id, name)


@router.delete("/games/{game_id}/cover", status_code=204)
def remove_cover(game_id: int, db: Session = Depends(get_db)) -> None:
    _set_cover(db, game_id, None)


def _set_cover(db: Session, game_id: int, name: str | None) -> None:
    with library_lock:
        db.expire_all()
        game = _get(db, game_id)
        game.cover = name
        game.locked_fields = sorted({*game.locked_fields, "cover"})
        db.commit()


@router.get("/covers/{name}")
def get_cover(name: str, folder: Path = Depends(_covers)) -> FileResponse:
    if not FILE_NAME.fullmatch(name) or not (folder / name).is_file():
        raise HTTPException(404, "not_found")
    # Named by content, so it never changes.
    headers = {"Cache-Control": "private, max-age=31536000, immutable"}
    return FileResponse(folder / name, headers=headers)


@router.get("/wishes")
def list_wishes(
    search: str = "",
    platform: int | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    db: Session = Depends(get_db),
) -> WishPage:
    """Wishes still open, which are the ones without files."""

    def apply(query):
        query = query.select_from(Release).join(Game).where(release_status() == "wanted")
        if text := search.strip():
            query = query.where(_matches_title(text))
        return query if platform is None else query.where(Release.platform_id == platform)

    columns = (
        Release.id.label("release_id"), Game.id.label("game_id"), Game.title, Game.year,
        Game.cover, Release.platform_id, Release.created_at,
    )  # fmt: skip
    rows = apply(select(*columns)).order_by(Game.title_key, Release.id).offset(offset).limit(limit)
    return WishPage(
        total=db.scalar(apply(select(func.count(Release.id)))),
        items=[WishOut(**row._mapping) for row in db.execute(rows)],
    )


@router.post("/games/{game_id}/wishes", status_code=204)
def create_wish(game_id: int, body: WishCreate, db: Session = Depends(get_db)) -> None:
    with library_lock:
        game = _get(db, game_id)
        _check_platform(db, body.platform_id)
        if not add_wish(db, game, body.platform_id):
            raise HTTPException(409, "release_exists")
        refresh(db)
        db.commit()


@router.delete("/wishes/{release_id}", status_code=204)
def remove_wish(release_id: int, db: Session = Depends(get_db)) -> None:
    with library_lock:
        release = db.get(Release, release_id)
        if release is None:
            raise HTTPException(404, "wish_not_found")
        release.wanted = False
        remove_empty(db)
        refresh(db)
        db.commit()


@router.patch("/releases/{release_id}", status_code=204)
def update_release(release_id: int, body: ReleaseUpdate, db: Session = Depends(get_db)) -> None:
    with library_lock:
        release = db.get(Release, release_id)
        if release is None:
            raise HTTPException(404, "release_not_found")
        release.version_rule = body.version_rule
        refresh(db)
        db.commit()

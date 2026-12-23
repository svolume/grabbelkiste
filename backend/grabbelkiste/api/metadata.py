from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from grabbelkiste import tgdb_match
from grabbelkiste.api.tasks import TaskOut, get_runner
from grabbelkiste.db import get_db
from grabbelkiste.igdb import Igdb, IgdbError
from grabbelkiste.library import library_lock, refresh
from grabbelkiste.metadata import (
    MAX_CANDIDATES,
    OPTION,
    PLATFORMS,
    Wanted,
    apply_entry,
    as_candidate,
    choose,
    detach,
    igdb_key,
    igdb_options,
    load_cover,
    look_up,
    look_up_new,
    rank,
    wants_cover,
)
from grabbelkiste.models import Game, Option, Release
from grabbelkiste.tasks import TaskRunner
from grabbelkiste.tgdb_match import tgdb_key, tgdb_options
from grabbelkiste.thegamesdb import TgdbError, TheGamesDb

router = APIRouter(tags=["metadata"])

Key = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class IgdbSettings(BaseModel):
    """The secret is never handed out again."""

    configured: bool
    client_id: str
    auto: bool


class IgdbSettingsUpdate(BaseModel):
    client_id: Key
    client_secret: Key | None = None  # None keeps the stored one
    auto: bool = True


class TgdbSettings(BaseModel):
    """The key is never handed out again."""

    configured: bool
    auto: bool
    allowance: int | None  # requests left this month, as last told


class TgdbSettingsUpdate(BaseModel):
    api_key: Key | None = None  # None keeps the stored one
    auto: bool = True


Source = Literal["igdb", "tgdb"]


class Candidate(BaseModel):
    id: int
    source: Source = "igdb"
    name: str
    year: int | None
    platforms: list[str]
    cover_url: str | None
    score: float


class IgdbTest(BaseModel):
    title: Key
    year: int | None = Field(None, ge=1950, le=2100)
    platform: str | None = Field(None, max_length=40)  # a platform slug


class IgdbTestResult(BaseModel):
    """What a lookup of this title would find, and which entry it would take."""

    candidates: list[Candidate]
    chosen: int | None


class MatchCounts(BaseModel):
    waiting: int
    matched: int
    unsure: int
    none: int
    off: int
    completed: int  # games with an entry of TheGamesDB
    to_complete: int  # games TheGamesDB has not been asked about yet, but could help


class OpenMatch(BaseModel):
    game_id: int
    title: str
    year: int | None
    cover: str | None
    platform_ids: list[int]
    candidates: list[Candidate]


class OpenMatches(BaseModel):
    total: int
    items: list[OpenMatch]


class LookupRequest(BaseModel):
    again: bool = False  # also the games without a clear result so far


class Choice(BaseModel):
    id: Annotated[int, Field(ge=1)]
    source: Source = "igdb"
    use_title: bool = False

    @model_validator(mode="before")
    @classmethod
    def _old_name(cls, values: Any) -> Any:
        """Before TheGamesDB, the number was called "igdb_id"."""
        if isinstance(values, dict) and "id" not in values and "igdb_id" in values:
            return {**values, "id": values["igdb_id"]}
        return values


def get_igdb(request: Request) -> Igdb:
    return request.app.state.igdb


def get_tgdb(request: Request) -> TheGamesDb:
    return request.app.state.tgdb


def _get_tgdb_key(db: Session = Depends(get_db)) -> str:
    key = tgdb_key(db)
    if key is None:
        raise HTTPException(409, "tgdb_not_configured")
    return key


def _get_key(db: Session = Depends(get_db)) -> tuple[str, str]:
    key = igdb_key(db)
    if key is None:
        raise HTTPException(409, "igdb_not_configured")
    return key


def _get(db: Session, game_id: int) -> Game:
    game = db.get(Game, game_id)
    if game is None:
        raise HTTPException(404, "game_not_found")
    return game


def _failed(error: IgdbError | TgdbError) -> HTTPException:
    code = str(error)
    if code in ("igdb_credentials", "tgdb_credentials"):
        return HTTPException(422, code)
    return HTTPException(429 if code == "tgdb_allowance" else 502, code)


def _candidate(stored: dict[str, Any]) -> Candidate:
    """Older lookups stored the number as "igdb_id"."""
    return Candidate(**({"id": stored.get("igdb_id")} | stored))


@router.get("/settings/igdb")
def get_settings(db: Session = Depends(get_db)) -> IgdbSettings:
    options = igdb_options(db)
    if options is None:
        return IgdbSettings(configured=False, client_id="", auto=True)
    return IgdbSettings(configured=True, client_id=options["client_id"], auto=options["auto"])


@router.put("/settings/igdb", status_code=204)
def save_settings(
    body: IgdbSettingsUpdate,
    db: Session = Depends(get_db),
    igdb: Igdb = Depends(get_igdb),
    runner: TaskRunner = Depends(get_runner),
) -> None:
    """Save the key, if Twitch accepts it."""
    old = igdb_options(db)
    secret = body.client_secret or (old["client_secret"] if old else None)
    if secret is None:
        raise HTTPException(422, "igdb_credentials")
    if old is None or (body.client_id, secret) != (old["client_id"], old["client_secret"]):
        try:
            igdb.login((body.client_id, secret))
        except IgdbError as error:
            raise _failed(error) from None
    value: dict[str, Any] = {
        "client_id": body.client_id, "client_secret": secret, "auto": body.auto,
    }  # fmt: skip
    db.merge(Option(key=OPTION, value=value))
    db.commit()
    look_up_new(runner, db)


@router.post("/settings/igdb/test")
def test_settings(
    body: IgdbTest,
    db: Session = Depends(get_db),
    igdb: Igdb = Depends(get_igdb),
) -> IgdbTestResult:
    """Log in afresh and look up one title, as the matching would. Nothing is stored."""
    key = _get_key(db)
    db.rollback()
    platforms = [PLATFORMS[body.platform]] if body.platform in PLATFORMS else []
    wanted = Wanted(body.title, body.year, platforms)
    try:
        igdb.login(key)
        ranked = look_up(igdb, key, wanted)
    except IgdbError as error:
        raise _failed(error) from None
    entry = choose(wanted, ranked)
    return IgdbTestResult(
        candidates=[
            Candidate(**as_candidate(igdb, score, e)) for score, e in ranked[:MAX_CANDIDATES]
        ],
        chosen=entry and entry["id"],
    )


@router.delete("/settings/igdb", status_code=204)
def remove_settings(db: Session = Depends(get_db)) -> None:
    """Forget the key. What was taken over stays."""
    if option := db.get(Option, OPTION):
        db.delete(option)
        db.commit()


@router.get("/settings/thegamesdb")
def get_tgdb_settings(db: Session = Depends(get_db)) -> TgdbSettings:
    options = tgdb_options(db)
    if options is None:
        return TgdbSettings(configured=False, auto=True, allowance=None)
    return TgdbSettings(configured=True, auto=options["auto"], allowance=options.get("allowance"))


@router.put("/settings/thegamesdb", status_code=204)
def save_tgdb_settings(
    body: TgdbSettingsUpdate,
    db: Session = Depends(get_db),
    tgdb: TheGamesDb = Depends(get_tgdb),
    runner: TaskRunner = Depends(get_runner),
) -> None:
    """Save the key, if TheGamesDB accepts it."""
    old = tgdb_options(db)
    key = body.api_key or (old["api_key"] if old else None)
    if key is None:
        raise HTTPException(422, "tgdb_credentials")
    value = (old or {}) | {"api_key": key, "auto": body.auto}
    if old is None or key != old["api_key"]:
        db.rollback()
        try:
            value |= tgdb_match.lists(db, tgdb, key)
        except TgdbError as error:
            raise _failed(error) from None
        value["allowance"] = tgdb.allowance
    tgdb_match.save_options(db, value)
    db.commit()
    look_up_new(runner, db)


@router.delete("/settings/thegamesdb", status_code=204)
def remove_tgdb_settings(db: Session = Depends(get_db)) -> None:
    """Forget the key. What was taken over stays."""
    if option := db.get(Option, tgdb_match.OPTION):
        db.delete(option)
        db.commit()


@router.get("/matches/counts")
def count_matches(db: Session = Depends(get_db)) -> MatchCounts:
    rows = dict(db.execute(select(Game.match, func.count()).group_by(Game.match)).all())
    completed = db.scalar(select(func.count(Game.id)).where(Game.tgdb_id.is_not(None)))
    to_complete = db.scalar(select(func.count(Game.id)).where(tgdb_match.needs_lookup(db)))
    return MatchCounts(
        completed=completed,
        to_complete=to_complete,
        waiting=rows.get(None, 0),
        matched=rows.get("auto", 0) + rows.get("manual", 0),
        unsure=rows.get("unsure", 0),
        none=rows.get("none", 0),
        off=rows.get("off", 0),
    )


@router.get("/matches")
def list_open(
    state: Literal["unsure", "none"] = "unsure",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    db: Session = Depends(get_db),
) -> OpenMatches:
    """Games that need a person to choose their entry."""
    total = db.scalar(select(func.count(Game.id)).where(Game.match == state))
    games = db.scalars(
        select(Game)
        .where(Game.match == state)
        .order_by(Game.id)  # as they are looked up, so a running lookup only adds at the end
        .offset(offset)
        .limit(limit)
    ).all()
    platforms: dict[int, list[int]] = {game.id: [] for game in games}
    for game_id, platform_id in db.execute(
        select(Release.game_id, Release.platform_id)
        .where(Release.game_id.in_(platforms))
        .distinct()
        .order_by(Release.platform_id)
    ):
        platforms[game_id].append(platform_id)
    return OpenMatches(
        total=total,
        items=[
            OpenMatch(
                game_id=g.id, title=g.title, year=g.year, cover=g.cover,
                platform_ids=platforms[g.id], candidates=[_candidate(c) for c in g.candidates],
            )
            for g in games
        ],
    )  # fmt: skip


@router.post("/matches/lookup", status_code=202)
def start_lookup(
    body: LookupRequest,
    db: Session = Depends(get_db),
    runner: TaskRunner = Depends(get_runner),
) -> TaskOut:
    if igdb_key(db) is None and tgdb_key(db) is None:
        raise HTTPException(409, "igdb_not_configured")
    if body.again:
        with library_lock:
            db.execute(
                update(Game)
                .where(Game.match.in_(("unsure", "none")))
                .values(match=None, candidates=[])
            )
            db.execute(update(Game).where(Game.tgdb_match == "none").values(tgdb_match=None))
            db.commit()
    return runner.enqueue("metadata", {}, "")


@router.get("/games/{game_id}/candidates")
def find_candidates(
    game_id: int,
    search: Annotated[str, Query(max_length=200)] = "",
    source: Source = "igdb",
    db: Session = Depends(get_db),
    igdb: Igdb = Depends(get_igdb),
    tgdb: TheGamesDb = Depends(get_tgdb),
) -> list[Candidate]:
    """Entries that could be this game, by its title or by what the user typed."""
    if source == "igdb":
        _get_key(db)
    wanted = Wanted.of(db, _get(db, game_id))
    text = search.strip()
    typed = bool(text) and text != wanted.title
    if typed:
        wanted.title = text
    if source == "tgdb":
        slugs = tgdb_match.game_slugs(db, game_id)
        try:
            options = tgdb_match.fresh_options(db, tgdb)
            if options is None:
                raise HTTPException(409, "tgdb_not_configured")
            db.rollback()
            ranked = tgdb_match.look_up(tgdb, options, wanted, slugs)
        except TgdbError as error:
            raise _failed(error) from None
        finally:
            tgdb_match.remember_allowance(db, tgdb)
            db.commit()
        return [Candidate(**tgdb_match.as_candidate(s, e)) for s, e in ranked[:12]]
    key = _get_key(db)
    db.rollback()  # do not keep a transaction open while waiting
    try:
        ranked = rank(wanted, igdb.search(key, text)) if typed else look_up(igdb, key, wanted)
    except IgdbError as error:
        raise _failed(error) from None
    return [Candidate(**as_candidate(igdb, score, entry)) for score, entry in ranked[:12]]


@router.put("/games/{game_id}/match", status_code=204)
def set_match(
    game_id: int,
    body: Choice,
    request: Request,
    db: Session = Depends(get_db),
    igdb: Igdb = Depends(get_igdb),
    tgdb: TheGamesDb = Depends(get_tgdb),
) -> None:
    folder: Path = request.app.state.settings.covers_dir
    if body.source == "igdb":
        _get_key(db)
    game = _get(db, game_id)
    if body.source == "tgdb":
        options = tgdb_match.tgdb_options(db)
        if options is None:
            raise HTTPException(409, "tgdb_not_configured")
        with_cover = tgdb_match.wants_cover(game, by_hand=True)
        db.rollback()
        try:
            found = tgdb.get(options["api_key"], body.id)
        except TgdbError as error:
            raise _failed(error) from None
        finally:
            tgdb_match.remember_allowance(db, tgdb)
            db.commit()
        if not found.games:
            raise HTTPException(404, "tgdb_entry_not_found")
        raw = found.games[0]
        entry = tgdb_match.to_entry(raw, found.covers.get(raw["id"]), options)
        cover = tgdb_match.load_cover(tgdb, folder, entry) if with_cover else None
        with library_lock:
            db.expire_all()
            game = _get(db, game_id)
            tgdb_match.apply_entry(db, game, entry, cover, by_hand=True, use_title=body.use_title)
            refresh(db)
            db.commit()
        return
    key = _get_key(db)
    with_cover = wants_cover(game)
    db.rollback()
    try:
        entry = igdb.get(key, body.id)
    except IgdbError as error:
        raise _failed(error) from None
    if entry is None:
        raise HTTPException(404, "igdb_entry_not_found")
    cover = load_cover(igdb, folder, entry) if with_cover else None
    with library_lock:
        db.expire_all()
        game = _get(db, game_id)
        apply_entry(db, game, entry, cover, by_hand=True, use_title=body.use_title)
        refresh(db)
        db.commit()


@router.delete("/games/{game_id}/match", status_code=204)
def remove_match(game_id: int, source: Source = "igdb", db: Session = Depends(get_db)) -> None:
    """This game has no entry, or the one it got is wrong."""
    with library_lock:
        game = _get(db, game_id)
        if source == "tgdb":
            tgdb_match.detach(game)
        else:
            detach(db, game)
        refresh(db)
        db.commit()

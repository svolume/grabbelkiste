"""Ask TheGamesDB for what IGDB leaves open, or for everything without IGDB.

Entries from there are turned into the shape IGDB gives them, so that both are judged
by the same rules (see metadata.rank and metadata.choose). The app on its own only fills
gaps; IGDB comes first wherever it has an entry.
"""

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, and_, false, or_, select
from sqlalchemy.orm import Session, selectinload

from grabbelkiste.covers import BadImage, store_cover
from grabbelkiste.library import library_lock, rename_game, title_key, title_taken
from grabbelkiste.metadata import (
    PLATFORMS,
    Wanted,
    _compact,
    _without_edition,
    choose,
    igdb_key,
    rank,
)
from grabbelkiste.models import Game, Option, Platform, Release, utcnow
from grabbelkiste.scanner.platforms import PlatformInfo, PlatformResolver
from grabbelkiste.tasks import TaskContext, TaskFailed
from grabbelkiste.thegamesdb import TgdbError, TheGamesDb, as_seconds, page_url

OPTION = "thegamesdb"
REFRESH_LISTS = timedelta(days=30)
_SURE = 0.98
# Makers in front of the names there: "Sony Playstation 2", "Nintendo Game Boy".
_MAKER = re.compile(
    r"^(?:sony|nintendo|microsoft|sega|atari|nec|snk|commodore|bandai|apple|ibm)\s+", re.I
)
_SYSTEMS = {"ms dos": "dos", "mac os": "macos", "sega genesis": "megadrive"}


# --- settings ---


def tgdb_options(db: Session) -> dict[str, Any] | None:
    option = db.get(Option, OPTION)
    return option.value if option else None


def tgdb_key(db: Session) -> str | None:
    options = tgdb_options(db)
    return options["api_key"] if options else None


def save_options(db: Session, values: dict[str, Any]) -> None:
    db.merge(Option(key=OPTION, value=values))


def remember_allowance(db: Session, client: TheGamesDb) -> None:
    options = tgdb_options(db)
    if options and client.allowance is not None and options.get("allowance") != client.allowance:
        save_options(db, options | {"allowance": client.allowance})


def lists(db: Session, client: TheGamesDb, key: str) -> dict[str, Any]:
    """Genres, and which platform there is which here. Fetched once a month."""
    genres = client.genres(key)
    platforms = client.platforms(key)
    return {
        "genres": {str(i): name for i, name in genres.items()},
        "platforms": {str(i): slug for i, slug in _platform_slugs(db, platforms).items()},
        "lists_from": utcnow().isoformat(),
    }


def _platform_slugs(db: Session, names: dict[int, str]) -> dict[int, str]:
    platforms = db.scalars(select(Platform)).all()
    resolver = PlatformResolver(
        PlatformInfo(
            p.id, p.slug, p.category, frozenset({p.slug, *p.folder_aliases}), frozenset(), p.name
        )
        for p in platforms
    )
    found = {}
    for number, text in names.items():
        name, _, alias = text.partition("|")
        bare = re.sub(r"\s*\([^)]*\)", "", name).strip()
        tries = [name, bare, _MAKER.sub("", bare), *re.findall(r"\(([^)]*)\)", name)]
        tries.append(alias.replace("-", " "))
        for text in tries:
            key = " ".join(re.sub(r"[\s_-]+", " ", text).lower().split())
            if slug := _SYSTEMS.get(key):
                found[number] = slug
                break
            if text and (platform := resolver.from_folder(text)):
                found[number] = platform.slug
                break
    return found


def fresh_options(db: Session, client: TheGamesDb) -> dict[str, Any] | None:
    """The settings, with lists not older than a month."""
    options = tgdb_options(db)
    if options is None:
        return None
    since = datetime.fromisoformat(options.get("lists_from") or "2000-01-01T00:00:00+00:00")
    if datetime.now(UTC) - since > REFRESH_LISTS:
        options = options | lists(db, client, options["api_key"])
        save_options(db, options)
        db.commit()
    return options


# --- what to ask for ---


def needs_lookup(db: Session) -> ColumnElement[bool]:
    """Games where TheGamesDB could add something.

    With IGDB, only those it has no entry for, and those that still lack a picture or a
    description. They wait until IGDB has had its turn.
    """
    if tgdb_key(db) is None:
        return false()
    if igdb_key(db) is None:
        return Game.tgdb_match.is_(None)
    return and_(
        Game.tgdb_match.is_(None),
        Game.match.is_not(None),
        or_(
            Game.match.in_(("none", "unsure", "off")),
            Game.cover.is_(None),
            Game.description.is_(None),
            Game.description == "",
        ),
    )


def game_slugs(db: Session, game_id: int) -> set[str]:
    return set(
        db.scalars(
            select(Platform.slug)
            .join(Release, Release.platform_id == Platform.id)
            .where(Release.game_id == game_id)
        )
    )


# --- matching ---


def to_entry(raw: dict[str, Any], cover: str | None, options: dict[str, Any]) -> dict[str, Any]:
    """An entry of TheGamesDB, as IGDB would give it."""
    slug = options.get("platforms", {}).get(str(raw.get("platform")))
    genres = options.get("genres", {})
    others = [a for a in raw.get("alternates") or [] if isinstance(a, str) and a.strip()]
    return {
        "id": raw["id"],
        "name": str(raw["game_title"])[:512],
        "alternative_names": [{"name": name} for name in others],
        "platforms": sorted(PLATFORMS.get(slug, set())) if slug else [],
        "first_release_date": as_seconds(raw),
        "summary": raw.get("overview") or "",
        "genres": [{"name": genres[str(g)]} for g in raw.get("genres") or [] if str(g) in genres],
        "game_type": 0,
        "url": page_url(raw["id"]),
        "boxart": cover,
    }


def look_up(
    client: TheGamesDb, options: dict[str, Any], wanted: Wanted, slugs: set[str]
) -> list[tuple[float, dict[str, Any]]]:
    key = options["api_key"]
    numbers = [int(i) for i, slug in options.get("platforms", {}).items() if slug in slugs]

    def search(title: str) -> list[dict[str, Any]]:
        found = client.search(key, title, numbers)
        return [to_entry(g, found.covers.get(g["id"]), options) for g in found.games]

    entries = search(wanted.title)
    ranked = rank(wanted, entries)
    if (not ranked or ranked[0][0] < _SURE) and (plain := _without_edition(wanted.title)) != (
        wanted.title
    ):
        ranked = rank(wanted, entries + search(plain))
    return ranked


def choose_entry(wanted: Wanted, ranked: list[tuple[float, dict]]) -> dict[str, Any] | None:
    """As for IGDB. The same game on several platforms counts once, by its richest entry."""
    best: dict[tuple[str, int | None], tuple[float, dict]] = {}
    for score, entry in ranked:
        same = (_compact(entry["name"]), _year_of(entry))
        if same not in best or (score, _richness(entry)) > (
            best[same][0],
            _richness(best[same][1]),
        ):
            best[same] = (score, entry)
    return choose(wanted, sorted(best.values(), key=lambda s: (-s[0], s[1]["id"])))


def _richness(entry: dict[str, Any]) -> int:
    return bool(entry["boxart"]) + bool(entry["summary"])


def _year_of(entry: dict[str, Any]) -> int | None:
    seconds = entry.get("first_release_date")
    return datetime.fromtimestamp(seconds, UTC).year if isinstance(seconds, int) else None


def as_candidate(score: float, entry: dict[str, Any]) -> dict[str, Any]:
    from grabbelkiste.metadata import _platform_slugs as slugs_of

    return {
        "id": entry["id"],
        "source": "tgdb",
        "name": entry["name"],
        "year": _year_of(entry),
        "platforms": slugs_of(entry),
        "cover_url": entry["boxart"],
        "score": score,
    }


# --- taking over ---


def load_cover(client: TheGamesDb, folder: Path, entry: dict[str, Any]) -> str | None:
    data = client.image(entry["boxart"]) if entry.get("boxart") else None
    if data is None:
        return None
    try:
        return store_cover(folder, data)
    except BadImage:
        return None


def wants_cover(game: Game, by_hand: bool = False) -> bool:
    """A picture of its own or one from IGDB stays, unless the user chooses this entry."""
    if "cover" in game.locked_fields:
        return False
    return game.cover in (None, game.tgdb_cover) or (by_hand and game.cover == game.igdb_cover)


def apply_entry(
    db: Session,
    game: Game,
    entry: dict[str, Any],
    cover: str | None,
    *,
    by_hand: bool,
    use_title: bool = False,
) -> None:
    """Take over an entry. Call with the library locked.

    What IGDB brought stays. Without an IGDB entry, a person's choice also replaces
    what came from a wrong entry here.
    """
    locked = set(game.locked_fields)
    replace = by_hand and game.igdb_id is None

    def take(field: str, value: Any) -> None:
        if value and field not in locked and (replace or not getattr(game, field)):
            setattr(game, field, value)

    take("description", entry["summary"].strip()[:20000])
    take("genres", [g["name"] for g in entry["genres"]])
    if (year := _year_of(entry)) and not title_taken(db, game, game.title, year):
        take("year", year)
    if cover and wants_cover(game, by_hand):
        game.cover = game.tgdb_cover = cover
    game.tgdb_match = "manual" if by_hand else "auto"
    game.tgdb_id, game.tgdb_name = entry["id"], entry["name"]
    if game.igdb_id is not None:
        return  # the name IGDB gives counts
    name = entry["name"]
    same = title_key(name) == game.title_key
    if (use_title or (same and "title" not in locked)) and name != game.title:
        if not title_taken(db, game, name, game.year):
            rename_game(db, game, name)


def detach(game: Game) -> None:
    """Undo a match and never ask TheGamesDB for this game again by itself."""
    if game.tgdb_id is not None and game.igdb_id is None:
        locked = set(game.locked_fields)
        if "description" not in locked:
            game.description = None
        if "genres" not in locked:
            game.genres = []
    if "cover" not in game.locked_fields and game.tgdb_cover and game.cover == game.tgdb_cover:
        game.cover = None
    game.tgdb_match = "off"
    game.tgdb_id = game.tgdb_name = game.tgdb_cover = None


def complete_games(
    context: TaskContext, client: TheGamesDb, folder: Path, counts: dict[str, int]
) -> None:
    """Part of the lookup task: ask TheGamesDB about each game that could use it."""
    tried: set[int] = set()
    try:
        while True:
            with Session(context.engine) as db:
                options = fresh_options(db, client)
                if options is None:
                    return
                game = db.scalar(
                    select(Game)
                    .where(needs_lookup(db), Game.id.not_in(tried))
                    .order_by(Game.id)
                    .limit(1)
                )
                if game is None:
                    return
                wanted, slugs = Wanted.of(db, game), game_slugs(db, game.id)
                game_id, with_cover = game.id, wants_cover(game)
            tried.add(game_id)
            context.progress("completing", len(tried))
            try:
                ranked = look_up(client, options, wanted, slugs)
            finally:
                with Session(context.engine) as db:
                    remember_allowance(db, client)
                    db.commit()
            entry = choose_entry(wanted, ranked)
            cover = load_cover(client, folder, entry) if entry and with_cover else None

            with library_lock, Session(context.engine) as db:
                game = db.get(Game, game_id, options=[selectinload(Game.releases)])
                if game is None or game.tgdb_match is not None or game.title != wanted.title:
                    continue
                if entry:
                    apply_entry(db, game, entry, cover, by_hand=False)
                    counts["completed"] += 1
                else:
                    game.tgdb_match = "none"
                db.commit()
    except TgdbError as error:
        raise TaskFailed(str(error)) from None

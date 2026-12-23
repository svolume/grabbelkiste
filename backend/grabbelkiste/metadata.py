"""Find the IGDB entry of each game and take over its details."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import exists, select
from sqlalchemy.orm import Session, selectinload

from grabbelkiste.covers import BadImage, store_cover
from grabbelkiste.igdb import Igdb, IgdbError
from grabbelkiste.library import library_lock, refresh, rename_game, title_key, title_taken
from grabbelkiste.models import Game, Option, Platform, Release, Unit
from grabbelkiste.tasks import TaskContext, TaskFailed, TaskRunner

if TYPE_CHECKING:
    from grabbelkiste.thegamesdb import TheGamesDb

OPTION = "igdb"
MAX_CANDIDATES = 6
_SURE = 0.98  # the same name, or another name of it
_EDITION_OF = 0.95  # the same name but for "Gold Edition" and the like
_LIKELY = 0.6  # less alike than this is not worth showing
_NEARLY = 0.9  # a typo or a word more; sure only if nothing else comes close
_KNOWN = 10  # ratings that make an entry the well-known game of that name
_BUNDLE = 3

# One library platform can be several there: a Famicom game is an NES game here.
_PC = {6, 3, 14, 13}  # Windows, Linux, macOS, DOS: GOG sells DOS games as Windows games
PLATFORMS: dict[str, set[int]] = {
    "windows": _PC, "linux": _PC, "macos": _PC, "dos": _PC,
    "switch": {130}, "switch2": {508, 130}, "wiiu": {41}, "wii": {5}, "3ds": {37, 137},
    "ps5": {167}, "ps4": {48}, "ps3": {9}, "psvita": {46}, "psp": {38},
    "xboxseries": {169}, "xboxone": {49}, "xbox360": {12}, "xbox": {11},
    "ps2": {8}, "ps1": {7}, "gamecube": {21}, "n64": {4}, "snes": {19, 58},
    "nes": {18, 99, 51}, "nds": {20, 159}, "gba": {24}, "gbc": {22, 33}, "gb": {33, 22},
    "virtualboy": {87}, "dreamcast": {23}, "saturn": {32}, "megadrive": {29},
    "segacd": {78}, "mastersystem": {64}, "gamegear": {35}, "pcengine": {86, 150, 128},
    "neogeo": {79, 80, 136}, "arcade": {52, 79}, "atari2600": {59}, "amiga": {16, 114},
    "c64": {15},
}  # fmt: skip
# Game, expansion, bundle, stand-alone expansion, remake, remaster, expanded game, port.
# The others are DLC, mods, episodes, seasons, forks, packs and updates.
_GAME_TYPES = {0, 2, 3, 4, 8, 9, 10, 11}
_FAN_MADE = {5, 12}  # mods and forks: never sure, even with the very name
# IGDB often has no entry of its own for an edition.
_EDITION = re.compile(
    r"[\s:-]+(?:the )?(?:(?:game of the year|goty|enhanced|definitive|complete|gold|deluxe|"
    r"digital deluxe|special|ultimate|premium|anniversary|classic|legendary|collectors?|"
    r"director'?s cut|remastered|hd)(?: edition| collection)?|\w+ edition)$",
    re.I,
)


@dataclass
class Wanted:
    """What is known about a game before the lookup."""

    title: str
    year: int | None
    platforms: list[set[int]]  # one set per platform that IGDB knows

    @classmethod
    def of(cls, db: Session, game: Game) -> "Wanted":
        slugs = db.scalars(
            select(Platform.slug)
            .join(Release, Release.platform_id == Platform.id)
            .where(Release.game_id == game.id)
        )
        return cls(game.title, game.year, [PLATFORMS[s] for s in set(slugs) if s in PLATFORMS])


# --- settings ---


def igdb_options(db: Session) -> dict[str, Any] | None:
    option = db.get(Option, OPTION)
    return option.value if option else None


def igdb_key(db: Session) -> tuple[str, str] | None:
    options = igdb_options(db)
    return (options["client_id"], options["client_secret"]) if options else None


def look_up_new(runner: TaskRunner, db: Session) -> None:
    """Queue a lookup if there are games that never had one, and the user wants that."""
    from grabbelkiste.tgdb_match import needs_lookup, tgdb_options

    options = igdb_options(db)
    waiting = (
        options and options["auto"] and db.scalar(select(exists().where(Game.match.is_(None))))
    )
    tgdb = tgdb_options(db)
    # Games new to the library wait for IGDB first, if it is there (see needs_lookup).
    waiting = waiting or (
        tgdb and tgdb["auto"] and db.scalar(select(exists().where(needs_lookup(db))))
    )
    if waiting:
        runner.enqueue("metadata", {}, "")


# --- matching ---


def _year(entry: dict[str, Any]) -> int | None:
    seconds = entry.get("first_release_date")
    if not isinstance(seconds, int):
        return None
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)).year


def _compact(title: str) -> str:
    """ "Fire Red" and "FireRed" are the same game."""
    return title_key(title).replace(" ", "")


def _names(entry: dict[str, Any]) -> list[str]:
    others = entry.get("alternative_names") or []
    return [entry["name"], *(o["name"] for o in others if isinstance(o, dict) and o.get("name"))]


def _without_edition(title: str) -> str:
    while (shorter := _EDITION.sub("", title)) != title and title_key(shorter):
        title = shorter
    return title


def _alike(wanted: str, name: str) -> float:
    # "1.5 + 2.5" is "1.5 and 2.5"
    wanted, name = (re.sub(r"\s\+\s", " and ", text) for text in (wanted, name))
    if _compact(wanted) == _compact(name):
        return 1.0
    a, b = title_key(wanted), title_key(name)
    ratio = SequenceMatcher(None, a, b, autojunk=False).ratio()
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        ratio *= 0.8  # part 2 is not part 3
    return min(ratio, 0.99)


def _on_platforms(wanted: Wanted, entry: dict[str, Any]) -> bool:
    known = set(entry.get("platforms") or [])
    return not known or not wanted.platforms or any(p & known for p in wanted.platforms)


def rank(wanted: Wanted, entries: list[dict[str, Any]]) -> list[tuple[float, dict[str, Any]]]:
    """Score entries from 0 to 1, best first."""
    scored = []
    for entry in {e["id"]: e for e in entries}.values():
        main, *others = _names(entry)
        score = _alike(wanted.title, main)
        if others:
            score = max(score, _SURE * max(_alike(wanted.title, other) for other in others))
        if score < _SURE and (plain := _without_edition(wanted.title)) != wanted.title:
            # "Some Game Gold Edition" is at least a kind of "Some Game".
            score = max(score, _EDITION_OF * _alike(plain, main))
        if not _on_platforms(wanted, entry):
            score *= 0.8
        year = _year(entry)
        if wanted.year and year and abs(wanted.year - year) > 1:
            score *= 0.85
        if entry.get("game_type", 0) in _FAN_MADE:
            score *= 0.8
        scored.append((round(score, 3), entry))
    return sorted(scored, key=lambda s: (-s[0], s[1]["id"]))


def choose(wanted: Wanted, ranked: list[tuple[float, dict[str, Any]]]) -> dict[str, Any] | None:
    """The entry that is beyond doubt, if there is one.

    It has to have this very name, and must not contradict platform or year. IGDB often
    has several entries of that name: ports and remasters of one game, bundles, empty
    stubs, or other games entirely. Each rule below only ever narrows down, and only a
    single entry left is taken.
    """
    sure = [entry for score, entry in ranked if score >= _SURE]
    sure = sure or [entry for score, entry in ranked if score == _EDITION_OF]
    sure = sure or _nearly(wanted, ranked) or _within(wanted, ranked)
    rules = [
        lambda e: bool(wanted.year) and _year(e) == wanted.year,
        # Named the platform, rather than none at all.
        lambda e: bool(wanted.platforms and e.get("platforms")) and _on_platforms(wanted, e),
        lambda e: _year(e) is not None,  # stubs have no date
        # A game rather than a DLC or mod of that name, but a DLC if that is all there is.
        lambda e: e.get("game_type", 0) in _GAME_TYPES,
        lambda e: e.get("game_type", 0) != _BUNDLE,
        # A main name beats the same words as another name of a different game.
        lambda e: _compact(e["name"]) == _compact(wanted.title),
    ]
    for rule in rules:
        if len(sure) > 1:
            sure = [e for e in sure if rule(e)] or sure
    if len(sure) > 1:
        sure = _one_family(wanted, sure)
    if len(sure) > 1:
        sure = _well_known(sure)
    return sure[0] if len(sure) == 1 else None


def _nearly(wanted: Wanted, ranked: list[tuple[float, dict[str, Any]]]) -> list[dict[str, Any]]:
    """ "Moon Bases" for "Moon Base": close, on the platform, and nothing else is."""
    if not ranked or ranked[0][0] < _NEARLY:
        return []
    best_score, best = ranked[0]
    if not (wanted.platforms and best.get("platforms") and _on_platforms(wanted, best)):
        return []
    # "Some Game 3 - AD" is an add-on of "Some Game 3", not a typo of it.
    words = set(title_key(wanted.title).split())
    if any(set(title_key(name).split()) < words for name in _names(best)):
        return []
    family = _family(best, ranked)
    rivals = [e for s, e in ranked[1:] if s > best_score - 0.1 and _family(e, ranked) != family]
    return [] if rivals else [best]


def _within(wanted: Wanted, ranked: list[tuple[float, dict[str, Any]]]) -> list[dict[str, Any]]:
    """ "Moon Base Rescue" for "Toy Maker: Moon Base Rescue": the only entry on the
    platform whose name holds every word of the title, and the same numbers."""
    words = title_key(wanted.title).split()
    if len(words) < 2 or not wanted.platforms:
        return []
    numbers = re.findall(r"\d+", " ".join(words))

    def holds(entry: dict[str, Any]) -> bool:
        for name in _names(entry):
            key = title_key(name)
            if set(words) <= set(key.split()) and re.findall(r"\d+", key) == numbers:
                return True
        return False

    found = [
        e
        for _, e in ranked
        if e.get("platforms")
        and _on_platforms(wanted, e)
        and e.get("game_type", 0) not in _FAN_MADE
        and holds(e)
    ]
    return _one_family(wanted, found) if len(found) > 1 else found


def _family(entry: dict[str, Any], ranked: list[tuple[float, dict[str, Any]]]) -> int:
    """The game that ports, remasters and versions come from, as far as IGDB tells."""
    by_id = {e["id"]: e for _, e in ranked}
    seen = {entry["id"]}
    while parent := entry.get("parent_game") or entry.get("version_parent"):
        if parent in seen or parent not in by_id:
            return parent if parent not in seen else entry["id"]
        seen.add(parent)
        entry = by_id[parent]
    return entry["id"]


def _one_family(wanted: Wanted, sure: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ports of one game are one game: the family that covers the most platforms, then
    its member on the most of them, the original before its ports, the best known."""
    ranked = [(1.0, e) for e in sure]
    families: dict[int, list[dict[str, Any]]] = {}
    for entry in sure:
        families.setdefault(_family(entry, ranked), []).append(entry)

    def covered(entries: list[dict[str, Any]]) -> int:
        known = {p for e in entries for p in e.get("platforms") or []}
        return sum(1 for wanted_one in wanted.platforms if wanted_one & known)

    most = max(covered(members) for members in families.values())
    best = [members for members in families.values() if covered(members) == most]
    if len(best) > 1:
        return sure
    return [
        max(
            best[0],
            key=lambda e: (
                covered([e]),
                len(set(e.get("platforms") or []) & set().union(*wanted.platforms)),
                e.get("game_type", 0) == 0,
                e.get("total_rating_count") or 0,
                -e["id"],
            ),
        )
    ]


def _well_known(sure: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One that many have rated, next to others hardly anyone knows."""
    counts = sorted(((e.get("total_rating_count") or 0, e["id"]) for e in sure), reverse=True)
    (top, top_id), (second, _) = counts[0], counts[1]
    if top >= _KNOWN and top >= 5 * second:
        return [e for e in sure if e["id"] == top_id]
    return sure


def look_up(igdb: Igdb, key: tuple[str, str], wanted: Wanted) -> list[tuple[float, dict]]:
    """Ask IGDB, trying harder as long as nothing fits exactly."""
    entries = igdb.search(key, wanted.title)
    ranked = rank(wanted, entries)
    if not ranked or ranked[0][0] < _SURE:
        entries += igdb.by_other_name(key, wanted.title)
        ranked = rank(wanted, entries)
    asked = {wanted.title}
    for query in _other_queries(wanted.title):
        if ranked and ranked[0][0] >= _SURE:
            break
        if query not in asked:
            asked.add(query)
            entries += igdb.search(key, query)
            ranked = rank(wanted, entries)
    return ranked


def _other_queries(title: str) -> list[str]:
    """IGDB finds nothing for "Moon-Base" or "Moon Base II - The Return", but does for
    "Moon Base" and "Moon Base II"."""
    plain = _without_edition(title)
    head = re.split(r"\s+-\s+|:\s*", plain)[0].strip()
    queries = [plain, _simple(plain), head, _simple(head)]
    return [q for i, q in enumerate(queries) if q and q not in queries[:i]]


def _simple(title: str) -> str:
    return " ".join(re.sub(r"['’`]", "", re.sub(r"[-:]", " ", title)).split())


def as_candidate(igdb: Igdb, score: float, entry: dict[str, Any]) -> dict[str, Any]:
    image = (entry.get("cover") or {}).get("image_id")
    return {
        "id": entry["id"],
        "source": "igdb",
        "name": entry["name"],
        "year": _year(entry),
        "platforms": _platform_slugs(entry),
        "cover_url": igdb.image_url(image) if image else None,
        "score": score,
    }


def _platform_slugs(entry: dict[str, Any]) -> list[str]:
    known = set(entry.get("platforms") or [])
    if known & _PC and 6 in known:
        known -= _PC - {6}
    exact = {"windows": {6}, "linux": {3}, "macos": {14}, "dos": {13}, "switch2": {508},
             "gbc": {22}, "gb": {33}, "arcade": {52}}  # fmt: skip
    return [slug for slug, ids in PLATFORMS.items() if exact.get(slug, ids) & known]


# --- taking over ---


def load_cover(igdb: Igdb, folder: Path, entry: dict[str, Any]) -> str | None:
    """Download the cover and return its file name."""
    image_id = (entry.get("cover") or {}).get("image_id")
    data = igdb.image(image_id) if image_id else None
    if data is None:
        return None
    try:
        return store_cover(folder, data)
    except BadImage:
        return None


def wants_cover(game: Game) -> bool:
    """Pictures the user chose or put next to the game come first."""
    return "cover" not in game.locked_fields and game.cover in (None, game.igdb_cover)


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

    The app on its own only fills gaps. A person's choice also replaces what came from a
    wrong entry. Neither touches what was set by hand.
    """
    locked = set(game.locked_fields)
    _forget_name(game)

    def take(field: str, value: Any) -> None:
        if value and field not in locked and (by_hand or not getattr(game, field)):
            setattr(game, field, value)

    take("description", (entry.get("summary") or "").strip()[:20000])
    genres = [g["name"] for g in entry.get("genres") or [] if isinstance(g, dict) and "name" in g]
    take("genres", genres)
    if (year := _year(entry)) and not title_taken(db, game, game.title, year):
        take("year", year)
    if wants_cover(game) and (cover or by_hand):
        game.cover = game.igdb_cover = cover

    name = entry["name"][:512]
    game.match = "manual" if by_hand else "auto"
    game.candidates = []
    game.igdb_id, game.igdb_name, game.igdb_url = entry["id"], name, entry.get("url")
    # The same title in better spelling is always welcome.
    same = title_key(name) == game.title_key
    if (use_title or (same and "title" not in locked)) and not title_taken(
        db, game, name, game.year
    ):
        if name != game.title:
            rename_game(db, game, name)
    elif title_key(_without_edition(game.title)) == title_key(name):
        pass  # files of the plain game are not files of this edition
    elif not same and "alt_titles" not in locked and name not in game.alt_titles:
        game.alt_titles = [*game.alt_titles, name]


def _forget_name(game: Game) -> None:
    """Drop the other title that an earlier entry brought along."""
    if game.igdb_name and "alt_titles" not in game.locked_fields:
        game.alt_titles = [n for n in game.alt_titles if n != game.igdb_name]


def detach(db: Session, game: Game) -> None:
    """Undo a match and never look this game up again by itself."""
    _forget_name(game)
    if game.igdb_id is not None:
        locked = set(game.locked_fields)
        if "description" not in locked:
            game.description = None
        if "genres" not in locked:
            game.genres = []
        if "year" not in locked:
            named = db.scalars(
                select(Unit.year)
                .join(Release, Release.id == Unit.release_id)
                .where(Release.game_id == game.id, Unit.year.is_not(None))
                .order_by(Unit.id)
            ).first()
            if not title_taken(db, game, game.title, named):
                game.year = named
        if "cover" not in locked and game.cover == game.igdb_cover:
            game.cover = None
    game.match, game.candidates = "off", []
    game.igdb_id = game.igdb_name = game.igdb_url = game.igdb_cover = None


def match_games(
    context: TaskContext,
    _params: dict[str, Any],
    igdb: Igdb,
    folder: Path,
    tgdb: "TheGamesDb | None" = None,
) -> dict[str, Any]:
    """Background task: look up every game that never was, at IGDB, then at TheGamesDB."""
    from grabbelkiste.tgdb_match import complete_games, tgdb_key

    counts = {"matched": 0, "unsure": 0, "not_found": 0, "completed": 0}
    with Session(context.engine) as db:
        with_igdb, with_tgdb = igdb_key(db) is not None, tgdb_key(db) is not None
    if not with_igdb and not with_tgdb:
        raise TaskFailed("igdb_not_configured")
    if with_igdb:
        _match_at_igdb(context, igdb, folder, counts)
    if with_tgdb and tgdb is not None:
        try:
            complete_games(context, tgdb, folder, counts)
        finally:
            if counts["completed"]:
                with library_lock, Session(context.engine) as db:
                    refresh(db)
                    db.commit()
    return counts


def _match_at_igdb(context: TaskContext, igdb: Igdb, folder: Path, counts: dict[str, int]) -> None:
    tried: set[int] = set()
    try:
        while True:
            with Session(context.engine) as db:
                key = igdb_key(db)
                game = db.scalar(
                    select(Game)
                    .where(Game.match.is_(None), Game.id.not_in(tried))
                    .order_by(Game.id)
                    .limit(1)
                )
                if key is None:
                    raise TaskFailed("igdb_not_configured")
                if game is None:
                    break
                wanted = Wanted.of(db, game)
                game_id, with_cover = game.id, wants_cover(game)
            tried.add(game_id)
            context.progress("matching", len(tried))
            ranked = look_up(igdb, key, wanted)
            entry = choose(wanted, ranked)
            cover = load_cover(igdb, folder, entry) if entry and with_cover else None
            likely = [as_candidate(igdb, s, e) for s, e in ranked[:MAX_CANDIDATES] if s >= _LIKELY]

            with library_lock, Session(context.engine) as db:
                game = db.get(Game, game_id, options=[selectinload(Game.releases)])
                # Somebody may have changed or removed it in the meantime.
                if game is None or game.match is not None:
                    continue
                if game.title != wanted.title:
                    tried.discard(game_id)  # again, by its new title
                    continue
                if entry:
                    apply_entry(db, game, entry, cover, by_hand=False)
                    counts["matched"] += 1
                elif likely:
                    game.match, game.candidates = "unsure", likely
                    counts["unsure"] += 1
                else:
                    game.match = "none"
                    counts["not_found"] += 1
                db.commit()
    except IgdbError as error:
        raise TaskFailed(str(error)) from None
    finally:
        if counts["matched"]:  # files waiting for import may belong to a game by its new name
            with library_lock, Session(context.engine) as db:
                refresh(db)
                db.commit()

"""File found units under games: propose, correct, import.

Everything here changes the database only, never files.
"""

import re
import threading
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable

from sqlalchemy import ColumnElement, and_, case, delete, exists, func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from grabbelkiste.models import Game, Release, Unit
from grabbelkiste.versions import Item, judge

# Held by everything that changes units, so a scan cannot overwrite a correction made
# while it was running. Take it before reading.
library_lock = threading.Lock()

ROLE_ORDER = {"base": 0, "update": 1, "patch": 2, "dlc": 3, "extra": 4}
EDITION_TAGS = re.compile(
    r"^(?:alpha|beta|proto(?:type)?|demo|sample|preview|kiosk|taikenban)(?:\s*\d+)?(?:,.*)?$", re.I
)

_ARTICLE = re.compile(r"^(?:the|a|an|der|die|das) (?=\S)")
_ROMAN = {
    roman: str(number)
    for number, roman in enumerate(
        "ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split(), 2
    )
    if len(roman) > 1  # "Duck Man X" is not "Duck Man 10"
}
_UNNAMED = re.compile(r"^(?:setup|install(?:er)?|autorun|rom|image|disc|disk|cd|dvd)(?: \w{1,2})?$")


def title_key(title: str) -> str:
    """Make "The Tinker III: Wild Goose" and "Tinker 3 - Wild Goose" the same."""
    text = unicodedata.normalize("NFKD", title).lower().replace("&", " and ")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"['’`.]", "", text)
    text = " ".join(re.findall(r"[^\W_]+", text))
    text = " ".join(_ROMAN.get(word, word) for word in _ARTICLE.sub("", text).split())
    return text or title.strip().lower()


def edition_from_tags(tags: Iterable[str]) -> str | None:
    return next((tag for tag in tags if EDITION_TAGS.match(tag)), None)


def _base_id(external_id: str) -> str:
    """The ID of the game an update or DLC belongs to. PlayStation shares one ID for all."""
    if not re.fullmatch(r"[0-9A-F]{16}", external_id):
        return external_id
    block = int(external_id, 16) & ~0xFFF
    if external_id[-3:] not in ("000", "800"):
        block -= 0x1000  # Switch: DLC IDs start right after the game's own block
    return f"{block:016X}"


def refresh(db: Session) -> None:
    """Bring everything up to date that is worked out from units, games and releases.

    Call it after any change to them.
    """
    db.flush()
    _refresh_proposals(db)
    _refresh_versions(db)


def _refresh_versions(db: Session) -> None:
    """Mark outdated files, order patch chains and note their gaps."""
    unit_columns = (
        Unit.id, Unit.release_id, Unit.role, Unit.version, Unit.from_version, Unit.external_id,
        Unit.title, Unit.languages, Unit.missing, Unit.keep, Unit.outdated, Unit.chain_position,
    )  # fmt: skip
    rows = db.execute(
        select(*unit_columns).where(
            or_(
                Unit.release_id.is_not(None),
                Unit.outdated.is_(True),
                Unit.chain_position.is_not(None),
            )
        )
    ).all()
    by_release = defaultdict(list)
    for row in rows:
        by_release[row.release_id].append(row)

    unit_updates, release_updates, superseded = [], [], []
    releases = select(Release.id, Release.version_rule, Release.version, Release.gaps)
    for release in db.execute(releases).all():
        members = by_release[release.id]
        items = [
            Item(
                id=row.id,
                role=row.role,
                version=row.version,
                from_version=row.from_version,
                identity=row.external_id or title_key(row.title),
                languages=frozenset(row.languages),
                present=not row.missing,
                keep=row.keep,
            )
            for row in members
        ]
        verdict = judge(items, release.version_rule)
        if (verdict.current, verdict.gaps) != (release.version, release.gaps):
            release_updates.append(
                {"id": release.id, "version": verdict.current, "gaps": verdict.gaps}
            )
        positions = {unit_id: n for n, unit_id in enumerate(verdict.order, 1)}
        for row in members:
            old = row.id in verdict.outdated
            if old and row.missing:
                superseded.append(row.id)
            elif (old, positions.get(row.id)) != (row.outdated, row.chain_position):
                unit_updates.append(
                    {"id": row.id, "outdated": old, "chain_position": positions.get(row.id)}
                )
    for row in by_release[None]:  # no longer in the library
        unit_updates.append({"id": row.id, "outdated": False, "chain_position": None})

    if unit_updates:
        db.execute(update(Unit), unit_updates)
    if release_updates:
        db.execute(update(Release), release_updates)
    # Replaced by a newer version and gone from disk: nothing left to say about them.
    for start in range(0, len(superseded), 500):
        db.execute(delete(Unit).where(Unit.id.in_(superseded[start : start + 500])))
    db.expire_all()


def _refresh_proposals(db: Session) -> None:
    """Work out, for every unit not yet imported, which game it belongs to.

    Updates and DLC look for their game by ID, then by title: "Some Game Extra Pack"
    belongs to "Some Game" if that exists on the same platform.
    """
    columns = (
        Unit.id, Unit.title, Unit.game_title, Unit.title_key, Unit.role, Unit.platform_id,
        Unit.external_id, Unit.overrides, Unit.review, Unit.release_id,
    )  # fmt: skip
    rows = db.execute(select(*columns).where(Unit.ignored.is_(False))).all()

    by_id: dict[tuple[int | None, str], str] = {}
    by_key: dict[tuple[int | None, str], str] = {}
    for row in rows:
        if row.role != "base":
            continue
        own = row.game_title if row.release_id else row.overrides.get("game_title", row.title)
        by_key.setdefault((row.platform_id, title_key(own)), own)
        if row.external_id:
            by_id.setdefault((row.platform_id, row.external_id), own)
    library = select(Release.platform_id, Game.title_key, Game.title).join(Release.game)
    for platform_id, key, title in db.execute(library):
        by_key[platform_id, key] = title

    # Other names of a game lead to it, unless a game really has that title.
    aliases: dict[str, str] = {}
    for title, names in db.execute(
        select(Game.title, Game.alt_titles).where(func.json_array_length(Game.alt_titles) > 0)
    ):
        for name in names:
            aliases.setdefault(title_key(name), title)
    if aliases:
        taken = select(Game.title_key).where(Game.title_key.in_(aliases))
        for key in db.scalars(taken).all():
            del aliases[key]

    updates = []
    for row in rows:
        if row.release_id:
            continue
        title, review = row.overrides.get("game_title"), []
        if title is None:
            title = aliases.get(title_key(row.title), row.title)
            if row.role != "base" and title == row.title:
                found, certain = _find_game(row, by_id, by_key)
                if found is None:
                    review.append("no_base")
                elif not certain:
                    review.append("game_guessed")
                title = found or title
            if _UNNAMED.match(title_key(title)):
                review.append("title_unclear")
        if row.platform_id is None:
            review.append("platform_unknown")
        new = (title, title_key(title), review)
        if new != (row.game_title, row.title_key, row.review):
            updates.append(
                {"id": row.id, "game_title": new[0], "title_key": new[1], "review": new[2]}
            )
    if updates:
        db.execute(update(Unit), updates)  # bulk update by primary key
        db.expire_all()


def _find_game(row, by_id: dict, by_key: dict) -> tuple[str | None, bool]:
    """Return the game's title and whether the match is certain."""
    if row.external_id and (title := by_id.get((row.platform_id, _base_id(row.external_id)))):
        return title, True
    words = title_key(row.title).split()
    for count in range(len(words), 0, -1):
        if title := by_key.get((row.platform_id, " ".join(words[:count]))):
            return title, count == len(words)
    return None, False


def import_units(db: Session, units: list[Unit]) -> tuple[int, Counter[str]]:
    """File units under games and releases, creating them as needed.

    Returns how many were imported, and why the others were not.
    """
    skipped: Counter[str] = Counter()
    keys = {u.title_key for u in units}
    query = select(Game).options(selectinload(Game.releases))
    if len(keys) <= 500:
        query = query.where(Game.title_key.in_(keys))
    games: dict[str, list[Game]] = defaultdict(list)
    for game in db.scalars(query):
        games[game.title_key].append(game)
    has_base = select(Unit.release_id).where(Unit.release_id.is_not(None), Unit.role == "base")
    filled_ids = set(db.scalars(has_base))
    filled = {r for found in games.values() for g in found for r in g.releases
              if r.id in filled_ids}  # fmt: skip

    imported = 0
    # Games first, so their updates find the release.
    for unit in sorted(units, key=lambda u: (ROLE_ORDER.get(u.role, 9), u.path)):
        if unit.release_id is not None:
            continue
        if unit.platform_id is None:
            skipped["platform_unknown"] += 1
            continue
        candidates = games[unit.title_key]
        game = _match_game(candidates, unit.year)
        if game is None and unit.year is None and len(candidates) > 1:
            skipped["game_ambiguous"] += 1
            continue
        release = None
        if game is not None:
            on_platform = [r for r in game.releases if r.platform_id == unit.platform_id]
            release = _match_release(on_platform, unit, filled)
            if release is None and unit.role != "base" and len(on_platform) > 1:
                skipped["release_ambiguous"] += 1
                continue
        if game is None:
            game = Game(title=unit.game_title, title_key=unit.title_key, year=unit.year)
            db.add(game)
            candidates.append(game)
        if release is None:
            release = Release(
                platform_id=unit.platform_id, regions=unit.regions, edition=unit.edition
            )
            game.releases.append(release)
        game.year = game.year or unit.year
        unit.release = release
        unit.game_title, unit.title_key = game.title, game.title_key
        unit.ignored, unit.review = False, []
        if unit.role == "base":
            filled.add(release)
        imported += 1
    db.flush()
    return imported, skipped


def _match_game(candidates: list[Game], year: int | None) -> Game | None:
    """Same title with two different years means two games (an original and its remake)."""
    if year is None:
        return candidates[0] if len(candidates) == 1 else None
    for game in candidates:
        if game.year == year:
            return game
    for game in candidates:
        if game.year is None:
            return game
    # A game often came out a year later elsewhere, and file names give either year.
    close = [g for g in candidates if abs(g.year - year) == 1]
    return close[0] if len(close) == 1 else None


def _match_release(releases: list[Release], unit: Unit, filled: set[Release]) -> Release | None:
    for release in releases:
        if set(release.regions) == set(unit.regions) and release.edition == unit.edition:
            return release
    if unit.role != "base":
        # Updates rarely name a region; with one release there is nothing to confuse.
        return releases[0] if len(releases) == 1 else None
    for release in releases:
        # An update imported earlier left a release without its game: this is it.
        if release not in filled and not release.regions and not release.edition:
            release.regions, release.edition = unit.regions, unit.edition
            return release
    return None


def unassign_units(db: Session, units: list[Unit]) -> None:
    """Take units out of the library and back to the import list."""
    for unit in units:
        if unit.missing:
            db.delete(unit)  # nothing on disk to import again
        else:
            unit.release_id = None
    remove_empty(db)
    refresh(db)


def remove_empty(db: Session) -> None:
    """Drop releases without files, then games without releases.

    Keeps wishes, and games somebody put work into.
    """
    db.flush()
    db.execute(
        delete(Release).where(
            Release.wanted.is_(False), ~exists().where(Unit.release_id == Release.id)
        )
    )
    db.execute(
        delete(Game).where(
            ~exists().where(Release.game_id == Game.id),
            func.json_array_length(Game.locked_fields) == 0,
            func.json_array_length(Game.collections) == 0,
        )
    )
    db.expire_all()


def release_status() -> ColumnElement[str]:
    """SQL for a release's status: wanted, available or incomplete."""
    units = exists().where(Unit.release_id == Release.id).correlate(Release)
    damaged = and_(
        Unit.outdated.is_(False),
        or_(Unit.missing.is_(True), func.json_array_length(Unit.issues) > 0),
    )
    return case(
        (~units, "wanted"),
        (func.json_array_length(Release.gaps) > 0, "incomplete"),
        (units.where(damaged), "incomplete"),
        (units.where(Unit.role == "base"), "available"),
        else_="incomplete",  # updates or DLC without the game
    )


def find_game(db: Session, title: str, year: int | None) -> Game | None:
    """The game an entry with this title and year would be filed under."""
    candidates = db.scalars(select(Game).where(Game.title_key == title_key(title))).all()
    return _match_game(list(candidates), year)


def add_wish(db: Session, game: Game, platform_id: int) -> bool:
    """Put a game on the wishlist for a platform. False if it is already there or owned."""
    if any(release.platform_id == platform_id for release in game.releases):
        return False
    game.releases.append(Release(platform_id=platform_id, regions=[], wanted=True))
    db.flush()
    return True


def title_taken(db: Session, game: Game, title: str, year: int | None) -> bool:
    """Two games may share a title only if their years tell them apart."""
    twins = db.scalars(
        select(Game.year).where(Game.title_key == title_key(title), Game.id != game.id)
    )
    return any(year is None or twin is None or twin == year for twin in twins)


def rename_game(db: Session, game: Game, title: str) -> None:
    """Change the title. The old one stays as another name, so new files still find the game."""
    if title_key(title) != game.title_key:
        names = [n for n in game.alt_titles if title_key(n) != title_key(title)]
        if game.title_key not in map(title_key, names):
            names.append(game.title)
        game.alt_titles = names
    game.title, game.title_key = title, title_key(title)
    _sync_units(db, game)


def _sync_units(db: Session, game: Game) -> None:
    """Imported units carry their game's title, for sorting and searching."""
    db.flush()
    releases = select(Release.id).where(Release.game_id == game.id)
    db.execute(
        update(Unit)
        .where(Unit.release_id.in_(releases))
        .values(game_title=game.title, title_key=game.title_key)
        .execution_options(synchronize_session=False)
    )
    db.expire_all()


def merge_games(db: Session, source: Game, target: Game) -> None:
    """Move everything from `source` into `target`. The target's own details win."""
    for release in list(source.releases):
        same_platform = [r for r in target.releases if r.platform_id == release.platform_id]
        twin = next(
            (
                r
                for r in same_platform
                if set(r.regions) == set(release.regions) and r.edition == release.edition
            ),
            None,
        )
        if not release.units and same_platform:
            continue  # a wish the target already fulfils or has itself
        if twin is None:
            # The other way round: these files fulfil a wish of the target.
            twin = next((r for r in same_platform if r.wanted and not r.units), None)
            if twin:
                twin.regions, twin.edition = release.regions, release.edition
        if twin is None:
            release.game = target
            continue
        twin.wanted = twin.wanted or release.wanted
        twin.version_rule = twin.version_rule or release.version_rule
        for unit in list(release.units):
            unit.release = twin
    if target.igdb_id is None and source.igdb_id is not None and target.match != "off":
        for field in ("match", "igdb_id", "igdb_name", "igdb_url"):
            setattr(target, field, getattr(source, field))
        target.candidates = []
    if target.tgdb_id is None and source.tgdb_id is not None and target.tgdb_match != "off":
        for field in ("tgdb_match", "tgdb_id", "tgdb_name"):
            setattr(target, field, getattr(source, field))
    if target.cover is None and "cover" not in target.locked_fields:
        target.cover = source.cover
        if source.cover == source.igdb_cover:
            target.igdb_cover = source.igdb_cover
        if source.cover == source.tgdb_cover:
            target.tgdb_cover = source.tgdb_cover
    target.year = target.year or source.year
    target.description = target.description or source.description
    target.genres = target.genres or source.genres
    target.collections = sorted({*target.collections, *source.collections}, key=str.casefold)
    names = [*target.alt_titles, source.title, *source.alt_titles]
    target.alt_titles = [n for n in dict.fromkeys(names) if title_key(n) != target.title_key]
    db.flush()
    db.refresh(source, ["releases"])
    db.delete(source)
    _sync_units(db, target)


def delete_game(db: Session, game: Game) -> None:
    """Remove a game. Its files go back to the import list."""
    units = [unit for release in game.releases for unit in release.units]
    for unit in units:
        if unit.missing:
            db.delete(unit)
        else:
            unit.release = None
    db.flush()
    db.delete(game)
    db.flush()
    refresh(db)

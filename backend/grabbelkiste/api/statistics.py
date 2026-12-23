"""Numbers about the library, and the library as a file."""

import csv
import io
import json
from collections import defaultdict
from collections.abc import Iterator
from importlib.metadata import version
from typing import Any, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from grabbelkiste.db import get_db
from grabbelkiste.files import trashed
from grabbelkiste.library import release_status
from grabbelkiste.models import Game, Move, Platform, Release, Unit, utcnow

router = APIRouter(tags=["statistics"])


class PlatformNumbers(BaseModel):
    platform_id: int
    games: int  # with files; wishes are not counted
    files: int
    size: int


class Statistics(BaseModel):
    games: int
    statuses: dict[Literal["available", "incomplete", "wanted"], int]  # of releases
    files: int
    size: int
    outdated_size: int
    import_size: int  # found, but not in the library yet
    trash_size: int
    platforms: list[PlatformNumbers]  # the largest first


@router.get("/statistics")
def get_statistics(db: Session = Depends(get_db)) -> Statistics:
    def total(column, *where) -> int:
        return db.scalar(select(func.coalesce(func.sum(column), 0)).where(*where))

    present = Unit.missing.is_(False)
    size = func.sum(Unit.size)
    platforms = [
        PlatformNumbers(platform_id=row[0], games=row[1], files=row[2], size=row[3])
        for row in db.execute(
            select(
                Release.platform_id,
                func.count(Release.game_id.distinct()),
                func.sum(Unit.file_count),
                size,
            )
            .join(Unit, Unit.release_id == Release.id)
            .where(present)
            .group_by(Release.platform_id)
            .order_by(size.desc(), Release.platform_id)
        )
    ]
    status = release_status()
    counts = dict(db.execute(select(status, func.count(Release.id)).group_by(status)).all())
    in_library = Unit.release_id.is_not(None)
    return Statistics(
        games=db.scalar(select(func.count(Game.id))),
        statuses={s: counts.get(s, 0) for s in ("available", "incomplete", "wanted")},
        files=sum(p.files for p in platforms),
        size=sum(p.size for p in platforms),
        outdated_size=total(Unit.size, in_library, present, Unit.outdated.is_(True)),
        import_size=total(Unit.size, ~in_library, present, Unit.ignored.is_(False)),
        trash_size=db.scalar(
            trashed().with_only_columns(func.coalesce(func.sum(Move.size), 0))
        ),
        platforms=platforms,
    )  # fmt: skip


def _rows(db: Session) -> Iterator[dict[str, Any]]:
    """One entry per release, in the order of the library."""
    status = release_status()
    found = db.execute(
        select(Game, Release, Platform.name, status)
        .join(Release, Release.game_id == Game.id, isouter=True)
        .join(Platform, Platform.id == Release.platform_id, isouter=True)
        .options(selectinload(Release.units).selectinload(Unit.files))
        .order_by(Game.title_key, Game.id, Platform.name, Release.id)
    )
    for game, release, platform, state in found:
        yield {"game": game, "release": release, "platform": platform, "status": state}


# A spreadsheet would run a cell that starts like this as a formula.
def _cell(value: Any) -> Any:
    return f"'{value}" if isinstance(value, str) and value[:1] in "=+-@\t\r" and value else value


def _as_csv(db: Session, separator: str) -> str:
    output = io.StringIO()
    writer = csv.writer(output, delimiter=separator)
    writer.writerow(
        ["title", "year", "platform", "status", "regions", "edition", "version", "files", "size",
         "genres", "collections", "igdb_id", "tgdb_id"]
    )  # fmt: skip
    for row in _rows(db):
        game, release = row["game"], row["release"]
        units = [u for u in release.units if not u.missing] if release else []
        cells = [
            game.title, game.year, row["platform"], row["status"] if release else None,
            ", ".join(release.regions) if release else None,
            release.edition if release else None,
            release.version if release else None,
            sum(u.file_count for u in units), sum(u.size for u in units),
            ", ".join(game.genres), ", ".join(game.collections), game.igdb_id, game.tgdb_id,
        ]  # fmt: skip
        writer.writerow([_cell(value) for value in cells])
    # Tells Excel that this is UTF-8.
    return "\ufeff" + output.getvalue()


def _as_json(db: Session, app_version: str) -> str:
    releases = defaultdict(list)
    games: dict[int, Game] = {}
    for row in _rows(db):
        game, release = row["game"], row["release"]
        games[game.id] = game
        if release is None:
            continue
        releases[game.id].append(
            {
                "platform": row["platform"],
                "status": row["status"],
                "wanted": release.wanted,
                "regions": release.regions,
                "edition": release.edition,
                "version": release.version,
                "entries": [
                    {
                        "role": unit.role,
                        "version": unit.version,
                        "from_version": unit.from_version,
                        "languages": unit.languages,
                        "outdated": unit.outdated,
                        "missing": unit.missing,
                        "files": [
                            {"path": f.path, "size": f.size, "sha1": f.sha1} for f in unit.files
                        ],
                    }
                    for unit in release.units
                ],
            }
        )
    return json.dumps(
        {
            "app": "Grabbelkiste",
            "version": app_version,
            "exported_at": utcnow().isoformat(timespec="seconds"),
            "games": [
                {
                    "title": game.title,
                    "year": game.year,
                    "description": game.description,
                    "genres": game.genres,
                    "alt_titles": game.alt_titles,
                    "collections": game.collections,
                    "igdb_id": game.igdb_id,
                    "tgdb_id": game.tgdb_id,
                    "releases": releases[game.id],
                }
                for game in games.values()
            ],
        },
        ensure_ascii=False,
        indent=1,
    )


@router.get("/export")
def export(
    format: Literal["csv", "json"] = "csv",
    separator: Literal["comma", "semicolon"] = "comma",
    db: Session = Depends(get_db),
) -> Response:
    """The whole library. German versions of Excel want semicolons in a CSV file."""
    name = f"grabbelkiste-{utcnow():%Y-%m-%d}.{format}"
    if format == "csv":
        text, kind = _as_csv(db, ";" if separator == "semicolon" else ","), "text/csv"
    else:
        text, kind = _as_json(db, version("grabbelkiste")), "application/json"
    return Response(
        text.encode(),
        media_type=kind,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )

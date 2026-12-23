"""Cover pictures: stored small and uniform in the config folder, named by content."""

import hashlib
import io
import logging
import posixpath
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from grabbelkiste.library import library_lock, title_key
from grabbelkiste.models import Game, Release, RootFolder, Unit
from grabbelkiste.scanner.platforms import PlatformResolver
from grabbelkiste.scanner.units import Unit as FoundUnit
from grabbelkiste.tasks import TaskContext

log = logging.getLogger(__name__)

MAX_SIZE = (600, 900)
MAX_BYTES = 20 * 1024 * 1024
FILE_NAME = re.compile(r"[0-9a-f]{32}\.webp")
_PICTURES = (".jpg", ".jpeg", ".png", ".webp")
_COVER_NAMES = ("cover", "folder", "front", "boxart", "poster")  # best first


class BadImage(Exception):
    pass


def store_cover(folder: Path, data: bytes) -> str:
    """Shrink a picture, save it and return its file name."""
    try:
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as image:
            # Check the size before decoding: a tiny file can unpack to gigabytes.
            if image.width * image.height > 50_000_000:
                raise BadImage
            picture = ImageOps.exif_transpose(image).convert("RGB")
            picture.thumbnail(MAX_SIZE)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise BadImage from error
    output = io.BytesIO()
    picture.save(output, "WEBP", quality=85)
    content = output.getvalue()
    name = hashlib.sha256(content).hexdigest()[:32] + ".webp"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    if not target.exists():
        temporary = target.with_suffix(".tmp")
        temporary.write_bytes(content)
        temporary.replace(target)
    return name


def remove_unused(db: Session, folder: Path) -> None:
    used = set(db.scalars(select(Game.cover).where(Game.cover.is_not(None))))
    if folder.is_dir():
        for file in folder.iterdir():
            if file.name not in used:
                file.unlink(missing_ok=True)


def find_covers(
    paths: Iterable[str],
    units: list[FoundUnit],
    resolver: PlatformResolver,
    inbox: str | None = None,
) -> dict[str, str]:
    """Map unit paths to a picture that shows their game.

    That is one with the same name ("Game.sfc", "Game.jpg"), or a "cover.jpg" in a folder
    that holds just this one game.
    """
    by_stem: dict[str, str] = {}
    generic: dict[str, dict[str, str]] = defaultdict(dict)
    for path in paths:
        stem, extension = posixpath.splitext(path)
        if extension.lower() not in _PICTURES:
            continue
        by_stem[stem.lower()] = path
        folder, name = posixpath.split(stem)
        if name.lower() in _COVER_NAMES:
            generic[folder][name.lower()] = path

    def home(unit: FoundUnit) -> str:
        return unit.path if unit.kind == "folder" else posixpath.dirname(unit.path)

    games: dict[str, set[str]] = defaultdict(set)
    for unit in units:
        if unit.name.role == "base":
            games[home(unit)].add(title_key(unit.name.title))

    covers = {}
    for unit in units:
        stem = posixpath.splitext(unit.path)[0] if unit.kind != "folder" else unit.path
        folder = home(unit)
        shared = folder in ("", inbox) or resolver.from_folder(posixpath.basename(folder))
        if own := by_stem.get(stem.lower()):
            covers[unit.path] = own
        elif folder in generic and not shared and len(games[folder]) == 1:
            found = generic[folder]
            covers[unit.path] = next(found[name] for name in _COVER_NAMES if name in found)
    return covers


def _waiting(db: Session) -> list[tuple[int, str, str]]:
    """Games without a cover that have a picture among their files."""
    query = (
        select(Game.id, Game.locked_fields, RootFolder.path, Unit.cover_path)
        .join(Release, Release.game_id == Game.id)
        .join(Unit, Unit.release_id == Release.id)
        .join(RootFolder, RootFolder.id == Unit.root_folder_id)
        .where(Game.cover.is_(None), Unit.cover_path.is_not(None), Unit.missing.is_(False))
        .order_by(Game.id, Unit.id)
    )
    return [(i, root, path) for i, locked, root, path in db.execute(query) if "cover" not in locked]


def covers_waiting(db: Session) -> bool:
    return bool(_waiting(db))


def collect_covers(context: TaskContext, _params: dict[str, Any], folder: Path) -> dict[str, Any]:
    """Background task: take over covers from the game folders."""
    with Session(context.engine) as db:
        waiting = _waiting(db)
    done: set[int] = set()
    failed = 0
    for game_id, root, path in waiting:
        context.progress("covers", len(done))
        if game_id in done:
            continue
        try:
            with open(Path(root) / path, "rb") as file:
                data = file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise BadImage
            name = store_cover(folder, data)
        except (OSError, BadImage):
            log.warning("Cannot use %s as a cover", Path(root) / path)
            failed += 1
            continue
        with library_lock, Session(context.engine) as db:
            game = db.get(Game, game_id)
            if game and game.cover is None and "cover" not in game.locked_fields:
                game.cover = name
                db.commit()
        done.add(game_id)
    return {"covers": len(done), "failed": failed}

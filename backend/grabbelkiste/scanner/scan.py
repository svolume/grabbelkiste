"""Scan a root folder: list its files, detect units, bring the database in line.

Only ever reads from disk.
"""

import logging
import os
import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from grabbelkiste import archives
from grabbelkiste.covers import covers_waiting, find_covers
from grabbelkiste.library import edition_from_tags, library_lock, refresh, release_status
from grabbelkiste.models import (
    Game,
    KeptFile,
    Platform,
    Release,
    RootFolder,
    Unit,
    UnitFile,
    utcnow,
)
from grabbelkiste.scanner import units as detection
from grabbelkiste.scanner.discs import identify_iso
from grabbelkiste.scanner.platforms import ARCHIVES, PlatformInfo, PlatformResolver
from grabbelkiste.scanner.units import FileEntry, detect_units
from grabbelkiste.tasks import TaskCancelled, TaskContext, TaskFailed

log = logging.getLogger(__name__)

TRASH = ".grabbelkiste-trash"  # our own, see files.py
PART = ".grabbelkiste-part"  # end of the names of files we are not done with, see transfer.py
# Trash and index folders of NAS systems and Windows.
SKIPPED_FOLDERS = {
    "@eadir", "#recycle", "@recycle", "$recycle.bin", "system volume information", "lost+found",
    TRASH,
}  # fmt: skip
MAX_SHEET_BYTES = 1024 * 1024
SETTLE = 120  # seconds without a change after which a file counts as complete
# How browsers, download tools and rsync name what they are not done with.
_UNFINISHED = re.compile(
    r"\.(?:part|partial|crdownload|download|!qb|!ut|aria2|filepart|tmp|temp|opdownload)$"
    r"|/\.[^/]+\.[A-Za-z0-9]{6}$",
    re.I,
)
# What disc images turned out to be, so that a rescan does not have to wake the disks.
_identified: dict[tuple[str, int, int], str | None] = {}


class Listing:
    def __init__(self) -> None:
        self.files: list[FileEntry] = []
        self.unreadable: list[str] = []  # folders, relative to the root
        self.skipped = 0  # files with names that are not valid text
        self.fresh: set[str] = set()  # written to just now, or marked as unfinished
        self.held: list[str] = []  # left out because of that, see hold_back
        self.kept: set[str] = set()  # left out, because sorted in already, see set_aside


def list_files(root: Path, on_progress: Callable[[int], None], start: str = "") -> Listing:
    """List everything below `start`, with paths relative to `root`."""
    listing = Listing()
    pending = [start]
    now = time.time()
    while pending:
        folder = pending.pop()
        on_progress(len(listing.files))
        try:
            with os.scandir(root / folder) as entries:
                for entry in entries:
                    path = f"{folder}/{entry.name}" if folder else entry.name
                    try:
                        path.encode()
                    except UnicodeEncodeError:
                        listing.skipped += 1
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() not in SKIPPED_FOLDERS:
                            pending.append(path)
                        continue
                    if entry.name.endswith(PART):
                        continue
                    try:
                        if entry.is_file():
                            stat = entry.stat()
                            listing.files.append(FileEntry(path, stat.st_size, stat.st_mtime_ns))
                            # Not the time of the last change (mtime): copying may set that to
                            # the original's, while this one cannot be set at all.
                            if 0 <= now - stat.st_ctime < SETTLE or _UNFINISHED.search(path):
                                listing.fresh.add(path)
                    except OSError:
                        listing.unreadable.append(path)
        except OSError:
            if folder == start:
                raise TaskFailed("path_not_readable") from None
            log.warning("Cannot read %s", root / folder)
            listing.unreadable.append(folder)
    return listing


def set_aside(db: Session, folder_id: int, listing: Listing) -> None:
    """Leave out what was sorted in as a link or copy, while the original stays in the inbox."""
    query = select(KeptFile.path, KeptFile.size, KeptFile.mtime_ns)
    known = {tuple(row) for row in db.execute(query.where(KeptFile.root_folder_id == folder_id))}
    if known:
        listing.kept = {f.path for f in listing.files if (f.path, f.size, f.mtime_ns) in known}
        listing.files = [f for f in listing.files if f.path not in listing.kept]


def hold_back(listing: Listing, inbox: str) -> None:
    """Leave out what is still being copied into the inbox.

    Files come one after the other, so a folder in there waits until all of it is done.
    Loose files wait for each other too, since they may be parts of one game.
    """
    prefix = inbox + "/"

    def bundle(path: str) -> str:
        first, _, rest = path[len(prefix) :].partition("/")
        return first if rest else ""

    inside = [f.path for f in listing.files if f.path.startswith(prefix)]
    busy = {bundle(path) for path in inside if path in listing.fresh}
    held = {path for path in inside if bundle(path) in busy}
    listing.files = [f for f in listing.files if f.path not in held]
    listing.held = sorted({prefix + bundle(p) if bundle(p) else p for p in held})


def text_reader(root: Path) -> Callable[[str], str | None]:
    def read(path: str) -> str | None:
        try:
            with open(root / path, "rb") as file:
                data = file.read(MAX_SHEET_BYTES)
        except OSError:
            return None
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("cp1252", errors="replace")

    return read


def _identify_archive(path: Path, resolver: PlatformResolver) -> str | None:
    """By the list of contents: a .zip or .7z with just a .sfc in it is for the Super Nintendo."""
    names = archives.names(path)
    if len(names) > 50:
        return None
    found = set()
    for name in names:
        extension = resolver.extension(name)
        if extension in {".md", ".sh"} and len(names) > 1:
            continue  # rather a readme or a script
        # An .exe or another archive can be anything.
        if extension and extension not in ARCHIVES | {".exe", ".msi"}:
            _, platform = resolver.resolve([], extension, name)
            found.add(platform.slug if platform else None)
    return found.pop() if len(found) == 1 else None


def _disc_identifier(
    root: Path, files: list[FileEntry], resolver: PlatformResolver
) -> Callable[[str], str | None]:
    entries = {f.path: f for f in files}

    def identify(path: str) -> str | None:
        entry = entries[path]
        key = (str(root / path), entry.size, entry.mtime_ns)
        if key not in _identified:
            try:
                if archives.readable(path):
                    _identified[key] = _identify_archive(root / path, resolver)
                else:
                    with open(root / path, "rb") as file:
                        _identified[key] = identify_iso(file)
            except OSError:
                return None
            except (archives.ArchiveError, ValueError):
                _identified[key] = None
        return _identified[key]

    return identify


def make_resolver(db: Session, folder: RootFolder) -> PlatformResolver:
    platforms = [
        PlatformInfo(
            id=p.id,
            slug=p.slug,
            category=p.category,
            folder_names=frozenset({p.slug, *p.folder_aliases}),
            extensions=frozenset(p.extensions),
            name=re.sub(r"\s*[/\\:|]\s*", "-", p.name),  # as it can stand in a path
        )
        for p in db.scalars(select(Platform))
    ]
    return PlatformResolver(platforms, folder.platform_id, Path(folder.path).name)


def scan_root_folder(
    context: TaskContext,
    params: dict[str, Any],
    on_arrival: Callable[[list[str]], None] = lambda lines: None,
) -> dict[str, Any]:
    """Background task: scan a root folder, or just the inbox in it.

    `on_arrival` is told what is new in the inbox.
    """
    folder_id = params["root_folder_id"]
    with Session(context.engine) as db:
        folder = db.get(RootFolder, folder_id)
        if folder is None:
            raise TaskCancelled
        root = Path(folder.path)
        resolver = make_resolver(db, folder)
        inbox = folder.inbox
    only = inbox if params.get("inbox") else None
    if params.get("inbox") and inbox is None:
        raise TaskCancelled

    listing = list_files(root, lambda count: context.progress("listing", count), only or "")
    with Session(context.engine) as db:
        set_aside(db, folder_id, listing)
    if inbox:
        hold_back(listing, inbox)
    context.progress("detecting", len(listing.files), force=True)
    found, ignored = detect_units(
        listing.files,
        resolver,
        text_reader(root),
        _disc_identifier(root, listing.files, resolver),
        inbox,
    )
    covers = find_covers((f.path for f in listing.files), found, resolver, inbox)
    context.progress("saving", len(found), force=True)

    with library_lock, Session(context.engine) as db:
        before = _in_inbox(db, folder_id, inbox)
        counts = _save(db, folder_id, found, listing, covers, only)
        refresh(db)
        arrived = _describe_new(db, _in_inbox(db, folder_id, inbox) - before)
        context.check()
        db.commit()
        if counts.pop("lost"):
            # Something from the library has left the inbox. Only a full scan finds it again.
            context.enqueue("scan", {"root_folder_id": folder_id}, str(root))
        if covers_waiting(db):
            context.enqueue("covers", {}, "")
    if arrived:
        on_arrival(arrived)
    return {
        "files": len(listing.files),
        "units": len(found),
        "ignored": ignored,
        "skipped": listing.skipped,
        "unreadable": len(listing.unreadable),
        **counts,
    }


def _save(
    db: Session,
    folder_id: int,
    found: list[detection.Unit],
    listing: Listing,
    covers: dict[str, str],
    only: str | None,
) -> dict[str, int]:
    """`only` says that nothing but this folder was looked at."""
    query = select(Unit).where(Unit.root_folder_id == folder_id).options(selectinload(Unit.files))
    if only:
        query = query.where(Unit.path.startswith(only + "/", autoescape=True))
    existing = {unit.path: unit for unit in db.scalars(query)}
    # An unmounted disk looks like an empty folder. Do not forget everything because of it.
    # With an inbox there is no doubt: if it were unmounted, it would not be there at all.
    if existing and not listing.files and not listing.held and not listing.kept and not only:
        raise TaskFailed("root_folder_empty")
    folder = db.get(RootFolder, folder_id)
    if folder is None:
        raise TaskCancelled

    # What lies in an unreadable folder is unknown, not gone. Nor is what is being written.
    unknown = listing.unreadable + listing.held

    def hidden(path: str) -> bool:
        return any(path == u or path.startswith(u + "/") for u in unknown)

    for file in db.scalars(select(KeptFile).where(KeptFile.root_folder_id == folder_id)):
        looked_at = not only or file.path.startswith(only + "/")
        if looked_at and file.path not in listing.kept and not hidden(file.path):
            db.delete(file)  # gone, or something new under the same name

    kept = {
        path: unit
        for path, unit in existing.items()
        if unknown and (hidden(path) or any(hidden(f.path) for f in unit.files))
    }
    kept_files = {f.path for unit in kept.values() for f in unit.files}
    units = {
        unit.path: unit
        for unit in found
        if unit.path not in kept and not any(f.path in kept_files for f in unit.files)
    }

    removed = {p: u for p, u in existing.items() if p not in units and p not in kept}
    _follow_moves(existing, removed, units)
    lost = 0
    if only:
        for path in [path for path, unit in removed.items() if unit.release_id is not None]:
            lost += not removed.pop(path).missing
    changed = [
        path
        for path, unit in units.items()
        if path in existing and _signature(existing[path].files) != _signature(unit.files)
    ]
    # Clear old files first: one may have moved from one unit to another.
    gone = 0
    for unit in removed.values():
        if unit.release_id is None:
            db.delete(unit)
            gone += 1
        else:  # part of the library, so say that it is missing instead of forgetting it
            gone += not unit.missing
            unit.missing = True
            unit.files.clear()
    for path in changed:
        existing[path].files.clear()
        existing[path].dump, existing[path].dump_names = None, []
    db.flush()

    added = 0
    for path, unit in units.items():
        row = existing.get(path)
        if row is None:
            row = Unit(root_folder_id=folder_id, overrides={}, game_title="", title_key="")
            row.review = []
            db.add(row)
            added += 1
        if path not in existing or path in changed:
            row.files = [
                UnitFile(root_folder_id=folder_id, path=f.path, size=f.size, mtime_ns=f.mtime_ns)
                for f in unit.files
            ]
        _describe(row, unit)
        row.cover_path = covers.get(path)
    if not only:
        folder.last_scanned_at = utcnow()
    db.flush()
    return {"added": added, "changed": len(changed), "removed": gone, "lost": lost}


def _in_inbox(db: Session, folder_id: int, inbox: str | None) -> set[str]:
    """Paths of what waits there for being imported."""
    if inbox is None:
        return set()
    query = select(Unit.path).where(
        Unit.root_folder_id == folder_id,
        Unit.path.startswith(inbox + "/", autoescape=True),
        Unit.release_id.is_(None),
        Unit.ignored.is_(False),
    )
    return set(db.scalars(query))


def _describe_new(db: Session, paths: set[str]) -> list[str]:
    """A line for each entry, "Comet Kart, Super Nintendo, [wish]" for example."""
    if not paths:
        return []
    wishes = {
        tuple(row)
        for row in db.execute(
            select(Game.title_key, Release.platform_id)
            .join(Release.game)
            .where(release_status() == "wanted")
        )
    }
    names = dict(db.execute(select(Platform.id, Platform.name)).all())
    rows = [u for u in db.scalars(select(Unit).order_by(Unit.title_key)) if u.path in paths]
    lines = []
    for unit in rows:
        line = unit.game_title + (f", {names[unit.platform_id]}" if unit.platform_id else "")
        wish = (unit.title_key, unit.platform_id) in wishes
        lines.append(f"{line}, [wish]" if wish else line)
    return list(dict.fromkeys(lines))


def _signature(files) -> set[tuple[str, int, int]]:
    return {(f.path, f.size, f.mtime_ns) for f in files}


def _follow_moves(
    existing: dict[str, Unit], removed: dict[str, Unit], units: dict[str, detection.Unit]
) -> None:
    """Keep corrections and library entries when files were renamed or regrouped.

    Moves entries of `removed` to their new path in `existing`.
    """
    worth_keeping = {
        path: unit
        for path, unit in removed.items()
        if unit.files and (unit.release_id or unit.overrides or unit.ignored)
    }
    if not worth_keeping:
        return

    def content(files) -> tuple:
        return tuple(sorted((f.size, f.mtime_ns) for f in files))

    new = {path: unit for path, unit in units.items() if path not in existing}
    by_file = {f.path: path for path, unit in new.items() for f in unit.files}
    by_content: dict[tuple, list[str]] = defaultdict(list)
    for path, unit in new.items():
        by_content[content(unit.files)].append(path)
    old_contents = Counter(content(unit.files) for unit in removed.values())

    for old_path, row in worth_keeping.items():
        # Regrouped: a playlist or an earlier disc was added to the same files.
        homes = {by_file.get(f.path) for f in row.files}
        target = homes.pop() if len(homes) == 1 else None
        if target is None:
            # Renamed: size and time of every file are the same, and no other unit's are.
            key = content(row.files)
            if len(by_content[key]) == 1 and old_contents[key] == 1:
                target = by_content[key][0]
        if target is not None and target not in existing:
            existing[target] = row
            del removed[old_path]


def _describe(row: Unit, unit: detection.Unit) -> None:
    row.path = unit.path
    row.kind = unit.kind
    row.issues = unit.issues
    row.file_count = len(unit.files)
    row.size = sum(f.size for f in unit.files)
    row.missing = False
    kind = unit.extra if unit.name.role == "extra" else None
    if row.release_id is not None:
        # What it is was settled on import. Extras from before there were kinds get one.
        if row.role == "extra" and row.extra_kind is None and "extra_kind" not in row.overrides:
            row.extra_kind = kind or "other"
        return
    detected = {
        "title": unit.name.title,
        "platform_id": unit.platform.id if unit.platform else None,
        "role": unit.name.role,
        "extra_kind": kind,
        "version": unit.name.version,
        "from_version": unit.name.from_version,
        "year": unit.name.year,
        "regions": unit.name.regions,
        "languages": unit.name.languages,
        "external_id": unit.name.external_id,
        "edition": edition_from_tags(unit.name.tags),
        "tags": unit.name.tags,
    }
    # The game title is settled afterwards, in refresh.
    corrections = {k: v for k, v in row.overrides.items() if k != "game_title"}
    for field, value in (detected | corrections).items():
        setattr(row, field, value)

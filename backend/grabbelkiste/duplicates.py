"""Find units with the same content, whatever they are called.

Reading whole collections takes hours, so it goes in three steps: only units of the same
size are compared at all, then a few places in each large file, and only what still looks
the same is read in full. Only the last step counts as proof.

A hash belongs to a file as it was scanned. If the file changes, the scan replaces its
row and the hash is gone with it.
"""

import hashlib
import logging
import os
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from grabbelkiste.models import Release, RootFolder, Unit, UnitFile
from grabbelkiste.organize import misplacement
from grabbelkiste.scanner.scan import make_resolver
from grabbelkiste.tasks import TaskContext

log = logging.getLogger(__name__)

BLOCK = 1024 * 1024
SAMPLED_FROM = 8 * BLOCK  # smaller files are quicker read in full


@dataclass(frozen=True)
class _File:
    id: int
    unit_id: int
    root_id: int
    path: str
    size: int
    mtime_ns: int
    sample: str | None
    sha1: str | None


@dataclass
class Copy:
    unit: Unit
    folder: str  # of its root folder


@dataclass
class Group:
    key: str
    copies: list[Copy]  # the one to keep first
    size: int  # of one copy

    @property
    def differs(self) -> bool:
        """Filed as different things: the same soundtrack for Windows and Linux, say."""
        return (
            len({(c.unit.platform_id, c.unit.title_key, c.unit.role) for c in self.copies}) > 1
            or len({c.unit.release_id for c in self.copies if c.unit.release_id}) > 1
        )


def _load(db: Session) -> dict[int, list[_File]]:
    """The files of all units that are on disk, by unit."""
    rows = db.execute(
        select(
            UnitFile.id, UnitFile.unit_id, UnitFile.root_folder_id, UnitFile.path, UnitFile.size,
            UnitFile.mtime_ns, UnitFile.sample, UnitFile.sha1,
        )
        .join(Unit, Unit.id == UnitFile.unit_id)
        .where(Unit.missing.is_(False))
    )  # fmt: skip
    units = defaultdict(list)
    for row in rows:
        units[row.unit_id].append(_File(*row))
    return units


def _alike(units: dict[int, list[_File]], mark: Callable[[_File], Any]) -> dict[int, list[_File]]:
    """Only the units that share all their marks with another one."""
    groups = defaultdict(list)
    for unit_id, files in units.items():
        if sum(f.size for f in files):
            groups[tuple(sorted((f.size, mark(f) or "") for f in files))].append(unit_id)
    return {i: units[i] for ids in groups.values() if len(ids) > 1 for i in ids}


def _to_sample(units: dict[int, list[_File]]) -> list[_File]:
    same_size = _alike(units, lambda f: None)
    files = (f for group in same_size.values() for f in group)
    return [f for f in files if f.size >= SAMPLED_FROM and not f.sample]


def _to_read(units: dict[int, list[_File]]) -> list[_File]:
    """What has to be read in full. Complete only once everything is sampled."""
    alike = _alike(units, lambda f: f.sample)
    return [f for group in alike.values() for f in group if not f.sha1]


def count_open(db: Session) -> int:
    """How many files a search would still have to look at."""
    units = _load(db)
    return len({f.id for f in _to_sample(units)} | {f.id for f in _to_read(units)})


def find(db: Session, prefer: tuple[int, str] | None = None) -> list[Group]:
    """Units with proven same content, the largest first.

    The copy to keep is one in the folder `prefer`, else one that lies where the naming
    templates want it, else one in the library with a short path.
    """
    by_content = defaultdict(list)
    for unit_id, files in _load(db).items():
        if all(f.sha1 for f in files) and sum(f.size for f in files):
            by_content[tuple(sorted(f.sha1 for f in files))].append(unit_id)
    same = {content: ids for content, ids in by_content.items() if len(ids) > 1}
    roots = dict(db.execute(select(RootFolder.id, RootFolder.path)).all())
    wanted = {i for ids in same.values() for i in ids}
    units = {u.id: u for u in db.scalars(select(Unit)) if u.id in wanted} if wanted else {}

    away = _misplaced(db, [[units[i] for i in ids if i in units] for ids in same.values()])

    def rank(unit: Unit) -> tuple:
        preferred = prefer is not None and is_below(unit, prefer)
        return (
            not preferred, away.get(unit.id, 2), unit.release_id is None, unit.path.count("/"),
            len(unit.path), unit.path, unit.id,
        )  # fmt: skip

    groups = []
    for content, ids in same.items():
        # While copies go to the trash, some may have vanished since the first query.
        copies = sorted((units[i] for i in ids if i in units), key=rank)
        if len(copies) < 2:
            continue
        key = hashlib.sha1("".join(content).encode()).hexdigest()
        groups.append(
            Group(key, [Copy(u, roots[u.root_folder_id]) for u in copies], copies[0].size)
        )
    return sorted(groups, key=lambda g: (-g.size * (len(g.copies) - 1), g.copies[0].unit.path))


def _misplaced(db: Session, groups: list[list[Unit]]) -> dict[int, int]:
    """How far each copy is from its place. What is not imported counts as what its twin is."""
    wanted: dict[int, dict[int, Release]] = defaultdict(dict)
    for copies in groups:
        known = min((u for u in copies if u.release), key=lambda u: (u.path, u.id), default=None)
        if known:
            for unit in copies:
                wanted[unit.root_folder_id][unit.id] = unit.release or known.release
    result = {}
    for folder_id, releases in wanted.items():
        resolver = make_resolver(db, db.get(RootFolder, folder_id))
        result |= misplacement(db, folder_id, resolver, releases)
    return result


def is_below(unit: Unit, folder: tuple[int, str]) -> bool:
    root_id, path = folder
    return unit.root_folder_id == root_id and unit.path.startswith(path + "/" if path else "")


def folders_of(groups: Iterable[Group], limit: int = 20) -> list[tuple[int, str, int]]:
    """Folders that hold copies, to choose which to keep: (root folder, path, count)."""
    counts: Counter[tuple[int, str]] = Counter()
    for group in groups:
        for copy in group.copies:
            parts = copy.unit.path.split("/")[:-1]
            for depth in range(1, len(parts) + 1):
                counts[copy.unit.root_folder_id, "/".join(parts[:depth])] += 1
    many = [(root_id, path, n) for (root_id, path), n in counts.most_common(limit) if n > 1]
    return sorted(many, key=lambda f: (f[0], f[1]))


# --- reading ---


class _Changed(Exception):
    """The file is no longer what was scanned."""


def _check_unchanged(file, expected: _File) -> None:
    stat = os.fstat(file.fileno())
    if (stat.st_size, stat.st_mtime_ns) != (expected.size, expected.mtime_ns):
        raise _Changed


def _sample(path: Path, expected: _File) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as file:
        _check_unchanged(file, expected)
        for start in (0, expected.size // 2, expected.size - BLOCK):
            file.seek(start)
            digest.update(file.read(BLOCK))
    return digest.hexdigest()


def _read(path: Path, expected: _File, on_read: Callable[[int], None]) -> str:
    digest = hashlib.sha1()
    with open(path, "rb", buffering=0) as file:
        _check_unchanged(file, expected)
        while block := file.read(BLOCK):
            digest.update(block)
            on_read(len(block))
        _check_unchanged(file, expected)
        # Do not push everything else out of the server's memory.
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(file.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    return digest.hexdigest()


def search(context: TaskContext, _params: dict[str, Any]) -> dict[str, Any]:
    """Background task: hash whatever could be a duplicate. Goes on where it left off."""
    with Session(context.engine) as db:
        roots = {i: Path(p) for i, p in db.execute(select(RootFolder.id, RootFolder.path))}
        todo = _to_sample(_load(db))
    skipped: set[int] = set()

    def store(file: _File, **values: str) -> None:
        with Session(context.engine) as db:
            db.execute(
                update(UnitFile)
                .where(UnitFile.id == file.id, UnitFile.mtime_ns == file.mtime_ns)
                .values(**values)
            )
            db.commit()

    for number, file in enumerate(todo):
        context.progress("sampling", number * 100 // len(todo))
        try:
            store(file, sample=_sample(roots[file.root_id] / file.path, file))
        except (OSError, _Changed):
            log.warning("Cannot compare %s", roots[file.root_id] / file.path)
            skipped.add(file.id)

    with Session(context.engine) as db:
        units = _load(db)
        # Without a sample nothing is known about a file, so its unit is left out.
        units = {i: files for i, files in units.items() if not skipped & {f.id for f in files}}
        todo = _to_read(units)
    total = sum(f.size for f in todo) or 1
    done = 0

    def on_read(size: int) -> None:
        nonlocal done
        done += size
        context.progress("reading", done * 100 // total)

    for file in todo:
        context.check()
        before = done
        try:
            store(file, sha1=_read(roots[file.root_id] / file.path, file, on_read))
        except (OSError, _Changed):
            log.warning("Cannot compare %s", roots[file.root_id] / file.path)
            skipped.add(file.id)
            done = before + file.size
    with Session(context.engine) as db:
        groups = find(db)
    return {
        "groups": len(groups),
        "size": sum(g.size * (len(g.copies) - 1) for g in groups if not g.differs),
        "skipped": len(skipped),
    }


def twin_is_there(db: Session, unit: Unit, twin_id: int) -> bool:
    """Look again right before a copy goes: is the other one really still there?"""
    twin = db.get(Unit, twin_id)
    if twin is None or twin.missing or twin.id == unit.id:
        return False
    content = sorted(f.sha1 or "" for f in twin.files)
    if not content or "" in content or content != sorted(f.sha1 or "" for f in unit.files):
        return False
    root = Path(db.get(RootFolder, twin.root_folder_id).path)
    for file in twin.files:
        try:
            stat = (root / file.path).stat()
        except OSError:
            return False
        if (stat.st_size, stat.st_mtime_ns) != (file.size, file.mtime_ns):
            return False
    return True


_FILED = (
    "release_id", "game_title", "title_key", "title", "platform_id", "role", "version",
    "from_version", "year", "regions", "languages", "edition", "external_id", "overrides",
    "tags", "keep",
)  # fmt: skip


def take_place(unit: Unit, twin: Unit) -> None:
    """The copy that stays takes over what the library knows about the one that goes."""
    if unit.release_id is not None and twin.release_id is None:
        for name in _FILED:
            setattr(twin, name, getattr(unit, name))
        twin.ignored = False

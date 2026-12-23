"""Compare files with the known good dumps of the DAT files.

Only contents count, never names. Two things keep the reading short: a file whose size is
in no DAT file cannot be a known dump, and what the search for duplicates has already read
is not read again. What was found out about a file stays with it, so after adding another
DAT file only what has become a candidate is read.

`Unit.dump` says how a unit compares:
- good: exactly a known dump (or several, for a game on several discs)
- bad: known, but the only known dump of it is a bad one
- partial: some files of it are known, others are not, or some are missing
- unknown: not in the DAT files. Altered, damaged, or just not listed.
- damaged: the archive cannot be read
- unsupported: a format that does not hold the original data as it was
- None: not known yet
"""

import hashlib
import logging
import os
import posixpath
import zlib
from array import array
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from grabbelkiste import archives
from grabbelkiste.dats import NO_DATA
from grabbelkiste.library import library_lock, title_key
from grabbelkiste.models import Dat, DatGame, DatRom, RootFolder, Unit, UnitFile
from grabbelkiste.organize import clean
from grabbelkiste.tasks import TaskContext

log = logging.getLogger(__name__)

BLOCK = 1024 * 1024
# Compressed, converted or unpacked: the original cannot be told from the bytes.
UNSUPPORTED = frozenset({
    ".chd", ".cso", ".ciso", ".rvz", ".gcz", ".wia", ".wbfs", ".pbp", ".nsz",
    ".xcz", ".wux", ".wua", ".zar", ".lha",
})  # fmt: skip
UNSUPPORTED_KINDS = ("folder", "installer", "archive_parts")
# Headers that copiers and emulators put in front. Some DAT files count them, some do not.
_HEADERS = {
    ".nes": (16, b"NES\x1a"), ".fds": (16, b"FDS\x1a"), ".a78": (128, b"\x01ATARI7800"),
    ".lnx": (64, b"LYNX"), ".smc": (512, b""), ".sfc": (512, b""), ".swc": (512, b""),
    ".fig": (512, b""), ".pce": (512, b""),
}  # fmt: skip
# The first bytes of a Nintendo 64 game tell the byte order. DAT files have the first one.
_N64 = {b"\x80\x37\x12\x40": None, b"\x37\x80\x40\x12": "H", b"\x40\x12\x37\x80": "I"}


# --- what the DAT files say ---


@dataclass
class _Game:
    id: int
    name: str
    roms: int = 0


@dataclass
class _Known:
    """The dumps known for one platform."""

    games: dict[int, _Game] = field(default_factory=dict)
    sizes: set[int] = field(default_factory=set)
    crc_sizes: set[int] = field(default_factory=set)  # where only the checksum is known
    by_sha1: dict[str, list[tuple[int, int, bool]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    by_crc: dict[tuple[int, str], list[tuple[int, int, bool]]] = field(
        default_factory=lambda: defaultdict(list)
    )

    def find(self, size: int, sha1: str | None, crc: str | None) -> list[tuple[int, int, bool]]:
        """(rom, game, whether it is a bad dump) for each place where this content is listed."""
        found = self.by_sha1.get(sha1, []) if sha1 else []
        return found or (self.by_crc.get((size, crc), []) if crc else [])


def _load_known(db: Session, platform_id: int) -> _Known:
    known = _Known()
    rows = db.execute(
        select(
            DatRom.id, DatRom.size, DatRom.crc, DatRom.sha1, DatRom.bad, DatGame.id, DatGame.name
        )
        .join(DatGame, DatGame.id == DatRom.game_id)
        .join(Dat, Dat.id == DatGame.dat_id)
        .where(Dat.platform_id == platform_id)
        .order_by(DatRom.id)
    )
    for rom_id, size, crc, sha1, bad, game_id, name in rows:
        game = known.games.setdefault(game_id, _Game(game_id, name))
        game.roms += 1
        known.sizes.add(size)
        place = (rom_id, game_id, bad)
        if sha1:
            known.by_sha1[sha1].append(place)
        else:  # otherwise the checksum could only contradict the better hash
            known.crc_sizes.add(size)
            known.by_crc[size, crc].append(place)
    return known


def covered_platforms(db: Session) -> set[int]:
    return set(db.scalars(select(Dat.platform_id).where(Dat.platform_id.is_not(None))))


# --- what is in a file ---


def _header_length(name: str, size: int) -> int:
    """The length of a header it may have, going by name and size."""
    length, magic = _HEADERS.get(posixpath.splitext(name)[1].lower(), (0, b""))
    return length if magic or size % 1024 == length else 0


def _is_candidate(name: str, size: int, known: _Known) -> bool:
    return size in known.sizes or size - _header_length(name, size) in known.sizes


def _is_n64(name: str) -> bool:
    return _extension(name) in (".z64", ".n64", ".v64")


def _is_read(content: dict[str, Any]) -> bool:
    return bool(content.get("sha1"))


def _hash(file: IO[bytes], name: str, size: int, on_read: Callable[[int], None]) -> dict[str, Any]:
    """Hashes of the whole content, and of it without header or in the usual byte order."""
    sha1, crc = hashlib.sha1(), 0
    bare_sha1, bare_crc = hashlib.sha1(), 0
    block = file.read(BLOCK)
    skip = _header_length(name, size)
    magic = _HEADERS.get(posixpath.splitext(name)[1].lower(), (0, b""))[1]
    if skip and not block.startswith(magic):
        skip = 0
    order = None
    if _is_n64(name) and size % 4 == 0:
        order = _N64.get(block[:4])
    differs = bool(skip or order)
    first = True
    while block:
        sha1.update(block)
        crc = zlib.crc32(block, crc)
        if differs:
            bare = block[skip:] if first else block
            if order:
                words = array(order, bare)
                words.byteswap()
                bare = words.tobytes()
            bare_sha1.update(bare)
            bare_crc = zlib.crc32(bare, bare_crc)
        first = False
        on_read(len(block))
        block = file.read(BLOCK)
    result: dict[str, Any] = {
        "name": name, "size": size, "sha1": sha1.hexdigest(), "crc": f"{crc:08x}",
    }  # fmt: skip
    if differs:
        result["bare"] = {
            "size": size - skip, "sha1": bare_sha1.hexdigest(), "crc": f"{bare_crc:08x}",
        }  # fmt: skip
    return result


def _look_into(
    path: Path, file: UnitFile, known: _Known, on_read: Callable[[int], None]
) -> list[dict[str, Any]]:
    """Read what could be a known dump; of the rest just note the size."""
    with open(path, "rb") as source:
        stat = os.fstat(source.fileno())
        if (stat.st_size, stat.st_mtime_ns) != (file.size, file.mtime_ns):
            raise OSError("changed since the last scan")
        if not _is_archive(file.path):
            found = [_hash(source, posixpath.basename(file.path), file.size, on_read)]
            if hasattr(os, "posix_fadvise"):  # do not push everything else out of memory
                os.posix_fadvise(source.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            return found
        found = []
        try:
            for path_in, size, read in archives.members(path):
                name = posixpath.basename(path_in)
                if not name or not size or _extension(name) in NO_DATA:
                    continue
                if _is_candidate(name, size, known):
                    with read() as member:
                        found.append(_hash(member, name, size, lambda _size: None))
                else:
                    found.append({"name": name, "size": size})
        except archives.ArchiveError as error:
            return [{"error": str(error)}]
        on_read(file.size)
        return found


def _extension(path: str) -> str:
    return posixpath.splitext(path)[1].lower()


def _is_archive(path: str) -> bool:
    """Any archive whose members can be read, not only .zip."""
    return archives.readable(path)


def _data_files(unit: Unit) -> list[UnitFile]:
    return [f for f in unit.files if f.size and _extension(f.path) not in NO_DATA]


def _is_supported(unit: Unit, files: list[UnitFile]) -> bool:
    return (
        bool(files)
        and unit.kind not in UNSUPPORTED_KINDS
        and not any(_extension(f.path) in UNSUPPORTED for f in files)
    )


def _contents(file: UnitFile, known: _Known) -> list[dict[str, Any]] | None:
    """What is in the file, or None if it first has to be read for that."""
    if _is_archive(file.path):
        contents = file.contents
        if contents is None:
            return None
    else:
        contents = file.contents or [
            {"name": posixpath.basename(file.path), "size": file.size, "sha1": file.sha1}
        ]
    for content in contents:
        if "error" in content:
            continue
        name, size = content["name"], content["size"]
        if not _is_candidate(name, size, known):
            continue
        if not _is_read(content):
            return None
        # The search for duplicates only left a hash of the whole. Mostly that settles it.
        if "crc" not in content and not known.find(size, content["sha1"], None):
            if size in known.crc_sizes or _header_length(name, size) or _is_n64(name):
                return None
    return contents


# --- judging ---


def _judge(unit: Unit, known: _Known) -> tuple[str | None, list[str]]:
    files = _data_files(unit)
    if not _is_supported(unit, files):
        return "unsupported", []
    contents: list[dict[str, Any]] = []
    for file in files:
        found = _contents(file, known)
        if found is None:
            return None, []
        contents += found
    if errors := {c["error"] for c in contents if "error" in c}:
        return min(errors), []  # "damaged" comes before "unsupported"

    # Which dumps each piece of content belongs to. Games can share one, a silent track say.
    places: list[list[tuple[int, int, bool]]] = []
    for content in contents:
        found = known.find(content["size"], content.get("sha1"), content.get("crc"))
        if not found and (bare := content.get("bare")):
            found = known.find(bare["size"], bare["sha1"], bare["crc"])
        places.append(found)

    stem = _stem(unit.path)
    left = set(range(len(places)))
    names: list[str] = []
    complete, bad = True, False
    while True:
        roms: dict[int, set[int]] = defaultdict(set)
        for index in left:
            for rom_id, game_id, _ in places[index]:
                roms[game_id].add(rom_id)
        if not roms:
            break
        best = min(
            roms,
            key=lambda i: (
                len(roms[i]) < known.games[i].roms, -len(roms[i]),
                clean(known.games[i].name).casefold() != stem, i,
            ),
        )  # fmt: skip
        game = known.games[best]
        names.append(game.name)
        complete &= len(roms[best]) == game.roms
        for index in list(left):
            if mine := [is_bad for _, game_id, is_bad in places[index] if game_id == best]:
                bad |= all(mine)
                left.discard(index)
    names = sorted(set(names))
    if not names:
        return "unknown", []
    if left or not complete:
        return "partial", names
    return ("bad" if bad else "good"), names


def _stem(path: str) -> str:
    name = posixpath.basename(path)
    return clean(posixpath.splitext(name)[0]).casefold()


def is_misnamed(unit: Unit) -> bool:
    """Whether a good dump is called something else than in the DAT file."""
    return (
        unit.dump == "good"
        and unit.kind == "single"
        and len(unit.dump_names) == 1
        and clean(unit.dump_names[0]).casefold() != _stem(unit.path)
    )


def judge_platforms(db: Session, platform_ids: Iterable[int]) -> None:
    """Compare again with what is known about the files. Reads none."""
    covered = covered_platforms(db)
    for platform_id in platform_ids:
        if platform_id not in covered:
            db.execute(
                update(Unit)
                .where(Unit.platform_id == platform_id)
                .values(dump=None, dump_names=[])
                .execution_options(synchronize_session=False)
            )
            continue
        known = _load_known(db, platform_id)
        for unit in _units(db, platform_id):
            dump, names = _judge(unit, known)
            if (unit.dump, unit.dump_names) != (dump, names):
                unit.dump, unit.dump_names = dump, names
    db.flush()


def _units(db: Session, platform_id: int) -> Iterator[Unit]:
    return db.scalars(
        select(Unit)
        .where(Unit.platform_id == platform_id, Unit.missing.is_(False), Unit.ignored.is_(False))
        .options(selectinload(Unit.files))
    )


# --- the task ---


def verify(context: TaskContext, _params: dict[str, Any]) -> dict[str, Any]:
    """Background task: read what could be a known dump. Goes on where it left off."""
    with Session(context.engine) as db:
        roots = {i: Path(p) for i, p in db.execute(select(RootFolder.id, RootFolder.path))}
        platform_ids = covered_platforms(db)
        todo: dict[int, list[UnitFile]] = {}
        for platform_id in platform_ids:
            known = _load_known(db, platform_id)
            todo[platform_id] = [
                file
                for unit in _units(db, platform_id)
                if _is_supported(unit, files := _data_files(unit))
                for file in files
                if _contents(file, known) is None
            ]
    total = sum(f.size for files in todo.values() for f in files) or 1
    done = skipped = 0

    def on_read(size: int) -> None:
        nonlocal done
        done += size
        context.progress("reading", min(done * 100 // total, 100))

    # Small ones first: the cartridges of a whole collection are done before one disc is.
    for platform_id in sorted(todo, key=lambda i: sum(f.size for f in todo[i])):
        with Session(context.engine) as db:
            known = _load_known(db, platform_id)
        try:
            for file in todo[platform_id]:
                context.check()
                before = done
                path = roots[file.root_folder_id] / file.path
                try:
                    contents = _look_into(path, file, known, on_read)
                except OSError as error:
                    log.warning("Cannot check %s: %s", path, error)
                    skipped += 1
                    done = before + file.size
                    continue
                values: dict[str, Any] = {"contents": contents}
                if not _is_archive(file.path):
                    values["sha1"] = contents[0]["sha1"]
                with Session(context.engine) as db:
                    db.execute(
                        update(UnitFile)
                        .where(UnitFile.id == file.id, UnitFile.mtime_ns == file.mtime_ns)
                        .values(**values)
                    )
                    db.commit()
        finally:  # also when cancelled: what has been read counts
            with library_lock, Session(context.engine) as db:
                judge_platforms(db, [platform_id])
                db.commit()
    with Session(context.engine) as db:
        counts: Counter[str | None] = Counter()
        for platform_id in platform_ids:
            counts.update(unit.dump for unit in _units(db, platform_id))
    good, unsupported, unread = counts["good"], counts["unsupported"], counts[None]
    other = counts.total() - good - unsupported - unread
    return {"good": good, "other": other, "unsupported": unsupported, "skipped": skipped}


# --- what is missing ---


@dataclass
class Title:
    title: str
    key: str
    regions: list[str]
    dumps: list[str]


def titles(db: Session, platform_id: int) -> tuple[list[Title], set[str]]:
    """The games known for a platform, and the keys of those that are there.

    A game counts as there in any version, and by its name, too: an altered dump is listed
    as such elsewhere, that does not make the game missing.
    """
    rows = db.execute(
        select(DatGame.name, DatGame.title, DatGame.title_key, DatGame.regions, DatGame.special)
        .join(Dat, Dat.id == DatGame.dat_id)
        .where(Dat.platform_id == platform_id)
        .order_by(DatGame.title_key, DatGame.name)
    ).all()
    found: dict[str, Title] = {}
    key_of: dict[str, str] = {}
    for name, title, key, regions, special in rows:
        key_of[name] = key
        if special:
            continue
        entry = found.setdefault(key, Title(title, key, [], []))
        entry.regions = list(dict.fromkeys(entry.regions + regions))
        if name not in entry.dumps:
            entry.dumps.append(name)
    here = set()
    for unit in _units(db, platform_id):
        here |= {unit.title_key, title_key(unit.title)}
        here |= {key_of[name] for name in unit.dump_names if name in key_of}
    return sorted(found.values(), key=lambda t: t.key), here & set(found)

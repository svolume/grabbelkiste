"""Read DAT files: lists of all known dumps of a platform, with their hashes.

There are two formats. No-Intro and Redump publish XML; others, libretro for one, use the
older text format of ClrMamePro. The files come from the user, the app downloads nothing.
"""

import io
import logging
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import IO
from xml.etree import ElementTree

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from grabbelkiste.library import title_key
from grabbelkiste.models import Dat, DatGame, DatRom, Platform, utcnow
from grabbelkiste.scanner.names import parse_name
from grabbelkiste.scanner.platforms import PlatformInfo, PlatformResolver

log = logging.getLogger(__name__)

MAX_BYTES = 512 * 1024 * 1024  # of one DAT file, unpacked
# Sheets describe a disc image. Everyone writes them differently, and they hold no data.
NO_DATA = frozenset({
    ".cue", ".gdi", ".ccd", ".mds", ".m3u", ".sub", ".sbi", ".txt", ".nfo", ".sfv", ".md5",
    ".sha1", ".diz", ".url", ".htm", ".html", ".jpg", ".jpeg", ".png", ".gif", ".pdf", ".xml",
})  # fmt: skip
# Names in DAT files that are no folder name people would use.
_SYSTEMS = {
    "super nintendo entertainment system": "snes",
    "family computer disk system": "nes",
    "mega cd & sega cd": "segacd",
    "pc engine cd & turbografx cd": "pcengine",
    "pc compatible": "windows",
}
_SPECIAL = re.compile(
    r"\[bios\]|\((?:[^()]*\b)?(?:proto(?:type)?|beta|alpha|demo|sample|kiosk|unl|pirate|aftermarket|"
    r"homebrew|program|promo|preview|debug|enhancement chip|bios)\b[^()]*\)",
    re.I,
)
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()"]+')


class BadDat(ValueError):
    pass


@dataclass
class Rom:
    size: int
    crc: str | None
    sha1: str | None
    bad: bool = False


@dataclass
class Entry:
    name: str
    special: bool
    roms: list[Rom] = field(default_factory=list)


@dataclass
class ParsedDat:
    name: str
    version: str | None
    entries: list[Entry]


@dataclass
class Added:
    dats: list[Dat]
    skipped: list[str]  # names of those in a pack that are for none of the platforms here


# --- parsing ---


def _hash(text: str | None, length: int) -> str | None:
    text = (text or "").strip().lower()
    return text if re.fullmatch(rf"[0-9a-f]{{{length}}}", text) else None


def _rom(values: dict[str, str]) -> Rom | None:
    name, size = values.get("name", ""), values.get("size", "")
    status = values.get("status") or values.get("flags") or ""
    if not size.isdecimal() or int(size) == 0 or status == "nodump":
        return None
    # What a clone shares with its parent is usually kept with the parent.
    if "merge" in values or PurePosixPath(name).suffix.lower() in NO_DATA:
        return None
    crc, sha1 = values.get("crc"), _hash(values.get("sha1"), 40)
    crc = _hash(crc.zfill(8), 8) if crc else None
    return Rom(int(size), crc, sha1, status == "baddump") if crc or sha1 else None


def _entry(name: str, category: str | None, roms: list[dict[str, str]]) -> Entry | None:
    found = [rom for rom in map(_rom, roms) if rom]
    if not name or not found:
        return None
    other = bool(category) and category.lower() not in ("games", "game")
    return Entry(name[:512], other or bool(_SPECIAL.search(name)), found)


def _parse_xml(file: IO[bytes]) -> ParsedDat:
    header: dict[str, str] = {}
    entries = []
    root = None
    for event, node in ElementTree.iterparse(file, events=("start", "end")):
        if root is None:
            root = node
            if node.tag != "datafile":
                raise BadDat("dat_invalid")
        if event == "start":
            continue
        if node.tag == "header":
            header = {child.tag: (child.text or "").strip() for child in node}
        elif node.tag in ("game", "machine"):
            entry = _entry(
                node.get("name", ""),
                node.findtext("category"),
                [rom.attrib for rom in node.iter("rom")],
            )
            entries += [entry] if entry else []
            root.clear()  # done with it; large files would fill the memory
    return ParsedDat(header.get("name", ""), header.get("version") or None, entries)


def _tokens(text: str) -> Iterator[str]:
    for match in _TOKEN.finditer(text):
        yield match[0]


def _block(tokens: Iterator[str]) -> Iterator[tuple[str, object]]:
    """Read `key value key ( … ) )` up to the closing bracket."""
    for key in tokens:
        if key == ")":
            return
        value = next(tokens, "")
        if value == "(":
            yield key, dict(_block(tokens)) if key != "rom" else _rom_block(tokens)
        else:
            yield key, re.sub(r"\\(.)", r"\1", value[1:-1]) if value[:1] == '"' else value


def _rom_block(tokens: Iterator[str]) -> dict[str, str]:
    return {key: value for key, value in _block(tokens) if isinstance(value, str)}


def _parse_text(file: IO[bytes]) -> ParsedDat:
    tokens = _tokens(file.read().decode("utf-8-sig", errors="replace"))
    header: dict[str, object] = {}
    entries = []
    for key in tokens:
        if next(tokens, "") != "(":
            raise BadDat("dat_invalid")
        values: dict[str, str] = {}
        roms = []
        for name, value in _block(tokens):
            if name == "rom" and isinstance(value, dict):
                roms.append(value)
            elif isinstance(value, str):
                values.setdefault(name, value)
        if key == "clrmamepro":
            header = values
        elif key in ("game", "machine"):
            entry = _entry(values.get("name", ""), values.get("category"), roms)
            entries += [entry] if entry else []
    return ParsedDat(str(header.get("name", "")), str(header.get("version", "")) or None, entries)


def parse(file: IO[bytes], filename: str = "") -> ParsedDat:
    start = file.read(512).lstrip(b"\xef\xbb\xbf \t\r\n")
    file.seek(0)
    try:
        dat = _parse_xml(file) if start.startswith(b"<") else _parse_text(file)
    except (ElementTree.ParseError, RecursionError, ValueError, LookupError) as error:
        raise BadDat("dat_invalid") from error
    if not dat.entries:
        raise BadDat("dat_invalid")
    dat.name = (dat.name or PurePosixPath(filename).stem or "DAT")[:512]
    dat.version = dat.version[:128] if dat.version else None
    return dat


def _read_all(file: IO[bytes], filename: str) -> Iterator[ParsedDat]:
    """The DAT file itself, or all that are in a ZIP archive."""
    if not zipfile.is_zipfile(file):
        file.seek(0)
        yield parse(file, filename)
        return
    file.seek(0)
    found = False
    try:
        with zipfile.ZipFile(file) as archive:
            for info in archive.infolist():
                if PurePosixPath(info.filename).suffix.lower() not in (".dat", ".xml"):
                    continue
                if info.file_size > MAX_BYTES:
                    raise BadDat("dat_too_large")
                try:
                    dat = parse(io.BytesIO(archive.read(info)), info.filename)
                except BadDat:
                    log.warning("Not a DAT file: %s in %s", info.filename, filename)
                    continue
                found = True
                yield dat
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as error:
        raise BadDat("dat_invalid") from error
    if not found:
        raise BadDat("dat_invalid")


# --- saving ---


def guess_platform(db: Session, name: str) -> int | None:
    """No-Intro and Redump call them "Nintendo - Game Boy Advance"."""
    platforms = db.scalars(select(Platform)).all()
    bare = re.sub(r"\s*\([^)]*\)", "", name).lower()
    for part in reversed(bare.split(" - ")):
        if slug := _SYSTEMS.get(part.strip()):
            return next((p.id for p in platforms if p.slug == slug), None)
    resolver = PlatformResolver(
        PlatformInfo(
            p.id, p.slug, p.category, frozenset({p.slug, *p.folder_aliases}), frozenset(), p.name
        )
        for p in platforms
    )
    platform = resolver.from_folder(name)
    return platform.id if platform else None


def _store(db: Session, parsed: ParsedDat, platform_id: int | None) -> Dat:
    dat = db.scalar(select(Dat).where(Dat.name == parsed.name))
    if dat is None:
        dat = Dat(name=parsed.name, platform_id=platform_id)
        db.add(dat)
    else:  # a newer edition; the platform stays, it may have been chosen by hand
        dat.platform_id = dat.platform_id or platform_id
        db.execute(delete(DatGame).where(DatGame.dat_id == dat.id))
    dat.version, dat.imported_at = parsed.version, utcnow()
    db.flush()
    # Numbered here, as SQLite does not say which row got which number. Nobody else writes
    # in between: the flush above has taken the database's only lock for writing.
    first = (db.scalar(select(func.max(DatGame.id))) or 0) + 1
    games, roms = [], []
    for game_id, entry in enumerate(parsed.entries, first):
        name = parse_name(entry.name)
        games.append(
            {
                "id": game_id,
                "dat_id": dat.id,
                "name": entry.name,
                "title": name.title[:512],
                "title_key": title_key(name.title)[:512],
                "regions": name.regions,
                "special": entry.special,
            }
        )
        roms += [
            {"game_id": game_id, "size": r.size, "crc": r.crc, "sha1": r.sha1, "bad": r.bad}
            for r in entry.roms
        ]
    db.execute(insert(DatGame), games)
    db.execute(insert(DatRom), roms)
    return dat


def add_file(db: Session, file: IO[bytes], filename: str, present: set[int]) -> Added:
    """Save a DAT file, or those of a ZIP archive. Replaces older editions of the same name.

    No-Intro offers all its lists in one pack. Of several, only those for a platform in
    `present` are taken, the ones the collection has something for.
    """
    added = Added([], [])
    waiting: ParsedDat | None = None  # the first one, until it is clear whether it is alone
    several = False
    for number, parsed in enumerate(_read_all(file, filename)):
        if number == 0:
            waiting = parsed
            continue
        several = True
        for dat in filter(None, (waiting, parsed)):
            _add_from_pack(db, dat, present, added)
        waiting = None
    if waiting and not several:
        added.dats.append(_store(db, waiting, guess_platform(db, waiting.name)))
    return added


def _add_from_pack(db: Session, parsed: ParsedDat, present: set[int], added: Added) -> None:
    platform_id = guess_platform(db, parsed.name)
    if platform_id in present:
        added.dats.append(_store(db, parsed, platform_id))
    else:
        added.skipped.append(parsed.name)

"""Put files in a second place while the originals stay, as hard links or copies.

This is for the inbox: a torrent client goes on finding its files where it put them.
Taking it back removes only what is still the same as its original. Used by files.py.

Every new file first gets a name that ends in PART. The scanner does not see those.
"""

import errno
import hashlib
import os
import shutil
from collections.abc import Callable
from pathlib import Path

from grabbelkiste.scanner.scan import PART, SKIPPED_FOLDERS

BLOCK = 8 * 1024 * 1024
_NO_LINKS = {errno.EXDEV, errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP, errno.EMLINK}

Tick = Callable[[int], None]  # told how many bytes were copied; may raise to stop


class MoveFailed(Exception):
    """The argument says why, as a code the frontend translates."""


def part_of(target: Path) -> Path:
    name = hashlib.sha1(target.name.encode(), usedforsecurity=False).hexdigest()[:16]
    return target.with_name(f".{name}{PART}")  # not longer, whatever the length of the name


def files_below(root: Path, path: str) -> list[str]:
    """The file itself, or everything in the folder. Paths are relative to the root folder."""
    top = root / path
    if top.is_symlink():
        raise MoveFailed("is_link")
    if not top.exists():
        raise MoveFailed("file_gone")
    if not top.is_dir():
        return [path]
    found, pending = [], [path]
    while pending:
        folder = pending.pop()
        with os.scandir(root / folder) as entries:
            for entry in entries:
                inside = f"{folder}/{entry.name}"
                if entry.is_symlink():
                    raise MoveFailed("is_link")
                if entry.is_dir():
                    if entry.name.lower() not in SKIPPED_FOLDERS:
                        pending.append(inside)
                elif not entry.name.endswith(PART):
                    found.append(inside)
    return sorted(found)


def _pairs(root: Path, old: str, new: str) -> list[tuple[Path, Path]]:
    return [(root / path, root / (new + path[len(old) :])) for path in files_below(root, old)]


def is_twin(one: Path, other: Path) -> bool:
    """Whether it is the same file, or a copy that nobody has changed since."""
    if one.is_symlink() or other.is_symlink() or not one.is_file() or not other.is_file():
        return False
    if one.samefile(other):
        return True
    a, b = one.stat(), other.stat()
    # Some file systems store times to two seconds only.
    return a.st_size == b.st_size and abs(a.st_mtime_ns - b.st_mtime_ns) <= 2 * 10**9


def _is_free(target: Path) -> bool:
    if not os.path.lexists(target):
        return True
    if target.is_symlink() or not target.is_dir():
        return False
    # Folders without a file, and what `prepare` has put there, are not in the way.
    return all(name.endswith(PART) for _, _, names in os.walk(target) for name in names)


# --- there ---


def _copy_part(source: Path, target: Path, tick: Tick) -> Path:
    """Copy to the name in between. Done already if that has the size and time of the source."""
    part = part_of(target)
    if os.path.lexists(part) and is_twin(source, part):
        return part
    target.parent.mkdir(parents=True, exist_ok=True)
    before = source.stat()
    with open(source, "rb") as reader, open(part, "wb") as writer:
        while block := reader.read(BLOCK):
            writer.write(block)
            tick(len(block))
        writer.flush()
        os.fsync(writer.fileno())
    after = source.stat()
    same = (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns)
    if not same or part.stat().st_size != before.st_size:
        raise MoveFailed("changed_on_disk")
    os.utime(part, ns=(before.st_atime_ns, before.st_mtime_ns))  # last: it says "complete"
    return part


def prepare(root: Path, pairs: list[list[str]], tick: Tick) -> None:
    """Do the slow part of copying, which nobody sees yet."""
    todo = [
        (source, target)
        for old, new in pairs
        for source, target in _pairs(root, old, new)
        if not os.path.lexists(target)
    ]
    if sum(source.stat().st_size for source, _ in todo) > shutil.disk_usage(root).free:
        raise MoveFailed("disk_full")
    for source, target in todo:
        _copy_part(source, target, tick)


def discard(root: Path, pairs: list[list[str]]) -> None:
    """Remove what `prepare` has left."""
    for old, new in pairs:
        try:
            for _, target in _pairs(root, old, new):
                part_of(target).unlink(missing_ok=True)
            if (root / new).is_dir():
                _clear(root / new)
        except (OSError, MoveFailed):
            continue


def place(root: Path, old: str, new: str, mode: str, resumed: bool = False) -> None:
    """Link or copy a file, or a folder with all that is in it: completely or not at all."""
    pairs = _pairs(root, old, new)
    if not resumed and not _is_free(root / new):
        raise MoveFailed("target_taken")
    done: list[Path] = []
    try:
        for source, target in pairs:
            if os.path.lexists(target):
                if resumed and is_twin(source, target):
                    continue  # from before the interruption
                raise MoveFailed("target_taken")
            target.parent.mkdir(parents=True, exist_ok=True)
            if mode == "link":
                _link(source, target)
            else:
                part = _copy_part(source, target, lambda size: None)
                if os.path.lexists(target):
                    raise MoveFailed("target_taken")
                os.rename(part, target)
            done.append(target)
    except (OSError, MoveFailed):
        for target in done:
            target.unlink(missing_ok=True)  # made just now, and the original is there
        discard(root, [[old, new]])
        raise


def _link(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError as error:
        if error.errno in _NO_LINKS:
            raise MoveFailed("no_links") from error
        raise


def can_link(root: Path, inbox: str) -> bool:
    """Try it out: whether a file in the inbox can have a second name outside of it."""
    name = f".{os.urandom(8).hex()}"
    source, target = root / inbox / f"{name}-1{PART}", root / f"{name}-2{PART}"
    try:
        source.touch(exist_ok=False)
    except OSError:
        return True  # not known; sorting in will tell
    try:
        os.link(source, target)
        return source.samefile(target)
    except OSError:
        return False
    finally:
        source.unlink(missing_ok=True)
        target.unlink(missing_ok=True)


# --- and back ---


def take_back(root: Path, here: str, there: str, resumed: bool = False) -> None:
    """Remove the link or copy `here`, as its original is `there`. If that is gone, move it."""
    if resumed and not os.path.lexists(root / here) and os.path.lexists(root / there):
        _clear(root / here)
        return
    pairs = _pairs(root, here, there)
    for copy, original in pairs:
        if os.path.lexists(original) and not is_twin(copy, original):
            raise MoveFailed("target_taken")
    # Renaming can be taken back if something goes wrong halfway. Deleting comes last.
    done: list[tuple[Path, Path]] = []
    try:
        for copy, original in pairs:
            aside = part_of(copy) if os.path.lexists(original) else original
            aside.parent.mkdir(parents=True, exist_ok=True)
            os.rename(copy, aside)
            done.append((copy, aside))
    except OSError:
        for copy, aside in reversed(done):
            os.rename(aside, copy)
        raise
    _clear(root / here)


def _clear(here: Path) -> None:
    """Delete what was set aside, and the folders that are empty then."""
    if not here.is_dir():
        part_of(here).unlink(missing_ok=True)
        return
    for folder, _, names in os.walk(here, topdown=False):
        for name in names:
            if name.endswith(PART):
                (Path(folder) / name).unlink(missing_ok=True)
        try:
            os.rmdir(folder)
        except OSError:
            continue  # something else is in there

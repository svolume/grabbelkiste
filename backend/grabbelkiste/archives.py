"""The table of contents of .zip, .7z and .rar archives, and reading their members.

Nothing is ever unpacked to disk. A .zip has its list at the end, so reading it is cheap.
For .7z and .rar libarchive walks the archive; a member is only decompressed when its
content is read.
"""

import posixpath
import zipfile
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import BinaryIO

import libarchive
from libarchive.exception import ArchiveError as _LibarchiveError

READABLE = frozenset({".zip", ".7z", ".rar"})
_ENCRYPTED = ("passphrase", "encrypt", "password")


class ArchiveError(Exception):
    """The argument is "damaged", or "unsupported" for a password or a rare method."""


def readable(path: str) -> bool:
    return posixpath.splitext(path)[1].lower() in READABLE


def names(path: Path) -> list[str]:
    """The files in the archive, without folders."""
    return [name for name, _size, _read in _walk(path, contents=False)]


def members(path: Path) -> Iterator[tuple[str, int, Callable[[], BinaryIO]]]:
    """Name, size and a way to read each file in the archive, in the archive's order.

    Read a member before going on to the next one: in a .7z or .rar it cannot be read later.
    """
    yield from _walk(path, contents=True)


def _walk(path: Path, contents: bool) -> Iterator[tuple[str, int, Callable[[], BinaryIO]]]:
    if posixpath.splitext(str(path))[1].lower() == ".zip":
        yield from _zip(path)
    else:
        yield from _other(path, contents)


def _zip(path: Path) -> Iterator[tuple[str, int, Callable[[], BinaryIO]]]:
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if not info.is_dir():
                    yield info.filename, info.file_size, lambda info=info: _ZipMember(archive, info)
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise ArchiveError("damaged") from None
    except (RuntimeError, NotImplementedError):  # a password, or a rare compression
        raise ArchiveError("unsupported") from None


def _other(path: Path, contents: bool) -> Iterator[tuple[str, int, Callable[[], BinaryIO]]]:
    try:
        with libarchive.file_reader(str(path)) as archive:
            for entry in archive:
                if entry.isdir or not entry.isfile:
                    continue
                size = entry.size or 0
                if contents:
                    yield entry.pathname, size, lambda entry=entry: _Blocks(entry.get_blocks())
                else:
                    yield entry.pathname, size, _unreadable
    except _LibarchiveError as error:
        raise _translated(error) from None


def _translated(error: _LibarchiveError) -> ArchiveError:
    text = str(error).lower()
    if any(word in text for word in _ENCRYPTED) or "unsupported" in text:
        return ArchiveError("unsupported")
    return ArchiveError("damaged")


class _ZipMember:
    """A member of a .zip whose errors are those of this module."""

    def __init__(self, archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> None:
        self._file = _zip_call(lambda: archive.open(info))

    def read(self, size: int = -1) -> bytes:
        return _zip_call(lambda: self._file.read(size))

    def __enter__(self) -> "_ZipMember":
        return self

    def __exit__(self, *_args: object) -> None:
        self._file.close()


def _zip_call[T](call: Callable[[], T]) -> T:
    try:
        return call()
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise ArchiveError("damaged") from None
    except (RuntimeError, NotImplementedError):  # a password, or a rare compression
        raise ArchiveError("unsupported") from None


def _unreadable() -> BinaryIO:
    raise ArchiveError("unsupported")


class _Blocks:
    """The blocks libarchive hands out, as a file to read from."""

    def __init__(self, blocks: Iterator[bytes]) -> None:
        self._blocks, self._rest = blocks, bytearray()

    def read(self, size: int = -1) -> bytes:
        while size < 0 or len(self._rest) < size:
            try:
                block = next(self._blocks, None)
            except _LibarchiveError as error:
                raise _translated(error) from None
            if block is None:
                break
            self._rest += block
        cut = len(self._rest) if size < 0 else size
        data = bytes(self._rest[:cut])
        del self._rest[:cut]
        return data

    def __enter__(self) -> "_Blocks":
        return self

    def __exit__(self, *_args: object) -> None:
        try:
            for _block in self._blocks:  # libarchive wants the member read to its end
                pass
        except _LibarchiveError:
            pass  # the caller already knows, or does not care

"""Archives for tests: .7z through libarchive, and a .rar written by hand.

Nothing can write a .rar but WinRAR, so this writes the simplest kind of RAR 4 archive
there is: every file stored without compression.
"""

import struct
import zlib
from pathlib import Path

import libarchive


def seven_zip(path: Path, members: dict[str, bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with libarchive.file_writer(str(path), "7zip") as archive:
        for name, data in members.items():
            archive.add_file_from_memory(name, len(data), data)


def rar(path: Path, members: dict[str, bytes]) -> None:
    def block(kind: int, flags: int, body: bytes, data: bytes = b"") -> bytes:
        head = struct.pack("<BHH", kind, flags, 7 + len(body)) + body
        return struct.pack("<H", zlib.crc32(head) & 0xFFFF) + head + data

    out = b"Rar!\x1a\x07\x00" + block(0x73, 0, bytes(6))
    for name, data in members.items():
        raw = name.encode()
        size, crc = len(data), zlib.crc32(data)
        # packed and unpacked size, host, CRC, DOS time, version, "stored", name size, attributes
        body = struct.pack("<IIBIIBBHI", size, size, 0, crc, 0x21, 20, 0x30, len(raw), 0x20)
        out += block(0x74, 0x8000, body + raw, data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out + block(0x7B, 0x4000, b""))

"""Tell from the first bytes of a disc image which system it is for.

An .iso says nothing in its name, but every console marks its discs.
"""

from typing import BinaryIO

_SECTOR = 0x800
_VOLUME = 16 * _SECTOR  # where the description of an ISO 9660 disc starts
# Start of the game partition: plain, and after the video part of three Xbox disc types.
_XBOX_PARTITIONS = (0, 0x18300000, 0x0FD90000, 0x02080000)


def identify_iso(file: BinaryIO) -> str | None:
    """Return the slug of the platform, or None if it cannot be told."""
    head = file.read(_VOLUME + _SECTOR)
    if head[0x1C:0x20] == bytes.fromhex("c2339f3d"):
        return "gamecube"
    if head[0x18:0x1C] == bytes.fromhex("5d1c9ea3"):
        return "wii"
    if head.startswith(b"SEGA SEGASATURN"):
        return "saturn"
    if head.startswith(b"SEGADISCSYSTEM"):
        return "segacd"
    if head[_SECTOR : _SECTOR + 12] == b"PlayStation3":
        return "ps3"
    for start in _XBOX_PARTITIONS:
        file.seek(start + 32 * _SECTOR)
        if file.read(20) == b"MICROSOFT*XBOX*MEDIA":
            # The first generation has its own place for the game, later ones share a format.
            return {0: None, 0x18300000: "xbox"}.get(start, "xbox360")
    volume = head[_VOLUME:]
    if volume[1:6] == b"CD001":
        system = volume[8:40].strip(b" \0")
        if system == b"PSP GAME":
            return "psp"
        if system == b"PLAYSTATION":
            return "ps1" if b"Licensed  by" in head[4 * _SECTOR : 5 * _SECTOR] else "ps2"
        return "windows"
    # A DVD with only the newer file system (UDF).
    return "windows" if volume[1:6] == b"BEA01" else None

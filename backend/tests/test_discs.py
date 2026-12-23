import io

import pytest

from grabbelkiste.scanner.discs import identify_iso


def image(*parts, size=0x9000):
    data = bytearray(size)
    for offset, content in parts:
        data[offset : offset + len(content)] = content
    return io.BytesIO(bytes(data))


def volume(system):
    return (0x8000, b"\x01CD001\x01\0" + system.ljust(32))


@pytest.mark.parametrize(
    ("file", "expected"),
    [
        (image((0x1C, bytes.fromhex("c2339f3d"))), "gamecube"),
        (image((0x18, bytes.fromhex("5d1c9ea3"))), "wii"),
        (image((0x800, b"PlayStation3"), volume(b"")), "ps3"),
        (image(volume(b"PSP GAME")), "psp"),
        (image(volume(b"PLAYSTATION")), "ps2"),
        (image(volume(b"PLAYSTATION"), (0x2000, b"  Licensed  by  ")), "ps1"),
        (image(volume(b"WIN32")), "windows"),
        (image((0x8000, b"\0BEA01")), "windows"),
        (image(), None),
        (io.BytesIO(b"x"), None),
        (
            image((0x2090000, b"MICROSOFT*XBOX*MEDIA"), volume(b""), size=0x2090100),
            "xbox360",
        ),
    ],
)
def test_identify_iso(file, expected):
    assert identify_iso(file) == expected

"""Reading DAT files, and comparing the collection with them."""

import hashlib
import io
import zipfile
import zlib
from xml.sax.saxutils import quoteattr

import pytest
from conftest import do_import, platform_id, rescan, units, wait_for_tasks
from packing import rar, seven_zip
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_files import call

from grabbelkiste import verify
from grabbelkiste.dats import BadDat, guess_platform, parse
from grabbelkiste.models import UnitFile

KART = b"kart" * 64
MOSS = b"moss" * 80


def rom(name, data, **more):
    return {
        "name": name,
        "size": str(len(data)),
        "crc": f"{zlib.crc32(data):08X}",
        "sha1": hashlib.sha1(data).hexdigest().upper(),
        **more,
    }


def dat(system, *games, version="20260101"):
    """An XML file like those of No-Intro. `games` are (name, roms…)."""
    lines = [f"<?xml version='1.0'?><datafile><header><name>{system}</name>"]
    lines.append(f"<version>{version}</version></header>")
    for name, *roms in games:
        lines.append(f"<game name={quoteattr(name)}><description>x</description>")
        for values in roms:
            attributes = " ".join(f"{k}={quoteattr(v)}" for k, v in values.items())
            lines.append(f"<rom {attributes}/>")
        lines.append("</game>")
    return "".join([*lines, "</datafile>"]).encode()


def add(client, data, name="list.dat", status=201):
    response = client.post("/api/v1/dats", params={"name": name}, content=data)
    assert response.status_code == status, response.text
    return response.json()


def check(client):
    call(client, "POST", "/verify")
    task = next(t for t in wait_for_tasks(client) if t["kind"] == "verify")
    assert task["status"] == "done", task
    return task["result"]


def dumps(client, state="pending"):
    items = units(client, state=state, limit=200)["items"]
    return {u["path"].split("/")[-1]: u["dump"] for u in items}


def put(scanned, path, data):
    target = scanned.root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def put_zip(scanned, path, **members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name.replace("__", "."), data)
    put(scanned, path, buffer.getvalue())


SNES = "Nintendo - Super Nintendo Entertainment System"


@pytest.fixture
def snes(client, scanned):
    put(scanned, "snes/Comet Kart (Europe).sfc", KART)
    put(scanned, "snes/moss.sfc", MOSS)
    put(scanned, "snes/Iron Harbor.sfc", b"x" * len(KART))
    put(scanned, "snes/Glacier Peak.sfc", b"a tiny one")
    scanned()
    add(
        client,
        dat(
            SNES,
            ("Comet Kart (Europe)", rom("Comet Kart (Europe).sfc", KART)),
            ("Moss Runner (USA)", rom("Moss Runner (USA).sfc", MOSS)),
            ("Lost Lantern (Japan)", rom("Lost Lantern (Japan).sfc", b"lantern")),
            ("Lost Lantern (USA)", rom("Lost Lantern (USA).sfc", b"lantern2")),
            ("Tin Parade (USA) (Proto)", rom("Tin Parade (USA) (Proto).sfc", b"tin")),
            ("[BIOS] Box (World)", rom("[BIOS] Box (World).bin", b"bios")),
        ),
    )
    return scanned


# --- reading DAT files ---


def test_text_format():
    text = b"""clrmamepro (
        name "Nintendo - Game Boy"
        version "2026.11.14"
    )
    game (
        name "Comet \\"Kart\\" (Europe)"
        release ( name "x" region "Europe" )
        rom ( name "a (b).gb" size 32 crc AB12 sha1 %s )
        rom ( name "nothing.gb" size 32 status nodump )
    )
    game ( name "Empty" )""" % (b"AB" * 20)
    parsed = parse(io.BytesIO(text))
    assert (parsed.name, parsed.version) == ("Nintendo - Game Boy", "2026.11.14")
    [entry] = parsed.entries
    assert entry.name == 'Comet "Kart" (Europe)'
    assert [(r.size, r.crc, r.sha1) for r in entry.roms] == [(32, "0000ab12", "ab" * 20)]


def test_xml_format():
    data = dat("Sega - Saturn", ("A (Europe)", rom("A.bin", KART), rom("A.cue", b"sheet")))
    parsed = parse(io.BytesIO(data))
    assert parsed.name == "Sega - Saturn"
    assert [len(e.roms) for e in parsed.entries] == [1]  # the sheet does not count


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"hello world",
        b"<html><body/></html>",
        b"<datafile><game",
        b"clrmamepro (",
        b"\x00\xff",
    ],
)
def test_other_files_are_refused(client, data):
    with pytest.raises(BadDat):
        parse(io.BytesIO(data))
    assert add(client, data, status=422)["detail"] == "dat_invalid"


@pytest.mark.parametrize(
    "name, slug",
    [
        (SNES, "snes"),
        ("Nintendo - Nintendo Entertainment System (Headered)", "nes"),
        ("Nintendo - Family Computer Disk System (FDS)", "nes"),
        ("Nintendo - Nintendo 64 (BigEndian)", "n64"),
        ("Sega - Mega CD & Sega CD", "segacd"),
        ("Sega - Mega Drive - Genesis", "megadrive"),
        ("Sony - PlayStation 2", "ps2"),
        ("Bandai - WonderSwan", None),
    ],
)
def test_platform_from_name(client, name, slug):
    with Session(client.app.state.engine) as db:
        assert guess_platform(db, name) == (platform_id(client, slug) if slug else None)


def test_pack_brings_only_what_the_collection_has(client, snes):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "hi")
        for system in (SNES, "Nintendo - Game Boy", "Bandai - WonderSwan"):
            archive.writestr(f"{system}.dat", dat(system, ("A", rom("A.x", KART)), version="2"))
    result = add(client, buffer.getvalue(), "pack.zip")
    assert result == {"added": [SNES], "skipped": 2, "without_platform": 0}
    [entry] = client.get("/api/v1/dats").json()  # the newer edition replaced the older one
    assert (entry["version"], entry["games"]) == ("2", 1)


def test_single_zipped_dat_is_always_taken(client):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("x.dat", dat("Bandai - WonderSwan", ("A", rom("A.ws", KART))))
    assert add(client, buffer.getvalue())["without_platform"] == 1


def test_dat_without_platform(client, scanned):
    put(scanned, "gb/Comet Kart.gb", KART)
    scanned()
    add(client, dat("Pocket things", ("Comet Kart", rom("Comet Kart.gb", KART))))
    assert client.get("/api/v1/verify").json() == []
    [entry] = client.get("/api/v1/dats").json()
    assert entry["platform_id"] is None
    call(client, "PATCH", f"/dats/{entry['id']}", 204, platform_id=platform_id(client, "gb"))
    assert check(client)["good"] == 1
    # A newer edition keeps the choice, and without any the result is void.
    add(client, dat("Pocket things", ("Other", rom("Other.gb", MOSS))))
    assert dumps(client) == {"Comet Kart.gb": "unknown"}
    assert client.delete(f"/api/v1/dats/{entry['id']}").status_code == 204
    assert dumps(client) == {"Comet Kart.gb": None}


# --- comparing ---


def test_checks_contents_not_names(client, snes):
    # The size alone shows that this one is no known dump.
    assert dumps(client) == {
        "Comet Kart (Europe).sfc": None, "moss.sfc": None, "Iron Harbor.sfc": None,
        "Glacier Peak.sfc": "unknown",
    }  # fmt: skip
    [summary] = client.get("/api/v1/verify").json()
    assert summary["counts"] == {"open": 3, "unknown": 1}
    assert check(client) == {"good": 2, "other": 2, "unsupported": 0, "skipped": 0}
    assert dumps(client) == {
        "Comet Kart (Europe).sfc": "good", "moss.sfc": "good", "Iron Harbor.sfc": "unknown",
        "Glacier Peak.sfc": "unknown",
    }  # fmt: skip
    [summary] = client.get("/api/v1/verify").json()
    assert (summary["counts"], summary["misnamed"]) == ({"good": 2, "unknown": 2}, 1)
    params = {"platform": platform_id(client, "snes"), "dump": "misnamed"}
    [item] = client.get("/api/v1/verify/units", params=params).json()["items"]
    assert (item["path"], item["dump_names"]) == ("snes/moss.sfc", ["Moss Runner (USA)"])


def test_reads_only_candidates_and_only_once(client, snes, monkeypatch):
    read = []
    original = verify._look_into
    monkeypatch.setattr(
        verify, "_look_into", lambda path, *rest: read.append(path.name) or original(path, *rest)
    )
    check(client)
    assert sorted(read) == ["Comet Kart (Europe).sfc", "Iron Harbor.sfc", "moss.sfc"]
    read.clear()
    check(client)
    assert read == []


def test_uses_hashes_of_the_duplicate_search(client, scanned, monkeypatch):
    for name in ("A", "B"):
        put(scanned, f"gba/{name}/Comet Kart.gba", KART)
        put(scanned, f"gba/{name}/Moss Runner.gba", MOSS)
    scanned()
    call(client, "POST", "/duplicates/search")
    wait_for_tasks(client)
    monkeypatch.setattr(verify, "_look_into", None)
    other = b"!" * len(MOSS)
    add(client, dat("Nintendo - Game Boy Advance", ("K", rom("K", KART)), ("M", rom("M", other))))
    assert dumps(client) == {"Comet Kart.gba": "good", "Moss Runner.gba": "unknown"}


def test_zip_contents(client, snes):
    put_zip(snes, "snes/Comet Kart.zip", kart__sfc=KART, info__txt=b"hello")
    put_zip(snes, "snes/Other.zip", other__sfc=b"other")
    put_zip(snes, "snes/Broken.zip", kart__sfc=KART)
    path = snes.root / "snes/Broken.zip"
    data = bytearray(path.read_bytes())
    data[45] ^= 0xFF  # in the packed data
    path.write_bytes(data)
    put(snes, "snes/Nonsense.zip", b"nonsense")
    put(snes, "snes/Packed.7z", b"7z")
    snes()
    check(client)
    found = dumps(client)
    assert found["Comet Kart.zip"] == "good"
    assert found["Other.zip"] == "unknown"
    assert found["Broken.zip"] == found["Nonsense.zip"] == found["Packed.7z"] == "damaged"


def test_7z_and_rar_contents(client, snes):
    seven_zip(snes.root / "snes/Comet Kart.7z", {"Comet Kart.sfc": KART, "info.txt": b"hello"})
    rar(snes.root / "snes/Moss Runner.rar", {"Moss/moss.sfc": MOSS})
    rar(snes.root / "snes/Other.rar", {"other.sfc": b"other"})
    rar(snes.root / "snes/Broken.rar", {"kart.sfc": KART})
    path = snes.root / "snes/Broken.rar"
    data = bytearray(path.read_bytes())
    data[25] ^= 0xFF  # in the header of the file, which has a checksum of its own
    path.write_bytes(data)
    snes()
    assert check(client)["good"] >= 3
    found = dumps(client)
    assert found["Comet Kart.7z"] == found["Moss Runner.rar"] == "good"
    assert found["Other.rar"] == "unknown"
    assert found["Broken.rar"] == "damaged"
    # What was read stays with the file: checking again reads nothing.
    with Session(client.app.state.engine) as db:
        stored = db.scalar(select(UnitFile).where(UnitFile.path.like("%Comet Kart.7z")))
        assert [c["name"] for c in stored.contents] == ["Comet Kart.sfc"]  # no readme


def test_headers_do_not_matter(client, scanned):
    bare = bytes(range(256)) * 4
    headered = b"NES\x1a" + bytes(12) + bare
    put(scanned, "nes/Comet Kart.nes", headered)
    put_zip(scanned, "nes/Moss Runner.zip", moss__nes=headered)
    put(scanned, "snes/Iron Harbor.smc", bytes(512) + bare)
    put(scanned, "n64/Glacier Peak.v64", b"\x37\x80\x40\x12" + b"badc")
    put(scanned, "n64/Tin Parade.n64", b"\x40\x12\x37\x80" + b"dcba")
    scanned()
    add(client, dat("Nintendo - Nintendo Entertainment System", ("A", rom("A.nes", bare))))
    add(client, dat(SNES, ("B", rom("B.sfc", bare))))
    cartridge = b"\x80\x37\x12\x40" + b"abcd"
    add(client, dat("Nintendo - Nintendo 64 (BigEndian)", ("C", rom("C.z64", cartridge))))
    assert check(client)["good"] == 5


def test_only_a_checksum_in_the_dat(client, scanned):
    put(scanned, "gb/Comet Kart.gb", KART)
    scanned()
    entry = rom("K.gb", KART)
    del entry["sha1"]
    add(client, dat("Nintendo - Game Boy", ("K", entry)))
    assert check(client)["good"] == 1


def test_bad_dump(client, scanned):
    put(scanned, "gb/Comet Kart.gb", KART)
    scanned()
    add(client, dat("Nintendo - Game Boy", ("K", rom("K.gb", KART, status="baddump"))))
    check(client)
    assert dumps(client) == {"Comet Kart.gb": "bad"}


def test_disc_images(client, scanned):
    track, silence = b"track" * 50, b"\0" * 99

    def disc(name, *tracks):
        sheet = "".join(
            f'FILE "{name} (Track {i}).bin" BINARY\n  TRACK 0{i} AUDIO\n'
            for i in range(1, len(tracks) + 1)
        )
        put(scanned, f"ps1/{name}/{name}.cue", sheet.encode())
        for i, data in enumerate(tracks, 1):
            put(scanned, f"ps1/{name}/{name} (Track {i}).bin", data)

    disc("Comet Kart", track, silence)
    disc("Moss Runner", track + b"!", silence)
    disc("Iron Harbor", b"iron" * 9)
    scanned()
    games = [
        ("Comet Kart (Europe)", rom("1.bin", track), rom("2.bin", silence), rom("c.cue", b"c")),
        ("Glacier Peak (Europe)", rom("1.bin", b"peak"), rom("2.bin", silence)),
        ("Iron Harbor (Europe)", rom("1.bin", b"iron" * 9), rom("2.bin", b"more")),
    ]
    add(client, dat("Sony - PlayStation", *games))
    check(client)
    assert dumps(client) == {
        "Comet Kart.cue": "good", "Moss Runner.cue": "partial", "Iron Harbor.cue": "partial",
    }  # fmt: skip


def test_several_discs(client, scanned):
    for number in (1, 2):
        put(scanned, f"ps2/Comet Kart (Disc {number}).iso", KART + bytes([number]))
    scanned()
    games = [(f"Comet Kart (Europe) (Disc {n})", rom("x.iso", KART + bytes([n]))) for n in (1, 2)]
    add(client, dat("Sony - PlayStation 2", *games))
    check(client)
    [unit] = units(client)["items"]
    assert (unit["kind"], unit["dump"]) == ("multi_disc", "good")
    detail = client.get(f"/api/v1/units/{unit['id']}").json()
    assert detail["dump_names"] == [g[0] for g in games]


def test_changed_file_has_to_be_checked_again(client, snes):
    check(client)
    put(snes, "snes/moss.sfc", b"m" * len(MOSS))
    rescan(client, snes.folder)
    assert dumps(client)["moss.sfc"] is None
    check(client)
    assert dumps(client)["moss.sfc"] == "unknown"


def test_other_platform_is_not_checked(client, snes):
    check(client)
    unit = next(u for u in units(client)["items"] if u["dump"] == "good")
    changes = {"platform_id": platform_id(client, "gba")}
    call(client, "POST", "/units/edit", 200, selection={"ids": [unit["id"]]}, changes=changes)
    assert dumps(client)[unit["path"].split("/")[-1]] is None


def test_unreadable_file_is_skipped(client, snes):
    (snes.root / "snes/moss.sfc").unlink()
    assert check(client)["skipped"] == 1
    with Session(client.app.state.engine) as db:
        unread = {f.path for f in db.scalars(select(UnitFile)) if f.contents is None}
    assert unread == {"snes/moss.sfc", "snes/Glacier Peak.sfc"}


# --- what is missing ---


def test_missing_titles(client, snes):
    check(client)
    snes_id = platform_id(client, "snes")

    def missing(**params):
        response = client.get("/api/v1/verify/missing", params={"platform": snes_id, **params})
        return response.json()

    page = missing()
    # One game in two versions. The prototype and the BIOS are nothing to miss.
    [title] = page["items"]
    assert (title["title"], title["wanted"]) == ("Lost Lantern", False)
    assert title["dumps"] == ["Lost Lantern (Japan)", "Lost Lantern (USA)"]
    assert page["regions"] == ["Japan", "USA"]
    assert missing(region="Europe")["total"] == 0
    assert missing(search="lantern (us")["total"] == 1
    [summary] = client.get("/api/v1/verify").json()
    assert (summary["titles"], summary["present"]) == (3, 2)
    call(client, "POST", "/games", 201, title="Lost Lantern", platform_ids=[snes_id])
    assert missing()["items"][0]["wanted"]


def test_altered_dump_is_not_missing(client, scanned):
    put(scanned, "gb/Comet Kart (Hack).gb", b"hacked")
    scanned()
    add(client, dat("Nintendo - Game Boy", ("Comet Kart (Europe)", rom("K.gb", KART))))
    [summary] = client.get("/api/v1/verify").json()
    assert (summary["counts"], summary["present"]) == ({"unknown": 1}, 1)


# --- naming ---


def test_files_can_be_named_after_the_dat(client, snes):
    check(client)
    do_import(client)
    naming = client.get("/api/v1/settings/naming").json()
    templates = naming["templates"]
    templates["retro"] = {"folder": "{platform}", "file": "{dat}"}
    response = client.put("/api/v1/settings/naming", json=templates)
    assert response.status_code == 200, response.text
    call(client, "POST", "/organize/plan")
    wait_for_tasks(client)
    draft = client.get("/api/v1/organize/draft").json()
    assert [m["files"] for m in draft["items"]] == [
        [["snes/moss.sfc", "snes/Moss Runner (USA).sfc"]]
    ]
    call(client, "POST", f"/organize/{draft['operation']['id']}/apply", without=[])
    wait_for_tasks(client)
    assert dumps(client, "imported")["Moss Runner (USA).sfc"] == "good"
    rescan(client, snes.folder)
    assert dumps(client, "imported")["Moss Runner (USA).sfc"] == "good"
    assert client.get("/api/v1/verify").json()[0]["misnamed"] == 0

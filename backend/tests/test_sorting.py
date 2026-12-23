"""Sorting by game first or by platform first, and changing from one to the other."""

import pytest
from conftest import do_import, platform_id, post, units, wait_for_tasks, write
from test_files import apply, blocked, call, draft, planned, tree


def sort_by(client, order):
    naming = client.get("/api/v1/settings/naming").json()
    body = {g: {"folder": f, "file": "{name}"} for g, f in naming["orders"][order].items()}
    return call(client, "PUT", "/settings/naming", 200, **body)


def test_game_first_is_the_default(client, scanned):
    scanned("snes/Comet Kart (Europe).sfc", "megadrive/Comet Kart (USA).md",
            "switch/Moss Runner.nsp", "switch/Moss Runner Update 1.1.nsp",
            "pc/setup_moss_runner_1.0.exe")  # fmt: skip
    do_import(client)
    assert set(planned(client).values()) == {
        "Comet Kart/Super Nintendo/Comet Kart (Europe).sfc",
        "Comet Kart/Sega Mega Drive - Genesis/Comet Kart (USA).md",
        "Moss Runner/Nintendo Switch/Moss Runner.nsp",
        "Moss Runner/Nintendo Switch/Updates/Moss Runner Update 1.1.nsp",
        "Moss Runner/PC (Windows)/setup_moss_runner_1.0.exe",
    }


def collection(client, scanned):
    root = scanned.root
    for disc in (1, 2):
        write(root, f"ps1/Ashen Crown/Ashen Crown (Disc {disc}).cue",
              content=f'FILE "Ashen Crown (Disc {disc}).bin" BINARY')  # fmt: skip
        write(root, f"ps1/Ashen Crown/Ashen Crown (Disc {disc}).bin", content=f"disc {disc}")
    write(root, "ps1/Ashen Crown/notes.txt", content="notes")
    write(root, "snes/Comet Kart.srm", content="savegame")
    scanned("snes/Comet Kart.sfc", "megadrive/Comet Kart.md", "pc/Clockwork Valley v1.1/setup.exe",
            "pc/Clockwork Valley v1.1/data/a.cab", "switch/Moss Runner.nsp")  # fmt: skip
    do_import(client)
    return tree(root)


def test_there_and_back(client, scanned):
    before = collection(client, scanned)
    assert apply(client)["result"]["failed"] == 0
    by_game = tree(scanned.root)
    assert set(by_game) == {
        "Ashen Crown/PlayStation/Ashen Crown (Disc 1).cue",
        "Ashen Crown/PlayStation/Ashen Crown (Disc 1).bin",
        "Ashen Crown/PlayStation/Ashen Crown (Disc 2).cue",
        "Ashen Crown/PlayStation/Ashen Crown (Disc 2).bin",
        "Ashen Crown/PlayStation/notes.txt",
        "Comet Kart/Super Nintendo/Comet Kart.sfc",
        "Comet Kart/Super Nintendo/Comet Kart.srm",
        "Comet Kart/Sega Mega Drive - Genesis/Comet Kart.md",
        # A platform's folder is never taken for an unpacked game, so that keeps its own.
        "Clockwork Valley/PC (Windows)/Clockwork Valley v1.1/setup.exe",
        "Clockwork Valley/PC (Windows)/Clockwork Valley v1.1/data/a.cab",
        "Moss Runner/Nintendo Switch/Moss Runner.nsp",
    }
    assert sorted(by_game.values()) == sorted(before.values())
    scan = next(t for t in wait_for_tasks(client) if t["kind"] == "scan")
    assert [scan["result"][k] for k in ("added", "changed", "removed")] == [0, 0, 0]
    assert draft(client)["total"] == 0 and blocked(client) == {}

    sort_by(client, "platform")
    assert apply(client)["result"]["failed"] == 0
    by_platform = tree(scanned.root)
    assert sorted(by_platform.values()) == sorted(before.values())
    assert {path.split("/")[0] for path in by_platform} == {
        "ps1", "snes", "megadrive", "windows", "switch"
    }  # fmt: skip
    assert "ps1/Ashen Crown/notes.txt" in by_platform
    assert draft(client)["total"] == 0 and blocked(client) == {}


def test_found_again_after_losing_the_database(client, scanned):
    collection(client, scanned)
    apply(client)
    call(client, "DELETE", f"/root-folders/{scanned.folder['id']}", 204)
    folder = client.post("/api/v1/root-folders", json={"path": str(scanned.root)})
    assert folder.status_code == 201
    wait_for_tasks(client)
    found = {(u["title"], u["platform_id"]) for u in units(client)["items"]}
    assert found == {
        (title, platform_id(client, slug))
        for title, slug in [
            ("Ashen Crown", "ps1"), ("Comet Kart", "snes"), ("Comet Kart", "megadrive"),
            ("Clockwork Valley", "windows"), ("Moss Runner", "switch"),
        ]
    }  # fmt: skip


def test_folder_of_a_single_platform_needs_no_platform_folder(client, tmp_path):
    root = tmp_path / "snes"
    write(root, "Comet Kart.sfc")
    client.post("/api/v1/root-folders", json={"path": str(root)})
    wait_for_tasks(client)
    do_import(client)
    assert planned(client) == {"Comet Kart.sfc": "Comet Kart/Comet Kart.sfc"}


@pytest.mark.parametrize("folder, slug", [("PC (Linux)", "linux"), ("PC (Windows)", "windows")])
def test_platform_is_known_by_its_full_name(client, scanned, folder, slug):
    path = f"Iron Harbor/{folder}/Iron Harbor.zip"
    assert scanned(path)[path]["platform_id"] == platform_id(client, slug)


def test_corrected_platform_wins(client, scanned):
    found = scanned("misc/Comet Kart.zip")
    post(client, "edit", selection={"ids": [found["misc/Comet Kart.zip"]["id"]]},
         changes={"platform_id": platform_id(client, "xboxseries")})  # fmt: skip
    do_import(client)
    assert planned(client) == {"misc/Comet Kart.zip": "Comet Kart/Xbox Series X-S/Comet Kart.zip"}


def test_preview_expires_when_the_order_changes(client, scanned):
    scanned("snes/Comet Kart.sfc")
    do_import(client)
    old = draft(client)["operation"]["id"]
    sort_by(client, "game")  # no change
    assert client.get("/api/v1/organize/draft").json()["operation"]["id"] == old
    sort_by(client, "platform")
    assert client.get("/api/v1/organize/draft").json()["operation"] is None
    call(client, "POST", f"/organize/{old}/apply", 409, without=[])

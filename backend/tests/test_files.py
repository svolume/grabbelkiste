"""Renaming, moving, the trash, and taking it all back."""

import os
import shutil

import pytest
from conftest import do_import, post, rescan, units, wait_for_tasks, write
from sqlalchemy import select
from sqlalchemy.orm import Session

from grabbelkiste import files
from grabbelkiste.models import Move, Operation, Task, Unit
from grabbelkiste.organize import ORDERS, clean, render, render_folder, shorten

TRASH = ".grabbelkiste-trash"


@pytest.fixture(autouse=True)
def platform_first(monkeypatch):
    """These tests are about moving; test_sorting.py is about where to."""
    templates = {g: {"folder": f, "file": "{name}"} for g, f in ORDERS["platform"].items()}
    monkeypatch.setattr("grabbelkiste.organize.DEFAULTS", templates)
    monkeypatch.setattr("grabbelkiste.api.files.DEFAULTS", templates)


def tree(root):
    """Every file with its content, so nothing can get lost or mixed up unnoticed."""
    return {str(p.relative_to(root)): p.read_text() for p in root.rglob("*") if p.is_file()}


def call(client, method, path, status=202, **body):
    response = client.request(method, f"/api/v1{path}", json=body or None)
    assert response.status_code == status, response.text
    return response.json() if response.content else None


def draft(client, state="planned"):
    call(client, "POST", "/organize/plan")
    assert wait_for_tasks(client)[0]["status"] == "done"
    return client.get("/api/v1/organize/draft", params={"state": state, "limit": 200}).json()


def planned(client):
    return {a: b for m in draft(client)["items"] for a, b in m["files"] + m["companions"]}


def blocked(client):
    return {m["files"][0][0]: m["problem"] for m in draft(client, "blocked")["items"]}


def apply(client, **body):
    operation = draft(client)["operation"]
    call(client, "POST", f"/organize/{operation['id']}/apply", **(body or {"without": []}))
    tasks = wait_for_tasks(client)
    return next(t for t in tasks if t["kind"] == "files")


def last_operation(client):
    return client.get("/api/v1/operations").json()[0]


def set_template(client, group, folder, file="{name}", status=200):
    return call(
        client, "PUT", "/settings/naming", status, **{group: {"folder": folder, "file": file}}
    )


# --- templates ---


def test_rendering():
    values = {
        "platform": "Super Nintendo",
        "title": "Comet Kart",
        "year": "1994",
        "region": "",
        "version": "",
    }
    assert render("{title} ({year}) [{region}] [v{version}]", values) == "Comet Kart (1994)"
    assert render("{title} - {version}", values) == "Comet Kart"
    assert render("{title} ({year}, {region})", {**values, "region": "Europe"}) == (
        "Comet Kart (1994, Europe)"
    )
    assert render("{title}", {"title": "-KLAUS-"}) == "-KLAUS-"
    assert render_folder("{platform}/{title}/{role}", values, "Roms/SNES") == "Roms/SNES/Comet Kart"
    assert render_folder("Games/{platform}/{title}", values, "Roms/SNES") == (
        "Games/Super Nintendo/Comet Kart"
    )


@pytest.mark.parametrize(
    "title, expected",
    [
        ("Moon Base: Eclipse", "Moon Base - Eclipse"),
        ("Who? What*", "Who What"),
        ("A/B\\C", "A-B-C"),
        ("../../etc", "..-..-etc"),
        ("..", ""),
        ("Etc...", "Etc"),
        ("CON", "CON_"),
        ("tab\there\x00", "tabhere"),
    ],
)
def test_clean_names(title, expected):
    assert clean(title) == expected


def test_long_names_stay_valid_text():
    assert shorten("ü" * 200) == "ü" * 127


@pytest.mark.parametrize(
    "folder, file, code",
    [
        ("{nonsense}", "{name}", "template_field"),
        ("{title", "{name}", "template_field"),
        ("../{title}", "{name}", "template_path"),
        ("{title}", "a/{name}", "template_path"),
        ("{title}", "{year}", "template_name"),
    ],
)
def test_bad_templates(client, folder, file, code):
    assert set_template(client, "pc", folder, file, status=422)["detail"] == code
    body = {"group": "pc", "template": {"folder": folder, "file": file}}
    assert call(client, "POST", "/settings/naming/example", 200, **body)["error"] == code


def test_naming_is_stored(client):
    result = set_template(client, "retro", "{platform}/{title}", "{title} ({region})")
    assert result["examples"]["retro"] == "snes/Comet Kart/Comet Kart (Europe).sfc"
    stored = client.get("/api/v1/settings/naming").json()
    assert stored["templates"]["retro"]["folder"] == "{platform}/{title}"
    assert stored["templates"]["pc"] == stored["defaults"]["pc"]


# --- planning ---


def test_plan_sorts_into_folders_and_changes_nothing(client, scanned):
    scanned("pc/setup_iron_harbor_1.0.exe", "pc/setup_iron_harbor_1.0-1.bin",
            "snes/Comet Kart (Europe).sfc", "waiting/unknown.zip")  # fmt: skip
    do_import(client, search="pc/")
    do_import(client, search="snes")
    before = tree(scanned.root)
    assert planned(client) == {
        "pc/setup_iron_harbor_1.0.exe": "pc/Iron Harbor/setup_iron_harbor_1.0.exe",
        "pc/setup_iron_harbor_1.0-1.bin": "pc/Iron Harbor/setup_iron_harbor_1.0-1.bin",
    }
    assert tree(scanned.root) == before


def test_existing_platform_folder_is_kept(client, scanned):
    scanned("Roms/Super Nintendo/a/Comet Kart.sfc", "Roms/Super Nintendo/Moss Runner.sfc",
            "Roms/Super Nintendo/Pixel Knights.sfc", "snes/Star Forge.sfc")  # fmt: skip
    do_import(client)
    assert planned(client) == {
        "Roms/Super Nintendo/a/Comet Kart.sfc": "Roms/Super Nintendo/Comet Kart.sfc",
        "snes/Star Forge.sfc": "Roms/Super Nintendo/Star Forge.sfc",
    }


def test_files_that_refer_to_each_other_keep_their_names(client, scanned):
    cue = "ps1/gp.cue"
    write(scanned.root, cue, content='FILE "gp.bin" BINARY')
    write(scanned.root, "ps1/gp.bin")
    scanned("ps2/Star Forge.iso")
    do_import(client)
    set_template(client, "disc", "{platform}/{title}", "{title} [x]")
    result = planned(client)
    assert result["ps2/Star Forge.iso"] == "ps2/Star Forge/Star Forge [x].iso"
    assert {os.path.basename(new) for old, new in result.items() if "gp" in old} == {
        "gp.cue", "gp.bin"
    }  # fmt: skip


def test_arcade_names_are_never_changed(client, scanned):
    scanned("arcade/pacmn.zip")
    do_import(client)
    set_template(client, "retro", "{platform}/{title}", "{title} !")
    assert all(new.endswith("/pacmn.zip") for new in planned(client).values())


def test_two_files_never_get_the_same_path(client, scanned):
    scanned("snes/a/Comet Kart.sfc", "snes/b/COMET KART.sfc", "snes/c/Moss Runner.sfc",
            "snes/Moss Runner.sfc")  # fmt: skip
    do_import(client)
    assert len(planned(client)) == 1
    assert sorted(blocked(client).values()) == ["target_taken", "target_taken"]


def test_probable_duplicate_is_named(client, scanned):
    scanned("snes/Comet Kart.sfc", "snes/Moss Runner.sfc")
    write(scanned.root, "snes/old/Comet Kart.sfc", content="snes/Comet Kart.sfc")
    scanned()
    do_import(client)
    assert blocked(client) == {"snes/old/Comet Kart.sfc": "same_there"}


def test_taken_by_a_file_that_is_no_game(client, scanned):
    write(scanned.root, "snes/Comet Kart.sfc/readme.txt")
    scanned("snes/x/Comet Kart.sfc")
    do_import(client)
    assert blocked(client) == {"snes/x/Comet Kart.sfc": "target_taken"}


def test_games_with_the_same_title_get_separate_folders(client, scanned):
    scanned("switch/Sky Lantern (2001).nsp", "switch/Sky Lantern (2019).nsp")
    do_import(client)
    assert set(planned(client).values()) == {
        "switch/Sky Lantern (2001)/Sky Lantern (2001).nsp",
        "switch/Sky Lantern (2019)/Sky Lantern (2019).nsp",
    }


def test_keys_go_with_their_own_game(client, scanned):
    keys = ("IH2CD_Key.txt", "IH2_LostBayCDKey.txt", "Moon Base serial.txt", "TGL CD Key.txt")
    write(scanned.root, *(f"pc/Shelf/{name}" for name in (*keys, "Monkey.txt", "notes.txt")))
    scanned(
        "pc/Shelf/IH2_D1.iso", "pc/Shelf/IH2_LostBay.iso", "pc/Shelf/Moon Base.iso",
        "pc/Shelf/The Glass Lake.iso",
    )  # fmt: skip
    do_import(client)
    found = planned(client)
    games = {old: new.rpartition("/")[0] for old, new in found.items() if old.endswith(".iso")}
    assert {old: new.rpartition("/")[0] for old, new in found.items() if old.endswith(".txt")} == {
        "pc/Shelf/IH2CD_Key.txt": games["pc/Shelf/IH2_D1.iso"],
        "pc/Shelf/IH2_LostBayCDKey.txt": games["pc/Shelf/IH2_LostBay.iso"],
        "pc/Shelf/Moon Base serial.txt": games["pc/Shelf/Moon Base.iso"],
        "pc/Shelf/TGL CD Key.txt": games["pc/Shelf/The Glass Lake.iso"],
    }
    apply(client)
    assert {"pc/Shelf/Monkey.txt", "pc/Shelf/notes.txt"} <= set(tree(scanned.root))


def test_crack_stays_with_its_game(client, scanned):
    crack = "new/Iron.Harbor-GROUP/Crack/game.exe"
    write(scanned.root, crack, content="crack")
    scanned("new/Iron.Harbor-GROUP/Iron Harbor/setup_iron_harbor_1.0.exe", "pc/Moss Runner.exe")
    do_import(client)
    found = planned(client)
    assert blocked(client) == {}
    assert found[crack] == "pc/Iron Harbor/Crack/game.exe"
    apply(client)
    call(client, "POST", "/organize/plan")
    wait_for_tasks(client)
    assert planned(client) == {}


def test_savegames_and_covers_come_along(client, scanned):
    write(scanned.root, "snes/old/Comet Kart.srm", "snes/old/Comet Kart.jpg",
          "snes/old/notes.txt", "snes/shared.txt", content="mine")  # fmt: skip
    scanned("snes/old/Comet Kart.sfc")
    do_import(client)
    set_template(client, "retro", "{platform}/{title}", "{title} (SNES)")
    assert planned(client) == {
        "snes/old/Comet Kart.sfc": "snes/Comet Kart/Comet Kart (SNES).sfc",
        "snes/old/Comet Kart.srm": "snes/Comet Kart/Comet Kart (SNES).srm",
        "snes/old/Comet Kart.jpg": "snes/Comet Kart/Comet Kart (SNES).jpg",
        "snes/old/notes.txt": "snes/Comet Kart/notes.txt",
    }
    apply(client)
    assert not (scanned.root / "snes/old").exists()
    assert (scanned.root / "snes/shared.txt").exists()


def test_leftovers_stay_if_another_game_does(client, scanned):
    write(scanned.root, "snes/mix/notes.txt")
    scanned("snes/mix/Comet Kart.sfc", "snes/mix/Moss Runner.sfc")
    do_import(client, search="Comet")
    assert planned(client) == {"snes/mix/Comet Kart.sfc": "snes/Comet Kart.sfc"}


def test_move_that_would_confuse_the_next_scan_is_blocked(client, scanned):
    # The folder with setup.exe counts as one game: anything put in there would vanish in it.
    scanned("pc/Iron Harbor/setup.exe", "pc/Iron Harbor/data.bin",
            "pc/new/setup_iron_harbor_2.0.exe")  # fmt: skip
    do_import(client)
    assert blocked(client) == {"pc/new/setup_iron_harbor_2.0.exe": "regrouped"}


def test_extras_stay_apart_from_an_unpacked_game(client, scanned):
    found = scanned("pc/Iron Harbor/setup.exe", "pc/dl/Iron Harbor Update 1.1.zip",
                    "pc/dl/Iron Harbor Artbook.zip")  # fmt: skip
    book = found["pc/dl/Iron Harbor Artbook.zip"]["id"]
    post(client, "edit", selection={"ids": [book]},
         changes={"role": "extra", "game_title": "Iron Harbor"})  # fmt: skip
    do_import(client)
    assert planned(client) == {
        "pc/dl/Iron Harbor Update 1.1.zip": "pc/Iron Harbor/Updates/Iron Harbor Update 1.1.zip",
        "pc/dl/Iron Harbor Artbook.zip": "pc/Iron Harbor/Extras/Iron Harbor Artbook.zip",
    }
    assert apply(client)["result"] == {"done": 2, "failed": 0}
    assert len(units(client, state="imported")["items"]) == 3


def test_extras_go_to_a_folder_of_their_kind(client, scanned):
    found = scanned(
        "pc/Iron Harbor/setup.exe",
        "pc/Iron Harbor/Soundtrack/01 Harbour Theme.flac",
        "pc/Iron Harbor Manual.pdf",
        "pc/dl/Iron Harbor Artbook.zip",
    )
    music = found["pc/Iron Harbor/Soundtrack"]
    manual = found["pc/Iron Harbor Manual.pdf"]
    assert (music["role"], music["extra_kind"], music["game_title"]) == (
        "extra", "soundtrack", "Iron Harbor"
    )  # fmt: skip
    assert (manual["role"], manual["extra_kind"]) == ("extra", "manual")
    book = found["pc/dl/Iron Harbor Artbook.zip"]["id"]
    changes = {"role": "extra", "extra_kind": "artbook", "game_title": "Iron Harbor"}
    post(client, "edit", selection={"ids": [book]}, changes=changes)
    do_import(client)
    assert planned(client) == {
        "pc/Iron Harbor/Soundtrack":
            "pc/Iron Harbor/Extras/Soundtrack",
        "pc/Iron Harbor Manual.pdf":
            "pc/Iron Harbor/Extras/Manuals/Iron Harbor Manual.pdf",
        "pc/dl/Iron Harbor Artbook.zip": "pc/Iron Harbor/Extras/Artbook/Iron Harbor Artbook.zip",
    }  # fmt: skip
    assert apply(client)["result"] == {"done": 3, "failed": 0}
    rescan(client, scanned.folder)
    kinds = {u["path"]: u["extra_kind"] for u in units(client, state="imported")["items"]}
    assert kinds == {
        "pc/Iron Harbor": None,
        "pc/Iron Harbor/Extras/Soundtrack": "soundtrack",
        "pc/Iron Harbor/Extras/Manuals": "manual",  # a folder of manuals now
        "pc/Iron Harbor/Extras/Artbook/Iron Harbor Artbook.zip": "artbook",
    }
    assert units(client, state="pending")["items"] == []
    assert planned(client) == {}  # all in place
    # Corrected after the import; no longer an extra, no longer a kind.
    response = client.patch(f"/api/v1/units/{manual['id']}", json={"extra_kind": "other"})
    assert response.status_code == 204
    response = client.patch(f"/api/v1/units/{book}", json={"role": "dlc"})
    assert response.status_code == 204
    after = {u["id"]: u for u in units(client, state="imported")["items"]}
    assert after[manual["id"]]["extra_kind"] == "other"
    assert (after[book]["role"], after[book]["extra_kind"]) == ("dlc", None)


# --- carrying it out ---


def test_apply_moves_files_and_the_library_follows(client, scanned):
    scanned("pc/setup_iron_harbor_1.0.exe", "switch/x/y/Moss Runner.nsp")
    do_import(client)
    before = tree(scanned.root)
    ids = {u["id"]: u["release_id"] for u in units(client, state="imported")["items"]}
    assert apply(client)["result"] == {"done": 2, "failed": 0}
    after = tree(scanned.root)
    assert sorted(after.values()) == sorted(before.values())
    assert set(after) == {
        "pc/Iron Harbor/setup_iron_harbor_1.0.exe", "switch/Moss Runner/Moss Runner.nsp"
    }  # fmt: skip
    items = units(client, state="imported")["items"]
    assert {u["id"]: u["release_id"] for u in items} == ids
    assert {u["path"] for u in items} == set(after)
    [scan] = [t for t in wait_for_tasks(client) if t["kind"] == "scan"][:1]
    assert (scan["result"]["added"], scan["result"]["changed"], scan["result"]["removed"]) == (
        0, 0, 0
    )  # fmt: skip
    assert not (scanned.root / "switch/x").exists()
    assert draft(client)["total"] == 0  # everything is where it belongs


def test_undo(client, scanned):
    scanned("pc/setup_iron_harbor_1.0.exe", "switch/x/Moss Runner.nsp")
    do_import(client)
    before = tree(scanned.root)
    apply(client)
    operation = last_operation(client)
    assert operation["counts"] == {"done": 2}
    call(client, "POST", f"/operations/{operation['id']}/undo")
    wait_for_tasks(client)
    assert tree(scanned.root) == before
    assert {u["path"] for u in units(client, state="imported")["items"]} == set(before)
    call(client, "POST", f"/operations/{operation['id']}/undo", 409)


def test_folder_moves_whole_and_what_is_nested_follows(client, scanned):
    scanned("pc/IH/setup.exe", "pc/IH/data/a.dat", "pc/IH/Patches/iron_harbor_patch.exe")
    found = units(client)["items"]
    post(client, "edit", selection={"ids": [u["id"] for u in found]},
         changes={"game_title": "Iron Harbor"})  # fmt: skip
    do_import(client)
    before = tree(scanned.root)
    assert apply(client)["result"]["failed"] == 0
    assert set(tree(scanned.root)) == {
        "pc/Iron Harbor/setup.exe", "pc/Iron Harbor/data/a.dat",
        "pc/Iron Harbor/Patches/iron_harbor_patch.exe",
    }  # fmt: skip
    assert not any(u["missing"] for u in units(client, state="imported")["items"])
    call(client, "POST", f"/operations/{last_operation(client)['id']}/undo")
    wait_for_tasks(client)
    assert tree(scanned.root) == before


def test_only_what_was_chosen_moves(client, scanned):
    scanned("switch/Comet Kart.nsp", "switch/Moss Runner.nsp")
    do_import(client)
    out = draft(client)
    skip = next(m["id"] for m in out["items"] if m["title"] == "Comet Kart")
    call(client, "POST", f"/organize/{out['operation']['id']}/apply", without=[skip])
    wait_for_tasks(client)
    assert set(tree(scanned.root)) == {
        "switch/Comet Kart.nsp",
        "switch/Moss Runner/Moss Runner.nsp",
    }


def test_old_draft_is_refused(client, scanned):
    scanned("switch/Comet Kart.nsp")
    do_import(client)
    old = draft(client)["operation"]["id"]
    draft(client)
    call(client, "POST", f"/organize/{old}/apply", 409, without=[])


def test_target_that_appeared_meanwhile_is_not_overwritten(client, scanned):
    scanned("switch/Comet Kart.nsp", "switch/Moss Runner.nsp")
    do_import(client)
    out = draft(client)
    write(scanned.root, "switch/Comet Kart/Comet Kart.nsp", content="precious")
    call(client, "POST", f"/organize/{out['operation']['id']}/apply", without=[])
    wait_for_tasks(client)
    after = tree(scanned.root)
    assert after["switch/Comet Kart/Comet Kart.nsp"] == "precious"
    assert after["switch/Comet Kart.nsp"] == "switch/Comet Kart.nsp"
    assert "switch/Moss Runner/Moss Runner.nsp" in after
    assert last_operation(client)["counts"] == {"done": 1, "failed": 1}


def test_file_that_vanished_meanwhile(client, scanned):
    scanned("switch/Comet Kart.nsp", "switch/Moss Runner.nsp")
    do_import(client)
    out = draft(client)
    (scanned.root / "switch/Comet Kart.nsp").unlink()
    call(client, "POST", f"/organize/{out['operation']['id']}/apply", without=[])
    wait_for_tasks(client)
    assert last_operation(client)["counts"] == {"done": 1, "failed": 1}
    assert set(tree(scanned.root)) == {"switch/Moss Runner/Moss Runner.nsp"}


def test_unit_moves_whole_or_not_at_all(client, scanned, monkeypatch):
    scanned("pc/setup_iron_harbor_1.0.exe", "pc/setup_iron_harbor_1.0-1.bin",
            "pc/setup_iron_harbor_1.0-2.bin")  # fmt: skip
    do_import(client)
    before = tree(scanned.root)
    real = os.rename

    def fail_on_last(old, new):
        if str(new).endswith("Iron Harbor/setup_iron_harbor_1.0-2.bin"):
            raise PermissionError(13, "no")
        real(old, new)

    monkeypatch.setattr(files.os, "rename", fail_on_last)
    assert apply(client)["result"] == {"done": 0, "failed": 1}
    assert tree(scanned.root) == before
    assert not (scanned.root / "pc/Iron Harbor").exists()
    [move] = call(
        client, "GET", f"/operations/{last_operation(client)['id']}/moves", 200
    )["items"]  # fmt: skip
    assert move["problem"] == "no_permission"


@pytest.mark.parametrize("already_moved", [0, 1, 2])
def test_interrupted_operation_goes_on(client, scanned, already_moved):
    """As after a crash in the middle of moving the two files of a game."""
    names = ["setup_iron_harbor_1.0.exe", "setup_iron_harbor_1.0-1.bin"]
    scanned(*(f"pc/{name}" for name in names))
    do_import(client)
    operation = draft(client)["operation"]["id"]
    engine = client.app.state.engine
    (scanned.root / "pc/Iron Harbor").mkdir()
    for name in names[:already_moved]:
        os.rename(scanned.root / "pc" / name, scanned.root / "pc/Iron Harbor" / name)
    with Session(engine) as db:
        db.get(Operation, operation).state = "running"
        db.scalar(select(Move)).state = "moving"
        db.commit()
        files.resume(db, client.app.state.tasks)
    wait_for_tasks(client)
    assert set(tree(scanned.root)) == {f"pc/Iron Harbor/{name}" for name in names}
    [unit] = units(client, state="imported")["items"]
    assert unit["path"] == f"pc/Iron Harbor/{names[0]}" and not unit["missing"]


def test_cancelled_before_it_began(client, scanned):
    scanned("switch/Comet Kart.nsp")
    do_import(client)
    operation = draft(client)["operation"]["id"]
    with Session(client.app.state.engine) as db:
        db.get(Operation, operation).state = "running"
        files.cancel(db, operation)
        assert not files.running(db)
    assert last_operation(client)["counts"] == {"skipped": 1}


def test_read_only_folder(client, scanned, monkeypatch):
    scanned("switch/Comet Kart.nsp")
    do_import(client)
    monkeypatch.setattr("grabbelkiste.api.files.is_writable", lambda path: False)
    out = draft(client)  # looking is fine
    assert out["total"] == 1
    path = f"/organize/{out['operation']['id']}/apply"
    assert call(client, "POST", path, 409, without=[])["detail"] == "root_not_writable"


def test_symbolic_links_are_left_alone(client, scanned):
    write(scanned.root.parent, "elsewhere/real.nsp")
    (scanned.root / "switch").mkdir()
    (scanned.root / "switch/Comet Kart.nsp").symlink_to("../../elsewhere/real.nsp")
    scanned()
    do_import(client)
    assert apply(client)["result"] == {"done": 0, "failed": 1}
    assert (scanned.root / "switch/Comet Kart.nsp").is_symlink()


# --- trash ---


@pytest.fixture
def outdated(client, scanned):
    scanned("pc/setup_iron_harbor_1.0.exe", "pc/setup_iron_harbor_2.0.exe")
    do_import(client)
    [unit] = units(client, state="imported", outdated=True)["items"]
    assert unit["version"] == "1.0"
    return unit


def test_trash_and_restore(client, scanned, outdated):
    before = tree(scanned.root)
    call(client, "POST", "/trash", filter={"state": "imported", "outdated": True})
    wait_for_tasks(client)
    assert len(units(client, state="imported")["items"]) == 1
    trash = client.get("/api/v1/trash").json()
    assert trash["total"] == 1 and trash["size"] == outdated["size"]
    assert trash["items"][0]["files"][0][0] == outdated["path"]
    assert sorted(tree(scanned.root).values()) == sorted(before.values())
    assert units(client, state="pending")["total"] == 0  # the scan afterwards ignores the trash

    call(client, "POST", "/trash/restore", ids=[trash["items"][0]["id"]])
    wait_for_tasks(client)
    assert tree(scanned.root) == before
    [back] = units(client, state="imported", outdated=True)["items"]
    assert back["release_id"] == outdated["release_id"]
    assert client.get("/api/v1/trash").json()["total"] == 0
    assert not (scanned.root / TRASH).exists()


def test_current_files_do_not_go_to_the_trash(client, scanned, outdated):
    current = next(u for u in units(client, state="imported")["items"] if not u["outdated"])
    assert call(client, "POST", "/trash", 422, ids=[current["id"]])["detail"] == "nothing_selected"


def test_restore_does_not_overwrite(client, scanned, outdated):
    call(client, "POST", "/trash", ids=[outdated["id"]])
    wait_for_tasks(client)
    write(scanned.root, outdated["path"], content="new")
    call(client, "POST", "/trash/restore", ids=None)
    wait_for_tasks(client)
    assert (scanned.root / outdated["path"]).read_text() == "new"
    assert client.get("/api/v1/trash").json()["total"] == 1


def test_empty_trash(client, scanned, outdated):
    call(client, "POST", "/trash", ids=[outdated["id"]])
    wait_for_tasks(client)
    call(client, "POST", "/trash/empty", ids=None)
    assert wait_for_tasks(client)[0]["result"] == {
        "deleted": 1, "failed": 0, "size": outdated["size"]
    }  # fmt: skip
    assert set(tree(scanned.root)) == {"pc/setup_iron_harbor_2.0.exe"}
    assert not (scanned.root / TRASH).exists()
    assert client.get("/api/v1/trash").json()["total"] == 0


def test_pending_folder_to_trash(client, scanned):
    found = scanned("pc/Iron Harbor/setup.exe", "pc/Iron Harbor/data/a.dat", "pc/Star Forge.zip")
    call(client, "POST", "/trash", ids=[found["pc/Iron Harbor"]["id"]])
    wait_for_tasks(client)
    assert not (scanned.root / "pc/Iron Harbor").exists()
    assert {u["path"] for u in units(client)["items"]} == {"pc/Star Forge.zip"}
    call(client, "POST", "/trash/restore", ids=None)
    wait_for_tasks(client)
    assert (scanned.root / "pc/Iron Harbor/data/a.dat").exists()
    assert units(client)["total"] == 2


def test_folder_holding_other_files_is_not_trashed(client, scanned):
    found = scanned("pc/Iron Harbor/setup.exe", "pc/Iron Harbor/Patches/iron_harbor_patch.exe")
    call(client, "POST", "/trash", ids=[found["pc/Iron Harbor"]["id"]])
    wait_for_tasks(client)
    assert (scanned.root / "pc/Iron Harbor/setup.exe").exists()
    assert last_operation(client)["counts"] == {"blocked": 1}


@pytest.mark.parametrize(
    "path",
    ["pc/game.exe", f"{TRASH}/1", f"{TRASH}/2/game.exe", f"{TRASH}/1/../../pc/game.exe", TRASH],
)
def test_nothing_outside_the_trash_is_ever_deleted(tmp_path, path):
    write(tmp_path, "pc/game.exe", f"{TRASH}/1/a.exe", f"{TRASH}/2/game.exe")
    with pytest.raises(files.MoveFailed):
        files._delete(tmp_path, 1, path)
    assert len(tree(tmp_path)) == 3


def test_trash_that_is_a_link_is_not_followed(tmp_path):
    write(tmp_path, "root/pc/x", "outside/1/game.exe")
    (tmp_path / "root" / TRASH).mkdir()
    (tmp_path / "root" / TRASH / "1").symlink_to(tmp_path / "outside/1")
    with pytest.raises(files.MoveFailed):
        files._delete(tmp_path / "root", 1, f"{TRASH}/1/game.exe")
    assert (tmp_path / "outside/1/game.exe").exists()


def test_root_folder_can_still_be_removed(client, scanned, outdated):
    call(client, "POST", "/trash", ids=[outdated["id"]])
    wait_for_tasks(client)
    call(client, "DELETE", f"/root-folders/{scanned.folder['id']}", 204)
    assert client.get("/api/v1/operations").json()[0]["counts"] == {}
    assert shutil.disk_usage(scanned.root)
    with Session(client.app.state.engine) as db:
        assert db.scalars(select(Unit)).all() == [] and db.scalars(select(Task)).all()

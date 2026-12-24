"""Finding files with the same content, and never losing the last copy."""

import os

import pytest
from conftest import do_import, platform_id, post, units, wait_for_tasks, write
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_files import call, last_operation, tree

from grabbelkiste import duplicates
from grabbelkiste.models import Unit, UnitFile
from grabbelkiste.organize import ORDERS


def search(client):
    call(client, "POST", "/duplicates/search")
    task = next(t for t in wait_for_tasks(client) if t["kind"] == "duplicates")
    assert task["status"] == "done", task
    return task["result"]


def groups(client, **params):
    return client.get("/api/v1/duplicates", params=params).json()


@pytest.fixture
def twice(client, scanned):
    """Comet Kart twice, and another game of the same size."""
    write(scanned.root, "snes/Comet Kart.sfc", "other/roms/snes/Comet Kart.sfc", content="kart!")
    write(scanned.root, "snes/Moss Runner.sfc", content="moss!")
    scanned()
    return scanned


def test_same_size_is_not_enough(client, twice):
    assert search(client) == {"groups": 1, "size": 5, "skipped": 0}
    found = groups(client)
    assert (found["open"], found["total"], found["size"]) == (0, 1, 5)
    [group] = found["items"]
    assert [c["path"] for c in group["copies"]] == [
        "snes/Comet Kart.sfc", "other/roms/snes/Comet Kart.sfc"
    ]  # fmt: skip


def test_large_files_are_told_apart_by_a_sample(client, scanned, monkeypatch):
    monkeypatch.setattr(duplicates, "SAMPLED_FROM", 4)
    monkeypatch.setattr(duplicates, "BLOCK", 1)
    for name, content in [("a", "x..y..z"), ("b", "x..y..z"), ("c", "x..q..z"), ("d", "x.!y..z")]:
        write(scanned.root, f"snes/{name}/Game {name}.sfc", content=content)
    scanned()
    search(client)
    [group] = groups(client)["items"]
    assert {c["path"][5] for c in group["copies"]} == {"a", "b"}
    with Session(client.app.state.engine) as db:
        read = {f.path[5] for f in db.scalars(select(UnitFile)) if f.sha1}
    assert read == {"a", "b", "d"}  # c was ruled out early; d only by reading it


def test_changed_file_is_compared_again(client, twice):
    search(client)
    write(twice.root, "snes/Comet Kart.sfc", content="cart?")
    os.utime(twice.root / "snes/Comet Kart.sfc", ns=(1, 1))
    twice()
    assert groups(client)["total"] == 0
    assert groups(client)["open"] > 0
    search(client)
    assert groups(client)["total"] == 0


def test_file_changed_since_the_scan_is_skipped(client, twice):
    write(twice.root, "snes/Comet Kart.sfc", content="cart?")
    os.utime(twice.root / "snes/Comet Kart.sfc", ns=(1, 1))
    assert search(client)["skipped"] == 1
    assert groups(client)["total"] == 0


def test_trash_keeps_one_copy(client, twice):
    do_import(client)
    search(client)
    call(client, "POST", "/duplicates/trash", without=[])
    wait_for_tasks(client)
    assert (twice.root / "snes/Comet Kart.sfc").exists()
    assert not (twice.root / "other").exists()
    assert groups(client)["total"] == 0
    assert client.get("/api/v1/trash").json()["total"] == 1
    assert {u["path"] for u in units(client, state="imported")["items"]} == {
        "snes/Comet Kart.sfc", "snes/Moss Runner.sfc"
    }  # fmt: skip


def test_preferred_folder_and_single_choice(client, twice):
    search(client)
    root = twice.folder["id"]
    found = groups(client, prefer_root=root, prefer_path="other/roms")
    assert found["items"][0]["copies"][0]["path"].startswith("other/")
    assert {"root_folder_id": root, "path": "other/roms", "count": 1} not in found["folders"]
    group = groups(client)["items"][0]
    call(client, "POST", "/duplicates/trash", keep={group["key"]: 9999}, status=409)
    call(client, "POST", "/duplicates/trash", prefer={"root_folder_id": root, "path": "other/roms"})
    wait_for_tasks(client)
    assert not (twice.root / "snes/Comet Kart.sfc").exists()
    assert (twice.root / "other/roms/snes/Comet Kart.sfc").exists()


def test_library_follows_to_the_copy_that_stays(client, twice):
    do_import(client, search="snes/Comet Kart.sfc", root_folder_id=twice.folder["id"])
    everything = units(client, state="imported")["items"]
    stays = next(u for u in everything if u["path"].startswith("other"))
    call(client, "POST", "/units/unassign", 200, ids=[stays["id"]])
    before = next(u for u in everything if not u["path"].startswith("other"))
    search(client)
    group = groups(client)["items"][0]
    call(client, "POST", "/duplicates/trash", keep={group["key"]: stays["id"]})
    wait_for_tasks(client)
    [unit] = units(client, state="imported")["items"]
    assert unit["id"] == stays["id"] and unit["release_id"] == before["release_id"]


@pytest.mark.parametrize("what", ["gone", "changed"])
def test_last_copy_never_goes(client, twice, what):
    """The copy to keep vanished or changed since the comparison."""
    search(client)
    keep = twice.root / "snes/Comet Kart.sfc"
    if what == "gone":
        keep.unlink()
    else:
        keep.write_text("cart?")
        os.utime(keep, ns=(1, 1))
    call(client, "POST", "/duplicates/trash", without=[])
    wait_for_tasks(client)
    assert (twice.root / "other/roms/snes/Comet Kart.sfc").read_text() == "kart!"
    operation = last_operation(client)
    assert operation["counts"] == {"failed": 1}
    [move] = call(client, "GET", f"/operations/{operation['id']}/moves", 200)["items"]
    assert move["problem"] == "twin_gone"


def test_same_file_for_two_platforms_is_not_chosen_by_itself(client, scanned):
    write(scanned.root, "pc/Iron Harbor OST.zip", "linux/Iron Harbor OST.zip", content="music")
    scanned()
    search(client)
    found = groups(client)
    assert (found["differing"], found["size"]) == (1, 0)
    assert call(client, "POST", "/duplicates/trash", 422, without=[])
    call(client, "POST", "/duplicates/trash", also=[found["items"][0]["key"]])
    wait_for_tasks(client)
    assert len(tree(scanned.root)) == 2  # one is in the trash


def test_several_files_count_as_one(client, scanned):
    for folder in ("pc/a", "pc/b"):
        write(scanned.root, f"{folder}/setup_iron_harbor_1.0.exe", content="exe")
        write(scanned.root, f"{folder}/setup_iron_harbor_1.0-1.bin", content="part")
    write(scanned.root, "pc/c/setup_iron_harbor_1.0.exe", content="exe")
    scanned()
    search(client)
    [group] = groups(client)["items"]
    assert [c["path"][:4] for c in group["copies"]] == ["pc/a", "pc/b"]


def test_empty_files_are_no_duplicates(client, scanned):
    write(scanned.root, "snes/A.sfc", "snes/B.sfc", content="")
    scanned()
    assert search(client)["groups"] == 0


def test_hashes_survive_moving(client, twice):
    do_import(client)
    search(client)
    call(client, "POST", "/organize/plan")
    wait_for_tasks(client)
    draft = client.get("/api/v1/organize/draft").json()["operation"]
    call(client, "POST", f"/organize/{draft['id']}/apply", without=[])
    wait_for_tasks(client)
    found = groups(client)
    assert (found["open"], found["total"]) == (0, 1)
    assert platform_id(client, "snes") == found["items"][0]["copies"][0]["platform_id"]


def test_list_while_copies_are_disappearing(client, twice, monkeypatch):
    """The page reloads itself while the copies go to the trash."""
    load = duplicates._load

    def load_and_lose(db):
        found = load(db)
        gone = [i for i, files in found.items() if files[0].path.startswith("other/")]
        with Session(client.app.state.engine) as other:
            for unit_id in gone:
                other.delete(other.get(Unit, unit_id))
            other.commit()
        return found

    search(client)
    monkeypatch.setattr(duplicates, "_load", load_and_lose)
    assert client.get("/api/v1/duplicates").status_code == 200


# --- which one to keep ---


def set_order(client, order):
    templates = {g: {"folder": f, "file": "{name}"} for g, f in ORDERS[order].items()}
    assert client.put("/api/v1/settings/naming", json=templates).status_code == 200


def first_copies(client):
    return [g["copies"][0]["path"] for g in groups(client)["items"]]


@pytest.mark.parametrize("known", ["both", "short", "long"])
def test_copy_in_its_place_stays(client, scanned, known):
    short, long = "snes/Comet Kart.sfc", "Comet Kart/Super Nintendo/Comet Kart.sfc"
    write(scanned.root, short, long, content="same")
    scanned("snes/Quest.sfc")
    if known == "both":
        do_import(client)
    else:
        wanted = short if known == "short" else long
        ids = [u["id"] for u in units(client)["items"] if u["path"] == wanted]
        post(client, "import", selection={"ids": ids}, only_ready=False)
    search(client)
    set_order(client, "game")
    assert first_copies(client) == [long]
    set_order(client, "platform")
    assert first_copies(client) == [short]
    # A folder chosen on the page comes before that.
    root = scanned.folder["id"]
    chosen = groups(client, prefer_root=root, prefer_path="Comet Kart")
    assert chosen["items"][0]["copies"][0]["path"] == long
    # And what goes is what the list says.
    client.post("/api/v1/duplicates/trash", json={})
    wait_for_tasks(client)
    assert (scanned.root / short).exists() and not (scanned.root / long).exists()


def test_right_folder_counts_more_than_a_short_path(client, scanned):
    """Neither has the name the template asks for, but one is in the right folder."""
    short, long = "snes/Comet Kart.sfc", "Comet Kart/Super Nintendo/Comet Kart (Europe).sfc"
    write(scanned.root, short, long, content="same")
    scanned()
    do_import(client)
    search(client)
    templates = {"folder": "{title}/{platform}", "file": "{title} {name}"}
    assert client.put("/api/v1/settings/naming", json={"retro": templates}).status_code == 200
    assert first_copies(client) == [long]

"""Sorting in from the inbox while the files stay there, as hard links or copies."""

import errno
import os
import shutil
from collections import namedtuple

import pytest
from conftest import do_import, units, wait_for_tasks, write
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_files import call, last_operation, tree
from test_inbox import look, paths, state

from grabbelkiste import files, transfer
from grabbelkiste.models import KeptFile, Move, Operation
from grabbelkiste.scanner import scan as scan_module
from grabbelkiste.tasks import TaskCancelled, TaskInterrupted

BOTH = pytest.mark.parametrize("mode", ["link", "copy"])
OLD, NEW = "Eingang/Comet Kart.sfc", "Comet Kart/Super Nintendo/Comet Kart.sfc"


@pytest.fixture(autouse=True)
def complete_at_once(monkeypatch):
    monkeypatch.setattr(scan_module, "SETTLE", 0)


def set_mode(client, folder, mode, sort=True, status=204):
    body = {"path": "Eingang", "sort": sort, "mode": mode}
    response = client.put(f"/api/v1/root-folders/{folder['id']}/inbox", json=body)
    assert response.status_code == status, response.text
    return response


@pytest.fixture
def arrive(client, scanned):
    """Set the mode, let files arrive, and import them. They are sorted in right away."""

    def run(mode, *names):
        set_mode(client, scanned.folder, mode)
        for name in names:
            write(scanned.root, f"Eingang/{name}", content=name)
        look(client)
        do_import(client)
        wait_for_tasks(client)
        return tree(scanned.root)

    run.root, run.folder, run.scan = scanned.root, scanned.folder, scanned
    return run


def undo(client):
    call(client, "POST", f"/operations/{last_operation(client)['id']}/undo")
    wait_for_tasks(client)
    [move] = client.get(f"/api/v1/operations/{last_operation(client)['id']}/moves").json()["items"]
    return move


def in_library(client):
    return {u["path"]: u["missing"] for u in units(client, state="imported", limit=200)["items"]}


@BOTH
def test_file_stays_and_is_not_offered_again(client, arrive, mode):
    after = arrive(mode, "Comet Kart.sfc")
    assert after == {OLD: "Comet Kart.sfc", NEW: "Comet Kart.sfc"}
    root = arrive.root
    assert (root / OLD).samefile(root / NEW) == (mode == "link")
    assert (root / OLD).stat().st_mtime_ns == (root / NEW).stat().st_mtime_ns
    look(client)
    arrive.scan()
    assert paths(client) == [] and in_library(client) == {NEW: False}
    found = state(client)
    assert (found["mode"], found["kept"], found["unsorted"]) == (mode, 1, 0)
    [move] = client.get(f"/api/v1/operations/{last_operation(client)['id']}/moves").json()["items"]
    assert move["mode"] == mode


@BOTH
def test_undo_removes_the_second_file_only(client, arrive, mode):
    arrive(mode, "Comet Kart.sfc")
    before = (arrive.root / OLD).stat().st_ino
    assert undo(client)["state"] == "done"
    assert tree(arrive.root) == {OLD: "Comet Kart.sfc"}
    assert (arrive.root / OLD).stat().st_ino == before
    assert not (arrive.root / "Comet Kart").exists()
    assert in_library(client) == {OLD: False}
    assert (state(client)["kept"], state(client)["unsorted"]) == (0, 1)


@BOTH
def test_undo_moves_back_what_is_gone_from_the_inbox(client, arrive, mode):
    arrive(mode, "Comet Kart.sfc")
    (arrive.root / OLD).unlink()
    look(client)
    assert state(client)["kept"] == 0 and in_library(client) == {NEW: False}
    assert undo(client)["state"] == "done"
    assert tree(arrive.root) == {OLD: "Comet Kart.sfc"}
    assert in_library(client) == {OLD: False}


@BOTH
def test_undo_deletes_nothing_that_differs(client, arrive, mode):
    arrive(mode, "Comet Kart.sfc")
    (arrive.root / OLD).unlink()
    write(arrive.root, OLD, content="another game")
    move = undo(client)
    assert (move["state"], move["problem"]) == ("failed", "target_taken")
    assert tree(arrive.root) == {OLD: "another game", NEW: "Comet Kart.sfc"}


def test_new_content_under_an_old_name_is_offered(client, arrive):
    arrive("copy", "Comet Kart.sfc")
    write(arrive.root, OLD, content="a newer dump")
    look(client)
    assert paths(client) == [OLD] and state(client)["kept"] == 0
    assert in_library(client) == {NEW: False}


@BOTH
def test_several_files_and_companions(client, arrive, mode):
    names = ["Iron Harbor/setup_iron_harbor_1.0.exe", "Iron Harbor/setup_iron_harbor_1.0-1.bin",
             "Iron Harbor/cover.jpg"]  # fmt: skip
    after = arrive(mode, *names)
    assert sorted(after.values()) == sorted(names * 2)
    assert {f"Eingang/{name}" for name in names} < set(after)
    assert state(client)["kept"] == 3
    look(client)
    assert paths(client) == []
    undo(client)
    assert set(tree(arrive.root)) == {f"Eingang/{name}" for name in names}
    assert state(client)["kept"] == 0


@BOTH
def test_a_whole_folder(client, arrive, mode):
    names = ["Moss Runner/setup.exe", "Moss Runner/data/a.cab", "Moss Runner/data/b.cab",
             "Moss Runner/Manuals/Moss Runner Manual.pdf"]  # fmt: skip
    after = arrive(mode, *names)
    # The manual lies in the folder and goes on from there: linked with it, and then moved.
    assert sorted(after.values()) == sorted(names * 2)
    assert {f"Eingang/{name}" for name in names} < set(after)
    look(client)
    arrive.scan()
    assert paths(client) == [] and state(client)["kept"] == 4
    assert not any(in_library(client).values())
    call(client, "POST", f"/operations/{last_operation(client)['id']}/undo")
    wait_for_tasks(client)
    assert set(tree(arrive.root)) == {f"Eingang/{name}" for name in names}
    assert all(path.startswith("Eingang/") for path in in_library(client))
    assert [p.name for p in arrive.root.iterdir()] == ["Eingang"]


@BOTH
def test_nothing_is_overwritten(client, arrive, mode):
    write(arrive.root, NEW, content="old")
    after = arrive(mode, "Comet Kart.sfc")
    assert after == {OLD: "Comet Kart.sfc", NEW: "old"}
    assert state(client)["kept"] == 0


def test_only_the_inbox_is_linked(client, arrive):
    """What is in the library already is moved, as ever."""
    arrive.scan("snes/Quest.sfc")
    do_import(client)
    set_mode(client, arrive.folder, "link", sort=False)
    write(arrive.root, OLD)
    look(client)
    do_import(client)
    call(client, "POST", "/organize/plan")
    wait_for_tasks(client)
    drawn = client.get("/api/v1/organize/draft").json()
    modes = {m["title"]: m["mode"] for m in drawn["items"]}
    assert modes == {"Comet Kart": "link", "Quest": "move"}
    # Another mode makes the preview wrong.
    set_mode(client, arrive.folder, "link", sort=True)
    assert client.get("/api/v1/organize/draft").json()["operation"] is not None
    set_mode(client, arrive.folder, "copy")
    assert client.get("/api/v1/organize/draft").json()["operation"] is None


def test_file_goes_to_the_trash_while_the_original_stays(client, arrive):
    arrive("link", "Comet Kart.sfc")
    [unit] = units(client, state="imported")["items"]
    client.post("/api/v1/units/unassign", json={"ids": [unit["id"]]})
    call(client, "POST", "/trash", ids=[unit["id"]])
    wait_for_tasks(client)
    call(client, "POST", "/trash/empty", ids=None)
    wait_for_tasks(client)
    look(client)
    assert tree(arrive.root) == {OLD: "Comet Kart.sfc"} and paths(client) == []


# --- when it does not work ---


def failing(code):
    def fail(*args, **kwargs):
        raise OSError(code, os.strerror(code))

    return fail


def test_no_hard_links(client, arrive, monkeypatch):
    arrive("link")
    monkeypatch.setattr(os, "link", failing(errno.EXDEV))
    after = arrive("link", "Comet Kart.sfc")  # the mode is set already, so it is not tried out
    assert after == {OLD: "Comet Kart.sfc"}
    [move] = client.get(f"/api/v1/operations/{last_operation(client)['id']}/moves").json()["items"]
    assert (move["state"], move["problem"]) == ("failed", "no_links")
    assert not (arrive.root / "Comet Kart").exists()
    set_mode(client, arrive.folder, "copy")
    assert set_mode(client, arrive.folder, "link", status=409).json()["detail"] == "no_hard_links"
    assert set(tree(arrive.root)) == {OLD}  # trying out leaves nothing


def test_link_that_fails_halfway_is_taken_back(client, arrive, monkeypatch):
    real, calls = os.link, []

    def link(source, target, **options):
        calls.append(source)
        if len(calls) == 4:  # 1 is trying it out
            failing(errno.EACCES)()
        real(source, target, **options)

    monkeypatch.setattr(os, "link", link)
    names = [f"Iron Harbor/setup_iron_harbor_1.0{end}" for end in (".exe", "-1.bin", "-2.bin")]
    after = arrive("link", *names)
    assert set(after) == {f"Eingang/{name}" for name in names}
    assert not (arrive.root / "Iron Harbor").exists()


def test_disk_full(client, arrive, monkeypatch):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(transfer.shutil, "disk_usage", lambda path: usage(10, 9, 1))
    assert arrive("copy", "Comet Kart.sfc") == {OLD: "Comet Kart.sfc"}
    [move] = client.get(f"/api/v1/operations/{last_operation(client)['id']}/moves").json()["items"]
    assert (move["state"], move["problem"]) == ("failed", "disk_full")
    assert not (arrive.root / "Comet Kart").exists()


class Context:
    """Stands in for a running task that is stopped while it copies."""

    def __init__(self, engine, stop=None):
        self.engine, self.stop, self.queued = engine, stop, []

    def progress(self, phase, count, force=False):
        if phase == "copying" and self.stop:
            raise self.stop

    def enqueue(self, *args):
        self.queued.append(args)


def draft_running(client, arrive):
    """An operation that has begun, but whose task has not."""
    set_mode(client, arrive.folder, "copy", sort=False)
    write(arrive.root, OLD, content="Comet Kart.sfc")
    look(client)
    do_import(client)
    call(client, "POST", "/inbox/sort")
    wait_for_tasks(client)
    operation_id = client.get("/api/v1/organize/draft").json()["operation"]["id"]
    with Session(client.app.state.engine) as db:
        db.get(Operation, operation_id).state = "running"
        db.commit()
    return operation_id


@pytest.mark.parametrize("stop", [TaskCancelled, TaskInterrupted])
def test_copying_can_be_stopped(client, arrive, stop):
    operation_id = draft_running(client, arrive)
    engine = client.app.state.engine
    with pytest.raises(stop):
        files.run_operation(Context(engine, stop), {"operation_id": operation_id})
    assert [p.name for p in arrive.root.rglob("*")] == ["Eingang", "Comet Kart.sfc"]
    # After a restart it starts anew; after a cancellation it is over.
    files.run_operation(Context(engine), {"operation_id": operation_id})
    assert (NEW in tree(arrive.root)) == (stop is TaskInterrupted)
    with Session(engine) as db:
        assert len(db.scalars(select(KeptFile)).all()) == (stop is TaskInterrupted)


@BOTH
def test_going_on_after_a_crash(client, arrive, mode):
    """The file was there already, but the database did not know."""
    operation_id = draft_running(client, arrive)
    engine = client.app.state.engine
    with Session(engine) as db:
        move = db.scalar(select(Move))
        move.state, move.mode = "moving", mode
        db.commit()
    (arrive.root / NEW).parent.mkdir(parents=True)
    (os.link if mode == "link" else shutil.copy2)(arrive.root / OLD, arrive.root / NEW)
    files.run_operation(Context(engine), {"operation_id": operation_id})
    assert in_library(client) == {NEW: False}
    assert tree(arrive.root) == {OLD: "Comet Kart.sfc", NEW: "Comet Kart.sfc"}


def test_half_a_copy_is_no_game(client, arrive):
    part = transfer.part_of(arrive.root / "snes/Quest.sfc")
    write(arrive.root, str(part.relative_to(arrive.root)))
    assert arrive.scan("snes/Moss Runner.sfc").keys() == {"snes/Moss Runner.sfc"}

import os
import threading

import pytest
from conftest import rescan, units, wait_for_tasks, write
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from grabbelkiste.app import create_app
from grabbelkiste.models import Task


@pytest.fixture
def games(tmp_path):
    root = tmp_path / "games"
    write(
        root,
        "snes/Super Meteor (Europe) (En,Fr,De).sfc",
        "snes/cover.jpg",
        "ps1/Game (Disc 1 of 2).chd",
        "unknown.zip",
        "@eaDir/snes/Thumb.sfc",
    )
    return root


@pytest.fixture
def folder(client, games):
    """A root folder that has been scanned once, which adding it does by itself."""
    created = client.post("/api/v1/root-folders", json={"path": str(games)}).json()
    wait_for_tasks(client)
    return created


def snapshot(root):
    return {p: p.stat().st_mtime_ns for p in root.rglob("*")}


def test_first_scan(client, folder):
    [task] = wait_for_tasks(client)
    assert task["status"] == "done"
    assert task["result"] == {
        "files": 4, "units": 3, "ignored": 1, "skipped": 0, "unreadable": 0,
        "added": 3, "changed": 0, "removed": 0,
    }  # fmt: skip
    meteor = units(client, search="meteor")["items"][0]
    assert meteor["title"] == "Super Meteor"
    assert meteor["languages"] == ["en", "fr", "de"]
    detail = client.get(f"/api/v1/units/{meteor['id']}").json()
    assert detail["files"] == [{"path": "snes/Super Meteor (Europe) (En,Fr,De).sfc", "size": 1}]
    [listed] = client.get("/api/v1/root-folders").json()
    assert listed["unit_count"] == 3 and listed["last_scanned_at"]


def test_rescan_finds_changes_and_keeps_ids(client, games, folder):
    before = {u["path"]: u["id"] for u in units(client)["items"]}
    files = snapshot(games)
    assert rescan(client, folder)["result"]["changed"] == 0
    assert snapshot(games) == files  # scanning touches nothing

    write(games, "snes/New.sfc")
    write(games, "unknown.zip", content="longer")
    write(games, "ps1/Game (Disc 2 of 2).chd")
    (games / "snes/Super Meteor (Europe) (En,Fr,De).sfc").unlink()
    result = rescan(client, folder)["result"]
    assert (result["added"], result["changed"], result["removed"]) == (1, 2, 1)
    after = {u["path"]: u for u in units(client)["items"]}
    assert after["unknown.zip"]["id"] == before["unknown.zip"]
    assert after["ps1/Game (Disc 1 of 2).chd"]["issues"] == []


def test_files_can_move_between_units(client, games, folder):
    write(games, "ps1/a.bin", "ps1/b.bin")
    rescan(client, folder)
    write(games, "ps1/a.cue", content='FILE "b.bin" BINARY')
    assert rescan(client, folder)["status"] == "done"
    write(games, "ps1/a.cue", content='FILE "a.bin" BINARY')
    assert rescan(client, folder)["status"] == "done"
    assert units(client, search="a.cue")["items"][0]["file_count"] == 2
    assert units(client, search="b.bin")["total"] == 1


def test_filters(client, folder):
    platforms = {p["slug"]: p["id"] for p in client.get("/api/v1/platforms").json()}
    assert units(client, platform=platforms["snes"])["total"] == 1
    assert [u["path"] for u in units(client, platform="none")["items"]] == ["unknown.zip"]
    assert [u["path"] for u in units(client, search="ps1", needs_review=True)["items"]] == [
        "ps1/Game (Disc 1 of 2).chd"
    ]
    assert units(client, search="%")["total"] == 0
    page = units(client, limit=1, offset=1)
    assert (page["total"], len(page["items"])) == (3, 1)


def test_empty_folder_does_not_wipe_the_results(client, games, folder):
    games.rename(games.with_name("elsewhere"))
    assert rescan(client, folder)["error"] == "path_not_readable"
    games.mkdir()  # what an unmounted disk looks like
    assert rescan(client, folder)["error"] == "root_folder_empty"
    assert units(client)["total"] == 3


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_unreadable_subfolder_keeps_its_units(client, games, folder):
    (games / "snes").chmod(0)
    try:
        result = rescan(client, folder)["result"]
    finally:
        (games / "snes").chmod(0o755)
    assert (result["unreadable"], result["removed"]) == (1, 0)
    assert units(client)["total"] == 3


def test_file_names_that_are_not_text(client, games, folder):
    with open(os.fsencode(games) + b"/snes/bad\xff.sfc", "w"):
        pass
    task = rescan(client, folder)
    assert (task["status"], task["result"]["skipped"]) == ("done", 1)


def test_removing_the_root_folder_removes_its_units(client, folder):
    assert client.delete(f"/api/v1/root-folders/{folder['id']}").status_code == 204
    assert units(client)["total"] == 0


def test_queue_deduplicates_cancels_and_reports_crashes(client):
    runner = client.app.state.tasks
    started, release = threading.Event(), threading.Event()

    def block(context, params):
        started.set()
        release.wait(5)
        context.check()
        return {}

    def crash(context, params):
        raise ValueError("secret detail")

    runner.handlers |= {"block": block, "crash": crash}
    running = runner.enqueue("block", {"n": 1}, "one")
    assert started.wait(5)
    assert runner.enqueue("block", {"n": 1}, "one").id == running.id
    queued = runner.enqueue("block", {"n": 2}, "two")
    crashing = runner.enqueue("crash", {}, "three")

    for task in (running, queued):
        assert client.post(f"/api/v1/tasks/{task.id}/cancel").status_code == 202
    release.set()
    tasks = {t["id"]: t for t in wait_for_tasks(client)}
    assert tasks[running.id]["status"] == tasks[queued.id]["status"] == "cancelled"
    assert (tasks[crashing.id]["status"], tasks[crashing.id]["error"]) == (
        "failed",
        "internal_error",
    )
    assert client.post(f"/api/v1/tasks/{queued.id}/cancel").status_code == 409


def test_interrupted_task_resumes_after_restart(client, settings, folder):
    with Session(client.app.state.engine) as db:
        db.add(Task(kind="scan", params={"root_folder_id": folder["id"]}, subject="x",
                    status="running"))  # fmt: skip
        db.commit()
    with TestClient(create_app(settings), cookies=client.cookies) as restarted:
        assert wait_for_tasks(restarted)[0]["status"] == "done"

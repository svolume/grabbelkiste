import sqlite3
import time
import zipfile
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from conftest import do_import, platform_id, units, wait_for_tasks, write
from fastapi.testclient import TestClient
from test_files import call as files_call
from test_files import tree

from grabbelkiste import backup
from grabbelkiste.app import create_app

URL = "/api/v1/system/backups"


def listed(client, kind="manual"):
    return [b["name"] for b in client.get(URL).json() if b["kind"] == kind]


def make(client):
    before = set(listed(client))
    assert client.post(URL).status_code == 204
    [name] = set(listed(client)) - before
    return name


def restore(client, name, status=204):
    response = client.post(f"{URL}/{name}/restore")
    assert response.status_code == status, response.text
    wait_for_tasks(client)
    return response


def titles(client):
    return {g["title"] for g in client.get("/api/v1/games").json()["items"]}


def add(client, title):
    body = {"title": title, "platform_ids": [platform_id(client, "snes")]}
    assert client.post("/api/v1/games", json=body).status_code == 201


def test_restore_brings_back_the_library(client):
    add(client, "Comet Kart")
    name = make(client)
    add(client, "Moss Runner")
    restore(client, name)  # still logged in
    assert titles(client) == {"Comet Kart"}
    [undo] = listed(client, "restore")
    restore(client, undo)
    assert titles(client) == {"Comet Kart", "Moss Runner"}


def test_library_works_on_after_restoring(client, scanned):
    scanned("snes/Comet Kart.sfc")
    do_import(client)
    name = make(client)
    (scanned.root / "snes/Comet Kart.sfc").unlink()
    write(scanned.root, "snes/Moss Runner.sfc", content="something else")
    restore(client, name)  # scans by itself
    assert units(client, state="imported")["items"][0]["missing"] is True
    assert units(client, state="pending")["items"][0]["path"] == "snes/Moss Runner.sfc"


def test_database_is_whole_after_restoring(client, settings):
    name = make(client)
    add(client, "Comet Kart")
    restore(client, name)
    with closing(sqlite3.connect(settings.database)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)


def test_trash_folders_are_never_used_twice(client, scanned):
    scanned("snes/A.sfc", "snes/B.sfc")
    name = make(client)
    files_call(client, "POST", "/trash", ids=[units(client)["items"][0]["id"]])
    wait_for_tasks(client)
    restore(client, name)
    files_call(client, "POST", "/trash", ids=[units(client)["items"][0]["id"]])
    wait_for_tasks(client)
    folders = {p.split("/")[1] for p in tree(scanned.root)}
    assert len(folders) == 2, folders


def test_withdrawn_key_stays_withdrawn(client):
    key = client.post("/api/v1/system/api-key").json()["key"]
    name = make(client)
    client.delete("/api/v1/system/api-key")
    restore(client, name)
    other = TestClient(client.app)
    assert other.get("/api/v1/games", headers={"X-Api-Key": key}).status_code == 401


def test_running_task_blocks_restoring(client):
    name = make(client)
    release = {"go": False}

    def slow(context, params):
        while not release["go"]:
            time.sleep(0.01)
        return {}

    client.app.state.tasks.handlers["slow"] = slow
    client.app.state.tasks.enqueue("slow", {}, "")
    try:
        assert restore_status(client, name) == (409, "tasks_active")
    finally:
        release["go"] = True
    wait_for_tasks(client)


def restore_status(client, name):
    response = client.post(f"{URL}/{name}/restore")
    return response.status_code, response.json()["detail"]


def test_damaged_and_foreign_files(client, settings):
    folder = settings.config_dir / "backups"
    (folder / "broken.zip").write_bytes(b"no zip")
    with zipfile.ZipFile(folder / "other.zip", "w") as archive:
        archive.writestr("readme.txt", "x")
    with zipfile.ZipFile(folder / "junk.zip", "w") as archive:
        archive.writestr("grabbelkiste.db", "x" * 5000)
    add(client, "Comet Kart")
    for name in ("broken.zip", "other.zip", "junk.zip"):
        assert restore_status(client, name) == (422, "backup_damaged"), name
    assert titles(client) == {"Comet Kart"}
    assert not list(folder.glob(".tmp-*"))


def test_backup_of_a_newer_version(client, settings, tmp_path):
    name = make(client)
    path = settings.config_dir / "backups" / name
    with zipfile.ZipFile(path) as archive:
        archive.extract("grabbelkiste.db", tmp_path)
    with closing(sqlite3.connect(tmp_path / "grabbelkiste.db")) as db, db:
        db.execute("UPDATE alembic_version SET version_num = '9999'")
    with zipfile.ZipFile(path, "w") as archive:
        archive.write(tmp_path / "grabbelkiste.db", "grabbelkiste.db")
    assert restore_status(client, name) == (422, "backup_too_new")


def test_download_and_delete(client, settings):
    name = make(client)
    assert client.get(f"{URL}/{name}").content[:2] == b"PK"
    assert client.get(f"{URL}/..%2fgrabbelkiste.db").status_code == 404
    assert client.get(f"{URL}/grabbelkiste.db").status_code == 404
    assert TestClient(client.app).get(f"{URL}/{name}").status_code == 401
    assert client.delete(f"{URL}/{name}").status_code == 204
    assert listed(client) == []
    assert settings.database.exists()


def test_once_a_day_and_not_forever(client, settings, monkeypatch):
    schedule = client.app.state.backups
    deadline = time.monotonic() + 5
    while not listed(client, "daily") and time.monotonic() < deadline:
        time.sleep(0.01)
    schedule.run_if_due()
    assert len(listed(client, "daily")) == 1
    now = datetime.now(UTC)
    folder = settings.config_dir / "backups"
    [first] = folder.glob("*-daily-*")
    first.unlink()
    for days in range(1, 11):
        stamp = now - timedelta(days=days, minutes=1)
        (folder / f"grabbelkiste-daily-{stamp:%Y%m%d-%H%M%S}.zip").write_bytes(b"x")
    schedule.run_if_due()
    assert len(listed(client, "daily")) == backup.KEEP["daily"]
    assert f"{now:%Y%m%d}" in listed(client, "daily")[0]


def test_failed_backup_is_reported(client, monkeypatch):
    client.app.state.backups.failed = True
    codes = [p["code"] for p in client.get("/api/v1/system").json()["problems"]]
    assert codes == ["backup_failed"]


def test_backup_before_an_update(settings):
    with TestClient(create_app(settings)):
        pass
    assert not [b for b in backup.list_backups(settings.database) if b.kind == "update"]
    config = Config()
    config.set_main_option("script_location", str(Path(backup.__file__).parent / "migrations"))
    config.set_main_option("sqlalchemy.url", settings.database_url)
    command.downgrade(config, "0008")
    with TestClient(create_app(settings)) as client:
        client.post("/api/v1/auth/setup", json={"username": "a", "password": "correct horse"})
        [name] = listed(client, "update")
        restore(client, name)  # an older one is brought up to date
        assert client.get("/api/v1/collections").json() == []


@pytest.mark.parametrize("kind", ["daily", "manual"])
def test_only_the_owner_can_read_them(client, settings, kind):
    name = backup.create_backup(settings.database, kind)
    assert (settings.config_dir / "backups" / name).stat().st_mode & 0o077 == 0

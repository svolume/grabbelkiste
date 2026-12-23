import shutil
import zipfile

import pytest
from conftest import platform_id, wait_for_tasks, write
from fastapi.testclient import TestClient
from packing import rar, seven_zip


def problems(client):
    return [(p["code"], p["subject"]) for p in client.get("/api/v1/system").json()["problems"]]


def test_all_well(client, scanned):
    scanned("snes/Comet Kart.sfc")
    assert problems(client) == []


def test_unreachable_folder(client, scanned):
    shutil.rmtree(scanned.root)
    assert problems(client) == [("root_unreachable", str(scanned.root))]


def test_failed_scan(client, scanned):
    scanned("snes/Comet Kart.sfc")
    shutil.rmtree(scanned.root / "snes")
    client.post("/api/v1/scan")
    wait_for_tasks(client)
    assert problems(client) == [("scan_failed", str(scanned.root))]


def test_low_space_is_reported_once_per_disk(client, scanned, monkeypatch):
    monkeypatch.setattr("grabbelkiste.health.LOW_SPACE", 2**70)
    assert [code for code, _ in problems(client)] == ["disk_low"]


def test_api_key(client):
    other = TestClient(client.app)  # without the session's cookie
    key = client.post("/api/v1/system/api-key").json()["key"]
    assert client.get("/api/v1/system").json()["api_key"] is True
    assert other.get("/api/v1/games").status_code == 401
    assert other.get("/api/v1/games", headers={"X-Api-Key": "wrong"}).status_code == 401
    assert other.get("/api/v1/games", headers={"X-Api-Key": key}).status_code == 200

    new = client.post("/api/v1/system/api-key").json()["key"]
    assert other.get("/api/v1/games", headers={"X-Api-Key": key}).status_code == 401
    assert client.delete("/api/v1/system/api-key").status_code == 204
    assert other.get("/api/v1/games", headers={"X-Api-Key": new}).status_code == 401


def test_key_is_not_stored_readable(client, settings):
    key = client.post("/api/v1/system/api-key").json()["key"]
    for file in settings.config_dir.glob("*.db*"):
        assert key.encode() not in file.read_bytes()


@pytest.mark.parametrize(
    "names, slug",
    [
        (["Comet Kart.sfc"], "snes"),
        (["Comet Kart.sfc", "readme.txt", "README.md"], "snes"),
        (["Comet Kart.md"], "megadrive"),
        (["tool.py", "README.md"], None),
        (["a.sfc", "b.gba"], None),
        (["setup.exe"], None),
    ],
)
@pytest.mark.parametrize("packing", ["zip", "7z", "rar"])
def test_platform_from_the_contents_of_an_archive(client, scanned, names, slug, packing):
    path = f"loose/Comet Kart.{packing}"
    members = {name: b"x" for name in names}
    if packing == "zip":
        write(scanned.root, path)
        with zipfile.ZipFile(scanned.root / path, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)
    else:
        (seven_zip if packing == "7z" else rar)(scanned.root / path, members)
    slug = slug or ("windows" if packing == "rar" else None)  # only Windows uses .rar
    expected = platform_id(client, slug) if slug else None
    assert scanned()[path]["platform_id"] == expected


def test_unreadable_archive_has_no_platform(client, scanned):
    write(scanned.root, "loose/Comet Kart.7z", "not an archive")
    write(scanned.root, "loose/Moss Runner.rar", "nor this")
    found = scanned()
    assert found["loose/Comet Kart.7z"]["platform_id"] is None
    assert found["loose/Moss Runner.rar"]["platform_id"] == platform_id(client, "windows")

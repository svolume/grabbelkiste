from collections import Counter

from fastapi.testclient import TestClient

from grabbelkiste.app import create_app
from grabbelkiste.seed import load_builtin_platforms

NEW = {
    "slug": "jaguar",
    "name": "Atari Jaguar",
    "category": "retro",
    "folder_aliases": [" Atari Jaguar ", ""],
    "extensions": ["J64", ".j64", "rom"],
}


def test_builtin_folder_names_are_unique():
    names = [n for p in load_builtin_platforms() for n in (p["slug"], *p["aliases"])]
    assert [n for n, count in Counter(names).items() if count > 1] == []
    assert all(n == n.lower() for n in names)


def test_create_normalizes_and_delete(client):
    created = client.post("/api/v1/platforms", json=NEW)
    assert created.status_code == 201
    body = created.json()
    assert body["folder_aliases"] == ["atari jaguar"]
    assert body["extensions"] == [".j64", ".rom"]
    assert client.delete(f"/api/v1/platforms/{body['id']}").status_code == 204
    assert client.delete(f"/api/v1/platforms/{body['id']}").status_code == 404


def test_folder_names_cannot_be_shared(client):
    for clash in ({"slug": "snes"}, {"folder_aliases": ["PSX"]}):
        response = client.post("/api/v1/platforms", json=NEW | clash)
        assert (response.status_code, response.json()["detail"]) == (409, "folder_name_taken")


def test_edits_to_builtin_platforms_survive_restart(client, settings):
    snes = next(p for p in client.get("/api/v1/platforms").json() if p["slug"] == "snes")
    edit = {"name": "SNES", "category": "retro", "folder_aliases": ["super"], "extensions": ["sfc"]}
    assert client.put(f"/api/v1/platforms/{snes['id']}", json=edit).status_code == 200
    assert client.delete(f"/api/v1/platforms/{snes['id']}").json()["detail"] == "platform_builtin"

    with TestClient(create_app(settings), cookies=client.cookies) as restarted:
        platforms = restarted.get("/api/v1/platforms").json()
    assert len(platforms) == len(load_builtin_platforms())
    after = next(p for p in platforms if p["slug"] == "snes")
    assert (after["name"], after["folder_aliases"]) == ("SNES", ["super"])

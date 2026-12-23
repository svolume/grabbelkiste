import csv
import io

import pytest
from conftest import do_import, platform_id, units


def call(client, action, status=200, **body):
    response = client.post(f"/api/v1/collections/{action}", json=body)
    assert response.status_code == status, response.text
    return response.json()


def names(client):
    return {c["name"]: c["count"] for c in client.get("/api/v1/collections").json()}


def games(client, **params):
    items = client.get("/api/v1/games", params=params).json()["items"]
    return {g["title"]: g["id"] for g in items}


@pytest.fixture
def library(client, scanned):
    scanned("snes/Comet Kart (Europe).sfc", "gba/Comet Kart (Europe).gba", "snes/Moss Runner.sfc")
    do_import(client)
    return games(client)


def test_add_find_and_take(client, library):
    assert call(client, "add", name=" Couch Co-op ", ids=[library["Comet Kart"]])["count"] == 1
    assert call(client, "add", name="Couch Co-op", ids=list(library.values()))["count"] == 1
    assert names(client) == {"Couch Co-op": 2}
    assert client.get("/api/v1/games/facets").json()["collections"] == ["Couch Co-op"]
    call(client, "take", name="Couch Co-op", ids=[library["Moss Runner"]])
    assert list(games(client, collection="Couch Co-op")) == ["Comet Kart"]
    detail = client.get(f"/api/v1/games/{library['Comet Kart']}").json()
    assert detail["collections"] == ["Couch Co-op"]


def test_add_everything_a_filter_finds(client, library):
    wanted = {"platform": platform_id(client, "gba")}
    assert call(client, "add", name="Unterwegs", filter=wanted)["count"] == 1
    assert list(games(client, collection="Unterwegs")) == ["Comet Kart"]
    call(client, "add", 422, name="x")
    call(client, "add", 422, name=" ", ids=[1])
    call(client, "add", 422, name="x", ids=[1], filter={})


def test_spelling_makes_no_second_collection(client, library):
    call(client, "add", name="Fertig", ids=[library["Comet Kart"]])
    call(client, "add", name="FERTIG", ids=[library["Moss Runner"]])
    assert names(client) == {"Fertig": 2}


def test_rename_and_join(client, library):
    call(client, "add", name="A", ids=list(library.values()))
    call(client, "add", name="B", ids=[library["Comet Kart"]])
    call(client, "rename", name="A", new_name="a")
    assert names(client) == {"a": 2, "B": 1}
    call(client, "rename", name="a", new_name="b")
    assert names(client) == {"B": 2}
    call(client, "rename", 404, name="a", new_name="c")
    call(client, "remove", name="B")
    assert names(client) == {}
    assert len(games(client)) == 2


def test_collected_game_outlives_its_files(client, library):
    call(client, "add", name="Merken", ids=[library["Moss Runner"]])
    unit = next(
        u for u in units(client, state="imported")["items"] if u["game_title"] == "Moss Runner"
    )
    client.post("/api/v1/units/unassign", json={"ids": [unit["id"]]})
    assert "Moss Runner" in games(client)
    call(client, "take", name="Merken", ids=[library["Moss Runner"]])
    assert "Moss Runner" not in games(client)


def test_merging_games_joins_their_collections(client, library):
    call(client, "add", name="A", ids=[library["Comet Kart"]])
    call(client, "add", name="B", ids=[library["Moss Runner"]])
    client.post(
        f"/api/v1/games/{library['Moss Runner']}/merge",
        json={"target_id": library["Comet Kart"]},
    )
    assert names(client) == {"A": 1, "B": 1}


def test_statistics(client, scanned, library):
    scanned("snes/Late Arrival.sfc")
    client.post(
        "/api/v1/games", json={"title": "Wish", "platform_ids": [platform_id(client, "snes")]}
    )
    found = client.get("/api/v1/statistics").json()
    assert (found["games"], found["files"]) == (3, 3)
    assert found["statuses"] == {"available": 3, "incomplete": 0, "wanted": 1}
    assert found["import_size"] == len("snes/Late Arrival.sfc")
    snes = next(p for p in found["platforms"] if p["platform_id"] == platform_id(client, "snes"))
    assert (snes["games"], snes["files"]) == (2, 2)
    assert snes["size"] == len("snes/Comet Kart (Europe).sfc") + len("snes/Moss Runner.sfc")
    assert found["size"] == sum(p["size"] for p in found["platforms"])
    assert found["trash_size"] == 0


def test_statistics_of_an_empty_library(client):
    found = client.get("/api/v1/statistics").json()
    assert (found["games"], found["size"], found["platforms"]) == (0, 0, [])


def test_export_as_csv(client, library):
    client.patch(f"/api/v1/games/{library['Moss Runner']}", json={"title": "=1+1"})
    call(client, "add", name="A, B", ids=[library["Comet Kart"]])
    response = client.get("/api/v1/export", params={"separator": "semicolon"})
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert ".csv" in response.headers["content-disposition"]
    text = response.content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text), delimiter=";"))
    assert len(rows) == 3
    assert {r["title"] for r in rows} == {"Comet Kart", "'=1+1"}  # no formula
    assert next(r for r in rows if r["title"] == "Comet Kart")["collections"] == "A, B"


def test_export_as_json(client, library):
    found = client.get("/api/v1/export", params={"format": "json"}).json()
    [kart] = [g for g in found["games"] if g["title"] == "Comet Kart"]
    assert len(kart["releases"]) == 2
    files = [e["files"][0]["path"] for r in kart["releases"] for e in r["entries"]]
    assert sorted(files) == ["gba/Comet Kart (Europe).gba", "snes/Comet Kart (Europe).sfc"]


def test_set_for_one_game(client, library):
    call(client, "add", name="Fertig", ids=[library["Moss Runner"]])
    url = f"/api/v1/collections/of-game/{library['Comet Kart']}"
    assert client.put(url, json={"names": ["neu", "fertig", "Neu"]}).status_code == 204
    assert names(client) == {"Fertig": 2, "neu": 1}
    client.put(url, json={"names": []})
    assert names(client) == {"Fertig": 1}

import io

import pytest
from conftest import do_import, platform_id, post, rescan, units, wait_for_tasks
from fastapi.testclient import TestClient
from PIL import Image

from grabbelkiste.app import create_app


def games(client, **params):
    return client.get("/api/v1/games", params=params).json()


def titles(client, **params):
    return [g["title"] for g in games(client, **params)["items"]]


def game(client, title):
    [found] = [g for g in games(client, limit=200)["items"] if g["title"] == title]
    return client.get(f"/api/v1/games/{found['id']}").json()


def statuses(client, title):
    slugs = {p["id"]: p["slug"] for p in client.get("/api/v1/platforms").json()}
    return {slugs[r["platform_id"]]: r["status"] for r in game(client, title)["releases"]}


def wish(client, title, *slugs, **extra):
    ids = [platform_id(client, slug) for slug in slugs]
    return client.post("/api/v1/games", json={"title": title, "platform_ids": ids, **extra})


def picture(color="red", size=(1200, 1800), kind="JPEG"):
    output = io.BytesIO()
    Image.new("RGB", size, color).save(output, kind)
    return output.getvalue()


def test_overview_shows_the_status_per_platform(client, scanned):
    scanned(
        "switch/Moss Runner.nsp",
        "pc/Moss Runner Patch 1.1.exe",
        "ps1/Moss Runner (Disc 2).chd",
    )
    do_import(client)
    wish(client, "moss runner", "snes")
    assert statuses(client, "Moss Runner") == {
        "switch": "available",
        "windows": "incomplete",  # a patch without the game
        "ps1": "incomplete",
        "snes": "wanted",
    }
    assert games(client)["total"] == 1

    (scanned.root / "switch/Moss Runner.nsp").unlink()
    scanned()
    assert statuses(client, "Moss Runner")["switch"] == "incomplete"


def test_wish_is_fulfilled_by_an_import(client, scanned):
    wish(client, "River Tale", "snes", "windows", year=1994)
    wishes = client.get("/api/v1/wishes").json()
    assert wishes["total"] == 2
    found = scanned("snes/River Tale (Europe).sfc")["snes/River Tale (Europe).sfc"]
    assert found["on_wishlist"]
    do_import(client)
    assert statuses(client, "River Tale") == {"snes": "available", "windows": "wanted"}
    assert client.get("/api/v1/wishes").json()["total"] == 1
    # Undoing the import brings the wish back.
    post(client, "unassign", filter={})
    assert client.get("/api/v1/wishes").json()["total"] == 2


def test_wishes_add_up_and_can_be_removed(client):
    first = wish(client, "River Tale", "snes").json()
    again = wish(client, "The River Tale", "snes", "nes").json()
    assert (again["id"], again["added"]) == (first["id"], 1)
    url = f"/api/v1/games/{first['id']}/wishes"
    assert client.post(url, json={"platform_id": platform_id(client, "nes")}).status_code == 409
    assert (
        client.get("/api/v1/wishes", params={"platform": platform_id(client, "nes")}).json()[
            "total"
        ]
        == 1
    )
    for item in client.get("/api/v1/wishes").json()["items"]:
        assert client.delete(f"/api/v1/wishes/{item['release_id']}").status_code == 204
    assert games(client)["total"] == 0


def test_same_title_needs_a_year(client):
    wish(client, "Doomed", "dos", year=1993)
    wish(client, "Doomed", "windows", year=2016)
    assert games(client)["total"] == 2
    assert wish(client, "Doomed", "ps4").json()["detail"] == "game_year_needed"


def test_filters(client, scanned):
    scanned(
        "snes/Quest (Europe) (En,De).sfc", "snes/Moss (USA).sfc", "nes/Moss (Europe).nes",
        "gba/Pébble (Japan).gba",
    )  # fmt: skip
    do_import(client)
    wish(client, "Quest", "nes")
    moss = game(client, "Moss")["id"]
    client.patch(f"/api/v1/games/{moss}", json={"genres": ["Platformer"], "alt_titles": ["Möös"]})
    snes, nes = platform_id(client, "snes"), platform_id(client, "nes")
    assert titles(client) == ["Moss", "Pébble", "Quest"]
    assert titles(client, platform=snes, region="Europe") == ["Quest"]  # on the same release
    assert titles(client, platform=nes, status="wanted") == ["Quest"]
    assert titles(client, language="de") == ["Quest"]
    assert titles(client, genre="Platformer") == ["Moss"]
    assert titles(client, search="pebble") == ["Pébble"]
    assert titles(client, search="möö") == ["Moss"]
    assert titles(client, search="%") == []
    assert client.get("/api/v1/games/facets").json() == {
        "collections": [],
        "genres": ["Platformer"],
        "regions": ["Europe", "Japan", "USA"],
        "languages": ["de", "en"],
    }


def test_rename_keeps_new_files_coming(client, scanned):
    scanned("snes/Thlema.sfc")
    do_import(client)
    found = game(client, "Thlema")
    url = f"/api/v1/games/{found['id']}"
    assert client.patch(url, json={"title": "Thelma", "description": "Fun"}).status_code == 204
    assert game(client, "Thelma")["alt_titles"] == ["Thlema"]
    assert units(client, state="imported")["items"][0]["game_title"] == "Thelma"
    later = scanned("nes/Thlema.nes", "snes/Thlema Update 1.1.sfc")
    assert {u["game_title"] for u in later.values()} == {"Thelma"}
    do_import(client)
    assert statuses(client, "Thelma") == {"snes": "available", "nes": "available"}


def test_rename_cannot_create_a_twin(client):
    wish(client, "One", "snes")
    other = wish(client, "Two", "snes", year=2000).json()["id"]
    url = f"/api/v1/games/{other}"
    assert client.patch(url, json={"title": "one"}).json()["detail"] == "game_title_taken"


def test_merge(client, scanned):
    scanned("snes/Breath.sfc", "nes/Breath.nes", "nes/Breath of Moss.nes")
    do_import(client)
    wish(client, "Breath of Moss", "snes")
    source, target = game(client, "Breath"), game(client, "Breath of Moss")
    url = f"/api/v1/games/{source['id']}/merge"
    assert client.post(url, json={"target_id": source["id"]}).status_code == 422
    assert client.post(url, json={"target_id": target["id"]}).status_code == 204
    merged = game(client, "Breath of Moss")
    assert games(client)["total"] == 1 and merged["alt_titles"] == ["Breath"]
    assert statuses(client, "Breath of Moss") == {"snes": "available", "nes": "available"}
    assert sorted(len(r["units"]) for r in merged["releases"]) == [1, 2]


def test_deleting_a_game_returns_its_files(client, scanned):
    scanned("snes/a.sfc")
    do_import(client)
    url = f"/api/v1/games/{game(client, 'a')['id']}"
    client.patch(url, json={"year": 1999})
    assert client.delete(url).status_code == 204
    assert (games(client)["total"], units(client)["total"]) == (0, 1)
    assert (scanned.root / "snes/a.sfc").exists()


def test_edited_games_outlive_their_files(client, scanned):
    scanned("snes/a.sfc", "snes/b.sfc")
    do_import(client)
    client.patch(f"/api/v1/games/{game(client, 'a')['id']}", json={"description": "mine"})
    post(client, "unassign", filter={})
    assert titles(client) == ["a"]
    do_import(client)
    assert game(client, "a")["description"] == "mine"


def test_cover_upload(client, settings):
    game_id = wish(client, "a", "snes").json()["id"]
    url = f"/api/v1/games/{game_id}/cover"
    for bad in (b"", b"nope", b"<svg/>", picture(kind="BMP"), picture(kind="JPEG")[:500]):
        assert client.put(url, content=bad).json()["detail"] == "image_invalid"
    assert client.put(url, content=b"x" * (20 * 1024 * 1024 + 1)).status_code == 413

    assert client.put(url, content=picture(kind="PNG")).status_code == 204
    name = game(client, "a")["cover"]
    response = client.get(f"/api/v1/covers/{name}")
    with Image.open(io.BytesIO(response.content)) as image:
        assert (image.format, image.size) == ("WEBP", (600, 900))
    assert client.get("/api/v1/covers/..%2Fgrabbelkiste.db").status_code == 404

    client.delete(url)
    assert game(client, "a")["cover"] is None
    with TestClient(create_app(settings)):  # starting cleans up
        assert list(settings.covers_dir.iterdir()) == []


@pytest.fixture
def with_pictures(scanned):
    for path, color in {
        "pc/Solo/cover.jpg": "red",
        "snes/Named.png": "green",
        "snes/cover.jpg": "blue",  # in the platform folder: belongs to nobody
        "nes/A-D/cover.jpg": "blue",  # two games: belongs to neither
    }.items():
        (scanned.root / path).parent.mkdir(parents=True, exist_ok=True)
        kind = "PNG" if path.endswith("png") else "JPEG"
        (scanned.root / path).write_bytes(picture(color, kind=kind))
    (scanned.root / "pc/Broken").mkdir()
    (scanned.root / "pc/Broken/cover.jpg").write_bytes(b"not a picture")
    scanned(
        "pc/Solo/setup_solo_1.0.exe", "snes/Named.sfc", "snes/Other.sfc", "nes/A-D/A.nes",
        "nes/A-D/B.nes", "pc/Broken/Broken.zip",
    )  # fmt: skip
    return scanned


def test_covers_from_game_folders(client, with_pictures):
    do_import(client)
    task = wait_for_tasks(client)[0]
    assert (task["kind"], task["result"]) == ("covers", {"covers": 2, "failed": 1})
    with_cover = {g["title"] for g in games(client)["items"] if g["cover"]}
    assert with_cover == {"Solo", "Named"}

    # Removed by hand stays removed.
    solo = game(client, "Solo")["id"]
    client.delete(f"/api/v1/games/{solo}/cover")
    rescan(client, with_pictures.folder)
    wait_for_tasks(client)
    assert game(client, "Solo")["cover"] is None


def test_cover_added_later_is_found_by_a_scan(client, scanned):
    scanned("pc/Solo/Solo.zip")
    do_import(client)
    (scanned.root / "pc/Solo/folder.jpg").write_bytes(picture())
    scanned()
    wait_for_tasks(client)
    assert game(client, "Solo")["cover"]

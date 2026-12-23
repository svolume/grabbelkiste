"""TheGamesDB as a second source, on its own and next to IGDB."""

import pytest
from conftest import platform_id, wait_for_tasks
from fake_igdb import SECRET, FakeIgdb, game
from fake_tgdb import KEY, FakeTgdb, entry
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from grabbelkiste import igdb as igdb_module
from grabbelkiste import thegamesdb
from grabbelkiste.app import create_app
from grabbelkiste.tgdb_match import _platform_slugs

API = "/api/v1"


@pytest.fixture
def services(monkeypatch):
    monkeypatch.setattr(igdb_module, "_INTERVAL", 0)
    monkeypatch.setattr(thegamesdb, "_INTERVAL", 0)
    igdb, tgdb = FakeIgdb().start(), FakeTgdb().start()
    yield igdb, tgdb
    igdb.stop()
    tgdb.stop()


@pytest.fixture
def igdb(services):
    return services[0]


@pytest.fixture
def tgdb(services):
    return services[1]


@pytest.fixture
def anonymous(settings, services):
    igdb, tgdb = services
    settings.igdb_url, settings.igdb_login_url = f"{igdb.url}/v4", f"{igdb.url}/login"
    settings.igdb_image_url = f"{igdb.url}/images"
    settings.tgdb_url = tgdb.url
    with TestClient(create_app(settings)) as client:
        yield client


def connect(client, key=KEY, auto=True):
    return client.put(f"{API}/settings/thegamesdb", json={"api_key": key, "auto": auto})


def connect_igdb(client):
    body = {"client_id": "me", "client_secret": SECRET, "auto": True}
    assert client.put(f"{API}/settings/igdb", json=body).status_code == 204


def wish(client, title, slug="windows"):
    body = {"title": title, "platform_ids": [platform_id(client, slug)]}
    response = client.post(f"{API}/games", json=body)
    assert response.status_code == 201, response.text
    wait_for_tasks(client)
    return response.json()["id"]


def detail(client, game_id):
    return client.get(f"{API}/games/{game_id}").json()


def searches(tgdb):
    return [params for path, params in tgdb.requests if "ByGameName" in path]


def test_platform_names(client):
    names = {
        1: "PC|pc", 7: "Nintendo Entertainment System (NES)|nintendo-entertainment-system-nes",
        6: "Super Nintendo (SNES)|super-nintendo-snes", 11: "Sony Playstation 2|sony-playstation-2",
        18: "Sega Genesis|sega-genesis", 36: "Sega Mega Drive|sega-mega-drive",
        4911: "Nintendo Game Boy Advance|nintendo-gameboy-advance", 20: "MS-DOS|ms-dos",
        8: "Nintendo DS|nintendo-ds", 9999: "Something Nobody Has|something",
    }  # fmt: skip
    with Session(client.app.state.engine) as db:
        assert _platform_slugs(db, names) == {
            1: "windows", 7: "nes", 6: "snes", 11: "ps2", 18: "megadrive", 36: "megadrive",
            4911: "gba", 20: "dos", 8: "nds",
        }  # fmt: skip


def test_key_is_checked_and_never_shown(client, tgdb):
    response = connect(client, key="wrong")
    assert (response.status_code, response.json()["detail"]) == (422, "tgdb_credentials")
    assert connect(client).status_code == 204
    settings = client.get(f"{API}/settings/thegamesdb").json()
    assert settings == {"configured": True, "auto": True, "allowance": 998}
    assert KEY not in client.get(f"{API}/settings/thegamesdb").text
    # Without a new key, nothing is asked.
    assert client.put(f"{API}/settings/thegamesdb", json={"auto": False}).status_code == 204
    assert len(tgdb.requests) == 2
    assert client.delete(f"{API}/settings/thegamesdb").status_code == 204
    assert client.get(f"{API}/settings/thegamesdb").json()["configured"] is False


def test_on_its_own(client, tgdb):
    tgdb.games = [
        entry(10, "Comet Kart", platform=6, date="1994-05-01", genres=(1, 8)),
        entry(11, "Comet Kart", platform=7, date="1993-01-01"),
    ]
    tgdb.boxart = {10}
    connect(client)
    game_id = wish(client, "comet kart", "snes")
    found = detail(client, game_id)
    assert (found["title"], found["year"], found["genres"]) == (
        "Comet Kart",
        1994,
        ["Action", "Platform"],
    )
    assert found["description"] == "About Comet Kart."
    assert found["cover"] and found["tgdb_name"] == "Comet Kart"
    assert found["tgdb_url"] == "https://thegamesdb.net/game.php?id=10"
    [search] = searches(tgdb)
    assert (search["name"], search["filter[platform]"]) == ("comet kart", "6")
    task = wait_for_tasks(client)[0]
    assert task["result"]["completed"] == 1


def test_same_game_on_several_platforms(client, tgdb):
    tgdb.games = [entry(20, "Moss Runner", platform=18), entry(21, "Moss Runner", platform=36)]
    tgdb.boxart = {21}
    connect(client)
    game_id = wish(client, "Moss Runner", "megadrive")
    assert detail(client, game_id)["tgdb_url"].endswith("id=21")  # the one with a cover


def test_only_what_igdb_leaves_open(client, igdb, tgdb):
    igdb.games = [game(1, "Moon Base", 1999)]
    tgdb.games = [entry(30, "Moon Base", overview="Other words."), entry(31, "Star Farm")]
    connect_igdb(client)
    connect(client)
    known = wish(client, "Moon Base")
    unknown = wish(client, "Star Farm")
    assert [s["name"] for s in searches(tgdb)] == ["Star Farm"]
    assert detail(client, known)["description"] == "About Moon Base."
    assert detail(client, unknown)["description"] == "About Star Farm."
    counts = client.get(f"{API}/matches/counts").json()
    assert (counts["none"], counts["completed"], counts["to_complete"]) == (1, 1, 0)


def test_igdb_without_a_cover(client, igdb, tgdb):
    igdb.games = [game(1, "Moon Base", 1999)]
    igdb.images = False
    tgdb.games = [entry(30, "Moon Base", date="1999-02-02", overview="Other words.")]
    tgdb.boxart = {30}
    connect_igdb(client)
    connect(client)
    found = detail(client, wish(client, "Moon Base"))
    assert found["description"] == "About Moon Base."  # IGDB came first
    assert found["cover"] and found["tgdb_name"] == "Moon Base"


def test_choose_by_hand_and_undo(client, tgdb):
    tgdb.games = [entry(40, "Iron Harbor", date="2001-01-01"), entry(41, "Iron Harbour II")]
    tgdb.boxart = {40, 41}
    connect(client)
    game_id = wish(client, "Harbor Thing")
    assert detail(client, game_id)["tgdb_name"] is None
    response = client.get(
        f"{API}/games/{game_id}/candidates", params={"source": "tgdb", "search": "Iron Harbor"}
    )
    found = response.json()
    assert [(c["id"], c["source"]) for c in found][:1] == [(40, "tgdb")]
    assert found[0]["cover_url"].endswith("/boxart/front/40-1.jpg")
    body = {"id": 40, "source": "tgdb", "use_title": True}
    assert client.put(f"{API}/games/{game_id}/match", json=body).status_code == 204
    chosen = detail(client, game_id)
    assert (chosen["title"], chosen["year"], bool(chosen["cover"])) == ("Iron Harbor", 2001, True)
    response = client.delete(f"{API}/games/{game_id}/match", params={"source": "tgdb"})
    assert response.status_code == 204
    gone = detail(client, game_id)
    assert (gone["cover"], gone["description"], gone["tgdb_name"]) == (None, None, None)
    # Not asked again by itself.
    client.post(f"{API}/matches/lookup", json={"again": True})
    wait_for_tasks(client)
    assert detail(client, game_id)["tgdb_name"] is None


def test_allowance_used_up(client, tgdb):
    connect(client)
    tgdb.allowance = 0
    wish(client, "Glacier Peak")
    task = wait_for_tasks(client)[0]
    assert (task["kind"], task["error"]) == ("metadata", "tgdb_allowance")
    assert client.get(f"{API}/settings/thegamesdb").json()["allowance"] == 0
    problems = client.get(f"{API}/system").json()["problems"]
    assert {"code": "tgdb_allowance", "subject": "TheGamesDB"} in problems
    tgdb.allowance = 5
    response = client.post(f"{API}/matches/lookup", json={})
    assert response.status_code == 202
    assert wait_for_tasks(client)[0]["status"] == "done"


def test_lookup_needs_some_source(client):
    response = client.post(f"{API}/matches/lookup", json={})
    assert (response.status_code, response.json()["detail"]) == (409, "igdb_not_configured")

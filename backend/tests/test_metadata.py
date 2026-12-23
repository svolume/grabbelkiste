import re

import fake_igdb
import pytest
from conftest import CREDENTIALS, do_import, platform_id, wait_for_tasks, write
from fake_igdb import SECRET, FakeIgdb, game
from fastapi.testclient import TestClient
from PIL import Image

from grabbelkiste import igdb as igdb_module
from grabbelkiste.app import create_app
from grabbelkiste.metadata import Wanted, choose, look_up, rank

API = "/api/v1"


@pytest.fixture
def igdb(monkeypatch):
    monkeypatch.setattr(igdb_module, "_INTERVAL", 0)
    fake = FakeIgdb().start()
    yield fake
    fake.stop()


@pytest.fixture
def anonymous(settings, igdb):
    settings.igdb_url, settings.igdb_login_url = f"{igdb.url}/v4", f"{igdb.url}/login"
    settings.igdb_image_url = f"{igdb.url}/images"
    with TestClient(create_app(settings)) as client:
        yield client


def connect(client, secret=SECRET, auto=True):
    body = {"client_id": "me", "client_secret": secret, "auto": auto}
    return client.put(f"{API}/settings/igdb", json=body)


def wish(client, title, slug="windows", year=None):
    body = {"title": title, "year": year, "platform_ids": [platform_id(client, slug)]}
    response = client.post(f"{API}/games", json=body)
    assert response.status_code == 201, response.text
    wait_for_tasks(client)
    return response.json()["id"]


def detail(client, game_id):
    return client.get(f"{API}/games/{game_id}").json()


def counts(client):
    return client.get(f"{API}/matches/counts").json()


# --- choosing ---


def pick(title, *entries, year=None, platforms=({6},)):
    wanted = Wanted(title, year, list(platforms))
    found = choose(wanted, rank(wanted, list(entries)))
    return found and found["id"]


def test_choose_needs_the_same_name():
    entries = [game(1, "Moon Base"), game(2, "Moon Base II"), game(3, "Moon Base: Eclipse")]
    assert pick("Moon Base", *entries) == 1
    assert pick("The Moon Base 2", *entries) == 2
    assert pick("MoonBase - Eclipse", *entries) == 3
    assert pick("Moon Base 3", *entries) is None
    assert pick("Moon", *entries) is None


def test_choose_between_original_and_remake():
    entries = [game(1, "Moon Base", 1999), game(2, "Moon Base", 2017)]
    assert pick("Moon Base", *entries) is None
    assert pick("Moon Base", *entries, year=2017) == 2
    assert pick("Moon Base", *entries, year=2018) == 2
    assert pick("Moon Base", *entries, year=2008) is None


def test_choose_respects_the_platform():
    entries = [game(1, "Moon Base", platforms=[19]), game(2, "Moon Base", platforms=[7])]
    assert pick("Moon Base", *entries, platforms=[{7}]) == 2
    assert pick("Moon Base", entries[0], platforms=[{7}]) is None
    assert pick("Moon Base", entries[0], platforms=[]) == 1  # a platform of the user's own


def test_choose_for_an_edition():
    plain, gold = game(1, "Moon Base"), game(2, "Moon Base: Gold")
    assert pick("Moon Base Gold Edition", plain) == 1
    assert pick("Moon Base Gold", plain, gold) == 2
    assert pick("Moon Base HD Remastered", plain) == 1
    assert pick("Moon Base Gold Edition", game(3, "Moon Base 2")) is None
    assert pick("Moon Base 2 Gold Edition", plain) is None


def test_choose_by_other_name_and_not_a_mod():
    assert pick("Mondbasis", game(1, "Moon Base", others=["Mondbasis"])) == 1
    main, other = game(1, "Moon Base"), game(2, "Star Farm", others=["Moon Base"])
    assert pick("Moon Base", main, other) == 1
    assert pick("Moon Base", game(1, "Moon Base", game_type=5)) is None


def test_choose_among_ports_of_one_game():
    original = game(1, "Moon Base", 1988, platforms=[52], total_rating_count=40)
    nes = game(2, "Moon Base", 1990, platforms=[18], game_type=11, parent_game=1)
    famicom = game(3, "Moon Base", 1991, platforms=[99], game_type=10, version_parent=2)
    both = game(4, "Moon Base", 1990, platforms=[18, 99], game_type=11, parent_game=1)
    assert pick("Moon Base", original, nes, famicom, platforms=[{18, 99}]) == 2
    assert pick("Moon Base", original, nes, famicom, both, platforms=[{18, 99}]) == 4
    # Two games that only share their name still need a choice.
    other = game(5, "Moon Base", 1993, platforms=[18])
    assert pick("Moon Base", nes, other, platforms=[{18}]) is None


def test_choose_the_one_that_covers_the_platforms():
    # A port to another console counts as the same game.
    first = game(1, "Moon Base", 1991, platforms=[6, 18])
    remake = game(2, "Moon Base", 2020, platforms=[6])
    assert pick("Moon Base", first, remake, platforms=[{6}, {18}]) == 1
    assert pick("Moon Base", first, remake, platforms=[{6}]) is None


def test_choose_over_stubs_and_bundles():
    real = game(1, "Moon Base", 1990, platforms=[18])
    stub = game(2, "Moon Base", platforms=[])
    assert pick("Moon Base", real, stub, platforms=[{18}]) == 1
    bundle = game(3, "Moon Base", 1990, platforms=[18], game_type=3)
    assert pick("Moon Base", real, bundle, platforms=[{18}]) == 1
    dlc = game(4, "Moon Base", 1990, platforms=[18], game_type=1)
    assert pick("Moon Base", real, dlc, platforms=[{18}]) == 1
    assert pick("Moon Base", dlc, platforms=[{18}]) == 4  # an add-on kept as a game


def test_choose_the_well_known_one():
    known = game(1, "Moon Base", 2004, total_rating_count=300)
    rerelease = game(2, "Moon Base", 2019, total_rating_count=20)
    assert pick("Moon Base", known, rerelease) == 1
    close = game(3, "Moon Base", 2012, total_rating_count=150)
    assert pick("Moon Base", known, close) is None


def test_choose_a_near_name_on_the_platform():
    near = game(1, "Moon Bases", 1990, platforms=[18])
    assert pick("Moon Base", near, platforms=[{18}]) == 1
    assert pick("Moon Base", near, platforms=[{6}]) is None
    assert pick("Moon Base", near, game(2, "Moon Based", platforms=[18]), platforms=[{18}]) is None
    assert pick("Moon Base 1 + 2", game(3, "Moon Base 1 and 2")) == 3
    # A short word more is an add-on, not a typo.
    assert (
        pick("Moon Base 2 - XP", game(4, "Moon Base 2", platforms=[18]), platforms=[{18}]) is None
    )


def test_choose_the_one_whose_name_holds_the_title():
    longer = game(1, "Toy Maker: Moon Base Rescue", 1990, platforms=[18])
    assert pick("Moon Base Rescue", longer, platforms=[{18}]) == 1
    assert pick("Moon Base Rescue", longer, platforms=[{6}]) is None
    assert pick("Moon Base Rescue 2", longer, platforms=[{18}]) is None  # not part 2
    other = game(2, "Moon Base Rescue Deluxe", 1992, platforms=[18])
    assert pick("Moon Base Rescue", longer, other, platforms=[{18}]) is None
    assert pick("Rescue", longer, platforms=[{18}]) is None  # one word says too little
    mod = game(3, "Moon Base Rescue Remix", 2015, platforms=[18], game_type=5)
    assert pick("Moon Base Rescue", mod, platforms=[{18}]) is None


class StrictIgdb:
    """Like IGDB, finds only what is asked for letter by letter."""

    def __init__(self, *entries):
        self.entries, self.asked = entries, []

    def search(self, _key, title):
        self.asked.append(title)
        return [e for e in self.entries if e["name"].lower().startswith(title.lower())]

    def by_other_name(self, _key, _title):
        return []


def test_look_up_asks_again_without_punctuation_and_subtitle():
    entry = game(1, "Moon Base II", 1990, platforms=[18])
    igdb = StrictIgdb(entry, game(2, "Moon-Base", 1988, platforms=[18]))
    wanted = Wanted("Moon-Base II - The Return", None, [{18}])
    ranked = look_up(igdb, ("id", "secret"), wanted)
    assert igdb.asked == [
        "Moon-Base II - The Return", "Moon Base II The Return", "Moon-Base II", "Moon Base II"
    ]  # fmt: skip
    assert entry in [e for _, e in ranked]
    stop = StrictIgdb(game(3, "Moon-Base II - The Return", 1990, platforms=[18]))
    look_up(stop, ("id", "secret"), wanted)
    assert stop.asked == ["Moon-Base II - The Return"]  # found at once


# --- settings ---


def test_without_a_key_nothing_is_asked(client, igdb):
    assert client.get(f"{API}/settings/igdb").json() == {
        "configured": False, "client_id": "", "auto": True,
    }  # fmt: skip
    game_id = wish(client, "Moon Base")
    for response in (
        client.post(f"{API}/matches/lookup", json={}),
        client.get(f"{API}/games/{game_id}/candidates"),
        client.put(f"{API}/games/{game_id}/match", json={"igdb_id": 1}),
    ):
        assert (response.status_code, response.json()["detail"]) == (409, "igdb_not_configured")
    assert igdb.logins == 0 and igdb.queries == []


def test_key_is_checked_and_never_shown(client, igdb):
    response = connect(client, secret="wrong")
    assert (response.status_code, response.json()["detail"]) == (422, "igdb_credentials")
    assert not client.get(f"{API}/settings/igdb").json()["configured"]
    assert connect(client).status_code == 204
    shown = client.get(f"{API}/settings/igdb")
    assert shown.json() == {"configured": True, "client_id": "me", "auto": True}
    assert SECRET not in shown.text
    # Changing another setting keeps the secret.
    body = {"client_id": "me", "auto": False}
    assert client.put(f"{API}/settings/igdb", json=body).status_code == 204
    assert client.get(f"{API}/settings/igdb").json()["auto"] is False
    assert client.delete(f"{API}/settings/igdb").status_code == 204
    assert not client.get(f"{API}/settings/igdb").json()["configured"]


def test_connection_test_logs_in_and_looks_up(client, igdb, monkeypatch):
    body = {"title": "Moon Base", "platform": "nes"}
    response = client.post(f"{API}/settings/igdb/test", json=body)
    assert (response.status_code, response.json()["detail"]) == (409, "igdb_not_configured")
    igdb.games = [
        game(1, "Moon Base", 1990, platforms=[18]),
        game(2, "Moon Base", 2015, platforms=[6]),
        game(3, "Moon Base Rescue", 1992, platforms=[18]),
    ]
    connect(client)
    wait_for_tasks(client)
    logins, queries = igdb.logins, len(igdb.queries)
    found = client.post(f"{API}/settings/igdb/test", json=body).json()
    assert igdb.logins == logins + 1  # with a fresh login, so a revoked key shows
    assert found["chosen"] == 1
    assert [c["id"] for c in found["candidates"]][0] == 1
    assert {c["platforms"][0] for c in found["candidates"]} == {"nes", "windows"}
    # Without a platform both are the same name: nothing would be chosen.
    loose = client.post(f"{API}/settings/igdb/test", json={"title": "Moon Base"}).json()
    assert loose["chosen"] is None and len(loose["candidates"]) == 3
    # Only the title went out, and nothing was stored.
    sent = {q for _, b in igdb.queries[queries:] for q in re.findall(r'(?:search|~) "(.*?)"', b)}
    assert sent == {"Moon Base"}
    assert client.get(f"{API}/games").json()["total"] == 0
    # A secret that Twitch no longer takes, and an IGDB that refuses
    monkeypatch.setattr(fake_igdb, "SECRET", "renewed")
    failed = client.post(f"{API}/settings/igdb/test", json=body)
    assert (failed.status_code, failed.json()["detail"]) == (422, "igdb_credentials")
    monkeypatch.undo()
    igdb.failures = [400]
    failed = client.post(f"{API}/settings/igdb/test", json=body)
    assert (failed.status_code, failed.json()["detail"]) == (502, "igdb_failed")
    assert client.post(f"{API}/settings/igdb/test", json={"title": " "}).status_code == 422


def test_settings_need_a_login(anonymous):
    assert anonymous.post(f"{API}/auth/setup", json=CREDENTIALS).status_code == 204
    anonymous.cookies.clear()
    assert anonymous.get(f"{API}/settings/igdb").status_code == 401
    assert connect(anonymous).status_code == 401


# --- looking up ---


def test_new_games_are_looked_up_after_the_import(client, scanned, igdb):
    igdb.games = [game(1, "Moon Base: Eclipse", 2004, summary="Dark.")]
    connect(client)
    scanned("pc/Moon Base - Eclipse.zip")
    do_import(client)
    task = wait_for_tasks(client)[0]
    assert (task["kind"], task["status"]) == ("metadata", "done")
    assert task["result"] == {"matched": 1, "unsure": 0, "not_found": 0, "completed": 0}
    [found] = client.get(f"{API}/games").json()["items"]
    assert (found["title"], found["year"]) == ("Moon Base: Eclipse", 2004)
    shown = detail(client, found["id"])
    assert (shown["match"], shown["description"], shown["genres"]) == (
        "auto", "Dark.", ["Adventure"],
    )  # fmt: skip
    assert client.get(f"{API}/covers/{shown['cover']}").status_code == 200
    # The old spelling still leads here.
    scanned("snes/Moon Base - Eclipse.sfc")
    do_import(client)
    assert client.get(f"{API}/games").json()["total"] == 1


def test_only_the_title_is_sent(client, igdb):
    connect(client)
    wish(client, 'Moon "Base"; where id = 5', year=1999)
    endpoint, body = igdb.queries[0]
    assert endpoint == "games" and body.startswith('search "Moon Base ; where id = 5"; fields ')


def test_found_by_other_name_keeps_the_title(client, igdb):
    igdb.games = [game(1, "Moon Base", others=["Die Mondbasis"])]
    connect(client)
    shown = detail(client, wish(client, "Die Mondbasis"))
    assert (shown["title"], shown["match"]) == ("Die Mondbasis", "auto")
    assert shown["alt_titles"] == ["Moon Base"]


def test_unclear_games_wait_for_a_choice(client, igdb):
    igdb.games = [game(1, "Moon Base", 1999), game(2, "Moon Base", 2017), game(3, "Star Farm")]
    connect(client)
    game_id = wish(client, "Moon Base Gold Edition")
    unknown = wish(client, "Completely Different Thing")
    assert counts(client) == {
        "waiting": 0, "matched": 0, "unsure": 1, "none": 1, "off": 0,
        "completed": 0, "to_complete": 0,
    }  # fmt: skip
    [item] = client.get(f"{API}/matches").json()["items"]
    assert [c["id"] for c in item["candidates"]] == [1, 2]
    assert item["candidates"][0]["platforms"] == ["windows"]
    [none] = client.get(f"{API}/matches", params={"state": "none"}).json()["items"]
    assert none["game_id"] == unknown

    choice = {"igdb_id": 2}
    assert client.put(f"{API}/games/{game_id}/match", json=choice).status_code == 204
    shown = detail(client, game_id)
    assert (shown["match"], shown["title"], shown["year"]) == (
        "manual", "Moon Base Gold Edition", 2017,
    )  # fmt: skip
    assert shown["alt_titles"] == []  # the plain game may come as a game of its own
    # Another choice replaces everything the first one brought.
    first_cover = shown["cover"]
    choice = {"igdb_id": 3, "use_title": True}
    assert client.put(f"{API}/games/{game_id}/match", json=choice).status_code == 204
    shown = detail(client, game_id)
    assert (shown["title"], shown["description"]) == ("Star Farm", "About Star Farm.")
    assert shown["alt_titles"] == ["Moon Base Gold Edition"]
    assert shown["cover"] not in (None, first_cover)


def test_details_set_by_hand_stay(client, igdb):
    game_id = wish(client, "Moon Base")
    mine = {"description": "Mine", "year": 1980, "title": "MOON BASE"}
    client.patch(f"{API}/games/{game_id}", json=mine)
    igdb.games = [game(1, "Moon Base", 1981)]
    connect(client)
    wait_for_tasks(client)
    shown = detail(client, game_id)
    assert shown | mine == shown and shown["match"] == "auto"
    assert shown["genres"] == ["Adventure"]


def test_own_cover_stays(client, scanned, igdb):
    igdb.games = [game(1, "Moon Base")]
    connect(client)
    write(scanned.root, "pc/Moon Base/x")
    Image.new("RGB", (30, 40), "red").save(scanned.root / "pc/Moon Base/cover.jpg")
    scanned("pc/Moon Base/Moon Base.zip")
    do_import(client)
    wait_for_tasks(client)
    [found] = client.get(f"{API}/games").json()["items"]
    before = found["cover"]
    assert detail(client, found["id"])["match"] == "auto"
    client.put(f"{API}/games/{found['id']}/match", json={"igdb_id": 1})
    assert detail(client, found["id"])["cover"] == before


def test_wrong_match_can_be_undone(client, igdb):
    igdb.games = [game(1, "Moon Base", 1999)]
    connect(client)
    game_id = wish(client, "Moon Base")
    assert detail(client, game_id)["cover"]
    assert client.delete(f"{API}/games/{game_id}/match").status_code == 204
    shown = detail(client, game_id)
    assert (shown["match"], shown["year"], shown["cover"], shown["description"]) == (
        "off", None, None, None,
    )  # fmt: skip
    client.post(f"{API}/matches/lookup", json={"again": True})
    wait_for_tasks(client)
    assert detail(client, game_id)["match"] == "off"


def test_search_again_by_hand_and_by_title(client, igdb):
    connect(client)
    game_id = wish(client, "Mun Bse")
    assert detail(client, game_id)["match"] == "none"
    igdb.games = [game(1, "Moon Base")]
    found = client.get(f"{API}/games/{game_id}/candidates", params={"search": "moon base"}).json()
    assert [(c["id"], c["score"]) for c in found] == [(1, 1.0)]
    client.patch(f"{API}/games/{game_id}", json={"title": "Moon Base"})  # a new title, a new try
    wait_for_tasks(client)
    assert detail(client, game_id)["match"] == "auto"


def test_two_games_never_get_the_same_title_and_year(client, igdb):
    old, new = wish(client, "Moon Base", year=1999), wish(client, "Moon Base", year=2017)
    igdb.games = [game(1, "Moon Base", 1999), game(2, "Moon Base", 2017)]
    connect(client)
    wait_for_tasks(client)
    assert [detail(client, g)["year"] for g in (old, new)] == [1999, 2017]
    client.put(f"{API}/games/{new}/match", json={"igdb_id": 1})
    assert detail(client, new)["year"] == 2017


def test_missing_picture_is_no_problem(client, igdb):
    igdb.games, igdb.images = [game(1, "Moon Base")], False
    connect(client)
    shown = detail(client, wish(client, "Moon Base"))
    assert (shown["match"], shown["cover"]) == ("auto", None)


def test_limits_and_expired_logins(client, igdb, monkeypatch):
    monkeypatch.setattr(igdb_module.time, "sleep", lambda _: None)
    igdb.games = [game(1, "Moon Base")]
    connect(client)
    igdb.failures = [429, 503]
    igdb.logins += 1  # makes the token invalid
    assert detail(client, wish(client, "Moon Base"))["match"] == "auto"


def test_failure_stops_and_can_be_repeated(client, igdb):
    igdb.games = [game(1, "Moon Base")]
    connect(client)
    igdb.failures = [400]
    game_id = wish(client, "Moon Base")
    task = wait_for_tasks(client)[0]
    assert (task["status"], task["error"]) == ("failed", "igdb_failed")
    assert counts(client)["waiting"] == 1
    assert client.post(f"{API}/matches/lookup", json={}).status_code == 202
    wait_for_tasks(client)
    assert detail(client, game_id)["match"] == "auto"


def test_merging_keeps_the_entry(client, igdb):
    igdb.games = [game(1, "Moon Base")]
    connect(client)
    source, target = wish(client, "Moon Base"), wish(client, "Mondbasis", "snes")
    body = {"target_id": target}
    assert client.post(f"{API}/games/{source}/merge", json=body).status_code == 204
    shown = detail(client, target)
    assert (shown["match"], shown["igdb_name"]) == ("auto", "Moon Base")
    assert shown["cover"]


def test_a_year_apart_is_the_same_game(client, scanned, igdb):
    igdb.games = [game(1, "Moon Base", 2003)]
    connect(client)
    scanned("pc/Moon Base.zip")
    do_import(client)
    wait_for_tasks(client)
    scanned("snes/Moon Base (2004).sfc")
    do_import(client)
    assert client.get(f"{API}/games").json()["total"] == 1

import sqlite3

import pytest
from alembic import command
from alembic.config import Config
from conftest import do_import, imported, platform_id, post, units
from fastapi.testclient import TestClient

import grabbelkiste.db
from grabbelkiste.app import create_app
from grabbelkiste.library import title_key

NO_INBOX = {"unsorted": 0, "sorting": False}


@pytest.mark.parametrize(
    "titles",
    [
        ["The Tinker III: Wild Goose", "Tinker 3 - Wild Goose", "the_tinker_3_wild_goose"],
        ["Pébble Rot", "Pebble Rot"],
        ["Duck's Gate II", "Ducks Gate 2"],
        ["Rocket & Crank", "Rocket and Crank"],
    ],
)
def test_title_key_ignores_spelling(titles):
    assert len({title_key(t) for t in titles}) == 1


def test_title_key_keeps_different_games_apart():
    titles = [
        "Duck Man X",
        "Duck Man 10",
        "Final Harbor VII",
        "Final Harbor VIII",
        "ゼルダ",
        "!!",
    ]
    assert len({title_key(t) for t in titles}) == len(titles)


def test_proposals_for_updates_and_dlc(scanned):
    found = scanned(
        "switch/Moss Runner [0100AAAABBBB0000][v0].nsp",
        "switch/Moss Runner [0100AAAABBBB0800][v131072].nsp",
        "switch/Winter Pack [0100AAAABBBB1001][v0].nsp",
        "pc/setup_river_tale_1.0.exe",
        "pc/setup_river_tale_dlc_hats_1.0.exe",
        "pc/patch_lonely_1.0_(1)_to_1.1_(2).exe",
        "pc/setup.exe",
        "other/thing.zip",
    )
    got = {p.split("/")[-1].split(".")[0]: (u["game_title"], u["review"]) for p, u in found.items()}
    assert got == {
        "Moss Runner [0100AAAABBBB0000][v0]": ("Moss Runner", []),
        "Moss Runner [0100AAAABBBB0800][v131072]": ("Moss Runner", []),
        "Winter Pack [0100AAAABBBB1001][v0]": ("Moss Runner", []),  # by its ID
        "setup_river_tale_1": ("River Tale", []),
        "setup_river_tale_dlc_hats_1": ("River Tale", ["game_guessed"]),
        "patch_lonely_1": ("Lonely", ["no_base"]),
        "setup": ("setup", ["title_unclear"]),
        "thing": ("thing", ["platform_unknown"]),
    }


def test_import_groups_into_games_and_releases(client, scanned):
    scanned(
        "switch/Moss Runner [0100AAAABBBB0000][v0].nsp",
        "switch/Moss Runner [0100AAAABBBB0800][v131072].nsp",
        "pc/moss_runner_v1.2.zip",
        "snes/Quest (Europe).sfc",
        "snes/Quest (USA).sfc",
        "snes/Quest (USA) (Beta).sfc",
    )
    assert do_import(client) == {"imported": 6, "skipped": {}, **NO_INBOX}
    releases = imported(client)
    assert (
        releases["Moss Runner [0100AAAABBBB0000][v0].nsp"]
        == releases["Moss Runner [0100AAAABBBB0800][v131072].nsp"]
    )
    assert len(set(releases.values())) == 5
    with sqlite3.connect(client.app.state.engine.url.database) as db:
        assert db.execute("select title from games order by title").fetchall() == [
            ("Moss Runner",), ("Quest",),
        ]  # fmt: skip
    assert units(client)["total"] == 0


def test_only_ready_leaves_the_rest(client, scanned):
    scanned("snes/Good.sfc", "other/thing.zip", "ps1/Half (Disc 2).chd")
    page = units(client)
    assert (page["total"], page["ready"]) == (3, 1)
    assert do_import(client, only_ready=True)["imported"] == 1
    # Asked for explicitly, an incomplete game is imported; one without platform cannot be.
    assert do_import(client) == {
        "imported": 1, "skipped": {"platform_unknown": 1}, **NO_INBOX
    }  # fmt: skip


def test_update_before_its_game(client, scanned):
    scanned("pc/Quest Patch 1.1.exe")
    do_import(client)
    found = scanned("pc/Quest (Europe) v1.0.exe", "pc/Quest (USA) v1.0.exe")
    assert all(u["in_library"] for u in found.values())
    do_import(client)
    releases = imported(client)
    assert releases["Quest Patch 1.1.exe"] == releases["Quest (Europe) v1.0.exe"]
    assert releases["Quest (USA) v1.0.exe"] != releases["Quest (Europe) v1.0.exe"]
    scanned("pc/Quest Patch 1.2.exe")
    assert do_import(client)["skipped"] == {"release_ambiguous": 1}


def test_same_title_with_different_years(client, scanned):
    scanned("pc/Doomed (1993).zip", "pc/Doomed (2016).zip")
    do_import(client)
    assert len(set(imported(client).values())) == 2
    scanned("pc/Doomed.zip")
    assert do_import(client)["skipped"] == {"game_ambiguous": 1}


def test_corrections_survive_a_rescan_and_group_rows(client, scanned):
    found = scanned("stuff/a.zip", "stuff/b.zip", "stuff/c.zip")
    dos = platform_id(client, "dos")
    ids = [found["stuff/a.zip"]["id"], found["stuff/b.zip"]["id"]]
    changes = {"game_title": " One Game ", "platform_id": dos, "regions": ["Germany", "Germany"]}
    assert post(client, "edit", selection={"ids": ids}, changes=changes) == {"count": 2}
    post(client, "edit", selection={"ids": ids[1:]}, changes={"role": "patch", "version": "2"})

    after = scanned()
    a, b, c = (after[f"stuff/{name}.zip"] for name in "abc")
    assert (a["game_title"], a["platform_id"], a["regions"], a["review"]) == (
        "One Game", dos, ["Germany"], [],
    )  # fmt: skip
    assert (b["game_title"], b["role"], b["version"]) == ("One Game", "patch", "2")
    assert c["game_title"] == "c"
    do_import(client)
    releases = imported(client)
    assert releases == {"a.zip": releases["a.zip"], "b.zip": releases["a.zip"]}


def test_extras_join_their_game(client, scanned):
    found = scanned("pc/Quest (Europe).zip", "pc/Quest Soundtrack.zip")
    extra = {"ids": [found["pc/Quest Soundtrack.zip"]["id"]]}
    post(client, "edit", selection=extra, changes={"role": "extra"})
    assert units(client, search="soundtrack")["items"][0]["game_title"] == "Quest"
    do_import(client)
    assert len(set(imported(client).values())) == 1


def test_edit_validation(client, scanned):
    [unit] = scanned("snes/a.sfc").values()
    for changes in ({"game_title": " "}, {"role": "x"}, {"path": "x"}, {"platform_id": None}):
        body = {"selection": {"ids": [unit["id"]]}, "changes": changes}
        assert client.post("/api/v1/units/edit", json=body).status_code == 422, changes
    body = {"selection": {"ids": [unit["id"]]}, "changes": {"platform_id": 9999}}
    assert client.post("/api/v1/units/edit", json=body).status_code == 404
    assert client.post("/api/v1/units/import", json={"selection": {}}).status_code == 422


def test_ignore_and_restore(client, scanned):
    scanned("snes/a.sfc", "snes/b.sfc")
    post(client, "ignore", selection={"filter": {"search": "a.sfc"}}, ignored=True)
    assert list(scanned()) == ["snes/b.sfc"]
    assert do_import(client)["imported"] == 1
    assert units(client, state="ignored")["total"] == 1
    assert post(client, "ignore", selection={"filter": {}}, ignored=False) == {"count": 1}
    assert units(client)["total"] == 1


def test_unassign(client, scanned):
    scanned("snes/a.sfc", "snes/b.sfc")
    do_import(client)
    post(client, "unassign", filter={"search": "a.sfc"})
    assert list(imported(client)) == ["b.sfc"]
    with sqlite3.connect(client.app.state.engine.url.database) as db:
        assert db.execute("select title from games").fetchall() == [("b",)]


def test_imported_files_that_vanish_or_move(client, scanned):
    scanned("snes/a.sfc", "snes/b.sfc", "ps1/S (Disc 2).chd")
    do_import(client)
    before = imported(client)

    (scanned.root / "snes/a.sfc").unlink()
    (scanned.root / "snes/b.sfc").rename(scanned.root / "snes/B renamed.sfc")
    assert scanned("ps1/S (Disc 1).chd") == {}  # nothing new to import
    after = {u["path"]: u for u in units(client, state="imported")["items"]}
    assert after["snes/a.sfc"]["missing"]
    assert not after["snes/B renamed.sfc"]["missing"]
    assert after["snes/B renamed.sfc"]["release_id"] == before["b.sfc"]
    disc = after["ps1/S (Disc 1).chd"]
    assert (disc["release_id"], disc["file_count"], disc["issues"]) == (
        before["S (Disc 2).chd"], 2, [],
    )  # fmt: skip

    scanned("snes/a.sfc")  # back again
    assert not any(u["missing"] for u in units(client, state="imported")["items"])


def test_platform_in_use_cannot_be_deleted(client, scanned):
    body = {"slug": "jaguar", "name": "Jaguar", "category": "retro", "extensions": ["j64"]}
    jaguar = client.post("/api/v1/platforms", json=body).json()
    url = f"/api/v1/platforms/{jaguar['id']}"
    scanned("jaguar/a.j64")
    do_import(client)
    assert client.delete(url).json()["detail"] == "platform_in_use"
    post(client, "unassign", filter={})
    assert client.delete(url).status_code == 204
    assert units(client)["items"][0]["review"] == ["platform_unknown"]


def test_removing_the_root_folder_cleans_the_library(client, scanned):
    scanned("snes/a.sfc")
    do_import(client)
    client.delete(f"/api/v1/root-folders/{scanned.folder['id']}")
    with sqlite3.connect(client.app.state.engine.url.database) as db:
        assert db.execute("select count(*) from games").fetchone() == (0,)


def test_title_suggestions(client, scanned):
    scanned("snes/Legend of Moss, The (USA).sfc", "snes/Moss.sfc")
    do_import(client, search="Legend")
    response = client.get("/api/v1/games/titles", params={"search": "moss"})
    assert response.json() == ["Moss", "The Legend of Moss"]


def test_upgrade_keeps_scan_results(settings):
    """A database from before the import list, with results in it."""
    settings.config_dir.mkdir()
    config = Config()
    migrations = grabbelkiste.db.Path(grabbelkiste.db.__file__).parent / "migrations"
    config.set_main_option("script_location", str(migrations))
    config.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(config, "0002")
    with sqlite3.connect(settings.config_dir / "grabbelkiste.db") as db:
        db.execute("insert into root_folders values (1, '/x', null, '2026-01-01', null)")
        db.execute(
            "insert into units values (1, 1, 'a.zip', 'single', null, 'My Game', 'base', null,"
            " null, null, '[]', '[]', null, '[]', '[]', 1, 5)"
        )
        db.execute("insert into unit_files values (1, 1, 1, 'a.zip', 5, 5)")
    settings.auth_enabled = False
    with TestClient(create_app(settings)) as client:
        [unit] = units(client)["items"]
        assert (unit["game_title"], unit["review"]) == ("My Game", ["platform_unknown"])
        assert len(client.get("/api/v1/units/1").json()["files"]) == 1

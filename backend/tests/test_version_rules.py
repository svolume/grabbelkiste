import os

from conftest import do_import, post, units
from test_library import game, games, statuses, titles


def the_release(client, title):
    [release] = game(client, title)["releases"]
    return release


def names(release, **wanted):
    return [
        os.path.basename(u["path"])
        for u in release["units"]
        if all(u[key] == value for key, value in wanted.items())
    ]


def test_new_version_marks_the_old_one(client, scanned):
    scanned("pc/quest/setup_quest_1.0.exe", "pc/quest/extra_quest.zip")
    do_import(client)
    assert games(client, outdated=True)["total"] == 0
    scanned("pc/quest/setup_quest_1.2.exe")
    do_import(client)
    release = the_release(client, "Quest")
    assert (release["version"], release["automatic_rule"]) == ("1.2", "latest")
    assert names(release, outdated=True) == ["setup_quest_1.0.exe"]
    assert titles(client, outdated=True) == ["Quest"]
    assert units(client, state="imported", outdated=True)["total"] == 1
    assert (scanned.root / "pc/quest/setup_quest_1.0.exe").exists()  # only marked


def test_patch_chain_with_a_gap_is_incomplete(client, scanned):
    scanned(
        "pc/setup_quest_1.0.exe",
        "pc/patch_quest_1.2_(3)_to_1.3_(4).exe",
        "pc/patch_quest_1.0_(1)_to_1.1_(2).exe",
    )
    do_import(client)
    release = the_release(client, "Quest")
    assert (release["status"], release["gaps"], release["automatic_rule"]) == (
        "incomplete", ["1.2"], "chain",
    )  # fmt: skip
    assert [u["chain_position"] for u in release["units"]] == [None, 1, 2]
    assert titles(client, status="incomplete") == ["Quest"]

    scanned("pc/patch_quest_1.1_(2)_to_1.2_(3).exe")
    do_import(client)
    release = the_release(client, "Quest")
    assert (release["status"], release["gaps"], release["version"]) == ("available", [], "1.3")

    (scanned.root / "pc/patch_quest_1.1_(2)_to_1.2_(3).exe").unlink()
    scanned()
    assert the_release(client, "Quest")["status"] == "incomplete"


def test_rule_can_be_chosen(client, scanned):
    scanned("pc/Quest v1.0.zip", "pc/Quest Update 1.1.zip", "pc/Quest Update 1.2.zip")
    do_import(client)
    release = the_release(client, "Quest")
    assert names(release, outdated=True) == ["Quest Update 1.1.zip"]
    url = f"/api/v1/releases/{release['id']}"
    assert client.patch(url, json={"version_rule": "chain"}).status_code == 204
    release = the_release(client, "Quest")
    assert names(release, outdated=True) == [] and release["version_rule"] == "chain"
    assert client.patch(url, json={"version_rule": "odd"}).status_code == 422
    client.patch(url, json={"version_rule": None})
    assert names(the_release(client, "Quest"), outdated=True) == ["Quest Update 1.1.zip"]


def test_correct_the_version_or_keep_a_file(client, scanned):
    scanned("pc/Quest v1.0.zip", "pc/Quest v1.1.zip")
    do_import(client)
    [old] = [u for u in the_release(client, "Quest")["units"] if u["outdated"]]
    url = f"/api/v1/units/{old['id']}"
    client.patch(url, json={"keep": True})
    scanned()
    assert names(the_release(client, "Quest"), outdated=True) == []
    client.patch(url, json={"keep": False, "version": "2.0"})
    release = the_release(client, "Quest")
    assert names(release, outdated=True) == ["Quest v1.1.zip"] and release["version"] == "2.0"
    # The correction is still there after taking the file out and back in.
    post(client, "unassign", ids=[old["id"]])
    scanned()
    assert units(client)["items"][0]["version"] == "2.0"
    assert client.patch(url, json={"version": "3"}).status_code == 404  # not in the library


def test_replaced_file_leaves_no_trace(client, scanned):
    scanned("pc/Quest v1.0.zip")
    do_import(client)
    (scanned.root / "pc/Quest v1.0.zip").unlink()
    scanned("pc/Quest v1.1.zip")
    assert statuses(client, "Quest") == {"windows": "incomplete"}
    do_import(client)
    release = the_release(client, "Quest")
    assert (release["status"], names(release)) == ("available", ["Quest v1.1.zip"])


def test_damaged_old_version_does_not_matter(client, scanned):
    scanned("ps1/Quest (Disc 2).chd", "ps1/Quest (Rev 1).chd")
    do_import(client)
    release = the_release(client, "Quest")
    assert names(release, outdated=True) == ["Quest (Disc 2).chd"]
    assert release["status"] == "available"


def test_marks_go_away_with_the_import(client, scanned):
    scanned("pc/Quest v1.0.zip", "pc/Quest v1.1.zip")
    do_import(client)
    post(client, "unassign", filter={})
    assert not any(u["outdated"] for u in units(client)["items"])

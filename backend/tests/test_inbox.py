"""New files arrive in a folder of their own, and go from there to where they belong."""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from conftest import do_import, platform_id, units, wait_for_tasks, write
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_files import call, tree

from grabbelkiste.health import Problem
from grabbelkiste.models import Unit
from grabbelkiste.notify import ProblemWatch, describe
from grabbelkiste.scanner import scan as scan_module


@pytest.fixture(autouse=True)
def complete_at_once(monkeypatch):
    monkeypatch.setattr(scan_module, "SETTLE", 0)


def set_inbox(client, folder, path="Eingang", sort=False, status=204):
    body = {"path": path, "sort": sort}
    response = client.put(f"/api/v1/root-folders/{folder['id']}/inbox", json=body)
    assert response.status_code == status, response.text


def look(client):
    client.app.state.inbox.look()
    return wait_for_tasks(client)


def state(client):
    [found] = client.get("/api/v1/inbox").json()
    return found


def paths(client, **params):
    return [u["path"] for u in units(client, limit=200, **params)["items"]]


@pytest.fixture
def inbox(client, scanned):
    scanned("snes/Moss Runner.sfc", "snes/Quest.sfc")
    do_import(client)
    set_inbox(client, scanned.folder)
    look(client)
    return scanned


# --- noticing ---


def test_new_files_turn_up_by_themselves(client, inbox):
    assert (inbox.root / "Eingang").is_dir()  # was created
    write(inbox.root, "Eingang/Comet Kart (Europe).sfc")
    tasks = look(client)
    assert tasks[0]["subject"].endswith("/Eingang")
    assert paths(client) == ["Eingang/Comet Kart (Europe).sfc"]
    assert paths(client, inbox=True) == paths(client)
    assert (state(client)["pending"], state(client)["unsorted"]) == (1, 0)


def test_nothing_new_means_no_scan(client, inbox):
    before = len(wait_for_tasks(client))
    assert len(look(client)) == before


def test_scan_of_the_inbox_leaves_the_rest_alone(client, inbox):
    write(inbox.root, "snes/Other.sfc", "Eingang/Comet Kart.sfc")
    (inbox.root / "snes/Quest.sfc").unlink()
    look(client)
    assert paths(client) == ["Eingang/Comet Kart.sfc"]
    assert not any(u["missing"] for u in units(client, state="imported")["items"])


def test_copying_is_waited_for(client, inbox, monkeypatch):
    monkeypatch.setattr(scan_module, "SETTLE", 60)
    write(inbox.root, "Eingang/Iron Harbor/setup_iron_harbor_1.0.exe", "Eingang/Comet Kart.sfc")
    look(client)
    assert paths(client) == []
    assert state(client)["waiting"] == ["Comet Kart.sfc", "Iron Harbor"]
    inbox()  # nor does a full scan take them
    assert paths(client) == []
    monkeypatch.setattr(scan_module, "SETTLE", 0)
    look(client)
    assert len(paths(client)) == 2 and state(client)["waiting"] == []


def test_unfinished_download_holds_up_its_folder_only(client, inbox):
    write(
        inbox.root,
        "Eingang/Iron Harbor/setup_iron_harbor_1.0.exe",
        "Eingang/Iron Harbor/setup_iron_harbor_1.0-1.bin.part",
        "Eingang/Comet Kart.sfc",
    )
    look(client)
    assert paths(client) == ["Eingang/Comet Kart.sfc"]
    assert state(client)["waiting"] == ["Iron Harbor"]


def test_imported_file_is_not_missing_while_it_is_written_again(client, inbox, monkeypatch):
    write(inbox.root, "Eingang/Comet Kart.sfc")
    look(client)
    do_import(client)
    monkeypatch.setattr(scan_module, "SETTLE", 60)
    write(inbox.root, "Eingang/Comet Kart.sfc", content="longer")
    inbox()
    assert not any(u["missing"] for u in units(client, state="imported")["items"])


def test_name_of_the_inbox_is_no_game(client, inbox):
    write(
        inbox.root,
        "Eingang/game.exe",
        "Eingang/engine.dll",
        "Eingang/data/level.dat",
        "Eingang/Comet Kart.sfc",
    )
    look(client)
    found = units(client)["items"]
    assert "Eingang" not in {u["path"] for u in found}
    assert "Eingang" not in {u["game_title"] for u in found}


def test_empty_or_vanished_inbox(client, inbox):
    write(inbox.root, "Eingang/Comet Kart.sfc")
    look(client)
    (inbox.root / "Eingang/Comet Kart.sfc").unlink()
    assert look(client)[0]["status"] == "done"
    assert paths(client) == []
    (inbox.root / "Eingang").rmdir()
    look(client)
    assert state(client)["accessible"] is False
    codes = [p["code"] for p in client.get("/api/v1/system").json()["problems"]]
    assert codes == ["inbox_unreachable"]


def test_file_sorted_in_by_hand_keeps_its_entry(client, inbox):
    write(inbox.root, "Eingang/Comet Kart.sfc", content="a game of its own")
    look(client)
    do_import(client)
    (inbox.root / "Eingang/Comet Kart.sfc").rename(inbox.root / "snes/Comet Kart.sfc")
    look(client)  # leads to a full scan
    found = {u["path"]: u["missing"] for u in units(client, state="imported")["items"]}
    assert found["snes/Comet Kart.sfc"] is False and len(found) == 3


# --- settings ---


@pytest.mark.parametrize("path", ["..", "a/../..", ".hidden", "#recycle", "/", "a\\b"])
def test_bad_paths(client, scanned, path):
    set_inbox(client, scanned.folder, path, status=422)


def test_inbox_must_lie_inside(client, scanned, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (scanned.root / "link").symlink_to(tmp_path / "elsewhere")
    set_inbox(client, scanned.folder, "link", status=422)


def test_folder_of_the_library_is_no_inbox(client, inbox):
    set_inbox(client, inbox.folder, "snes", status=409)


def test_inbox_can_be_given_up(client, inbox):
    set_inbox(client, inbox.folder, None)
    look(client)
    assert client.get("/api/v1/inbox").json() == []
    assert (inbox.root / "Eingang").is_dir()


def test_read_only_folder(client, scanned, monkeypatch):
    monkeypatch.setattr("grabbelkiste.api.inbox.is_writable", lambda root: False)
    set_inbox(client, scanned.folder, status=409)  # cannot be created
    (scanned.root / "Eingang").mkdir()
    set_inbox(client, scanned.folder)
    set_inbox(client, scanned.folder, sort=True, status=409)


# --- sorting in ---


def test_sorting_with_a_preview(client, inbox):
    write(inbox.root, "Eingang/Comet Kart (Europe).sfc", "Eingang/notes.txt")
    look(client)
    result = do_import(client)
    assert (result["unsorted"], result["sorting"]) == (1, False)
    assert state(client)["unsorted"] == 1
    call(client, "POST", "/inbox/sort")
    wait_for_tasks(client)
    draft = client.get("/api/v1/organize/draft").json()
    # Moss Runner and Quest would be moved by a full plan, but are not in the inbox.
    assert [m["files"] for m in draft["items"]] == [
        [["Eingang/Comet Kart (Europe).sfc",
          "Comet Kart/Super Nintendo/Comet Kart (Europe).sfc"]]
    ]  # fmt: skip
    call(client, "POST", f"/organize/{draft['operation']['id']}/apply", without=[])
    wait_for_tasks(client)
    assert set(tree(inbox.root)) == {
        "Comet Kart/Super Nintendo/Comet Kart (Europe).sfc", "Eingang/notes.txt",
        "snes/Moss Runner.sfc", "snes/Quest.sfc",
    }  # fmt: skip


def test_sorting_right_after_importing(client, inbox):
    set_inbox(client, inbox.folder, sort=True)
    write(inbox.root, "Eingang/Iron Harbor/setup_iron_harbor_1.0.exe",
          "Eingang/Iron Harbor/setup_iron_harbor_1.0-1.bin", "Eingang/Comet Kart.sfc")  # fmt: skip
    look(client)
    before = tree(inbox.root)
    result = do_import(client)
    assert (result["unsorted"], result["sorting"]) == (2, True)
    wait_for_tasks(client)
    after = tree(inbox.root)
    assert not any(path.startswith("Eingang") for path in after)
    assert sorted(after.values()) == sorted(before.values())
    assert (inbox.root / "Eingang").is_dir()  # stays, though empty
    assert "snes/Quest.sfc" in after  # not in the inbox, so not touched
    assert state(client)["unsorted"] == 0

    operation = client.get("/api/v1/operations").json()[0]
    call(client, "POST", f"/operations/{operation['id']}/undo")
    wait_for_tasks(client)
    assert tree(inbox.root) == before


def test_sorting_never_overwrites(client, inbox):
    set_inbox(client, inbox.folder, sort=True)
    write(inbox.root, "Comet Kart/Super Nintendo/Comet Kart.sfc", content="old")
    write(inbox.root, "Eingang/Comet Kart.sfc", content="new!")
    look(client)
    do_import(client)
    wait_for_tasks(client)
    files = tree(inbox.root)
    assert files["Comet Kart/Super Nintendo/Comet Kart.sfc"] == "old"
    assert files["Eingang/Comet Kart.sfc"] == "new!"
    assert state(client)["unsorted"] == 1


def test_import_elsewhere_sorts_nothing(client, inbox):
    set_inbox(client, inbox.folder, sort=True)
    inbox("snes/Other.sfc")
    assert do_import(client)["sorting"] is False


def test_platform_folder_in_the_inbox_is_no_home(client, scanned):
    """The first game of a platform must not make the inbox the place for all of them."""
    templates = {"folder": "{platform}", "file": "{name}"}
    call(client, "PUT", "/settings/naming", 200, retro=templates)
    set_inbox(client, scanned.folder, sort=True)
    write(scanned.root, "Eingang/snes/Comet Kart.sfc")
    look(client)
    do_import(client)
    wait_for_tasks(client)
    assert set(tree(scanned.root)) == {"snes/Comet Kart.sfc"}


# --- telling ---


@pytest.fixture
def messages():
    """A server that receives messages."""
    import json

    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append(json.loads(body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    received_url = f"json://user:geheim@127.0.0.1:{server.server_port}/"
    yield received, received_url
    server.shutdown()


def flush(client):
    """Wait until everything queued so far has been sent."""
    queue = client.app.state.notifier._queue
    done = threading.Event()
    client.app.state.notifier._send, send = (
        lambda *item: done.set() if item[0] == "flush" else send(*item),
        client.app.state.notifier._send,
    )
    queue.put(("flush", "", {}, []))
    assert done.wait(10)
    client.app.state.notifier._send = send


def test_messages_about_new_files(client, inbox, messages):
    received, url = messages
    call(client, "POST", "/settings/notifications/targets", 204, url=url)
    call(client, "POST", "/games", 201, title="Comet Kart",
         platform_ids=[platform_id(client, "snes")])  # fmt: skip
    write(inbox.root, "Eingang/Comet Kart.sfc", "Eingang/Zebra.gba")
    look(client)
    inbox()  # once is enough
    flush(client)
    [message] = received
    assert message["title"] == "2 neue Einträge im Eingang"
    lines = message["message"].split("\n")
    assert lines[0] == "Comet Kart, Super Nintendo, von der Wunschliste"
    assert lines[1].startswith("Zebra, ")


def test_address_is_never_shown_again(client, messages):
    received, url = messages
    call(client, "POST", "/settings/notifications/targets", 204, url=url, language="en")
    text = client.get("/api/v1/settings/notifications").text
    assert "geheim" not in text
    [target] = client.get("/api/v1/settings/notifications").json()["targets"]
    call(client, "POST", f"/settings/notifications/targets/{target['id']}/test", 204)
    assert received[0]["title"] == "Test message"
    call(client, "DELETE", f"/settings/notifications/targets/{target['id']}", 204)
    assert client.get("/api/v1/settings/notifications").json()["targets"] == []


def test_unknown_and_unreachable_addresses(client):
    call(client, "POST", "/settings/notifications/targets", 422, url="unsinn")
    call(client, "POST", "/settings/notifications/targets", 204, url="json://127.0.0.1:9/")
    [target] = client.get("/api/v1/settings/notifications").json()["targets"]
    call(client, "POST", f"/settings/notifications/targets/{target['id']}/test", 502)


def test_unwanted_events_are_not_sent(client, inbox, messages):
    received, url = messages
    call(client, "POST", "/settings/notifications/targets", 204, url=url)
    call(client, "PUT", "/settings/notifications", 204, events=["problem"])
    write(inbox.root, "Eingang/Comet Kart.sfc")
    look(client)
    flush(client)
    assert received == []


def test_problems_are_reported_once():
    sent, current = [], []

    class Fake:
        def send_problems(self, problems):
            sent.append(problems)

    watch = ProblemWatch(Fake(), lambda: current)
    current.append(Problem("disk_low", "/x"))
    watch.look()
    assert sent == []  # may pass
    watch.look()
    watch.look()
    assert sent == [[("disk_low", "/x")]]
    current.clear()
    watch.look()
    current.append(Problem("disk_low", "/x"))
    watch.look()
    watch.look()
    assert len(sent) == 2


def test_units_know_nothing_of_held_files(client, inbox, monkeypatch):
    monkeypatch.setattr(scan_module, "SETTLE", 60)
    write(inbox.root, "Eingang/Comet Kart.sfc")
    inbox()
    with Session(client.app.state.engine) as db:
        assert not [u for u in db.scalars(select(Unit)) if u.path.startswith("Eingang")]


@pytest.mark.parametrize(
    ("url", "secret"),
    [
        ("ntfy://mytopic", "mytopic"),
        ("ntfy://ntfy.example.org/mytopic", "mytopic"),
        ("json://example.org/hooks/abcdef", "abcdef"),
        ("mailto://someone:pass@example.org", "pass"),
        ("discord://123456789012345678/" + "abcdefgh" * 8 + "wxyz", "abcdefgh"),
    ],
)
def test_addresses_hide_what_gives_access(url, secret):
    service, address = describe(url)
    assert service != "?" and "://" in address
    assert secret not in address

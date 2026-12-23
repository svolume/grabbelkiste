import time

import pytest
from fastapi.testclient import TestClient

from grabbelkiste.app import create_app
from grabbelkiste.config import Settings

CREDENTIALS = {"username": "admin", "password": "correct horse"}


@pytest.fixture
def settings(tmp_path):
    return Settings(config_dir=tmp_path / "config")


@pytest.fixture
def anonymous(settings):
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture
def client(anonymous):
    assert anonymous.post("/api/v1/auth/setup", json=CREDENTIALS).status_code == 204
    return anonymous


def wait_for_tasks(client):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        tasks = client.get("/api/v1/tasks").json()
        if all(t["status"] not in ("queued", "running") for t in tasks):
            return tasks
        time.sleep(0.01)
    raise AssertionError("tasks did not finish")


def write(root, *paths, content="x"):
    for path in paths:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(content)


def units(client, **params):
    return client.get("/api/v1/units", params=params).json()


def rescan(client, folder):
    assert client.post(f"/api/v1/root-folders/{folder['id']}/scan").status_code == 202
    return wait_for_tasks(client)[0]


@pytest.fixture
def scanned(client, tmp_path):
    """Return a function that writes files and scans them."""
    root = tmp_path / "games"
    root.mkdir()
    folder = client.post("/api/v1/root-folders", json={"path": str(root)}).json()
    wait_for_tasks(client)

    def scan(*paths):
        for path in paths:  # different sizes, as real files have
            write(root, path, content=path)
        task = rescan(client, folder)
        assert task["status"] == "done", task
        return {u["path"]: u for u in units(client, limit=200)["items"]}

    scan.root = root
    scan.folder = folder
    return scan


def post(client, action, **body):
    response = client.post(f"/api/v1/units/{action}", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def do_import(client, only_ready=False, **wanted):
    return post(client, "import", selection={"filter": wanted}, only_ready=only_ready)


def imported(client):
    """Map each imported path to its release."""
    items = units(client, state="imported", limit=200)["items"]
    return {u["path"].split("/")[-1]: u["release_id"] for u in items}


def platform_id(client, slug):
    return next(p["id"] for p in client.get("/api/v1/platforms").json() if p["slug"] == slug)

def add(client, path, **extra):
    return client.post("/api/v1/root-folders", json={"path": str(path), **extra})


def test_add_list_and_remove_leaves_files_alone(client, tmp_path):
    games = tmp_path / "games"
    games.mkdir()
    (games / "game.iso").write_text("data")

    folder = add(client, games).json()
    assert folder["accessible"] and folder["free_bytes"] > 0
    assert [f["path"] for f in client.get("/api/v1/root-folders").json()] == [str(games)]

    assert client.delete(f"/api/v1/root-folders/{folder['id']}").status_code == 204
    assert client.get("/api/v1/root-folders").json() == []
    assert (games / "game.iso").read_text() == "data"


def test_rejects_bad_paths(client, tmp_path):
    file = tmp_path / "file"
    file.touch()
    assert add(client, "relative").json()["detail"] == "path_not_absolute"
    assert add(client, tmp_path / "missing").json()["detail"] == "path_not_found"
    assert add(client, file).json()["detail"] == "path_not_found"


def test_rejects_overlapping_folders(client, tmp_path):
    (tmp_path / "games" / "snes").mkdir(parents=True)
    (tmp_path / "games2").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "games")
    assert add(client, tmp_path / "games").status_code == 201
    for overlapping in ("games", "games/snes", ".", "link"):
        assert add(client, tmp_path / overlapping).json()["detail"] == "path_overlaps"
    assert add(client, tmp_path / "games2").status_code == 201


def test_vanished_folder_is_reported_not_dropped(client, tmp_path):
    games = tmp_path / "games"
    games.mkdir()
    add(client, games)
    games.rmdir()
    [folder] = client.get("/api/v1/root-folders").json()
    assert not folder["accessible"] and folder["free_bytes"] is None


def test_platform_assignment(client, tmp_path):
    assert add(client, tmp_path, platform_id=9999).json()["detail"] == "platform_not_found"
    custom = {"slug": "jaguar", "name": "Jaguar", "category": "retro"}
    platform = client.post("/api/v1/platforms", json=custom).json()
    assert add(client, tmp_path, platform_id=platform["id"]).json()["platform_id"] == platform["id"]
    client.delete(f"/api/v1/platforms/{platform['id']}")
    assert client.get("/api/v1/root-folders").json()[0]["platform_id"] is None


def test_browse(client, tmp_path):
    base = tmp_path / "browse"
    for name in ("b", "A", ".hidden"):
        (base / name).mkdir(parents=True)
    (base / "file").touch()
    listing = client.get("/api/v1/filesystem", params={"path": str(base)}).json()
    assert listing == {"path": str(base), "parent": str(tmp_path), "directories": ["A", "b"]}
    assert client.get("/api/v1/filesystem", params={"path": "/"}).json()["parent"] is None

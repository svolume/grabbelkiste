from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient

from grabbelkiste.app import create_app
from grabbelkiste.models import Base


def test_migrations_match_models(anonymous):
    with anonymous.app.state.engine.connect() as connection:
        context = MigrationContext.configure(connection)
        assert compare_metadata(context, Base.metadata) == []


def test_serves_frontend_without_leaking_files(settings, tmp_path):
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<app>")
    (static / "app.js").write_text("js")
    (tmp_path / "secret").write_text("secret")
    settings.static_dir = static
    with TestClient(create_app(settings)) as client:
        assert client.get("/app.js").text == "js"
        assert client.get("/settings/platforms").text == "<app>"
        assert client.get("/..%2Fsecret").text == "<app>"
        assert client.get("/api/v1/nope").status_code == 404
        assert client.get("/api/v1/health").json()["status"] == "ok"

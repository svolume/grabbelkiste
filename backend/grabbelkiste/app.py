import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial
from importlib.metadata import version
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from grabbelkiste.api import (
    auth,
    collections,
    duplicates,
    files,
    games,
    inbox,
    metadata,
    notifications,
    platforms,
    root_folders,
    statistics,
    system,
    tasks,
    units,
    verify,
)  # fmt: skip
from grabbelkiste.backup import Schedule, before_update
from grabbelkiste.config import Settings
from grabbelkiste.covers import collect_covers, remove_unused
from grabbelkiste.db import make_engine, migrate
from grabbelkiste.duplicates import search
from grabbelkiste.files import empty_trash, plan_names, resume, run_operation
from grabbelkiste.health import Problem
from grabbelkiste.igdb import Igdb
from grabbelkiste.inbox import InboxWatch
from grabbelkiste.library import refresh
from grabbelkiste.metadata import match_games
from grabbelkiste.notify import Notifier, ProblemWatch
from grabbelkiste.scanner.scan import scan_root_folder
from grabbelkiste.seed import seed_platforms
from grabbelkiste.tasks import Handler, TaskContext, TaskRunner, Timer
from grabbelkiste.thegamesdb import TheGamesDb
from grabbelkiste.verify import verify as check_dumps

LONG_TASK = 300  # seconds; nobody waits for the end of a longer one


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.config_dir.mkdir(parents=True, exist_ok=True)
        before_update(settings.database)
        migrate(settings.database_url)
        app.state.engine = make_engine(settings.database_url)
        seed_platforms(app.state.engine)
        with Session(app.state.engine) as db:
            refresh(db)  # the rules may have changed with an update
            db.commit()
            remove_unused(db, settings.covers_dir)
        notifier = app.state.notifier = Notifier(app.state.engine)

        def announce(lines: list[str]) -> None:
            text = "inbox_one" if len(lines) == 1 else "inbox_many"
            notifier.send("inbox", text, {"count": len(lines)}, lines)

        def report(kind: str, handler: Handler) -> Handler:
            def run(context: TaskContext, params: dict[str, Any]) -> dict[str, Any]:
                started = time.monotonic()
                result = handler(context, params)
                if time.monotonic() - started >= LONG_TASK:
                    notifier.send("task", kind, result)
                return result

            return run

        handlers = {
            "scan": partial(scan_root_folder, on_arrival=announce),
            "covers": partial(collect_covers, folder=settings.covers_dir),
            "plan": plan_names,
            "files": report("files", run_operation),
            "empty_trash": empty_trash,
            "duplicates": report("duplicates", search),
            "verify": report("verify", check_dumps),
        }
        app.state.igdb = Igdb(settings.igdb_url, settings.igdb_login_url, settings.igdb_image_url)
        app.state.tgdb = TheGamesDb(settings.tgdb_url)
        handlers["metadata"] = partial(
            match_games, igdb=app.state.igdb, folder=settings.covers_dir, tgdb=app.state.tgdb
        )
        app.state.tasks = TaskRunner(app.state.engine, handlers)
        with Session(app.state.engine) as db:
            resume(db, app.state.tasks)
        app.state.tasks.start()
        app.state.backups = Schedule(settings.database)
        app.state.backups.start()
        app.state.inbox = InboxWatch(app.state.engine, app.state.tasks)

        def problems() -> list[Problem]:
            with Session(app.state.engine) as db:
                return system.find_all(db, app)

        app.state.inbox_timer = Timer("inbox", InboxWatch.EVERY, app.state.inbox.look)
        timers = [
            app.state.inbox_timer,
            Timer("problems", 15 * 60, ProblemWatch(notifier, problems).look),
        ]
        notifier.start()
        for timer in timers:
            timer.start()
        yield
        for timer in timers:
            timer.stop()
        app.state.backups.stop()
        app.state.tasks.stop()
        notifier.stop()
        app.state.igdb.close()
        app.state.tgdb.close()
        app.state.engine.dispose()

    app = FastAPI(
        title="Grabbelkiste",
        version=version("grabbelkiste"),
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings

    api = APIRouter(prefix="/api/v1")

    @api.get("/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok", "version": app.version}

    api.include_router(auth.router)
    protected = [Depends(auth.require_access)]
    api.include_router(platforms.router, dependencies=protected)
    api.include_router(root_folders.router, dependencies=protected)
    api.include_router(tasks.router, dependencies=protected)
    api.include_router(games.router, dependencies=protected)
    api.include_router(units.router, dependencies=protected)
    api.include_router(metadata.router, dependencies=protected)
    api.include_router(files.router, dependencies=protected)
    api.include_router(duplicates.router, dependencies=protected)
    api.include_router(verify.router, dependencies=protected)
    api.include_router(system.router, dependencies=protected)
    api.include_router(collections.router, dependencies=protected)
    api.include_router(statistics.router, dependencies=protected)
    api.include_router(inbox.router, dependencies=protected)
    api.include_router(notifications.router, dependencies=protected)
    app.include_router(api)

    @app.api_route(
        "/api/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    def unknown_api(path: str) -> None:
        raise HTTPException(404, "not_found")

    if settings.static_dir:
        static = settings.static_dir.resolve()

        @app.get("/{path:path}", include_in_schema=False)
        def frontend(path: str) -> FileResponse:
            file = (static / path).resolve()
            if path and file.is_relative_to(static) and file.is_file():
                return FileResponse(file)
            # Client-side routes all load the same page, which must not go stale.
            return FileResponse(static / "index.html", headers={"Cache-Control": "no-cache"})

    return app

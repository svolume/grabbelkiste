"""Copies of the database: once a day, before an update, and whenever asked for.

They hold everything but the cover pictures. SQLite copies a database that is in use
without stopping anything, so this does not go through the task queue, where it might
wait for hours behind a search for duplicates.
"""

import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic.script import ScriptDirectory

from grabbelkiste.db import make_engine, migrate
from grabbelkiste.seed import seed_platforms

log = logging.getLogger(__name__)

FILE_NAME = re.compile(r"[\w][\w .()-]{0,120}\.zip", re.ASCII)
_OWN = re.compile(r"grabbelkiste-(daily|manual|update|restore)-(\d{8}-\d{6})(?:-\d+)?\.zip")
_INSIDE = "grabbelkiste.db"
# How many to keep. The ones made by hand are only removed by hand.
KEEP = {"daily": 7, "update": 3, "restore": 3}
EVERY = timedelta(days=1)
RETRY = 3600.0


class BadBackup(Exception):
    """The argument is an error code the frontend translates."""


@dataclass
class Backup:
    name: str
    kind: str | None  # None: put there by somebody else
    created_at: datetime
    size: int


def folder_of(database: Path) -> Path:
    return database.parent / "backups"


def list_backups(database: Path) -> list[Backup]:
    """The newest first."""
    found = []
    folder = folder_of(database)
    for path in folder.glob("*.zip") if folder.is_dir() else []:
        if not FILE_NAME.fullmatch(path.name) or not path.is_file() or path.is_symlink():
            continue
        stat = path.stat()
        created = datetime.fromtimestamp(stat.st_mtime, UTC)
        if match := _OWN.fullmatch(path.name):
            created = datetime.strptime(match[2], "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
        found.append(Backup(path.name, match[1] if match else None, created, stat.st_size))
    return sorted(found, key=lambda b: (b.created_at, b.name), reverse=True)


@contextmanager
def _workspace(database: Path) -> Iterator[Path]:
    """On the same disk as the rest, and readable by nobody else: it holds password hashes."""
    folder = folder_of(database)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".tmp-", dir=folder) as name:
        yield Path(name)


def _copy(source: Path, target: Path) -> None:
    with (
        closing(sqlite3.connect(source, timeout=30)) as a,
        closing(sqlite3.connect(target, timeout=30)) as b,
    ):
        a.backup(b)


def create_backup(database: Path, kind: str) -> str:
    """Write a backup and return its file name."""
    with _workspace(database) as workspace:
        _copy(database, workspace / _INSIDE)
        packed = workspace / "packed"
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(workspace / _INSIDE, _INSIDE)
        os.chmod(packed, 0o600)
        now = datetime.now(UTC)
        stem = f"grabbelkiste-{kind}-{now:%Y%m%d-%H%M%S}"
        name, number = f"{stem}.zip", 1
        while (folder_of(database) / name).exists():
            number += 1
            name = f"{stem}-{number}.zip"
        packed.rename(folder_of(database) / name)
    old = [b for b in list_backups(database) if b.kind == kind][KEEP.get(kind, 10**6) :]
    for backup in old:
        (folder_of(database) / backup.name).unlink(missing_ok=True)
    return name


# --- updates ---


def _revision(database: Path) -> str | None:
    with closing(sqlite3.connect(database, timeout=30)) as db:
        try:
            row = db.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.DatabaseError:
            return None
    return row[0] if row else None


def _revisions() -> list[str]:
    """All known ones, the newest first."""
    script = ScriptDirectory(str(Path(__file__).parent / "migrations"))
    return [revision.revision for revision in script.walk_revisions()]


def before_update(database: Path) -> None:
    """There is no way back from a migration, other than this."""
    if not database.exists():
        return
    current = _revision(database)
    if current is None or current == _revisions()[0]:
        return
    try:
        create_backup(database, "update")
    except (OSError, sqlite3.Error):
        log.exception("No backup before the update")


# --- restoring ---


def _unpack(path: Path, target: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive, archive.open(_INSIDE) as source:
            with open(target, "wb") as file:
                shutil.copyfileobj(source, file)
        with closing(sqlite3.connect(target)) as db:
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise BadBackup("backup_damaged")
    except (zipfile.BadZipFile, KeyError, RuntimeError, EOFError, sqlite3.DatabaseError):
        raise BadBackup("backup_damaged") from None


def _carry_over(old: Path, current: Path) -> None:
    """Adapt a backup to today: what must not go back in time stays as it is."""
    with closing(sqlite3.connect(old)) as db:
        db.execute("ATTACH DATABASE ? AS today", (str(current),))
        with db:
            # Whoever restores it stays logged in, and a withdrawn key stays withdrawn.
            for table in ("login_sessions", "users"):
                db.execute(f"DELETE FROM main.{table}")
            for table in ("users", "login_sessions"):
                db.execute(f"INSERT INTO main.{table} SELECT * FROM today.{table}")
            db.execute("DELETE FROM main.options WHERE key = 'api_key'")
            db.execute("INSERT INTO main.options SELECT * FROM today.options WHERE key = 'api_key'")
            # Nothing that was going on then may start again now.
            db.execute("DELETE FROM main.tasks WHERE status IN ('queued', 'running')")
            db.execute(
                "UPDATE main.moves SET state = CASE state WHEN 'moving' THEN 'failed'"
                " ELSE 'skipped' END, problem = CASE state WHEN 'moving' THEN 'changed_on_disk'"
                " ELSE problem END WHERE state IN ('planned', 'moving') AND operation_id IN"
                " (SELECT id FROM main.operations WHERE state = 'running')"
            )
            db.execute("UPDATE main.operations SET state = 'done' WHERE state = 'running'")
            db.execute(
                "DELETE FROM main.moves WHERE operation_id IN"
                " (SELECT id FROM main.operations WHERE state = 'draft')"
            )
            db.execute("DELETE FROM main.operations WHERE state = 'draft'")
            # Numbers of operations name folders in the trash and must not be used twice.
            row = db.execute(
                "SELECT max(seq) FROM (SELECT seq FROM main.sqlite_sequence WHERE name ="
                " 'operations' UNION ALL SELECT seq FROM today.sqlite_sequence WHERE name ="
                " 'operations')"
            ).fetchone()
            if row[0] is not None:
                db.execute("DELETE FROM main.sqlite_sequence WHERE name = 'operations'")
                db.execute("INSERT INTO main.sqlite_sequence VALUES ('operations', ?)", row)


def _forget_lost_covers(database: Path, covers: Path) -> None:
    with closing(sqlite3.connect(database)) as db, db:
        names = db.execute("SELECT DISTINCT cover FROM games WHERE cover IS NOT NULL").fetchall()
        lost = [row for row in names if not (covers / row[0]).is_file()]
        db.executemany("UPDATE games SET cover = NULL WHERE cover = ?", lost)


def restore(database: Path, name: str, covers: Path) -> None:
    """Replace the contents of the database in use.

    Everything that can go wrong happens to a copy first. Call it while nothing else writes.
    """
    path = folder_of(database) / name
    with _workspace(database) as workspace:
        copy = workspace / _INSIDE
        _unpack(path, copy)
        if _revision(copy) is None:
            raise BadBackup("backup_damaged")
        if _revision(copy) not in _revisions():
            raise BadBackup("backup_too_new")
        url = f"sqlite:///{copy}"
        migrate(url)
        engine = make_engine(url)
        seed_platforms(engine)
        engine.dispose()
        _carry_over(copy, database)
        _forget_lost_covers(copy, covers)
        create_backup(database, "restore")
        _copy(copy, database)


# --- every day ---


class Schedule:
    """Makes the daily backup, in a thread of its own."""

    def __init__(self, database: Path) -> None:
        self.database = database
        self.failed = False
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="backup", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopping.set()
        self._thread.join()

    def run_if_due(self) -> None:
        last = next((b for b in list_backups(self.database) if b.kind == "daily"), None)
        if last is None or datetime.now(UTC) - last.created_at >= EVERY:
            create_backup(self.database, "daily")

    def _loop(self) -> None:
        while True:
            try:
                self.run_if_due()
                self.failed = False
            except Exception:
                log.exception("Daily backup failed")
                self.failed = True
            if self._stopping.wait(RETRY):
                return

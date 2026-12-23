"""What is wrong at the moment."""

import shutil
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from grabbelkiste.metadata import igdb_key
from grabbelkiste.models import RootFolder, Task
from grabbelkiste.tgdb_match import tgdb_key

LOW_SPACE = 5 * 1024**3


@dataclass(frozen=True)
class Problem:
    code: str
    subject: str


def find_problems(db: Session, config_dir: Path) -> list[Problem]:
    problems = []
    disks = set()
    for folder in db.scalars(select(RootFolder).order_by(RootFolder.path)):
        path = Path(folder.path)
        try:
            next(path.iterdir(), None)
            disks.add((path.stat().st_dev, folder.path))
            inbox_gone = folder.inbox is not None and not (path / folder.inbox).is_dir()
        except OSError:
            problems.append(Problem("root_unreachable", folder.path))
            continue
        if inbox_gone:
            problems.append(Problem("inbox_unreachable", str(path / folder.inbox)))
        last = db.scalar(
            select(Task)
            .where(Task.kind == "scan", Task.subject == folder.path, Task.finished_at.is_not(None))
            .order_by(Task.id.desc())
            .limit(1)
        )
        if last and last.status == "failed":
            problems.append(Problem("scan_failed", folder.path))
        elif last and (last.result or {}).get("unreadable"):
            problems.append(Problem("partly_unreadable", folder.path))
    seen = set()
    for device, path in [(config_dir.stat().st_dev, str(config_dir)), *sorted(disks)]:
        if device not in seen and shutil.disk_usage(path).free < LOW_SPACE:
            problems.append(Problem("disk_low", path))
        seen.add(device)
    lookup = db.scalar(
        select(Task)
        .where(Task.kind == "metadata", Task.finished_at.is_not(None))
        .order_by(Task.id.desc())
        .limit(1)
    )
    if lookup and lookup.error:
        if lookup.error.startswith("tgdb_") and tgdb_key(db):
            problems.append(Problem(lookup.error, "TheGamesDB"))
        elif igdb_key(db):
            problems.append(Problem(lookup.error, "IGDB"))
    return problems

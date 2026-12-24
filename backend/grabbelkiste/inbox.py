"""Watch the inboxes: folders inside a root folder where new files arrive.

An inbox is part of its root folder, so sorting a game in is a rename like any other. It
costs no time or space, and can be undone. If the files are to stay in the inbox as well,
they are linked or copied instead (see transfer.py).

Looking happens by listing the folder once a minute. Being told by the system instead
(inotify) does not work for changes that other machines make on a network share.
"""

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from grabbelkiste.models import RootFolder
from grabbelkiste.scanner.scan import hold_back, list_files, set_aside
from grabbelkiste.tasks import TaskFailed, TaskRunner

log = logging.getLogger(__name__)


@dataclass
class InboxState:
    accessible: bool = True
    waiting: list[str] = field(default_factory=list)  # still being copied


class InboxWatch:
    EVERY = 60.0

    def __init__(self, engine: Engine, runner: TaskRunner) -> None:
        self.engine, self.runner = engine, runner
        self.states: dict[int, InboxState] = {}
        self._seen: dict[int, tuple] = {}  # root folder -> what was scanned last
        self._lock = threading.Lock()

    def look(self) -> None:
        """Scan an inbox if something has changed in it and copying is done."""
        with self._lock:
            with Session(self.engine) as db:
                inboxes = db.execute(
                    select(RootFolder.id, RootFolder.path, RootFolder.inbox).where(
                        RootFolder.inbox.is_not(None)
                    )
                ).all()
            for known in set(self.states) - {row.id for row in inboxes}:
                self.states.pop(known, None)
                self._seen.pop(known, None)
            for folder_id, path, inbox in inboxes:
                try:
                    listing = list_files(Path(path), lambda count: None, inbox)
                except TaskFailed:
                    self.states[folder_id] = InboxState(accessible=False)
                    continue
                with Session(self.engine) as db:
                    set_aside(db, folder_id, listing)
                hold_back(listing, inbox)
                self.states[folder_id] = InboxState(waiting=_names(listing.held, inbox))
                files = frozenset((f.path, f.size, f.mtime_ns) for f in listing.files)
                found = (inbox, files, frozenset(listing.kept))
                if self._seen.get(folder_id) != found:
                    self._seen[folder_id] = found
                    params = {"root_folder_id": folder_id, "inbox": True}
                    self.runner.enqueue("scan", params, f"{path.rstrip('/')}/{inbox}")


def _names(held: list[str], inbox: str) -> list[str]:
    return sorted(path[len(inbox) + 1 :] for path in held)

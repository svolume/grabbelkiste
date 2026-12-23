"""Background jobs: one worker thread that takes tasks from the database in order."""

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session

from grabbelkiste.models import Task, utcnow

log = logging.getLogger(__name__)

ACTIVE = ("queued", "running")
KEEP_FINISHED = 50


class TaskFailed(Exception):
    """An expected failure; the argument is an error code the frontend translates."""


class TaskCancelled(Exception):
    pass


class TaskInterrupted(Exception):
    """The app is shutting down; the task starts over next time."""


class TaskContext:
    def __init__(self, runner: "TaskRunner", task_id: int) -> None:
        self.engine = runner.engine
        self._runner = runner
        self._task_id = task_id
        self._written = 0.0

    def check(self) -> None:
        if self._runner.stopping.is_set():
            raise TaskInterrupted
        if self._task_id in self._runner.cancelled:
            raise TaskCancelled

    def enqueue(self, kind: str, params: dict[str, Any], subject: str) -> None:
        """Queue a follow-up task."""
        self._runner.enqueue(kind, params, subject)

    def progress(self, phase: str, count: int, force: bool = False) -> None:
        """Report progress. Do not call while holding a write transaction."""
        self.check()
        now = time.monotonic()
        if force or now - self._written > 0.5:
            self._written = now
            self._runner.set_fields(self._task_id, phase=phase, progress=count)


class Timer:
    """Calls a function every now and then, in a thread of its own."""

    def __init__(self, name: str, every: float, function: Callable[[], None]) -> None:
        self.every, self.function = every, function
        self._stopping = False
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._loop, name=name, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        """Call it now."""
        self._wake.set()

    def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        self._thread.join()

    def _loop(self) -> None:
        while not self._stopping:
            self._wake.clear()
            try:
                self.function()
            except Exception:
                log.exception("%s failed", self._thread.name)
            if not self._stopping:
                self._wake.wait(self.every)


Handler = Callable[[TaskContext, dict[str, Any]], dict[str, Any]]


class TaskRunner:
    def __init__(self, engine: Engine, handlers: dict[str, Handler]) -> None:
        self.engine = engine
        self.handlers = handlers
        self.stopping = threading.Event()
        self.cancelled: set[int] = set()
        self._wake = threading.Event()
        self._lock = threading.Lock()  # guards status changes
        self._thread = threading.Thread(target=self._loop, name="tasks", daemon=True)

    def start(self) -> None:
        with Session(self.engine) as db:  # tasks cut off by a crash or restart
            db.execute(update(Task).where(Task.status == "running").values(status="queued"))
            db.commit()
        self._thread.start()

    def stop(self) -> None:
        self.stopping.set()
        self._wake.set()
        self._thread.join()

    def enqueue(self, kind: str, params: dict[str, Any], subject: str) -> Task:
        """Queue a task, or return the same one if it is already waiting or running."""
        with self._lock, Session(self.engine, expire_on_commit=False) as db:
            for task in db.scalars(select(Task).where(Task.status.in_(ACTIVE), Task.kind == kind)):
                if task.params == params and task.id not in self.cancelled:
                    return task
            task = Task(kind=kind, params=params, subject=subject)
            db.add(task)
            db.commit()
        self._wake.set()
        return task

    @contextmanager
    def paused(self) -> Iterator[bool]:
        """Keep new tasks from starting. Says False if one is active already."""
        with self._lock:
            with Session(self.engine) as db:
                active = db.scalar(select(Task.id).where(Task.status.in_(ACTIVE)).limit(1))
            yield active is None

    def cancel(self, task_id: int) -> bool:
        with self._lock, Session(self.engine) as db:
            task = db.get(Task, task_id)
            if task is None or task.status not in ACTIVE:
                return False
            if task.status == "queued":
                task.status, task.finished_at = "cancelled", utcnow()
                db.commit()
            else:
                self.cancelled.add(task_id)
            return True

    def set_fields(self, task_id: int, **values: Any) -> None:
        with Session(self.engine) as db:
            db.execute(update(Task).where(Task.id == task_id).values(**values))
            db.commit()

    def _loop(self) -> None:
        while not self.stopping.is_set():
            self._wake.clear()
            try:
                worked = self._run_next()
            except Exception:
                log.exception("Task worker failed")
                self.stopping.wait(5)
                continue
            if not worked:
                self._wake.wait()

    def _run_next(self) -> bool:
        with self._lock, Session(self.engine, expire_on_commit=False) as db:
            task = db.scalar(select(Task).where(Task.status == "queued").order_by(Task.id).limit(1))
            if task is None:
                return False
            task.status, task.started_at = "running", utcnow()
            task.phase, task.progress = None, 0
            db.commit()

        outcome: dict[str, Any]
        try:
            result = self.handlers[task.kind](TaskContext(self, task.id), task.params)
            outcome = {"status": "done", "result": result}
        except TaskCancelled:
            outcome = {"status": "cancelled"}
        except TaskFailed as error:
            outcome = {"status": "failed", "error": str(error)}
        except TaskInterrupted:
            self.set_fields(task.id, status="queued")
            return True
        except Exception:
            log.exception("Task %s (%s) failed", task.id, task.kind)
            outcome = {"status": "failed", "error": "internal_error"}

        with self._lock:
            self.set_fields(task.id, finished_at=utcnow(), phase=None, **outcome)
            self.cancelled.discard(task.id)
            self._prune()
        return True

    def _prune(self) -> None:
        finished = select(Task.id).where(Task.status.not_in(ACTIVE)).order_by(Task.id.desc())
        with Session(self.engine) as db:
            old = db.scalars(finished.offset(KEEP_FINISHED)).all()
            db.execute(delete(Task).where(Task.id.in_(old)))
            db.commit()

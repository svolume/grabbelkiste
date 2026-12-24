"""The only place that changes files: move, put into the trash, take back, delete for good.

Everything is a rename within one root folder, except for what is to stay in the inbox: that
is linked or copied (see transfer.py). Nothing is overwritten.
Each step is written to the database before and after it happens, so an interrupted
operation goes on where it stopped, and a finished one can be undone.
"""

import errno
import logging
import os
import posixpath
import shutil
from collections import Counter
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, delete, func, select, update
from sqlalchemy.orm import Session

from grabbelkiste import transfer
from grabbelkiste.duplicates import take_place, twin_is_there
from grabbelkiste.library import library_lock, refresh, remove_empty, title_key
from grabbelkiste.models import (
    KeptFile,
    Move,
    Operation,
    Release,
    RootFolder,
    Unit,
    UnitFile,
    utcnow,
)
from grabbelkiste.organize import PlannedMove, as_columns, drop_regrouped, plan_folder
from grabbelkiste.scanner.scan import TRASH, list_files, make_resolver, set_aside, text_reader
from grabbelkiste.tasks import TaskCancelled, TaskContext, TaskFailed, TaskInterrupted, TaskRunner
from grabbelkiste.transfer import MoveFailed

log = logging.getLogger(__name__)

KEEP_OPERATIONS = 100
_ERRORS = {
    errno.EACCES: "no_permission",
    errno.EPERM: "no_permission",
    errno.EROFS: "no_permission",
    errno.EXDEV: "other_disk",
    errno.ENOENT: "file_gone",
    errno.ENAMETOOLONG: "name_too_long",
    errno.ENOSPC: "disk_full",
}
_DONE = {"move": "Moved", "link": "Linked", "copy": "Copied"}
_SNAPSHOT = (
    "path", "kind", "platform_id", "title", "role", "version", "from_version", "year", "regions",
    "languages", "external_id", "tags", "issues", "file_count", "size", "game_title", "edition",
    "overrides", "ignored", "release_id", "keep", "cover_path",
)  # fmt: skip


def is_writable(root: Path) -> bool:
    try:
        return root.is_dir() and os.access(root, os.W_OK | os.X_OK)
    except OSError:
        return False


# --- on disk ---


def _rename(root: Path, old: str, new: str) -> None:
    source, target = root / old, root / new
    if source.is_symlink():
        raise MoveFailed("is_link")
    if not source.exists():
        raise MoveFailed("file_gone")
    if os.path.lexists(target):
        # On a share that ignores case, "game" and "Game" are the same file.
        same = not target.is_symlink() and target.samefile(source)
        empty = source.is_dir() and target.is_dir() and not any(target.iterdir())
        if not same and not empty:
            raise MoveFailed("target_taken")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(source, target)


def _error_code(error: Exception) -> str:
    if isinstance(error, MoveFailed):
        return str(error)
    return _ERRORS.get(getattr(error, "errno", None) or 0, "file_failed")


def _remove_empty_folders(root: Path, paths: list[str], inbox: str | None) -> None:
    """Remove the folders that `paths` left empty. rmdir refuses any other. The inbox stays."""
    for path in paths:
        folder = posixpath.dirname(path)
        while folder and folder != inbox:
            try:
                os.rmdir(root / folder)
            except FileNotFoundError:
                pass
            except OSError:
                break
            folder = posixpath.dirname(folder)


def _move_all(
    root: Path, pairs: list[list[str]], resumed: bool, inbox: str | None
) -> list[list[str]]:
    """Move the files of a unit, all or none. Return the pairs."""
    done: list[list[str]] = []
    try:
        for old, new in pairs:
            if old == new:
                continue
            if resumed and not os.path.lexists(root / old) and os.path.lexists(root / new):
                done.append([old, new])  # moved before the interruption
                continue
            _rename(root, old, new)
            done.append([old, new])
    except (OSError, MoveFailed) as error:
        for old, new in reversed(done):
            try:
                _rename(root, new, old)
            except (OSError, MoveFailed):
                # The next scan finds out what is where; the files are all still there.
                log.exception("Cannot move %s back to %s", root / new, root / old)
        _remove_empty_folders(root, [new for _, new in pairs], inbox)
        raise MoveFailed(_error_code(error)) from error
    return done


def _carry(
    root: Path, pairs: list[list[str]], resumed: bool, inbox: str | None, mode: str, back: bool
) -> list[list[str]]:
    """Bring the files of a unit to their new place, all or none. Return the pairs.

    With `mode` link or copy the originals stay, and `back` removes the second file again.
    """
    if mode == "move":
        return _move_all(root, pairs, resumed, inbox)
    done: list[list[str]] = []
    try:
        for old, new in pairs:
            if back:
                transfer.take_back(root, old, new, resumed)
            else:
                transfer.place(root, old, new, mode, resumed)
            done.append([old, new])
    except (OSError, MoveFailed) as error:
        for old, new in reversed(done):
            try:
                if back:
                    transfer.place(root, new, old, mode)
                else:
                    transfer.take_back(root, new, old)
            except (OSError, MoveFailed):
                log.exception("Cannot restore %s", root / old)
        _remove_empty_folders(root, [new for _, new in pairs], inbox)
        raise MoveFailed(_error_code(error)) from error
    return done


# --- in the database ---


def in_inbox(inbox: str) -> ColumnElement[bool]:
    return below(Unit.path, inbox)


def below(column, folder: str):
    prefix = folder + "/"
    return func.substr(column, 1, len(prefix)) == prefix


def _relocate(db: Session, root_id: int, pairs: list[list[str]], folder: bool) -> None:
    for old, new in pairs:
        for model, column in (
            (UnitFile, UnitFile.path), (Unit, Unit.path), (Unit, Unit.cover_path),
        ):  # fmt: skip
            here = update(model).where(model.root_folder_id == root_id)
            db.execute(here.where(column == old).values({column: new}))
            if folder:
                moved = new + func.substr(column, len(old) + 1)
                db.execute(here.where(below(column, old)).values({column: moved}))
    db.expire_all()


def _remember_kept(db: Session, root: Path, root_id: int, originals: list[str]) -> None:
    """Note what stays in the inbox although it is sorted in."""
    for original in originals:
        _forget_kept(db, root_id, [original])
        for path in transfer.files_below(root, original):
            stat = (root / path).stat()
            db.add(
                KeptFile(
                    root_folder_id=root_id, path=path, size=stat.st_size, mtime_ns=stat.st_mtime_ns
                )
            )


def _forget_kept(db: Session, root_id: int, originals: list[str]) -> None:
    for original in originals:
        mine = (KeptFile.path == original) | below(KeptFile.path, original)
        db.execute(delete(KeptFile).where(KeptFile.root_folder_id == root_id, mine))


def _known_elsewhere(db: Session, root_id: int, unit_id: int | None, pairs: list) -> bool:
    """Whether the database still has another unit at one of the new paths."""
    targets = [new for old, new in pairs if old != new]
    for start in range(0, len(targets), 500):
        part = targets[start : start + 500]
        units = select(Unit.id).where(Unit.root_folder_id == root_id, Unit.path.in_(part))
        files = select(UnitFile.unit_id).where(
            UnitFile.root_folder_id == root_id, UnitFile.path.in_(part)
        )
        if any(found != unit_id for query in (units, files) for found in db.scalars(query)):
            return True
    return False


def _is_current(unit: Unit | None, move: Move) -> bool:
    """Whether the unit is still where it was when the move was planned."""
    if unit is None or unit.missing or unit.root_folder_id != move.root_folder_id:
        return False
    if unit.kind == "folder":
        return [unit.path] == [old for old, _ in move.files]
    return {f.path for f in unit.files} == {old for old, _ in move.files}


def _take_snapshot(unit: Unit) -> dict[str, Any]:
    return {name: getattr(unit, name) for name in _SNAPSHOT} | {
        "files": [[f.path, f.size, f.mtime_ns] for f in unit.files]
    }


def _bring_back(db: Session, root_id: int, snapshot: dict[str, Any]) -> Unit:
    values = {k: v for k, v in snapshot.items() if k != "files"}
    if values["release_id"] and db.get(Release, values["release_id"]) is None:
        values["release_id"] = None
    unit = Unit(
        root_folder_id=root_id, review=[], title_key=title_key(values["game_title"]), **values
    )
    unit.files = [
        UnitFile(root_folder_id=root_id, path=path, size=size, mtime_ns=mtime)
        for path, size, mtime in snapshot["files"]
    ]
    db.add(unit)
    return unit


# --- operations ---


def running(db: Session) -> bool:
    return db.scalar(select(func.count(Operation.id)).where(Operation.state == "running")) > 0


def start(db: Session, runner: TaskRunner, operation: Operation) -> None:
    operation.state = "running"
    db.commit()
    enqueue(runner, operation)


def enqueue(runner: TaskRunner, operation: Operation) -> None:
    runner.enqueue("files", {"operation_id": operation.id, "kind": operation.kind}, "")


def resume(db: Session, runner: TaskRunner) -> None:
    """After a crash between saving an operation and queueing its task."""
    for operation in db.scalars(select(Operation).where(Operation.state == "running")):
        enqueue(runner, operation)


def cancel(db: Session, operation_id: int) -> None:
    """Its task was cancelled before it began."""
    operation = db.get(Operation, operation_id)
    if operation is None or operation.state != "running":
        return
    for move in operation.moves:
        if move.state == "planned":
            move.state = "skipped"
    operation.state, operation.finished_at = "done", utcnow()
    db.commit()


def trash_operation(
    db: Session, units: list[Unit], twins: dict[int, int] | None = None
) -> Operation:
    """Plan to put units into the trash, a hidden folder in their root folder.

    `twins` names for a duplicate the copy that stays. It only goes if that one is there.
    """
    operation = Operation(kind="trash", state="draft")
    db.add(operation)
    db.flush()
    for unit in units:
        paths = [unit.path] if unit.kind == "folder" else [f.path for f in unit.files]
        files = [[path, f"{TRASH}/{operation.id}/{path}"] for path in paths]
        problem = None
        if unit.kind == "folder":
            inside = select(Unit.id).where(
                Unit.root_folder_id == unit.root_folder_id, below(Unit.path, unit.path)
            )
            problem = "contains_others" if db.scalar(inside.limit(1)) else None
        operation.moves.append(
            Move(
                root_folder_id=unit.root_folder_id,
                unit_id=unit.id,
                title=unit.game_title,
                size=unit.size,
                files=files,
                companions=[],
                snapshot={"twin": twins[unit.id]} if twins else None,
                state="blocked" if problem else "planned",
                problem=problem,
            )
        )
    return operation


def reverse_operation(db: Session, kind: str, moves: list[Move]) -> Operation:
    """Plan to take moves back, the last one first."""
    operation = Operation(kind=kind, state="draft")
    for move in sorted(moves, key=lambda m: m.id, reverse=True):
        operation.moves.append(
            Move(
                root_folder_id=move.root_folder_id,
                unit_id=move.unit_id,
                reverses_id=move.id,
                title=move.title,
                size=move.size,
                files=[[new, old] for old, new in move.files],
                companions=[[new, old] for old, new in move.companions],
                snapshot=move.snapshot,
                mode=move.mode,
            )
        )
    db.add(operation)
    return operation


def plan_names(context: TaskContext, params: dict[str, Any]) -> dict[str, Any]:
    """Background task: draft which files to move where. Replaces the previous draft.

    With `inbox` in `params` it is about what lies in the inboxes. With `apply`, the user has
    asked for sorting in right away: then what can be moved is, in the folders of `roots`.
    """
    only_inbox, apply = params.get("inbox", False), params.get("apply", False)
    query = select(RootFolder.id, RootFolder.path).order_by(RootFolder.path)
    if only_inbox:
        query = query.where(RootFolder.inbox.is_not(None))
    if apply:
        query = query.where(RootFolder.id.in_(params["roots"]), RootFolder.inbox_sort.is_(True))
    with Session(context.engine) as db:
        folders = db.execute(query).all()
    planned: list[tuple[int, list[PlannedMove]]] = []
    unreadable = 0
    for folder_id, path in folders:
        root = Path(path)
        if apply and not is_writable(root):
            raise TaskFailed("root_not_writable")
        try:
            listing = list_files(root, lambda count: context.progress("listing", count))
        except TaskFailed:
            unreadable += 1
            continue
        context.progress("planning", len(listing.files), force=True)
        with library_lock, Session(context.engine) as db:
            folder = db.get(RootFolder, folder_id)
            if folder is None or (only_inbox and folder.inbox is None):
                continue
            set_aside(db, folder_id, listing)
            resolver = make_resolver(db, folder)
            moves = plan_folder(
                db, folder_id, listing.files, resolver, text_reader(root), folder.inbox,
                only_inbox, folder.inbox_mode,
            )  # fmt: skip
            planned.append((folder_id, moves))
    context.check()
    counts: Counter[str] = Counter()
    with library_lock, Session(context.engine) as db:
        operation = Operation(kind="organize", state="running" if apply else "draft")
        for folder_id, moves in planned:
            for move in moves:
                row = Move(root_folder_id=folder_id, **as_columns(move))
                counts[row.state] += 1
                if row.state == "planned" or not apply:
                    operation.moves.append(row)
        if not apply:
            for old in db.scalars(
                select(Operation).where(Operation.kind == "organize", Operation.state == "draft")
            ):
                db.delete(old)
        if operation.moves or not apply:
            db.add(operation)
        db.commit()
        if apply and operation.moves:
            values = {"operation_id": operation.id, "kind": operation.kind}
            context.enqueue("files", values, "")
    return {
        "planned": counts["planned"], "blocked": counts["blocked"], "unreadable": unreadable,
    }  # fmt: skip


def run_operation(context: TaskContext, params: dict[str, Any]) -> dict[str, Any]:
    """Background task: carry an operation out."""
    operation_id = params["operation_id"]
    try:
        with Session(context.engine) as db:
            operation = db.get(Operation, operation_id)
            if operation is None or operation.state != "running":
                return {"done": 0, "failed": 0}
            kind = operation.kind
        if kind == "organize":
            _check_again(context, operation_id)
        ids = _open_moves(context, operation_id)
        copying = _copy_progress(context, ids)
        for number, move_id in enumerate(ids):
            context.progress("moving", number)
            if kind == "organize" and not _prepare_copy(context, move_id, copying):
                continue
            _run_move(context, kind, move_id)
        context.progress("moving", len(ids), force=True)
    except TaskInterrupted:
        raise  # goes on after the restart
    except Exception:
        _finish(context, operation_id)
        raise
    counts = _finish(context, operation_id)
    return {"done": counts["done"], "failed": counts["failed"]}


def _open_moves(context: TaskContext, operation_id: int) -> list[int]:
    with Session(context.engine) as db:
        return list(
            db.scalars(
                select(Move.id)
                .where(Move.operation_id == operation_id, Move.state.in_(("planned", "moving")))
                .order_by(Move.id)
            )
        )


def _copy_progress(context: TaskContext, ids: list[int]) -> transfer.Tick:
    """Report how much of all that is to be copied is done, in percent."""
    with Session(context.engine) as db:
        rows = db.execute(select(Move.id, Move.mode, Move.size)).all()
    wanted = set(ids)
    total = sum(size for move_id, mode, size in rows if mode == "copy" and move_id in wanted)
    copied = 0

    def tick(size: int) -> None:
        nonlocal copied
        copied += size
        context.progress("copying", min(99, copied * 100 // max(total, 1)))

    return tick


def _prepare_copy(context: TaskContext, move_id: int, tick: transfer.Tick) -> bool:
    """Copy the files under another name first. That takes long, so nothing is locked meanwhile.

    `_run_move` checks everything again, and gives them their names. False: it is no use.
    """
    with library_lock, Session(context.engine) as db:
        move = db.get(Move, move_id)
        if move.mode != "copy":
            return True
        folder = db.get(RootFolder, move.root_folder_id)
        root, inbox = Path(folder.path), folder.inbox
        unit = db.get(Unit, move.unit_id) if move.unit_id else None
        if move.state == "moving" or not is_writable(root) or not _is_current(unit, move):
            return True  # it says what is wrong
        files, companions = move.files, move.companions
    try:
        transfer.prepare(root, files, tick)
        for pair in companions:
            try:
                transfer.prepare(root, [pair], tick)
            except (OSError, MoveFailed):
                transfer.discard(root, [pair])
        return True
    except (TaskCancelled, TaskInterrupted, OSError, MoveFailed) as error:
        transfer.discard(root, files + companions)
        _remove_empty_folders(root, [new for _, new in files + companions], inbox)
        if isinstance(error, TaskCancelled | TaskInterrupted):
            raise
        log.warning("Not copied, %s: %s", error, root / files[0][0])
        with library_lock, Session(context.engine) as db:
            move = db.get(Move, move_id)
            move.state, move.problem = "failed", _error_code(error)
            db.commit()
        return False


def _check_again(context: TaskContext, operation_id: int) -> None:
    """The draft may be old, and some of it was left out: play the rest through once more."""
    with Session(context.engine) as db:
        rows = db.execute(
            select(Move.state, Move.root_folder_id).where(Move.operation_id == operation_id)
        ).all()
        if any(state in ("moving", "done", "failed") for state, _ in rows):
            return  # interrupted halfway, and checked before
        roots = {i: Path(db.get(RootFolder, i).path) for i in {root_id for _, root_id in rows}}
    for root_id, root in roots.items():
        listing = list_files(root, lambda count: context.progress("listing", count))
        with library_lock, Session(context.engine) as db:
            set_aside(db, root_id, listing)
            rows = db.scalars(
                select(Move)
                .where(
                    Move.operation_id == operation_id,
                    Move.root_folder_id == root_id,
                    Move.state == "planned",
                )
                .order_by(Move.id)
            ).all()
            planned, files = [], {}
            for row in rows:
                unit = db.get(Unit, row.unit_id) if row.unit_id else None
                if unit is None or unit.missing:
                    row.state, row.problem = "failed", "changed_on_disk"
                    continue
                move = PlannedMove(
                    unit_id=unit.id,
                    title=row.title,
                    size=row.size,
                    files=row.files,
                    folder=unit.kind == "folder",
                    companions=row.companions,
                )
                planned.append((row, move))
                files[unit.id] = [f.path for f in unit.files]
            folder = db.get(RootFolder, root_id)
            resolver = make_resolver(db, folder)
            moves = [move for _, move in planned]
            drop_regrouped(moves, files, listing.files, resolver, text_reader(root), folder.inbox)
            for row, move in planned:
                if move.problem:
                    row.state, row.problem = "failed", move.problem
            db.commit()


def _run_move(context: TaskContext, kind: str, move_id: int) -> None:
    with library_lock, Session(context.engine, expire_on_commit=False) as db:
        move = db.get(Move, move_id)
        folder = db.get(RootFolder, move.root_folder_id)
        root, inbox = Path(folder.path), folder.inbox
        resumed, back = move.state == "moving", kind == "undo"
        unit = db.get(Unit, move.unit_id) if move.unit_id else None
        try:
            if not is_writable(root):
                raise MoveFailed("not_writable")
            if kind != "restore" and not _is_current(unit, move):
                raise MoveFailed("changed_on_disk")
            twin_id = (move.snapshot or {}).get("twin")
            if twin_id and not resumed and not twin_is_there(db, unit, twin_id):
                raise MoveFailed("twin_gone")
            if kind != "trash" and _known_elsewhere(db, move.root_folder_id, move.unit_id,
                                                    move.files):  # fmt: skip
                raise MoveFailed("target_taken")
            move.state = "moving"
            db.commit()
            done = _carry(root, move.files, resumed, inbox, move.mode, back)
        except MoveFailed as error:
            log.warning("Not moved, %s: %s", error, root / move.files[0][0])
            if move.mode == "copy" and not back:
                transfer.discard(root, move.files + move.companions)
                targets = [new for _, new in move.files + move.companions]
                _remove_empty_folders(root, targets, inbox)
            move.state, move.problem = "failed", str(error)
            db.commit()
            return

        companions = []
        for pair in move.companions:  # nice to have: one that does not work stays behind
            try:
                companions += _carry(root, [pair], resumed, inbox, move.mode, back)
            except MoveFailed as error:
                log.warning("Left behind, %s: %s", error, root / pair[0])
        move.companions = companions
        for old, new in done + companions:
            log.info("%s %s to %s", _DONE[move.mode], root / old, root / new)

        if kind == "trash":
            move.snapshot = _take_snapshot(unit)
            if twin_id and (twin := db.get(Unit, twin_id)):
                take_place(unit, twin)
            db.delete(unit)
        elif kind == "restore":
            unit = _bring_back(db, move.root_folder_id, move.snapshot)
            db.flush()
            move.unit_id = unit.id
        else:
            _relocate(db, move.root_folder_id, done, unit.kind == "folder")
            _relocate(db, move.root_folder_id, companions, False)
            if move.mode != "move" and back:
                _forget_kept(db, move.root_folder_id, [new for _, new in done + companions])
            elif move.mode != "move":
                originals = [old for old, _ in done + companions]
                _remember_kept(db, root, move.root_folder_id, originals)
        move = db.get(Move, move_id)
        move.state = "done"
        if move.reverses_id and (original := db.get(Move, move.reverses_id)):
            original.state = "undone"
        db.commit()
        _remove_empty_folders(root, [old for old, _ in done + companions], inbox)


def _finish(context: TaskContext, operation_id: int) -> Counter[str]:
    with library_lock, Session(context.engine) as db:
        operation = db.get(Operation, operation_id)
        if operation is None:
            return Counter()
        counts = Counter(move.state for move in operation.moves)
        for move in operation.moves:
            if move.state == "planned":
                move.state = "skipped"
            elif move.state == "moving":  # cut off by an error; the scan sorts it out
                move.state, move.problem = "failed", "file_failed"
        operation.state, operation.finished_at = "done", utcnow()
        roots = {m.root_folder_id for m in operation.moves if m.state in ("done", "failed")}
        db.flush()
        _forget_old(db)
        if operation.kind == "trash":
            remove_empty(db)
        refresh(db)
        db.commit()
        # Nothing should turn up there. If something does, the library has to know.
        for folder in db.scalars(select(RootFolder).where(RootFolder.id.in_(roots))):
            context.enqueue("scan", {"root_folder_id": folder.id}, folder.path)
        return counts


def _forget_old(db: Session) -> None:
    """Keep the last operations, and all that still have something in the trash."""
    in_trash = select(Move.operation_id).join(Operation).where(
        Operation.kind == "trash", Move.state == "done"
    )  # fmt: skip
    old = db.scalars(
        select(Operation)
        .where(Operation.state == "done", Operation.id.not_in(in_trash))
        .order_by(Operation.id.desc())
        .offset(KEEP_OPERATIONS)
    )
    for operation in old:
        db.delete(operation)


# --- trash ---


def trashed():
    """The moves whose files are in the trash now."""
    return (
        select(Move)
        .join(Operation, Operation.id == Move.operation_id)
        .where(Operation.kind == "trash", Move.state == "done")
    )


def empty_trash(context: TaskContext, params: dict[str, Any]) -> dict[str, Any]:
    """Background task: delete for good what is in the trash, or a part of it."""
    ids = params["ids"]
    with Session(context.engine) as db:
        found = db.execute(trashed().with_only_columns(Move.id).order_by(Move.id)).scalars().all()
    wanted = [i for i in found if ids is None and i <= params["up_to"] or ids and i in set(ids)]
    deleted = failed = size = 0
    for number, move_id in enumerate(wanted):
        context.progress("deleting", number)
        with library_lock, Session(context.engine) as db:
            move = db.get(Move, move_id)
            if move is None or move.state != "done":
                continue
            root = Path(db.get(RootFolder, move.root_folder_id).path)
            try:
                for _, path in move.files:
                    _delete(root, move.operation_id, path)
            except (OSError, MoveFailed):
                log.exception("Cannot delete from the trash: %s", root / move.files[0][1])
                failed += 1
                continue
            move.state, move.snapshot = "purged", None
            db.commit()
            deleted += 1
            size += move.size
            _remove_empty_folders(root, [path for _, path in move.files], None)
    return {"deleted": deleted, "failed": failed, "size": size}


def _delete(root: Path, operation_id: int, path: str) -> None:
    # Whatever the database says: nothing outside the trash is ever deleted.
    parts = path.split("/")
    if parts[:2] != [TRASH, str(operation_id)] or len(parts) < 3 or {"", ".", ".."} & set(parts):
        raise MoveFailed("not_in_trash")
    target = root / path
    if not target.parent.resolve().is_relative_to((root / TRASH).resolve()):
        raise MoveFailed("not_in_trash")
    if target.is_dir() and not target.is_symlink():
        shutil.rmtree(target)
    else:
        target.unlink(missing_ok=True)

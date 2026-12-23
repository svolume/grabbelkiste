from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from grabbelkiste import files
from grabbelkiste.db import get_db
from grabbelkiste.models import RootFolder, Task
from grabbelkiste.tasks import TaskRunner

router = APIRouter(tags=["tasks"])


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    subject: str
    status: str
    phase: str | None
    progress: int
    result: dict | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


def get_runner(request: Request) -> TaskRunner:
    return request.app.state.tasks


def enqueue_scan(runner: TaskRunner, folder: RootFolder) -> Task:
    return runner.enqueue("scan", {"root_folder_id": folder.id}, folder.path)


@router.get("/tasks")
def list_tasks(db: Session = Depends(get_db)) -> list[TaskOut]:
    return db.scalars(select(Task).order_by(Task.id.desc())).all()


@router.post("/tasks/{task_id}/cancel", status_code=202)
def cancel_task(
    task_id: int, db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)
) -> None:
    if not runner.cancel(task_id):
        raise HTTPException(409, "task_not_active")
    task = db.get(Task, task_id)
    if task and task.kind == "files" and task.status == "cancelled":
        files.cancel(db, task.params["operation_id"])


@router.post("/scan", status_code=202)
def scan_all(
    db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)
) -> list[TaskOut]:
    folders = db.scalars(select(RootFolder).order_by(RootFolder.path)).all()
    return [enqueue_scan(runner, folder) for folder in folders]


@router.post("/root-folders/{folder_id}/scan", status_code=202)
def scan_folder(
    folder_id: int, db: Session = Depends(get_db), runner: TaskRunner = Depends(get_runner)
) -> TaskOut:
    folder = db.get(RootFolder, folder_id)
    if folder is None:
        raise HTTPException(404, "root_folder_not_found")
    return enqueue_scan(runner, folder)

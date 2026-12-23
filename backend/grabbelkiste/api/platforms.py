from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from grabbelkiste.db import get_db
from grabbelkiste.library import library_lock, refresh
from grabbelkiste.models import Platform, Release, Unit

router = APIRouter(prefix="/platforms", tags=["platforms"])


def _clean_aliases(values: list[str]) -> list[str]:
    return list(dict.fromkeys(v.strip().lower() for v in values if v.strip()))


def _clean_extensions(values: list[str]) -> list[str]:
    bare = (v.strip().lower().lstrip(".") for v in values)
    return list(dict.fromkeys(f".{v}" for v in bare if v))


class PlatformUpdate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
    category: Literal["pc", "console", "retro"]
    folder_aliases: Annotated[list[str], AfterValidator(_clean_aliases)] = []
    extensions: Annotated[list[str], AfterValidator(_clean_extensions)] = []


class PlatformCreate(PlatformUpdate):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$", max_length=64)


class PlatformOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    category: str
    folder_aliases: list[str]
    extensions: list[str]
    builtin: bool


def _get(db: Session, platform_id: int) -> Platform:
    platform = db.get(Platform, platform_id)
    if platform is None:
        raise HTTPException(404, "platform_not_found")
    return platform


def _check_names_free(db: Session, names: set[str], own_id: int | None = None) -> None:
    """A folder name must point to exactly one platform, or scanning would have to guess."""
    for other in db.scalars(select(Platform)):
        if other.id != own_id and names & {other.slug, *other.folder_aliases}:
            raise HTTPException(409, "folder_name_taken")


@router.get("")
def list_platforms(db: Session = Depends(get_db)) -> list[PlatformOut]:
    return db.scalars(select(Platform).order_by(Platform.name)).all()


@router.post("", status_code=201)
def create_platform(body: PlatformCreate, db: Session = Depends(get_db)) -> PlatformOut:
    _check_names_free(db, {body.slug, *body.folder_aliases})
    platform = Platform(**body.model_dump(), builtin=False)
    db.add(platform)
    db.commit()
    return platform


@router.put("/{platform_id}")
def update_platform(
    platform_id: int, body: PlatformUpdate, db: Session = Depends(get_db)
) -> PlatformOut:
    platform = _get(db, platform_id)
    _check_names_free(db, set(body.folder_aliases), own_id=platform.id)
    for field, value in body.model_dump().items():
        setattr(platform, field, value)
    db.commit()
    return platform


@router.delete("/{platform_id}", status_code=204)
def delete_platform(platform_id: int, db: Session = Depends(get_db)) -> None:
    with library_lock:
        platform = _get(db, platform_id)
        if platform.builtin:  # would come back on the next start
            raise HTTPException(409, "platform_builtin")
        if db.scalar(select(Release.id).where(Release.platform_id == platform_id).limit(1)):
            raise HTTPException(409, "platform_in_use")
        for unit in db.scalars(select(Unit).where(Unit.platform_id == platform_id)):
            unit.overrides = {k: v for k, v in unit.overrides.items() if k != "platform_id"}
            unit.platform_id = None
        db.delete(platform)
        db.flush()
        refresh(db)
        db.commit()

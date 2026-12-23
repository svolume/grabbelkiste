"""Collections: names a user gives to groups of games. One exists while a game is in it."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import func, literal_column, select
from sqlalchemy.orm import Session

from grabbelkiste.api.games import GameFilter, _contains, _filtered, _get
from grabbelkiste.db import get_db
from grabbelkiste.library import library_lock, remove_empty
from grabbelkiste.models import Game

router = APIRouter(prefix="/collections", tags=["collections"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
COVERS = 5


class CollectionOut(BaseModel):
    name: str
    count: int
    covers: list[str]


class Change(BaseModel):
    """The games are given one by one, or as everything a filter finds."""

    name: Name
    ids: Annotated[list[int], Field(max_length=10000)] | None = None
    filter: GameFilter | None = None

    @model_validator(mode="after")
    def one_of(self):
        if (self.ids is None) == (self.filter is None):
            raise ValueError("either ids or filter")
        return self


class Changed(BaseModel):
    count: int


class Rename(BaseModel):
    name: Name
    new_name: Name


class Names(BaseModel):
    names: Annotated[list[Name], Field(max_length=100)]


class Remove(BaseModel):
    name: Name


def known_names(db: Session) -> list[str]:
    each = func.json_each(Game.collections).table_valued("value")
    return sorted(
        db.scalars(
            select(each.c.value).select_from(Game).join(each, literal_column("1=1")).distinct()
        ),
        key=_fold,
    )


def _fold(name: str) -> str:
    return name.casefold()


def as_known(db: Session, names: list[str]) -> list[str]:
    """Use the spelling that is there already: "couch co-op" is no second "Couch Co-op"."""
    known = {_fold(name): name for name in known_names(db)}
    result: dict[str, str] = {}
    for name in names:
        result.setdefault(_fold(name), known.get(_fold(name), name))
    return sorted(result.values(), key=_fold)


def _chosen(db: Session, body: Change) -> list[Game]:
    if body.filter is not None:
        return list(db.scalars(_filtered(select(Game), body.filter)))
    return list(db.scalars(select(Game).where(Game.id.in_(body.ids))))


def _members(db: Session, name: str) -> list[Game]:
    games = list(db.scalars(select(Game).where(_contains(Game.collections, name))))
    if not games:
        raise HTTPException(404, "collection_not_found")
    return games


@router.get("")
def list_collections(db: Session = Depends(get_db)) -> list[CollectionOut]:
    found: dict[str, CollectionOut] = {}
    rows = db.execute(
        select(Game.collections, Game.cover)
        .where(func.json_array_length(Game.collections) > 0)
        .order_by(Game.title_key)
    )
    for names, cover in rows:
        for name in names:
            item = found.setdefault(name, CollectionOut(name=name, count=0, covers=[]))
            item.count += 1
            if cover and len(item.covers) < COVERS:
                item.covers.append(cover)
    return sorted(found.values(), key=lambda c: _fold(c.name))


@router.post("/add")
def add_games(body: Change, db: Session = Depends(get_db)) -> Changed:
    """Put games into a collection, which is created if there is none of that name."""
    with library_lock:
        [name] = as_known(db, [body.name])
        games = [g for g in _chosen(db, body) if name not in g.collections]
        for game in games:
            game.collections = sorted([*game.collections, name], key=_fold)
        db.commit()
    return Changed(count=len(games))


@router.post("/take")
def take_games(body: Change, db: Session = Depends(get_db)) -> Changed:
    """Take games out of a collection."""
    with library_lock:
        games = [g for g in _chosen(db, body) if body.name in g.collections]
        _drop(db, games, body.name)
    return Changed(count=len(games))


def _drop(db: Session, games: list[Game], name: str) -> None:
    for game in games:
        game.collections = [n for n in game.collections if n != name]
    remove_empty(db)  # being in a collection may have been all that kept a game
    db.commit()


@router.post("/rename")
def rename(body: Rename, db: Session = Depends(get_db)) -> Changed:
    """Give a collection another name. If that exists already, the two become one."""
    with library_lock:
        games = _members(db, body.name)
        others = {_fold(n): n for n in known_names(db) if n != body.name}
        name = others.get(_fold(body.new_name), body.new_name)
        for game in games:
            rest = [n for n in game.collections if n not in (body.name, name)]
            game.collections = sorted([*rest, name], key=_fold)
        db.commit()
    return Changed(count=len(games))


@router.post("/remove")
def remove(body: Remove, db: Session = Depends(get_db)) -> Changed:
    """Remove a collection. Its games stay in the library."""
    with library_lock:
        games = _members(db, body.name)
        _drop(db, games, body.name)
    return Changed(count=len(games))


@router.put("/of-game/{game_id}", status_code=204)
def set_for_game(game_id: int, body: Names, db: Session = Depends(get_db)) -> None:
    """All collections of one game at once."""
    with library_lock:
        game = _get(db, game_id)
        game.collections = as_known(db, body.names)
        remove_empty(db)
        db.commit()

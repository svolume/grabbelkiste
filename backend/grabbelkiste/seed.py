from pathlib import Path

import yaml
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from grabbelkiste.models import Platform


def load_builtin_platforms() -> list[dict]:
    text = (Path(__file__).parent / "platforms.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)


def seed_platforms(engine: Engine) -> None:
    with Session(engine) as db:
        existing = db.scalars(select(Platform)).all()
        slugs = {p.slug for p in existing}
        # A name the user already gave to a platform stays with that platform.
        taken = slugs | {alias for p in existing for alias in p.folder_aliases}
        for entry in load_builtin_platforms():
            if entry["slug"] in slugs:
                continue
            db.add(
                Platform(
                    slug=entry["slug"],
                    name=entry["name"],
                    category=entry["category"],
                    folder_aliases=[a for a in entry["aliases"] if a not in taken],
                    extensions=entry["extensions"],
                    builtin=True,
                )
            )
        db.commit()

"""Private, local inbox for people who explicitly request a short demo."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sellbird.gate import EMAIL_RE
from sellbird.paths import PROJECT_ROOT

DB = PROJECT_ROOT / "data" / "sav" / "demandes.db"


class RequestDemo(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    boutique: str = Field(min_length=2, max_length=100)
    email: str = Field(max_length=254)
    volume: Literal["0-4", "5-20", "21-50", "51+", "inconnu"]
    accord: Literal[True]

    @field_validator("accord", mode="before")
    @classmethod
    def consent(cls, value):
        if value is not True:
            raise ValueError("Accord explicite requis")
        return value

    @field_validator("email")
    @classmethod
    def business_email(cls, value):
        local, _, domain = value.partition("@")
        if (
            not EMAIL_RE.fullmatch(value)
            or ".." in value
            or len(local) > 64
            or local.startswith(".")
            or local.endswith(".")
            or any(
                not label or label.startswith("-") or label.endswith("-") or len(label) > 63
                for label in domain.split(".")
            )
        ):
            raise ValueError("Adresse invalide")
        return value.lower()

    @field_validator("boutique")
    @classmethod
    def plain_name(cls, value):
        if not value.isprintable():
            raise ValueError("Nom invalide")
        return value


@contextmanager
def inbox(path: Path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        path.touch(mode=0o600)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS demandes (
            email TEXT PRIMARY KEY, boutique TEXT NOT NULL, volume TEXT NOT NULL,
            created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("DELETE FROM demandes WHERE created < datetime('now', '-30 days')")
        yield db


def save(path: Path, request: RequestDemo) -> bool:
    with inbox(path) as db:
        # No public read endpoint, no third-party form processor, no autoresponder.
        count = db.execute(
            "SELECT COUNT(*) FROM demandes WHERE created > datetime('now', '-1 hour')"
        ).fetchone()
        if count[0] >= 60:
            return False
        db.execute(
            "INSERT OR IGNORE INTO demandes (email, boutique, volume) VALUES (?, ?, ?)",
            (request.email, request.boutique, request.volume),
        )
        return True


if __name__ == "__main__":
    with inbox(DB) as db:
        print("UTC · Boutique · E-mail · Demandes/jour")
        for row in db.execute(
            "SELECT created, boutique, email, volume FROM demandes ORDER BY created DESC"
        ):
            print(" · ".join(row))

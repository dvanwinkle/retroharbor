"""Recent activity in plain words, kept for a year (decision 054)."""

import re
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import Connection, Engine

KEPT = 365 * 86400  # seconds
PAGE = 50

# How to name what an entry points at, and what to say once it is gone.
NAMES = {
    "person": ("select name from people where id=?", "a former player"),
    "device": ("select name from devices where id=?", "a former handheld"),
    "offer": ("select title from offers where id=?", "a former title"),
    "shelf": ("select name from collections where id=?", "a deleted collection"),
    "want": ("select name from wants where id=?", "a wanted game"),
    "token": ("select name from tokens where id=?", "a revoked token"),
    "setup": ("select name from provisioning where id=?", "a handheld"),
    "game": (
        """select coalesce(json_extract(cast(m.body as text),'$.title'),g.title) from games g
        left join media m on m.game=g.id and m.kind='json' where g.id=?""",
        "a former game",
    ),
}
WORDS = [
    (re.compile(pattern), words)
    for pattern, words in [
        ("setup", "The administrator account was created"),
        ("denied", "Someone entered a wrong username or password"),
        ("login", "Someone signed in"),
        ("login administrator", "The administrator signed in"),
        ("login (?P<person>.+)", "{person} signed in"),
        ("app login", "Someone signed in to an app"),
        ("app login administrator", "The administrator signed in to an app"),
        ("app login (?P<person>.+)", "{person} signed in to an app"),
        ("password changed", "Someone changed their own password"),
        (
            "password changed administrator",
            "The administrator changed their own password",
        ),
        ("password changed (?P<person>.+)", "{person} changed their own password"),
        ("password reset (?P<person>.+)", "The password of {person} was reset"),
        ("account created (?P<person>.+)", "An account was created for {person}"),
        ("disabled (?P<person>.+)", "The account of {person} was disabled"),
        ("enabled (?P<person>.+)", "The account of {person} was enabled again"),
        ("theme (?P<text>.+)", "The look was changed to {text}"),
        ("platform mapped", "A platform was renamed"),
        ("policy (?P<person>.+) revision .+", "Play rules were saved for {person}"),
        ("extension (?P<person>.+)", "{person} got 15 minutes of extra time"),
        ("shared catalog choices", "Games were shared for requests"),
        (
            "request (?P<person>[^/]+)/(?P<offer>.+) added to handheld (?P<device>.+)",
            "{offer} was added to {device} for {person}",
        ),
        (
            "request (?P<person>[^/]+)/(?P<offer>.+) declined, same game as .+",
            "{offer} was declined for {person}, along with another title for the same game",
        ),
        (
            "request (?P<person>[^/]+)/(?P<offer>[^ ]+) (?P<text>[a-z]+)"
            "(, was (?P<was>[a-z]+))?, for handheld (?P<device>.+)",
            "{offer} was {text} for {person} on {device}",
        ),
        (
            "request (?P<person>[^/]+)/(?P<offer>[^ ]+) (?P<text>[a-z]+)(, was .+)?",
            "{offer} was {text} for {person}",
        ),
        ("fulfilled (?P<offer>.+)", "{offer} was linked to a game"),
        ("collection created", "A collection was created"),
        ("collection (?P<shelf>.+) edited", "{shelf} was changed in Collections"),
        ("collection .+ removed", "A collection was deleted"),
        (
            "wanted game added to collection (?P<shelf>.+)",
            "A wanted game was added to {shelf}",
        ),
        (
            "want (?P<want>.+) copied from the archive",
            "{want} was copied from the archive",
        ),
        ("inbox filed (?P<text>.+)", "The inbox added {text} to the library"),
        ("inbox removed (?P<text>.+)", "{text} was removed from the inbox"),
        ("missing game .+ removed", "A missing game was removed from the library"),
        (
            "IGDB match of (?P<game>.+) changed from .+ to none",
            "The IGDB match of {game} was cleared",
        ),
        (
            "IGDB match of (?P<game>.+) changed from .+",
            "The IGDB match of {game} was changed",
        ),
        ("pairing issued", "A pairing code was created"),
        ("invalid pairing", "A handheld used a wrong pairing code"),
        ("enrolled (?P<device>.+)", "{device} asked to be paired"),
        ("approved (?P<device>.+)", "{device} was approved"),
        ("revoked (?P<device>.+)", "Access was revoked for {device}"),
        ("rotated (?P<device>.+)", "{device} changed its key"),
        ("assigned (?P<device>.+) revision .+", "{device} got new contents to sync"),
        (
            "device (?P<device>.+) given to administrator",
            "{device} was given to the administrator",
        ),
        (
            "device (?P<device>.+) given to (?P<person>.+)",
            "{device} was given to {person}",
        ),
        ("provision (?P<setup>.+) started", "Setup of {setup} was started"),
        (
            "provision (?P<setup>.+) (?P<text>.+) failed",
            "Setup of {setup} failed at the {text} step",
        ),
        (
            "space freed on (?P<device>.+)",
            "Removed games were set to be deleted from {device}",
        ),
        ("backup .+", "A save was backed up"),
        ("restore requested .+", "A save restore was requested"),
        ("token (?P<token>.+) created for .+", "An API token was created: {token}"),
        ("token .+ revoked", "An API token was revoked"),
        ("token (?P<token>.+) called (?P<text>.+)", "{token} used the API: {text}"),
        ("integration scan", "Another service started a library scan"),
        ("collections upgraded", "Collections were updated for this version"),
    ]
]
# Each step of a handheld setup is recorded. Only its start and failures matter.
STEPS = "event not glob 'provision * running' and event not glob 'provision * ok'"


def describe(c: Connection, events: list[str]) -> list[str]:
    @lru_cache(None)
    def name(kind: str, key: str) -> str:
        query, gone = NAMES[kind]
        return str(c.exec_driver_sql(query, (key,)).scalar() or gone)

    def words(event: str) -> str:
        for pattern, text in WORDS:
            if found := pattern.fullmatch(event):
                parts = {
                    k: name(k, v) if k in NAMES else v
                    for k, v in found.groupdict().items()
                    if v is not None
                }
                said = text.format(**parts)
                return said[0].upper() + said[1:]
        return event  # still better than hiding it

    return [words(e) for e in events]


def trim(db: Engine) -> None:
    """Forget what is over a year old. The newest event and notice stay, because
    SQLite would otherwise give their numbers out again and readers that ask for
    everything after a number would miss the next ones."""
    with db.begin() as c:
        c.exec_driver_sql("delete from audit where at<unixepoch()-?", (KEPT,))
        for table in ("events", "notices"):
            c.exec_driver_sql(
                f"delete from {table} where created<unixepoch()-? and id<(select max(id) from {table})",
                (KEPT,),
            )


def register(admin: APIRouter, db: Engine) -> None:
    @admin.get("/audit")
    def recent(before: int = Query(2**62, ge=1, le=2**62)) -> dict[str, Any]:
        """Newest first. Pass the last ID as `before` for older entries."""
        with db.connect() as c:
            c.exec_driver_sql("begin")
            rows = c.exec_driver_sql(
                f"select rowid id,at,event from audit where rowid<? and {STEPS} order by rowid desc limit ?",
                (before, PAGE + 1),
            ).all()
            shown = rows[:PAGE]
            texts = describe(c, [r.event for r in shown])
        return {
            "entries": [
                {"id": r.id, "at": r.at, "text": t}
                for r, t in zip(shown, texts, strict=True)
            ],
            "more": len(rows) > PAGE,
        }

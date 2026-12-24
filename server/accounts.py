"""Who is asking: the administrator or one of the household's users."""

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, Request


@dataclass(frozen=True)
class Caller:
    person: int | None  # None is the administrator
    role: str

    @property
    def admin(self) -> bool:
        return self.person is None


Identify = Callable[[Request], Caller]


def caller(req: Request) -> Caller:
    """The caller that a router's own check already identified."""
    found: Caller = req.state.caller
    return found


def adult(req: Request) -> Caller:
    who = caller(req)
    if who.role == "child":
        raise HTTPException(403, "Ask an adult to do this.")
    return who

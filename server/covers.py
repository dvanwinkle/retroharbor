"""Covers for Find games, a few at a time, so that a slow image server cannot
hold up anything else. Everything here runs on the event loop except the fetch
itself, which has threads of its own."""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any

from fastapi import HTTPException

from . import igdb
from .assets import valid_png

KEPT = 400  # kept in memory, so paging back does not fetch them again
SLOTS = 4  # covers fetched at the same time
QUEUE = 120  # covers being fetched or waiting for it, three pages of them
LIMIT = 5  # seconds the image server gets for one cover
WAIT = 15  # seconds a browser waits for one, including its time in the queue


class Fetch:
    """One cover on its way, for everyone who asked for it."""

    task: asyncio.Task[bytes | HTTPException]

    def __init__(self) -> None:
        self.waiting, self.running = 0, False


def busy() -> HTTPException:
    return HTTPException(
        503, "Covers are slow to arrive. Try again later.", {"Retry-After": "10"}
    )


async def gone(receive: Callable[[], Awaitable[Any]]) -> None:
    """Returns once the browser has closed the request."""
    while (await receive())["type"] != "http.disconnect":
        pass


class Covers:
    def __init__(self) -> None:
        self.kept: OrderedDict[str, bytes] = OrderedDict()
        self.fetches: dict[str, Fetch] = {}
        self.slots = asyncio.Semaphore(SLOTS)
        self.pool = ThreadPoolExecutor(SLOTS, "covers")

    async def get(self, image: str, receive: Callable[[], Awaitable[Any]]) -> bytes:
        """Failures are never kept, so asking again later tries again."""
        if body := self.kept.get(image):
            return body
        fetch = self.fetches.get(image)
        if not fetch:
            if len(self.fetches) >= QUEUE:
                raise busy()
            fetch = self.fetches[image] = Fetch()
            fetch.task = asyncio.create_task(self.run(image, fetch))
        fetch.waiting += 1
        left = asyncio.create_task(gone(receive))
        try:
            await asyncio.wait(
                {fetch.task, left}, timeout=WAIT, return_when=asyncio.FIRST_COMPLETED
            )
            if not fetch.task.done():
                raise busy()
            result = fetch.task.result()
        finally:
            left.cancel()
            fetch.waiting -= 1
            # A fetch under way is short and worth keeping. One that is still
            # queued leaves with the last browser that wanted it.
            if not fetch.waiting and not fetch.running:
                fetch.task.cancel()
                self.forget(image, fetch)
        if isinstance(result, HTTPException):
            raise result
        return result

    def forget(self, image: str, fetch: Fetch) -> None:
        if self.fetches.get(image) is fetch:
            del self.fetches[image]

    async def run(self, image: str, fetch: Fetch) -> bytes | HTTPException:
        """Returns a failure instead of raising it, as nobody may be left to
        hear of it."""
        try:
            async with self.slots:
                fetch.running = True
                body = await asyncio.get_running_loop().run_in_executor(
                    self.pool,
                    partial(igdb.http, igdb.COVER.format(image), limit=LIMIT),
                )
        except igdb.Missing:
            return HTTPException(404, "Unknown cover")
        except igdb.Failed as exc:
            return HTTPException(502, str(exc))
        finally:
            self.forget(image, fetch)
        if not valid_png(body):
            return HTTPException(404, "Unknown cover")
        self.kept[image] = body
        while len(self.kept) > KEPT:
            self.kept.popitem(last=False)
        return body

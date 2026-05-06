"""
Task queue abstraction.

`TaskQueue` is the interface workers and producers depend on. The default
implementation (`InMemoryTaskQueue`) wraps `asyncio.Queue` so the project
runs out of the box without external dependencies.

Swapping to Redis (e.g. arq, taskiq, RQ) becomes a matter of providing
another `TaskQueue` implementation - no other module needs to change.
"""

from __future__ import annotations

import abc
import asyncio
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from uuid import uuid4


@dataclass
class ScrapeTask:
    """Single unit of work for the scraping worker."""

    target_date: date | None = None
    section: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid4().hex)


class TaskQueue(abc.ABC):
    """Minimal interface, intentionally similar to asyncio.Queue."""

    @abc.abstractmethod
    async def put(self, task: ScrapeTask) -> None: ...

    @abc.abstractmethod
    async def get(self) -> ScrapeTask: ...

    @abc.abstractmethod
    def task_done(self) -> None: ...

    @abc.abstractmethod
    async def join(self) -> None: ...

    @abc.abstractmethod
    def qsize(self) -> int: ...


class InMemoryTaskQueue(TaskQueue):
    """`asyncio.Queue`-backed implementation. Single-process only."""

    def __init__(self, maxsize: int = 0) -> None:
        self._queue: asyncio.Queue[ScrapeTask] = asyncio.Queue(maxsize=maxsize)

    async def put(self, task: ScrapeTask) -> None:
        await self._queue.put(task)

    async def get(self) -> ScrapeTask:
        return await self._queue.get()

    def task_done(self) -> None:
        self._queue.task_done()

    async def join(self) -> None:
        await self._queue.join()

    def qsize(self) -> int:
        return self._queue.qsize()

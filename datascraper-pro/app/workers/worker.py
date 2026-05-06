"""
Async scraping worker.

Two cooperating coroutines:

* `_scheduler_loop` — periodically enqueues a fresh `ScrapeTask` (today's
  date, default section). Acts as a poor-man's cron.
* `_consumer_loop` — `N` workers pull tasks off the queue and execute the
  `ScrapingPipeline`. Failed jobs are logged but never crash the worker.

Run standalone with `python -m app.workers.worker`. In Docker, this is the
entrypoint of the `worker` service.
"""

from __future__ import annotations

import asyncio
import signal
from datetime import date

from app.core.config import settings
from app.core.logging import configure_logging, get_logger
from app.db.database import dispose_engine, init_db
from app.services.pipeline import ScrapingPipeline
from app.workers.queue import InMemoryTaskQueue, ScrapeTask, TaskQueue

logger = get_logger(__name__)


class ScrapingWorker:
    """Owns the queue + scheduler + consumer pool lifecycle."""

    def __init__(
        self,
        *,
        queue: TaskQueue | None = None,
        pipeline: ScrapingPipeline | None = None,
        concurrency: int | None = None,
        interval_seconds: int | None = None,
    ) -> None:
        self._queue: TaskQueue = queue or InMemoryTaskQueue()
        self._pipeline: ScrapingPipeline = pipeline or ScrapingPipeline()
        self._concurrency = concurrency or settings.worker_concurrency
        self._interval = interval_seconds or settings.worker_interval_seconds
        self._stop_event = asyncio.Event()

    async def enqueue(
        self,
        *,
        target_date: date | None = None,
        section: str | None = None,
    ) -> ScrapeTask:
        task = ScrapeTask(target_date=target_date, section=section)
        await self._queue.put(task)
        logger.info(
            "worker.enqueue",
            task_id=task.id,
            target_date=(task.target_date.isoformat() if task.target_date else None),
            section=task.section,
            queue_size=self._queue.qsize(),
        )
        return task

    def request_stop(self) -> None:
        if not self._stop_event.is_set():
            logger.info("worker.stop.requested")
            self._stop_event.set()

    async def run(self) -> None:
        logger.info(
            "worker.start",
            concurrency=self._concurrency,
            interval_seconds=self._interval,
        )
        scheduler = asyncio.create_task(self._scheduler_loop(), name="scheduler")
        consumers = [
            asyncio.create_task(self._consumer_loop(i), name=f"consumer-{i}")
            for i in range(self._concurrency)
        ]

        await self._stop_event.wait()
        logger.info("worker.stopping")

        scheduler.cancel()
        for c in consumers:
            c.cancel()

        await asyncio.gather(scheduler, *consumers, return_exceptions=True)
        logger.info("worker.stopped")

    # --------------------------------------------------------------- loops

    async def _scheduler_loop(self) -> None:
        try:
            # Enqueue immediately on startup, then once per interval.
            while not self._stop_event.is_set():
                await self.enqueue()
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(), timeout=self._interval
                    )
                except asyncio.TimeoutError:
                    continue
        except asyncio.CancelledError:
            return

    async def _consumer_loop(self, idx: int) -> None:
        log = logger.bind(consumer=idx)
        log.info("worker.consumer.start")
        try:
            while True:
                task = await self._queue.get()
                try:
                    log.info(
                        "worker.task.start",
                        task_id=task.id,
                        target_date=(
                            task.target_date.isoformat() if task.target_date else None
                        ),
                        section=task.section,
                    )
                    result = await self._pipeline.run(
                        target_date=task.target_date, section=task.section
                    )
                    log.info(
                        "worker.task.success",
                        task_id=task.id,
                        **result.as_dict(),
                    )
                except Exception:  # noqa: BLE001 - never let one task kill the worker
                    log.exception("worker.task.error", task_id=task.id)
                finally:
                    self._queue.task_done()
        except asyncio.CancelledError:
            log.info("worker.consumer.stopped")
            return


# ---------------------------------------------------------------- entrypoint


def _install_signal_handlers(worker: ScrapingWorker, loop: asyncio.AbstractEventLoop) -> None:
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:  # Windows lacks SIGTERM
            continue
        try:
            loop.add_signal_handler(sig, worker.request_stop)
        except NotImplementedError:
            # Signal handlers aren't available on Windows event loops.
            pass


async def _main() -> None:
    configure_logging()
    await init_db()
    worker = ScrapingWorker()
    loop = asyncio.get_running_loop()
    _install_signal_handlers(worker, loop)
    try:
        await worker.run()
    finally:
        await dispose_engine()


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()

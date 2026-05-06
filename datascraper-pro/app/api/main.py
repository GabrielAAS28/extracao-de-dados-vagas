"""
FastAPI application.

Endpoints
---------
* GET  /health                — liveness/readiness probe.
* GET  /data                  — list stored publications (paginated, filterable).
* POST /scrape                — enqueue a manual scrape job (handy for demos
                                and a clear extension point for Redis tasks).

The HTTP service also runs an embedded `ScrapingWorker` so a single
`docker-compose up` produces both API + worker. In a real deployment the
worker would typically be a separate process/container.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import date

from fastapi import Depends, FastAPI, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    HealthOut,
    PaginatedPublications,
    PublicationOut,
    TriggerScrapeIn,
    TriggerScrapeOut,
)
from app.core.config import settings
from app.core.logging import configure_logging, get_logger
from app.db.database import dispose_engine, get_db_session, init_db
from app.db.models import Publication
from app.workers.worker import ScrapingWorker

logger = get_logger(__name__)


@asynccontextmanager
async def _lifespan(app: FastAPI):
    """Initialize DB and start the embedded worker on startup."""
    configure_logging()
    logger.info("api.startup", env=settings.app_env)

    await init_db()

    worker = ScrapingWorker()
    app.state.worker = worker
    app.state.worker_task = asyncio.create_task(worker.run(), name="embedded-worker")

    try:
        yield
    finally:
        logger.info("api.shutdown")
        worker.request_stop()
        try:
            await asyncio.wait_for(app.state.worker_task, timeout=10)
        except asyncio.TimeoutError:
            app.state.worker_task.cancel()
        await dispose_engine()


def create_app() -> FastAPI:
    app = FastAPI(
        title="DataScraper Pro",
        description=(
            "Async scraping pipeline for the Brazilian Diário Oficial da União. "
            "Built with FastAPI + aiohttp + SQLAlchemy."
        ),
        version="1.0.0",
        lifespan=_lifespan,
    )

    # ---------------------------------------------------------------- routes

    @app.get("/health", response_model=HealthOut, tags=["meta"])
    async def health() -> HealthOut:
        return HealthOut(status="ok", app=settings.app_name, env=settings.app_env)

    @app.get("/data", response_model=PaginatedPublications, tags=["data"])
    async def list_data(
        limit: int = Query(50, ge=1, le=500),
        offset: int = Query(0, ge=0),
        section: str | None = Query(None, max_length=16),
        date_from: date | None = Query(None, alias="from"),
        date_to: date | None = Query(None, alias="to"),
        session: AsyncSession = Depends(get_db_session),
    ) -> PaginatedPublications:
        """Return stored publications with pagination and basic filters."""
        filters = []
        if section:
            filters.append(Publication.section == section)
        if date_from:
            filters.append(Publication.date >= date_from)
        if date_to:
            filters.append(Publication.date <= date_to)

        count_stmt = select(func.count()).select_from(Publication)
        if filters:
            count_stmt = count_stmt.where(*filters)
        total_result = await session.execute(count_stmt)
        total = int(total_result.scalar_one())

        items_stmt = (
            select(Publication)
            .order_by(Publication.date.desc(), Publication.id.desc())
            .limit(limit)
            .offset(offset)
        )
        if filters:
            items_stmt = items_stmt.where(*filters)
        rows = await session.execute(items_stmt)

        items = [PublicationOut.model_validate(row) for row in rows.scalars().all()]
        return PaginatedPublications(
            items=items, total=total, limit=limit, offset=offset
        )

    @app.post(
        "/scrape",
        response_model=TriggerScrapeOut,
        status_code=status.HTTP_202_ACCEPTED,
        tags=["jobs"],
    )
    async def trigger_scrape(payload: TriggerScrapeIn) -> TriggerScrapeOut:
        """Manually enqueue a scrape job onto the embedded worker."""
        worker: ScrapingWorker | None = getattr(app.state, "worker", None)
        if worker is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Worker is not initialized",
            )
        task = await worker.enqueue(
            target_date=payload.target_date, section=payload.section
        )
        return TriggerScrapeOut(
            task_id=task.id,
            queued=True,
            target_date=task.target_date,
            section=task.section,
        )

    return app


app = create_app()

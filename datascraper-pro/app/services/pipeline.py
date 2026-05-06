"""
Scraping pipeline service.

Coordinates a single scraping job:
    scraper.scrape() -> dedup -> persist

Designed to be the single integration point used by both the API (manual
triggers) and the worker (scheduled runs). Keeps the scraper and the DB
unaware of each other (clean architecture).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.database import session_scope
from app.db.models import Publication
from app.scrapers.base_scraper import BaseScraper, ScrapedItem
from app.scrapers.diario_oficial_scraper import DiarioOficialScraper

logger = get_logger(__name__)


@dataclass
class PipelineResult:
    """Outcome of a single pipeline run."""

    fetched: int
    inserted: int
    duplicates: int
    invalid: int

    def as_dict(self) -> dict[str, int]:
        return {
            "fetched": self.fetched,
            "inserted": self.inserted,
            "duplicates": self.duplicates,
            "invalid": self.invalid,
        }


class ScrapingPipeline:
    """High-level orchestration of a scraping job."""

    def __init__(self, scraper: BaseScraper | None = None) -> None:
        self._scraper = scraper

    async def run(
        self,
        *,
        target_date: date | None = None,
        section: str | None = None,
    ) -> PipelineResult:
        """Execute the pipeline. Returns aggregate counters."""
        log = logger.bind(
            target_date=(target_date.isoformat() if target_date else None),
            section=section,
        )
        log.info("pipeline.run.start")

        scraper = self._scraper or DiarioOficialScraper()
        async with scraper:
            items = await scraper.scrape(target_date=target_date, section=section)

        valid_items, invalid = self._filter_valid(items)

        async with session_scope() as session:
            inserted, duplicates = await self._persist(session, valid_items)

        result = PipelineResult(
            fetched=len(items),
            inserted=inserted,
            duplicates=duplicates,
            invalid=invalid,
        )
        log.info("pipeline.run.complete", **result.as_dict())
        return result

    # --------------------------------------------------------------- helpers

    @staticmethod
    def _filter_valid(items: Iterable[ScrapedItem]) -> tuple[list[ScrapedItem], int]:
        valid: list[ScrapedItem] = []
        invalid = 0
        for item in items:
            if item.is_valid():
                valid.append(item)
            else:
                invalid += 1
                logger.debug("pipeline.invalid_item", title=item.title, link=item.link)
        return valid, invalid

    @staticmethod
    async def _persist(
        session: AsyncSession, items: list[ScrapedItem]
    ) -> tuple[int, int]:
        """Insert items, skipping duplicates by `link`. Returns (inserted, dup)."""
        if not items:
            return 0, 0

        # 1. Pre-check: load existing links in one round-trip.
        candidate_links = [it.link for it in items]
        existing_query = select(Publication.link).where(
            Publication.link.in_(candidate_links)
        )
        existing_rows = await session.execute(existing_query)
        existing: set[str] = {row[0] for row in existing_rows.all()}

        new_items = [it for it in items if it.link not in existing]
        duplicates = len(items) - len(new_items)
        if not new_items:
            return 0, duplicates

        # 2. Insert with ON CONFLICT DO NOTHING (defense-in-depth deduplication).
        rows = [
            {
                "title": it.title,
                "link": it.link,
                "date": it.date,
                "section": it.section,
                "source": it.source,
            }
            for it in new_items
        ]
        stmt = pg_insert(Publication).values(rows).on_conflict_do_nothing(
            index_elements=[Publication.link]
        )
        try:
            result = await session.execute(stmt)
        except IntegrityError:
            # Should be impossible thanks to ON CONFLICT, but keep a safety net.
            logger.exception("pipeline.persist.integrity_error")
            await session.rollback()
            return 0, duplicates + len(new_items)

        inserted = result.rowcount or 0
        # Anything dropped by ON CONFLICT is also a duplicate.
        duplicates += len(new_items) - inserted
        return inserted, duplicates

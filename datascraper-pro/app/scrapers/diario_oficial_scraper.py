"""
Scraper for the Brazilian Diário Oficial da União (in.gov.br).

Strategy
--------
The leitura-jornal page lists publications inside <a> tags that point to
`/web/dou/-/<slug>` (the article URL). On in.gov.br each result block
typically renders as:

    <h5 class="title-marker">...section badge...</h5>
    <a href="/en/web/dou/-/...slug" class="title">Título da publicação</a>
    <p class="abstract">...</p>
    <p class="date">Publicado em: 01/01/2024</p>

Because the page can be SSR or hydrated client-side, we use multiple
selector heuristics so the scraper is resilient to small HTML changes:
1. Anchors whose href contains `/web/dou/-/` (the canonical article path).
2. Elements with class `resultado` or `result-row` (block-level wrappers).
3. Generic <article> tags as final fallback.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from app.core.config import settings
from app.core.logging import get_logger
from app.scrapers.base_scraper import (
    BaseScraper,
    ScrapedItem,
    ScraperParseError,
)

logger = get_logger(__name__)


_DATE_RE = re.compile(r"(\d{2})/(\d{2})/(\d{4})")
_ISO_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_ARTICLE_PATH_RE = re.compile(r"/web/dou/-/")


class DiarioOficialScraper(BaseScraper):
    """Scraper for https://www.in.gov.br/leiturajornal."""

    name = "diario_oficial"

    def build_url(self) -> str:
        base = settings.scraper_base_url.rstrip("/")
        path = settings.scraper_target_path
        if not path.startswith("/"):
            path = "/" + path
        return f"{base}{path}"

    async def scrape(
        self,
        *,
        target_date: date | None = None,
        section: str | None = None,
        **_: Any,
    ) -> list[ScrapedItem]:
        """Fetch the listing page for `target_date` / `section` and parse it."""
        target_date = target_date or date.today()
        section = section or settings.scraper_default_section

        params = {
            "data": target_date.isoformat(),
            "secao": section,
        }
        url = self.build_url()

        logger.info(
            "scraper.diario.start",
            url=url,
            target_date=target_date.isoformat(),
            section=section,
        )

        html = await self.fetch(url, params=params)
        items = self.parse(html, target_date=target_date, section=section)

        logger.info(
            "scraper.diario.complete",
            target_date=target_date.isoformat(),
            section=section,
            items_found=len(items),
        )
        return items

    # ------------------------------------------------------------------ parse

    def parse(
        self,
        html: str,
        *,
        target_date: date | None = None,
        section: str | None = None,
        **_: Any,
    ) -> list[ScrapedItem]:
        """Parse the listing HTML and return ScrapedItem instances."""
        if not html or not html.strip():
            raise ScraperParseError("Empty HTML payload")

        soup = BeautifulSoup(html, "lxml")
        target_date = target_date or date.today()
        section = section or settings.scraper_default_section

        items: list[ScrapedItem] = []
        seen_links: set[str] = set()

        # Strategy 1: anchors pointing to article path.
        for anchor in soup.find_all("a", href=_ARTICLE_PATH_RE):
            item = self._build_from_anchor(
                anchor, target_date=target_date, section=section
            )
            if item and item.link not in seen_links:
                seen_links.add(item.link)
                items.append(item)

        # Strategy 2: block-level wrappers (resilience to layout changes).
        if not items:
            blocks = soup.select(
                "div.resultado, div.result-row, article, li.resultado-item"
            )
            for block in blocks:
                item = self._build_from_block(
                    block, target_date=target_date, section=section
                )
                if item and item.link not in seen_links:
                    seen_links.add(item.link)
                    items.append(item)

        if not items:
            logger.warning(
                "scraper.diario.no_items",
                target_date=target_date.isoformat(),
                section=section,
            )

        return items

    # ------------------------------------------------------------- internal

    def _build_from_anchor(
        self,
        anchor: Tag,
        *,
        target_date: date,
        section: str,
    ) -> ScrapedItem | None:
        href = (anchor.get("href") or "").strip()
        if not href:
            return None

        link = self._absolute(href)
        title = self._extract_title(anchor)
        if not title:
            return None

        # Try to find a date hint near the anchor (parent siblings / parent text).
        parsed_date = self._extract_date_near(anchor) or target_date

        return ScrapedItem(
            title=title,
            link=link,
            date=parsed_date,
            section=section,
            source=self.name,
        )

    def _build_from_block(
        self,
        block: Tag,
        *,
        target_date: date,
        section: str,
    ) -> ScrapedItem | None:
        anchor = block.find("a", href=True)
        if anchor is None:
            return None
        href = (anchor.get("href") or "").strip()
        if not href:
            return None

        link = self._absolute(href)
        title = (
            self._extract_title(anchor)
            or self._first_text(block.select_one(".title, h2, h3, h4, h5"))
        )
        if not title:
            return None

        parsed_date = self._extract_date_near(block) or target_date

        return ScrapedItem(
            title=title,
            link=link,
            date=parsed_date,
            section=section,
            source=self.name,
        )

    def _absolute(self, href: str) -> str:
        if href.startswith("http://") or href.startswith("https://"):
            return href
        return urljoin(settings.scraper_base_url.rstrip("/") + "/", href.lstrip("/"))

    @staticmethod
    def _extract_title(anchor: Tag) -> str:
        # Prefer aria-label / title attributes when explicit.
        for attr in ("aria-label", "title"):
            value = anchor.get(attr)
            if value:
                cleaned = value.strip()
                if cleaned:
                    return cleaned

        text = anchor.get_text(" ", strip=True)
        return text or ""

    @staticmethod
    def _first_text(node: Tag | None) -> str:
        if node is None:
            return ""
        return node.get_text(" ", strip=True)

    @classmethod
    def _extract_date_near(cls, node: Tag) -> date | None:
        # Walk up to two parents to find a date string.
        candidates: list[str] = []
        current: Tag | None = node
        for _ in range(3):
            if current is None:
                break
            text = current.get_text(" ", strip=True)
            if text:
                candidates.append(text)
            current = current.parent

        for text in candidates:
            parsed = cls._parse_date(text)
            if parsed is not None:
                return parsed
        return None

    @staticmethod
    def _parse_date(text: str) -> date | None:
        match = _DATE_RE.search(text)
        if match:
            day, month, year = (int(part) for part in match.groups())
            try:
                return date(year, month, day)
            except ValueError:
                return None

        match = _ISO_DATE_RE.search(text)
        if match:
            year, month, day = (int(part) for part in match.groups())
            try:
                return date(year, month, day)
            except ValueError:
                return None

        return None

    @staticmethod
    def _normalize_url(link: str) -> str:
        """Return a canonical version of a URL for deduplication purposes."""
        parsed = urlparse(link)
        scheme = parsed.scheme or "https"
        netloc = parsed.netloc.lower()
        path = parsed.path.rstrip("/")
        if parsed.query:
            return f"{scheme}://{netloc}{path}?{parsed.query}"
        return f"{scheme}://{netloc}{path}"

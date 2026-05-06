"""
Abstract async scraper base class.

Provides:
* aiohttp session lifecycle (context manager friendly)
* Custom User-Agent and timeout handling
* Retry with exponential backoff via tenacity
* Structured logging hooks
* Hookable parse() method that subclasses must implement.

Subclasses define `name`, `parse()` and (optionally) override `build_url()`.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import aiohttp
from tenacity import (
    AsyncRetrying,
    RetryError,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


# Network-level errors worth retrying. HTTP 4xx/5xx errors are checked
# explicitly inside `_fetch` and re-raised as `ScraperFetchError`.
_RETRYABLE_EXC = (
    aiohttp.ClientConnectionError,
    aiohttp.ServerTimeoutError,
    aiohttp.ClientPayloadError,
    TimeoutError,
)


class ScraperFetchError(RuntimeError):
    """Raised when a scrape request cannot be completed after all retries."""


class ScraperParseError(RuntimeError):
    """Raised when the page HTML cannot be parsed into items."""


@dataclass
class ScrapedItem:
    """Normalized item produced by any scraper.

    Subclasses can attach extra fields via `extra` to remain forward-compatible
    without changing the model immediately.
    """

    title: str
    link: str
    date: date
    section: str | None = None
    source: str = "unknown"
    extra: dict[str, Any] = field(default_factory=dict)

    def is_valid(self) -> bool:
        return bool(self.title and self.link and self.date)


class BaseScraper(abc.ABC):
    """Abstract base for all async scrapers."""

    #: Human readable identifier, used as `source` in DB rows.
    name: str = "base"

    def __init__(
        self,
        *,
        session: aiohttp.ClientSession | None = None,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
        backoff_seconds: float | None = None,
        user_agent: str | None = None,
    ) -> None:
        self._external_session = session is not None
        self._session = session
        self._timeout = aiohttp.ClientTimeout(
            total=timeout_seconds or settings.scraper_timeout_seconds
        )
        self._max_retries = max_retries or settings.scraper_max_retries
        self._backoff_seconds = backoff_seconds or settings.scraper_backoff_seconds
        self._user_agent = user_agent or settings.scraper_user_agent

    # ------------------------------------------------------------------ public

    async def __aenter__(self) -> BaseScraper:
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=self._timeout,
                headers=self._default_headers(),
            )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._session is not None and not self._external_session:
            await self._session.close()
            self._session = None

    @abc.abstractmethod
    async def scrape(self, **kwargs: Any) -> list[ScrapedItem]:
        """Run a complete scrape and return parsed items."""

    @abc.abstractmethod
    def parse(self, html: str, **kwargs: Any) -> list[ScrapedItem]:
        """Parse raw HTML into a list of items."""

    # ----------------------------------------------------------------- helpers

    def _default_headers(self) -> dict[str, str]:
        return {
            "User-Agent": self._user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
        }

    async def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=self._timeout,
                headers=self._default_headers(),
            )
        return self._session

    async def fetch(self, url: str, *, params: dict[str, Any] | None = None) -> str:
        """Fetch `url` returning the response text. Retries transient errors."""
        log = logger.bind(scraper=self.name, url=url, params=params)
        try:
            async for attempt in AsyncRetrying(
                reraise=True,
                stop=stop_after_attempt(self._max_retries),
                wait=wait_exponential(
                    multiplier=self._backoff_seconds, min=self._backoff_seconds, max=30
                ),
                retry=retry_if_exception_type(_RETRYABLE_EXC + (ScraperFetchError,)),
            ):
                with attempt:
                    log.info("scraper.fetch.attempt", attempt=attempt.retry_state.attempt_number)
                    return await self._fetch(url, params=params)
        except RetryError as exc:  # pragma: no cover - defensive
            log.error("scraper.fetch.retries_exhausted", error=str(exc))
            raise ScraperFetchError(f"Failed to fetch {url} after retries") from exc
        # The "for...with attempt" pattern returns inside the try, so this is
        # unreachable in practice. mypy/typers, however, want a fallback.
        raise ScraperFetchError(f"Failed to fetch {url}")  # pragma: no cover

    async def _fetch(self, url: str, *, params: dict[str, Any] | None = None) -> str:
        session = await self._ensure_session()
        async with session.get(url, params=params, allow_redirects=True) as response:
            if response.status >= 500:
                raise ScraperFetchError(
                    f"Server error {response.status} for {response.url}"
                )
            if response.status >= 400:
                # 4xx is generally not retryable — fail fast.
                raise ScraperFetchError(
                    f"Client error {response.status} for {response.url}"
                )
            return await response.text()

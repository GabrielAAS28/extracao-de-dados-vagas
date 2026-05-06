"""Unit tests for the Diário Oficial scraper parser."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.scrapers.base_scraper import ScraperParseError
from app.scrapers.diario_oficial_scraper import DiarioOficialScraper


FIXTURE = Path(__file__).parent / "fixtures" / "sample_listing.html"


@pytest.fixture(scope="module")
def html_payload() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def test_parse_extracts_expected_items(html_payload: str) -> None:
    scraper = DiarioOficialScraper()
    items = scraper.parse(
        html_payload, target_date=date(2024, 1, 1), section="do1"
    )

    assert len(items) == 3, f"expected 3 publications, got {len(items)}"

    titles = [item.title for item in items]
    assert "PORTARIA CONJUNTA Nº 1, DE 1 DE JANEIRO DE 2024" in titles
    assert "DECRETO Nº 11.999, DE 1 DE JANEIRO DE 2024" in titles
    assert "INSTRUÇÃO NORMATIVA Nº 7" in titles


def test_parse_normalizes_links_to_absolute(html_payload: str) -> None:
    scraper = DiarioOficialScraper()
    items = scraper.parse(
        html_payload, target_date=date(2024, 1, 1), section="do1"
    )

    for item in items:
        assert item.link.startswith("https://www.in.gov.br/web/dou/-/"), item.link


def test_parse_extracts_dates_from_block(html_payload: str) -> None:
    scraper = DiarioOficialScraper()
    items = scraper.parse(
        html_payload, target_date=date(2024, 6, 30), section="do1"
    )

    # Even though we passed a different fallback `target_date`, the page
    # itself contains 01/01/2024, which should win.
    assert all(item.date == date(2024, 1, 1) for item in items)


def test_parse_assigns_section_metadata(html_payload: str) -> None:
    scraper = DiarioOficialScraper()
    items = scraper.parse(
        html_payload, target_date=date(2024, 1, 1), section="do1"
    )

    assert all(item.section == "do1" for item in items)
    assert all(item.source == "diario_oficial" for item in items)


def test_parse_dedupes_repeated_links() -> None:
    html = """
    <html><body>
      <a href="/web/dou/-/abc">Title A</a>
      <a href="/web/dou/-/abc">Title A duplicate</a>
      <a href="/web/dou/-/def">Title B</a>
    </body></html>
    """
    scraper = DiarioOficialScraper()
    items = scraper.parse(html, target_date=date(2024, 1, 1), section="do1")
    assert len(items) == 2


def test_parse_raises_on_empty_payload() -> None:
    scraper = DiarioOficialScraper()
    with pytest.raises(ScraperParseError):
        scraper.parse("", target_date=date(2024, 1, 1), section="do1")


def test_parse_returns_empty_when_no_matches() -> None:
    html = "<html><body><p>nothing here</p></body></html>"
    scraper = DiarioOficialScraper()
    items = scraper.parse(html, target_date=date(2024, 1, 1), section="do1")
    assert items == []


def test_items_validation_helper() -> None:
    scraper = DiarioOficialScraper()
    items = scraper.parse(
        FIXTURE.read_text(encoding="utf-8"),
        target_date=date(2024, 1, 1),
        section="do1",
    )
    assert all(item.is_valid() for item in items)

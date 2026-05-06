"""Pydantic schemas exposed by the HTTP API."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class PublicationOut(BaseModel):
    """Single publication entry returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    link: str
    date: date
    section: str | None
    source: str
    created_at: datetime


class PaginatedPublications(BaseModel):
    """Page of publications."""

    items: list[PublicationOut]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1)
    offset: int = Field(..., ge=0)


class TriggerScrapeIn(BaseModel):
    """Body of POST /scrape — all fields optional."""

    target_date: date | None = None
    section: str | None = None


class TriggerScrapeOut(BaseModel):
    """Response after enqueuing a manual scrape job."""

    task_id: str
    queued: bool = True
    target_date: date | None
    section: str | None


class HealthOut(BaseModel):
    status: str
    app: str
    env: str

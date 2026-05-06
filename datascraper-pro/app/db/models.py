"""
SQLAlchemy ORM models.

The `Publication` model represents a single article extracted from the
Diário Oficial da União. Links are unique to enforce deduplication at
the database level (defense-in-depth alongside the worker's pre-check).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Index, Integer, String, Text, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base for all ORM models."""


class Publication(Base):
    """A single Diário Oficial publication entry."""

    __tablename__ = "publications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    title: Mapped[str] = mapped_column(Text, nullable=False)
    link: Mapped[str] = mapped_column(String(2048), nullable=False, unique=True, index=True)
    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)

    # Bookkeeping
    section: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="diario_oficial")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("ix_publications_date_section", "date", "section"),
    )

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return (
            f"<Publication id={self.id} date={self.date} "
            f"section={self.section} title={self.title[:40]!r}>"
        )

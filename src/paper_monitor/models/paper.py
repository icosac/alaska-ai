"""Provider-independent paper data model.

Design decision: plain ``@dataclass`` objects (frozen) instead of Pydantic.
The framework has no requirement for schema coercion or serialization of
the domain model at this stage, and dataclasses keep the runtime
dependency footprint at stdlib + ``arxiv`` + ``PyYAML``. Validation is
explicit in ``__post_init__``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def now_utc() -> datetime:
    """Return the current time as a timezone-aware UTC datetime.

    Returns
    -------
    datetime
        Current time in UTC.
    """
    return datetime.now(timezone.utc)


def require_aware(name: str, value: datetime) -> None:
    """Check that a datetime carries timezone information.

    Parameters
    ----------
    name : str
        Field name used in the error message.
    value : datetime
        Datetime to check.

    Raises
    ------
    ValueError
        If ``value`` is naive.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware, got {value!r}")


def to_utc(value: datetime) -> datetime:
    """Convert a datetime to UTC.

    Parameters
    ----------
    value : datetime
        Datetime to convert. Naive values are assumed to already be UTC.

    Returns
    -------
    datetime
        Timezone-aware datetime in UTC.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class Paper:
    """A scientific paper, normalized away from any specific provider.

    Attributes
    ----------
    provider : str
        Identifier of the provider the paper came from, e.g. ``"arxiv"``.
    source_id : str
        Canonical, version-stripped identifier within the provider.
    title : str
        Paper title.
    submitted_at : datetime
        Original submission/publication date.
    updated_at : datetime
        Last revision date.
    retrieved_at : datetime
        When this framework fetched the metadata.
    url : str
        Landing page of the paper.
    abstract : str
        Paper abstract, empty when unavailable.
    authors : tuple of str
        Author names in publication order.
    primary_category : str or None
        Main subject category.
    categories : tuple of str
        All subject categories, including cross-listings.
    source_version : int or None
        Revision number within the provider, if it has one.
    pdf_url : str or None
        Link to the PDF.
    doi : str or None
        Digital Object Identifier.
    journal_ref : str or None
        Journal reference.
    extra : dict of str to Any
        Provider-specific metadata kept out of the common model.
    id : str
        Internal identifier, a random UUID by default.
    """

    provider: str
    source_id: str
    title: str
    submitted_at: datetime
    updated_at: datetime
    retrieved_at: datetime
    url: str
    abstract: str = ""
    authors: tuple[str, ...] = ()
    primary_category: str | None = None
    categories: tuple[str, ...] = ()
    source_version: int | None = None
    pdf_url: str | None = None
    doi: str | None = None
    journal_ref: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __post_init__(self) -> None:
        """Validate required fields and timestamps.

        Raises
        ------
        ValueError
            If ``provider``, ``source_id`` or ``title`` is blank, a timestamp
            is naive, or ``submitted_at`` is after ``updated_at``.
        """
        if not self.provider.strip():
            raise ValueError("provider must be non-empty")
        if not self.source_id.strip():
            raise ValueError("source_id must be non-empty")
        if not self.title.strip():
            raise ValueError("title must be non-empty")
        for name in ("submitted_at", "updated_at", "retrieved_at"):
            require_aware(name, getattr(self, name))
        if self.submitted_at > self.updated_at:
            raise ValueError("submitted_at must not be after updated_at")


@dataclass(frozen=True)
class RetrievalRequest:
    """A provider-agnostic retrieval window.

    Attributes
    ----------
    start : datetime
        Inclusive lower bound.
    end : datetime
        Exclusive upper bound: papers with a timestamp ``>= end`` are out
        of range.
    limit : int or None
        Maximum number of papers to retrieve, or None for no limit.
    provider_filters : dict of str to Any
        Provider-specific options (e.g. ``{"categories": ["cs.RO"]}``), so
        the common request does not grow provider-specific fields.
    """

    start: datetime
    end: datetime
    limit: int | None = None
    provider_filters: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate the window and the limit.

        Raises
        ------
        ValueError
            If a bound is naive, ``start`` is not before ``end``, or ``limit``
            is not positive.
        """
        require_aware("start", self.start)
        require_aware("end", self.end)
        if self.start >= self.end:
            raise ValueError(f"start ({self.start}) must be before end ({self.end})")
        if self.limit is not None and self.limit <= 0:
            raise ValueError(f"limit must be positive, got {self.limit}")

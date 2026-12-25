"""Persistence interface.

Deduplication key is ``(provider, source_id)`` where ``source_id`` is
the canonical, version-stripped identifier (for arXiv: ``2601.12345``
regardless of ``v2``/``v3``). Cross-provider deduplication by DOI is a
future extension and is intentionally not handled here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol, runtime_checkable

from paper_monitor.models.paper import Paper


class UpsertOutcome(Enum):
    """Effect of storing a paper."""

    INSERTED = "inserted"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


@dataclass(frozen=True)
class IngestionRunRecord:
    """Persistent record of one ingestion run.

    Attributes
    ----------
    id : str
        Unique run identifier.
    provider : str
        Provider identifier.
    started_at : datetime
        When the run started.
    finished_at : datetime
        When the run finished.
    status : str
        ``"success"``, ``"partial"`` or ``"failed"``.
    retrieved : int
        Papers yielded by the provider.
    inserted : int
        Papers stored for the first time.
    updated : int
        Stored papers whose metadata changed.
    unchanged : int
        Papers already stored with the same or a newer revision.
    failed : int
        Papers that could not be stored.
    window_start : datetime
        Inclusive start of the retrieval window.
    window_end : datetime
        Exclusive end of the retrieval window.
    error : str or None
        Retrieval error message, if any.
    """

    id: str
    provider: str
    started_at: datetime
    finished_at: datetime
    status: str  # "success" | "partial" | "failed"
    retrieved: int
    inserted: int
    updated: int
    unchanged: int
    failed: int
    window_start: datetime
    window_end: datetime
    error: str | None = None


@runtime_checkable
class PaperStore(Protocol):
    """Minimal persistence contract for paper metadata."""

    def initialize(self) -> None:
        """Create the storage schema if it does not exist yet."""
        ...

    def tables_exist(self) -> bool:
        """Check whether the storage schema exists.

        Returns
        -------
        bool
            True when the store has been initialized.
        """
        ...

    def upsert(self, paper: Paper) -> UpsertOutcome:
        """Insert a paper or update its stored metadata.

        An older revision never overwrites a newer one.

        Parameters
        ----------
        paper : Paper
            Paper to store.

        Returns
        -------
        UpsertOutcome
            Whether the paper was inserted, updated or left unchanged.
        """
        ...

    def get_by_source(self, provider: str, source_id: str) -> Paper | None:
        """Look up a paper by its provider identifier.

        Parameters
        ----------
        provider : str
            Provider identifier.
        source_id : str
            Canonical, version-stripped identifier.

        Returns
        -------
        Paper or None
            Stored paper, or None when it is unknown.
        """
        ...

    def query_by_date_range(
        self,
        start: datetime,
        end: datetime,
        category: str | None = None,
        limit: int | None = None,
    ) -> list[Paper]:
        """Return papers submitted within a date range.

        Parameters
        ----------
        start : datetime
            Inclusive lower bound on ``submitted_at``.
        end : datetime
            Exclusive upper bound on ``submitted_at``.
        category : str or None, optional
            Only return papers in this category, cross-listings included.
        limit : int or None, optional
            Maximum number of papers.

        Returns
        -------
        list of Paper
            Matching papers, oldest submission first.
        """
        ...

    def list_recent(self, limit: int = 20, category: str | None = None) -> list[Paper]:
        """Return the most recently retrieved papers.

        Parameters
        ----------
        limit : int, default 20
            Maximum number of papers.
        category : str or None, optional
            Only return papers in this category, cross-listings included.

        Returns
        -------
        list of Paper
            Matching papers, newest retrieval first.
        """
        ...

    def count(self, category: str | None = None) -> int:
        """Count stored papers.

        Parameters
        ----------
        category : str or None, optional
            Only count papers in this category, cross-listings included.

        Returns
        -------
        int
            Number of papers.
        """
        ...

    def record_ingestion_run(self, record: IngestionRunRecord) -> None:
        """Store the record of an ingestion run.

        Parameters
        ----------
        record : IngestionRunRecord
            Run to store.
        """
        ...

    def get_latest_ingestion_run(self, provider: str | None = None) -> IngestionRunRecord | None:
        """Return the most recently started ingestion run.

        Parameters
        ----------
        provider : str or None, optional
            Only consider runs of this provider.

        Returns
        -------
        IngestionRunRecord or None
            Latest run, or None when there is none.
        """
        ...

    def get_checkpoint(self, provider: str) -> datetime | None:
        """Return the checkpoint of a provider.

        Parameters
        ----------
        provider : str
            Provider identifier.

        Returns
        -------
        datetime or None
            Checkpoint in UTC, or None when none is stored.
        """
        ...

    def set_checkpoint(self, provider: str, checkpoint_at: datetime) -> None:
        """Set the checkpoint of a provider, replacing any previous one.

        Parameters
        ----------
        provider : str
            Provider identifier.
        checkpoint_at : datetime
            New checkpoint.
        """
        ...

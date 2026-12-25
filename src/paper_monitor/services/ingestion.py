"""Ingestion service: retrieval -> normalization -> idempotent storage.

The checkpoint is advanced only after a fully successful run without
``limit`` or ``provider_filters``. A partial run leaves the checkpoint
untouched, and because storage upserts are idempotent, re-running the same
window is safe.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from paper_monitor.models.paper import RetrievalRequest, now_utc
from paper_monitor.retrieval.base import PaperProvider, ProviderError
from paper_monitor.storage.base import IngestionRunRecord, PaperStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IngestionResult:
    """Outcome of one ingestion run.

    Attributes
    ----------
    provider : str
        Provider identifier.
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
    started_at : datetime
        When the run started.
    finished_at : datetime
        When the run finished.
    dry_run : bool
        Whether the run skipped all writes.
    error : str or None
        Retrieval error message, if any.
    """

    provider: str
    status: str  # "success" | "partial" | "failed"
    retrieved: int
    inserted: int
    updated: int
    unchanged: int
    failed: int
    window_start: datetime
    window_end: datetime
    started_at: datetime
    finished_at: datetime
    dry_run: bool
    error: str | None = None

    @property
    def duration_seconds(self) -> float:
        """Run duration.

        Returns
        -------
        float
            Seconds between ``started_at`` and ``finished_at``.
        """
        return (self.finished_at - self.started_at).total_seconds()


class IngestionService:
    """Moves papers from a provider into a store.

    Parameters
    ----------
    provider : PaperProvider
        Source of papers.
    store : PaperStore
        Destination of papers, run records and checkpoints.
    clock : callable, optional
        Function returning the current time, replaceable in tests.
    """

    def __init__(
        self,
        provider: PaperProvider,
        store: PaperStore,
        clock: Callable[[], datetime] = now_utc,
    ) -> None:
        self._provider = provider
        self._store = store
        self._clock = clock

    def run(
        self,
        start: datetime,
        end: datetime,
        *,
        limit: int | None = None,
        provider_filters: dict[str, Any] | None = None,
        dry_run: bool = False,
    ) -> IngestionResult:
        """Retrieve and store all papers of a window.

        Provider and storage errors for individual papers are reported in the
        result instead of being raised. Unless ``dry_run`` is set, the run is
        recorded, and a successful run without ``limit`` or ``provider_filters``
        can advance the checkpoint

        Parameters
        ----------
        start : datetime
            Inclusive start of the retrieval window.
        end : datetime
            Exclusive end of the retrieval window.
        limit : int or None, optional
            Maximum number of papers to retrieve.
        provider_filters : dict of str to Any or None, optional
            Provider-specific options passed through to the provider.
        dry_run : bool, default False
            Retrieve without writing to the store.

        Returns
        -------
        IngestionResult
            Status, counts and timing of the run.

        Raises
        ------
        ValueError
            If the window or ``limit`` is invalid.
        """
        request = RetrievalRequest(
            start=start, end=end, limit=limit, provider_filters=provider_filters or {}
        )
        started_at = self._clock()
        monotonic_start = time.monotonic()
        counts = {"retrieved": 0, "inserted": 0, "updated": 0, "unchanged": 0, "failed": 0}
        error: str | None = None
        provider_failed = False
        logger.info(
            "%s retrieval %s: window=[%s, %s) limit=%s dry_run=%s",
            self._provider.name,
            "dry-run" if dry_run else "started",
            start.isoformat(),
            end.isoformat(),
            limit,
            dry_run,
        )
        try:
            for paper in self._provider.retrieve(request):
                counts["retrieved"] += 1
                if dry_run:
                    continue
                try:
                    outcome = self._store.upsert(paper)
                except Exception as exc:  # one bad record must not abort the run
                    counts["failed"] += 1
                    logger.exception(
                        "Failed to store %s %s: %s", paper.provider, paper.source_id, exc
                    )
                    continue
                counts[outcome.value] += 1
        except ProviderError as exc:
            provider_failed = True
            error = str(exc)
            logger.error("%s retrieval failed: %s", self._provider.name, exc)
        except Exception as exc:  # defensive: providers should raise ProviderError
            provider_failed = True
            error = f"unexpected error during retrieval: {exc}"
            logger.exception(error)

        finished_at = self._clock()
        if provider_failed:
            status = "failed" if counts["retrieved"] == 0 else "partial"
        elif counts["failed"]:
            status = "partial"
        else:
            status = "success"
        logger.info(
            "%s retrieval %s: retrieved=%d inserted=%d updated=%d unchanged=%d "
            "failed=%d duration=%.2fs",
            self._provider.name,
            status,
            counts["retrieved"],
            counts["inserted"],
            counts["updated"],
            counts["unchanged"],
            counts["failed"],
            time.monotonic() - monotonic_start,
        )
        if not dry_run:
            self._store.record_ingestion_run(
                IngestionRunRecord(
                    id=str(uuid.uuid4()),
                    provider=self._provider.name,
                    started_at=started_at,
                    finished_at=finished_at,
                    status=status,
                    window_start=start,
                    window_end=end,
                    error=error,
                    **counts,
                )
            )
            if status == "success" and limit is None and not provider_filters:
                last_checkpoint = self._store.get_checkpoint(self._provider.name)
                if last_checkpoint is None or (start <= last_checkpoint and end > last_checkpoint):
                    logger.debug(
                        "%s checkpoint advanced from %s to %s",
                        self._provider.name,
                        last_checkpoint.isoformat() if last_checkpoint else "None",
                        end,
                    )
                    self._store.set_checkpoint(self._provider.name, end)
                else:
                    logger.debug(
                        "%s checkpoint not advanced: last=%s window=[%s, %s)",
                        self._provider.name,
                        last_checkpoint.isoformat() if last_checkpoint else "None",
                        start,
                        end,
                    )

        return IngestionResult(
            provider=self._provider.name,
            status=status,
            window_start=start,
            window_end=end,
            started_at=started_at,
            finished_at=finished_at,
            dry_run=dry_run,
            error=error,
            **counts,
        )

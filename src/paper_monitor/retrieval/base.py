"""Retrieval provider interface.

Providers own external communication and metadata normalization. They
must not touch the database; persistence is the ingestion service's job.
"""

from __future__ import annotations

from typing import Iterator, Protocol, runtime_checkable

from paper_monitor.models.paper import Paper, RetrievalRequest


class ProviderError(Exception):
    """Raised when a provider cannot complete a retrieval."""


@runtime_checkable
class PaperProvider(Protocol):
    """Minimal contract every literature provider implements."""

    @property
    def name(self) -> str:
        """Stable provider identifier.

        Returns
        -------
        str
            Identifier such as ``"arxiv"``.
        """
        ...

    def retrieve(self, request: RetrievalRequest) -> Iterator[Paper]:
        """Yield normalized papers in ``[request.start, request.end)``.

        Parameters
        ----------
        request : RetrievalRequest
            Window, limit and provider-specific filters.

        Yields
        ------
        Paper
            Normalized papers.

        Raises
        ------
        ProviderError
            On unrecoverable failure. Papers already yielded stay valid, so
            callers may persist partial results and safely repeat the run
            (storage is idempotent).
        """
        ...

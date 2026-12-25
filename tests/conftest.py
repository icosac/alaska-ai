from collections.abc import Iterable, Iterator
from datetime import datetime, timezone
from typing import Any

import arxiv

from paper_monitor.models.paper import Paper, RetrievalRequest


def make_result(
    entry_id: str = "http://arxiv.org/abs/2601.12345v2",
    title: str = "A Title",
    published: datetime | None = None,
    updated: datetime | None = None,
    authors: tuple[str, ...] = ("Alice One", "Bob Two"),
    summary: str = "An abstract.",
    primary_category: str = "cs.RO",
    categories: tuple[str, ...] = ("cs.RO", "cs.AI"),
    doi: str | None = None,
    journal_ref: str | None = None,
    pdf_url: str | None = "https://arxiv.org/pdf/2601.12345v2",
) -> arxiv.Result:
    """Build an arXiv API result with sensible defaults.

    Parameters
    ----------
    entry_id : str
        Abstract URL, including the version.
    title : str
        Paper title.
    published : datetime or None, optional
        Submission date, 2026-01-02 by default.
    updated : datetime or None, optional
        Last revision date, 2026-01-05 by default.
    authors : tuple of str
        Author names.
    summary : str
        Abstract.
    primary_category : str
        Main category.
    categories : tuple of str
        All categories.
    doi : str or None, optional
        Digital Object Identifier.
    journal_ref : str or None, optional
        Journal reference.
    pdf_url : str or None
        PDF link, or None to omit it.

    Returns
    -------
    arxiv.Result
        Result as the ``arxiv`` client would return it.
    """
    links = []
    if pdf_url:
        links.append(arxiv.Result.Link(pdf_url, title="pdf"))
    return arxiv.Result(
        entry_id=entry_id,
        updated=updated or datetime(2026, 1, 5, tzinfo=timezone.utc),
        published=published or datetime(2026, 1, 2, tzinfo=timezone.utc),
        title=title,
        authors=[arxiv.Result.Author(a) for a in authors],
        summary=summary,
        primary_category=primary_category,
        categories=list(categories),
        links=links,
        doi=doi,
        journal_ref=journal_ref,
    )


def make_paper(**overrides: Any) -> Paper:
    """Build a paper with sensible defaults.

    Parameters
    ----------
    **overrides : Any
        :class:`Paper` fields to replace.

    Returns
    -------
    Paper
        Test paper.
    """
    data: dict[str, Any] = dict(
        provider="arxiv",
        source_id="2601.12345",
        source_version=2,
        title="A Title",
        abstract="An abstract.",
        authors=("Alice One", "Bob Two"),
        primary_category="cs.RO",
        categories=("cs.RO", "cs.AI"),
        submitted_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
        updated_at=datetime(2026, 1, 5, tzinfo=timezone.utc),
        retrieved_at=datetime(2026, 1, 6, tzinfo=timezone.utc),
        url="https://arxiv.org/abs/2601.12345v2",
    )
    data.update(overrides)
    return Paper(**data)


class FakeClient(arxiv.Client):
    """arXiv client returning queued result lists, one per ``results()`` call.

    Parameters
    ----------
    pages : iterable of list of arxiv.Result
        Results for each successive call.

    Attributes
    ----------
    searches : list of arxiv.Search
        Searches received so far.
    """

    def __init__(self, pages: Iterable[list[arxiv.Result]]) -> None:
        self._pages = list(pages)
        self.searches: list[arxiv.Search] = []

    def results(self, search: arxiv.Search, offset: int = 0) -> Iterator[arxiv.Result]:
        """Return the next queued result list.

        Parameters
        ----------
        search : arxiv.Search
            Search to record.
        offset : int, default 0
            Ignored; present to match the real client.

        Returns
        -------
        iterator of arxiv.Result
            Queued results, empty when the queue is exhausted.
        """
        self.searches.append(search)
        if not self._pages:
            return iter(())
        return iter(self._pages.pop(0))


class FakeProvider:
    """Provider returning fixed papers or raising a fixed error.

    Parameters
    ----------
    papers : iterable of Paper or None, optional
        Papers returned by every call.
    error : Exception or None, optional
        Error raised by every call.

    Attributes
    ----------
    requests : list of RetrievalRequest
        Requests received so far.
    """

    def __init__(
        self, papers: Iterable[Paper] | None = None, error: Exception | None = None
    ) -> None:
        self._papers = list(papers or [])
        self._error = error
        self.requests: list[RetrievalRequest] = []

    @property
    def name(self) -> str:
        """Stable provider identifier.

        Returns
        -------
        str
            Always ``"arxiv"``.
        """
        return "arxiv"

    def retrieve(self, request: RetrievalRequest) -> Iterator[Paper]:
        """Return the configured papers.

        Parameters
        ----------
        request : RetrievalRequest
            Request to record.

        Returns
        -------
        iterator of Paper
            Configured papers.

        Raises
        ------
        Exception
            The configured error, if any.
        """
        self.requests.append(request)
        if self._error is not None:
            raise self._error
        return iter(self._papers)


def utc(*args: int) -> datetime:
    """Build a UTC datetime.

    Parameters
    ----------
    *args : int
        Positional arguments of :class:`datetime.datetime`.

    Returns
    -------
    datetime
        Timezone-aware datetime.
    """
    return datetime(*args, tzinfo=timezone.utc)

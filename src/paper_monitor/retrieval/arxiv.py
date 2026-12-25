"""arXiv retrieval provider, built on the ``arxiv`` package.

Behaviour notes:

* The window applies to ``submittedDate`` *or* ``lastUpdatedDate`` so
  revisions of older papers are captured incrementally, not only first
  submissions. Storage deduplicates by canonical id and keeps the
  highest version seen.
* Long ranges are split into fixed-size date windows so no single API
  query has to return an unbounded result set.
* ``Client`` enforces ``delay_seconds`` (arXiv ToU minimum: 3s) between
  requests and retries transient failures itself; this provider does
  not add a second retry loop.
* No PDFs are downloaded in this phase.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone

import arxiv

from paper_monitor.models.paper import Paper, RetrievalRequest, now_utc, to_utc
from paper_monitor.retrieval.base import ProviderError

logger = logging.getLogger(__name__)

_DATE_FORMAT = "%Y%m%d%H%M"
_VERSION_SUFFIX = re.compile(r"^(?P<canonical>.+?)v(?P<version>\d+)$")


def parse_arxiv_id(identifier: str) -> tuple[str, int]:
    """Split an arXiv id into its canonical id and version.

    Parameters
    ----------
    identifier : str
        Full abstract URL (``https://arxiv.org/abs/2601.12345v2``), short
        id, or legacy id (``hep-th/9901001v2``).

    Returns
    -------
    tuple of (str, int)
        Canonical id and version. A missing ``vN`` suffix means version 1.

    Raises
    ------
    ValueError
        If the identifier is empty.
    """
    short = identifier.strip()
    if "/abs/" in short:
        short = short.rsplit("/abs/", 1)[1]
    short = short.split("?")[0].strip()
    if not short:
        raise ValueError(f"empty arXiv identifier: {identifier!r}")
    match = _VERSION_SUFFIX.match(short)
    if match:
        return match.group("canonical"), int(match.group("version"))
    return short, 1


def split_windows(
    start: datetime, end: datetime, window_days: int
) -> Iterator[tuple[datetime, datetime]]:
    """Split ``[start, end)`` into consecutive windows.

    Parameters
    ----------
    start : datetime
        Inclusive, timezone-aware lower bound.
    end : datetime
        Exclusive, timezone-aware upper bound.
    window_days : int
        Maximum window length in days.

    Yields
    ------
    tuple of (datetime, datetime)
        Start and end of each window, in chronological order.

    Raises
    ------
    ValueError
        If ``window_days`` is not positive or a bound is naive.
    """
    if window_days <= 0:
        raise ValueError(f"window_days must be positive, got {window_days}")
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("window boundaries must be timezone-aware")
    cursor = start
    while cursor < end:
        nxt = min(cursor + timedelta(days=window_days), end)
        yield cursor, nxt
        cursor = nxt


def build_query(categories: list[str], start: datetime, end: datetime) -> str:
    """Build an arXiv API query for ``categories`` in ``[start, end)``.

    ``end`` is exclusive; the API's ``TO`` bound is inclusive and only has
    minute precision, so it is shifted back one minute.

    Parameters
    ----------
    categories : list of str
        arXiv categories, combined with OR.
    start : datetime
        Inclusive lower bound.
    end : datetime
        Exclusive upper bound.

    Returns
    -------
    str
        Value for the API's ``search_query`` parameter.

    Raises
    ------
    ValueError
        If ``categories`` is empty.
    """
    if not categories:
        raise ValueError("at least one category is required")
    cat_clause = " OR ".join(f"cat:{c}" for c in categories)
    lo = start.astimezone(timezone.utc).strftime(_DATE_FORMAT)
    hi = (end - timedelta(minutes=1)).astimezone(timezone.utc).strftime(_DATE_FORMAT)
    return f"({cat_clause}) AND (submittedDate:[{lo} TO {hi}] OR lastUpdatedDate:[{lo} TO {hi}])"


def _clean(value: str | None) -> str | None:
    """Strip a string and map blank values to None.

    Parameters
    ----------
    value : str or None
        Raw metadata value.

    Returns
    -------
    str or None
        Stripped value, or None when nothing is left.
    """
    if value is None:
        return None
    value = value.strip()
    return value or None


def normalize_result(result: arxiv.Result, retrieved_at: datetime) -> Paper:
    """Normalize an arXiv result into a provider-independent paper.

    Parameters
    ----------
    result : arxiv.Result
        Result returned by the ``arxiv`` client.
    retrieved_at : datetime
        Timezone-aware time of retrieval.

    Returns
    -------
    Paper
        Normalized paper.

    Raises
    ------
    ValueError
        If the record is too malformed to store, e.g. its id or title is
        missing.
    """
    entry_id = getattr(result, "entry_id", "") or ""
    if not entry_id:
        raise ValueError("arXiv result is missing entry_id")
    title = (getattr(result, "title", "") or "").strip()
    if not title:
        raise ValueError(f"arXiv result {entry_id} is missing a title")
    canonical, version = parse_arxiv_id(result.get_short_id())
    categories = list(dict.fromkeys(c.strip() for c in (result.categories or []) if c.strip()))
    primary = _clean(getattr(result, "primary_category", None)) or (
        categories[0] if categories else None
    )
    short_id = result.get_short_id()
    return Paper(
        provider="arxiv",
        source_id=canonical,
        source_version=version,
        title=title,
        abstract=(getattr(result, "summary", "") or "").strip(),
        authors=tuple(a.name.strip() for a in (result.authors or []) if a.name.strip()),
        primary_category=primary,
        categories=tuple(categories),
        submitted_at=to_utc(result.published),
        updated_at=to_utc(result.updated),
        retrieved_at=retrieved_at,
        url=f"https://arxiv.org/abs/{short_id}",
        pdf_url=_clean(getattr(result, "pdf_url", None)),
        doi=_clean(getattr(result, "doi", None)),
        journal_ref=_clean(getattr(result, "journal_ref", None)),
        extra={"entry_id": entry_id, "short_id": short_id},
    )


class ArxivProvider:
    """Retrieves and normalizes papers from the arXiv API.

    Parameters
    ----------
    categories : list of str or None, optional
        Categories retrieved by default. Required in practice: None or an
        empty list is rejected.
    page_size : int, default 100
        Results fetched per API request.
    request_delay_seconds : float, default 3.0
        Minimum delay between API requests.
    max_retries : int, default 3
        Number of retries for a failing API request.
    window_days : int, default 7
        Maximum length in days of the window covered by one query.
    client : arxiv.Client or None, optional
        Client to use instead of building one from the options above.
    clock : callable, optional
        Function returning the current time, replaceable in tests.

    Raises
    ------
    ValueError
        If there is no category or a numeric option is out of range.
    """

    def __init__(
        self,
        categories: list[str] | None = None,
        page_size: int = 100,
        request_delay_seconds: float = 3.0,
        max_retries: int = 3,
        window_days: int = 7,
        client: arxiv.Client | None = None,
        clock: Callable[[], datetime] = now_utc,
    ) -> None:
        if not categories:
            raise ValueError("at least one category is required")
        if page_size <= 0:
            raise ValueError("page_size must be positive")
        if request_delay_seconds < 0:
            raise ValueError("request_delay_seconds must be >= 0")
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if window_days <= 0:
            raise ValueError("window_days must be positive")
        self._categories = list(dict.fromkeys(c.strip() for c in categories if c.strip()))
        if not self._categories:
            raise ValueError("at least one category is required")
        self._window_days = window_days
        self._clock = clock
        self._client = client or arxiv.Client(
            page_size=page_size,
            delay_seconds=float(request_delay_seconds),
            num_retries=max_retries,
        )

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
        """Yield normalized arXiv papers for a request.

        Malformed records are logged and skipped, and repeated records are
        yielded once.

        Parameters
        ----------
        request : RetrievalRequest
            Window and limit. A ``"categories"`` entry in
            ``provider_filters`` overrides the default categories.

        Yields
        ------
        Paper
            Normalized papers.

        Raises
        ------
        ProviderError
            If no category is left or the arXiv API fails.
        """
        categories = request.provider_filters.get("categories") or self._categories
        if isinstance(categories, str):
            categories = [categories]
        categories = [str(c).strip() for c in categories if str(c).strip()]
        if not categories:
            raise ProviderError("arXiv retrieval requires at least one category")
        logger.info(
            "arXiv retrieval: categories=%s window=[%s, %s) limit=%s",
            categories,
            request.start.isoformat(),
            request.end.isoformat(),
            request.limit,
        )
        seen: set[tuple[str, int | None]] = set()
        yielded = 0
        for win_start, win_end in split_windows(request.start, request.end, self._window_days):
            if request.limit is not None and yielded >= request.limit:
                break
            query = build_query(categories, win_start, win_end)
            remaining = None if request.limit is None else request.limit - yielded
            search = arxiv.Search(
                query=query,
                max_results=remaining,
                sort_by=arxiv.SortCriterion.SubmittedDate,
                sort_order=arxiv.SortOrder.Ascending,
            )
            try:
                results = self._client.results(search)
                for result in results:
                    if request.limit is not None and yielded >= request.limit:
                        break
                    try:
                        paper = normalize_result(result, self._clock())
                    except ValueError as exc:
                        logger.warning("Skipping malformed arXiv record: %s", exc)
                        continue
                    key = (paper.source_id, paper.source_version)
                    if key in seen:
                        continue
                    seen.add(key)
                    yielded += 1
                    yield paper
            except ProviderError:
                raise
            except Exception as exc:  # arxiv raises HTTPError / UnexpectedEmptyPageError
                raise ProviderError(
                    f"arXiv retrieval failed for window "
                    f"[{win_start.isoformat()}, {win_end.isoformat()}): {exc}"
                ) from exc

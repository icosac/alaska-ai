from datetime import datetime

import pytest

from paper_monitor.models.paper import RetrievalRequest
from tests.conftest import make_paper, utc


def test_paper_defaults_and_utc() -> None:
    p = make_paper()
    assert p.id
    assert p.doi is None and p.pdf_url is None or p.pdf_url


def test_paper_rejects_naive_timestamps() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        make_paper(submitted_at=datetime(2026, 1, 2))


def test_paper_rejects_empty_title() -> None:
    with pytest.raises(ValueError, match="title"):
        make_paper(title="  ")


def test_paper_rejects_submitted_after_updated() -> None:
    with pytest.raises(ValueError):
        make_paper(submitted_at=utc(2026, 1, 9), updated_at=utc(2026, 1, 5))


def test_request_rejects_inverted_window() -> None:
    with pytest.raises(ValueError):
        RetrievalRequest(start=utc(2026, 1, 8), end=utc(2026, 1, 1))


def test_request_rejects_bad_limit() -> None:
    with pytest.raises(ValueError):
        RetrievalRequest(start=utc(2026, 1, 1), end=utc(2026, 1, 2), limit=0)


def test_request_accepts_provider_filters() -> None:
    req = RetrievalRequest(
        start=utc(2026, 1, 1),
        end=utc(2026, 1, 2),
        provider_filters={"categories": ["cs.RO"]},
    )
    assert req.provider_filters == {"categories": ["cs.RO"]}

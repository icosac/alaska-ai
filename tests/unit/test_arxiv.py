from collections.abc import Iterator
from typing import Any

import arxiv
import pytest

from paper_monitor.models.paper import RetrievalRequest
from paper_monitor.retrieval.arxiv import (
    ArxivProvider,
    build_query,
    normalize_result,
    parse_arxiv_id,
    split_windows,
)
from paper_monitor.retrieval.base import ProviderError
from tests.conftest import FakeClient, make_result, utc


@pytest.mark.parametrize(
    "identifier, expected",
    [
        ("http://arxiv.org/abs/2601.12345v2", ("2601.12345", 2)),
        ("https://arxiv.org/abs/2601.12345v10", ("2601.12345", 10)),
        ("2601.12345", ("2601.12345", 1)),
        ("hep-th/9901001v3", ("hep-th/9901001", 3)),
        ("cond-mat/0302001", ("cond-mat/0302001", 1)),
    ],
)
def test_parse_arxiv_id(identifier: str, expected: tuple[str, int]) -> None:
    assert parse_arxiv_id(identifier) == expected


def test_parse_arxiv_id_empty() -> None:
    with pytest.raises(ValueError):
        parse_arxiv_id("  ")


def test_build_query_combines_categories_and_dates() -> None:
    q = build_query(["cs.RO", "cs.AI"], utc(2026, 12, 1), utc(2026, 12, 8))
    assert q == (
        "(cat:cs.RO OR cat:cs.AI) AND "
        "(submittedDate:[202612010000 TO 202612080000] OR "
        "lastUpdatedDate:[202612010000 TO 202612080000])"
    )


def test_build_query_requires_categories() -> None:
    with pytest.raises(ValueError):
        build_query([], utc(2026, 1, 1), utc(2026, 1, 2))


def test_split_windows() -> None:
    assert list(split_windows(utc(2026, 1, 1), utc(2026, 1, 15), 7)) == [
        (utc(2026, 1, 1), utc(2026, 1, 8)),
        (utc(2026, 1, 8), utc(2026, 1, 15)),
    ]
    assert list(split_windows(utc(2026, 1, 1), utc(2026, 1, 3), 7)) == [
        (utc(2026, 1, 1), utc(2026, 1, 3))
    ]
    with pytest.raises(ValueError):
        list(split_windows(utc(2026, 1, 1), utc(2026, 1, 3), 0))


def test_normalize_result() -> None:
    paper = normalize_result(make_result(), utc(2026, 1, 6))
    assert paper.provider == "arxiv"
    assert paper.source_id == "2601.12345"
    assert paper.source_version == 2
    assert paper.authors == ("Alice One", "Bob Two")  # order preserved
    assert paper.categories == ("cs.RO", "cs.AI")  # cross-listing preserved
    assert paper.primary_category == "cs.RO"
    assert paper.submitted_at == utc(2026, 1, 2)
    assert paper.updated_at == utc(2026, 1, 5)
    assert paper.retrieved_at == utc(2026, 1, 6)
    assert paper.url == "https://arxiv.org/abs/2601.12345v2"
    assert paper.pdf_url == "https://arxiv.org/pdf/2601.12345v2"
    assert paper.doi is None and paper.journal_ref is None


def test_normalize_missing_optional_metadata() -> None:
    paper = normalize_result(
        make_result(doi="10.1000/x", journal_ref="J. Test 1 (2026)", pdf_url=None),
        utc(2026, 1, 6),
    )
    assert paper.doi == "10.1000/x"
    assert paper.journal_ref == "J. Test 1 (2026)"
    assert paper.pdf_url is None


def test_normalize_missing_title_raises() -> None:
    with pytest.raises(ValueError):
        normalize_result(make_result(title=" "), utc(2026, 1, 6))


def _provider(pages: list[list[arxiv.Result]], **kwargs: Any) -> ArxivProvider:
    return ArxivProvider(categories=["cs.RO"], client=FakeClient(pages), **kwargs)


def test_provider_paginates_across_windows() -> None:
    client = FakeClient(
        [[make_result()], [make_result(entry_id="http://arxiv.org/abs/2601.99999v1")]]
    )
    provider = ArxivProvider(categories=["cs.RO"], client=client, window_days=7)
    papers = list(provider.retrieve(RetrievalRequest(utc(2026, 1, 1), utc(2026, 1, 15))))
    assert len(papers) == 2
    assert len(client.searches) == 2  # one query per window, no silent truncation
    assert client.searches[0].sort_by.name == "SubmittedDate"


def test_provider_deduplicates_same_version() -> None:
    r = make_result()
    papers = list(_provider([[r, r]]).retrieve(RetrievalRequest(utc(2026, 1, 1), utc(2026, 1, 8))))
    assert len(papers) == 1


def test_provider_respects_limit() -> None:
    pages = [[make_result(), make_result(entry_id="http://arxiv.org/abs/2601.22222v1")]]
    papers = list(
        _provider(pages).retrieve(RetrievalRequest(utc(2026, 1, 1), utc(2026, 1, 8), limit=1))
    )
    assert len(papers) == 1


def test_provider_categories_override() -> None:
    client = FakeClient([[]])
    provider = ArxivProvider(categories=["cs.RO"], client=client)
    list(
        provider.retrieve(
            RetrievalRequest(
                utc(2026, 1, 1), utc(2026, 1, 8), provider_filters={"categories": ["cs.AI"]}
            )
        )
    )
    assert "cat:cs.AI" in client.searches[0].query


def test_provider_skips_malformed_records() -> None:
    papers = list(
        _provider([[make_result(title=" "), make_result()]]).retrieve(
            RetrievalRequest(utc(2026, 1, 1), utc(2026, 1, 8))
        )
    )
    assert len(papers) == 1


def test_provider_wraps_client_errors() -> None:
    class Boom(FakeClient):
        def results(self, search: arxiv.Search, offset: int = 0) -> Iterator[arxiv.Result]:
            raise RuntimeError("network down")

    provider = ArxivProvider(categories=["cs.RO"], client=Boom([]))
    with pytest.raises(ProviderError, match="network down"):
        list(provider.retrieve(RetrievalRequest(utc(2026, 1, 1), utc(2026, 1, 8))))

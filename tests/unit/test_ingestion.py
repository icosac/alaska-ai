from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from paper_monitor.models.paper import Paper, RetrievalRequest
from paper_monitor.retrieval.base import ProviderError
from paper_monitor.services.ingestion import IngestionService
from paper_monitor.storage.base import UpsertOutcome
from paper_monitor.storage.sqlite import SQLiteStore
from tests.conftest import FakeProvider, make_paper, utc


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SQLiteStore]:
    s = SQLiteStore(tmp_path / "papers.db")
    s.initialize()
    yield s
    s.close()


def test_successful_ingestion_and_checkpoint(store: SQLiteStore) -> None:
    svc = IngestionService(FakeProvider([make_paper(), make_paper(source_id="2601.99999")]), store)
    result = svc.run(utc(2026, 1, 1), utc(2026, 1, 8))
    assert result.status == "success"
    assert (result.retrieved, result.inserted) == (2, 2)
    assert result.duration_seconds >= 0
    assert store.count() == 2
    assert store.get_checkpoint("arxiv") == utc(2026, 1, 8)
    assert store.get_latest_ingestion_run("arxiv").status == "success"


@pytest.mark.parametrize("start", [utc(2026, 1, 6), utc(2026, 1, 8)], ids=["overlaps", "touches"])
def test_checkpoint_advances_when_window_overlaps_or_touches(
    store: SQLiteStore, start: datetime
) -> None:
    svc = IngestionService(FakeProvider([]), store)
    svc.run(utc(2026, 1, 1), utc(2026, 1, 8))
    assert svc.run(start, utc(2026, 1, 15)).status == "success"
    assert store.get_checkpoint("arxiv") == utc(2026, 1, 15)


def test_checkpoint_ignores_gap(store: SQLiteStore) -> None:
    svc = IngestionService(FakeProvider([]), store)
    svc.run(utc(2026, 1, 1), utc(2026, 1, 8))
    assert svc.run(utc(2026, 12, 1), utc(2026, 12, 31)).status == "success"
    assert store.get_checkpoint("arxiv") == utc(2026, 1, 8)


def test_checkpoint_ignores_backfill(store: SQLiteStore) -> None:
    svc = IngestionService(FakeProvider([]), store)
    svc.run(utc(2026, 1, 1), utc(2026, 1, 8))
    assert svc.run(utc(2020, 12, 1), utc(2020, 12, 31)).status == "success"
    assert store.get_checkpoint("arxiv") == utc(2026, 1, 8)


@pytest.mark.parametrize(
    "extra",
    [{"limit": 1}, {"provider_filters": {"categories": ["cs.RO"]}}],
    ids=["limit", "provider_filters"],
)
def test_checkpoint_ignores_limit_or_provider_filters(
    store: SQLiteStore, extra: dict[str, Any]
) -> None:
    svc = IngestionService(FakeProvider([]), store)
    svc.run(utc(2026, 1, 1), utc(2026, 1, 8))
    assert svc.run(utc(2026, 1, 8), utc(2026, 1, 20), **extra).status == "success"
    assert store.get_checkpoint("arxiv") == utc(2026, 1, 8)


def test_repeated_run_is_idempotent(store: SQLiteStore) -> None:
    papers = [make_paper()]
    svc = IngestionService(FakeProvider(papers), store)
    svc.run(utc(2026, 1, 1), utc(2026, 1, 8))
    result = IngestionService(FakeProvider(papers), store).run(utc(2026, 1, 1), utc(2026, 1, 8))
    assert result.status == "success" and result.unchanged == 1 and store.count() == 1


def test_provider_failure_without_papers(store: SQLiteStore) -> None:
    svc = IngestionService(FakeProvider(error=ProviderError("boom")), store)
    result = svc.run(utc(2026, 1, 1), utc(2026, 1, 8))
    assert result.status == "failed" and result.error == "boom"
    assert store.get_checkpoint("arxiv") is None
    assert store.get_latest_ingestion_run("arxiv").status == "failed"


def test_partial_failure_keeps_checkpoint_and_papers(store: SQLiteStore) -> None:
    def gen() -> Iterator[Paper]:
        yield make_paper()
        raise ProviderError("dropped mid-stream")

    class PartialProvider:
        @property
        def name(self) -> str:
            return "arxiv"

        def retrieve(self, request: RetrievalRequest) -> Iterator[Paper]:
            return gen()

    result = IngestionService(PartialProvider(), store).run(utc(2026, 1, 1), utc(2026, 1, 8))
    assert result.status == "partial" and result.retrieved == 1
    assert store.count() == 1  # partial work is kept
    assert store.get_checkpoint("arxiv") is None  # but checkpoint not advanced


def test_upsert_failure_counts_as_failed(store: SQLiteStore) -> None:
    class FlakyStore(SQLiteStore):
        def upsert(self, paper: Paper) -> UpsertOutcome:
            if paper.source_id == "bad":
                raise RuntimeError("db exploded")
            return super().upsert(paper)

    flaky = FlakyStore(store.path)
    result = IngestionService(FakeProvider([make_paper(source_id="bad"), make_paper()]), flaky).run(
        utc(2026, 1, 1), utc(2026, 1, 8)
    )
    assert result.status == "partial" and result.failed == 1 and result.inserted == 1
    assert store.get_checkpoint("arxiv") is None


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "papers.db")
    store.initialize()
    result = IngestionService(FakeProvider([make_paper()]), store).run(
        utc(2026, 1, 1), utc(2026, 1, 8), dry_run=True
    )
    assert result.status == "success" and result.retrieved == 1
    assert store.count() == 0
    assert store.get_checkpoint("arxiv") is None
    assert store.get_latest_ingestion_run("arxiv") is None


def test_dry_run_on_missing_database_creates_nothing(tmp_path: Path) -> None:
    path = tmp_path / "papers.db"
    store = SQLiteStore(path)
    result = IngestionService(FakeProvider([make_paper()]), store).run(
        utc(2026, 1, 1), utc(2026, 1, 8), dry_run=True
    )
    assert result.status == "success"
    assert not path.exists()

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from paper_monitor.storage.base import IngestionRunRecord, UpsertOutcome
from paper_monitor.storage.sqlite import SCHEMA_VERSION, SQLiteStore
from tests.conftest import make_paper, utc


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SQLiteStore]:
    s = SQLiteStore(tmp_path / "papers.db")
    s.initialize()
    yield s
    s.close()


def test_initialize_sets_schema_version_and_is_idempotent(store: SQLiteStore) -> None:
    conn = sqlite3.connect(store.path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    store.initialize()
    assert store.count() == 0


def test_insert_and_get_by_source(store: SQLiteStore) -> None:
    assert store.upsert(make_paper()) is UpsertOutcome.INSERTED
    got = store.get_by_source("arxiv", "2601.12345")
    assert got is not None and got.title == "A Title"
    assert got.authors == ("Alice One", "Bob Two")
    assert store.get_by_source("arxiv", "nope") is None


def test_duplicate_same_version_unchanged(store: SQLiteStore) -> None:
    assert store.upsert(make_paper()) is UpsertOutcome.INSERTED
    assert store.upsert(make_paper()) is UpsertOutcome.UNCHANGED
    assert store.count() == 1


def test_newer_version_updates_older_ignored(store: SQLiteStore) -> None:
    store.upsert(make_paper(source_version=1, updated_at=utc(2026, 1, 2)))
    assert (
        store.upsert(make_paper(source_version=2, updated_at=utc(2026, 1, 5)))
        is UpsertOutcome.UPDATED
    )
    assert (
        store.upsert(make_paper(source_version=1, updated_at=utc(2026, 1, 2)))
        is UpsertOutcome.UNCHANGED
    )
    got = store.get_by_source("arxiv", "2601.12345")
    assert got.source_version == 2
    assert got.submitted_at == utc(2026, 1, 2)  # original submission preserved
    assert store.count() == 1


def test_same_version_changed_metadata_updates(store: SQLiteStore) -> None:
    store.upsert(make_paper())
    assert store.upsert(make_paper(title="A Better Title")) is UpsertOutcome.UPDATED


def test_query_by_date_range_and_category(store: SQLiteStore) -> None:
    store.upsert(make_paper())
    store.upsert(
        make_paper(
            source_id="2601.99999",
            submitted_at=utc(2026, 2, 1),
            updated_at=utc(2026, 2, 1),
            primary_category="cs.AI",
            categories=("cs.AI",),
        )
    )
    assert len(store.query_by_date_range(utc(2026, 1, 1), utc(2026, 1, 10))) == 1
    # First paper is cross-listed in cs.AI, so only cs.RO isolates it.
    assert len(store.query_by_date_range(utc(2026, 1, 1), utc(2026, 3, 1), category="cs.RO")) == 1
    assert store.count(category="cs.AI") == 2
    assert store.count(category="cs.RO") == 1
    assert store.count() == 2


def test_list_recent_order(store: SQLiteStore) -> None:
    store.upsert(make_paper(source_id="a", retrieved_at=utc(2026, 1, 6)))
    store.upsert(make_paper(source_id="b", retrieved_at=utc(2026, 1, 7)))
    assert [p.source_id for p in store.list_recent()] == ["b", "a"]


def test_checkpoint_roundtrip(store: SQLiteStore) -> None:
    assert store.get_checkpoint("arxiv") is None
    store.set_checkpoint("arxiv", utc(2026, 1, 8))
    assert store.get_checkpoint("arxiv") == utc(2026, 1, 8)
    store.set_checkpoint("arxiv", utc(2026, 1, 9))
    assert store.get_checkpoint("arxiv") == utc(2026, 1, 9)


def test_ingestion_run_record(store: SQLiteStore) -> None:
    store.record_ingestion_run(
        IngestionRunRecord(
            id="run-1",
            provider="arxiv",
            started_at=utc(2026, 1, 6),
            finished_at=utc(2026, 1, 6),
            status="success",
            retrieved=3,
            inserted=2,
            updated=1,
            unchanged=0,
            failed=0,
            window_start=utc(2026, 1, 1),
            window_end=utc(2026, 1, 8),
        )
    )
    last = store.get_latest_ingestion_run()
    assert last is not None and last.id == "run-1" and last.inserted == 2
    assert store.get_latest_ingestion_run("other") is None


def test_checkpoint_missing_db_returns_none(tmp_path: Path) -> None:
    assert SQLiteStore(tmp_path / "missing.db").get_checkpoint("arxiv") is None

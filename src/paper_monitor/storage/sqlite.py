"""SQLite persistence backend.

Schema version is tracked with ``PRAGMA user_version``; ``initialize``
creates the v1 schema only when absent, so re-running it is a no-op.
All statements are parameterized. ``upsert`` never overwrites newer
metadata with an older revision: a strictly lower ``source_version``
(and, for equal versions, identical stored fields) is a no-op.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from paper_monitor.models.paper import Paper, to_utc
from paper_monitor.storage.base import IngestionRunRecord, UpsertOutcome

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    id               TEXT PRIMARY KEY,
    provider         TEXT NOT NULL,
    source_id        TEXT NOT NULL,
    source_version   INTEGER,
    title            TEXT NOT NULL,
    abstract         TEXT NOT NULL DEFAULT '',
    authors          TEXT NOT NULL DEFAULT '[]',
    primary_category TEXT,
    categories       TEXT NOT NULL DEFAULT '[]',
    submitted_at     TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    retrieved_at     TEXT NOT NULL,
    url              TEXT NOT NULL,
    pdf_url          TEXT,
    doi              TEXT,
    journal_ref      TEXT,
    extra            TEXT NOT NULL DEFAULT '{}',
    UNIQUE (provider, source_id)
);
CREATE INDEX IF NOT EXISTS idx_papers_submitted
    ON papers (submitted_at);
CREATE INDEX IF NOT EXISTS idx_papers_retrieved
    ON papers (retrieved_at);

CREATE TABLE IF NOT EXISTS ingestion_runs (
    id           TEXT PRIMARY KEY,
    provider     TEXT NOT NULL,
    started_at   TEXT NOT NULL,
    finished_at  TEXT NOT NULL,
    status       TEXT NOT NULL,
    retrieved    INTEGER NOT NULL DEFAULT 0,
    inserted     INTEGER NOT NULL DEFAULT 0,
    updated      INTEGER NOT NULL DEFAULT 0,
    unchanged    INTEGER NOT NULL DEFAULT 0,
    failed       INTEGER NOT NULL DEFAULT 0,
    window_start TEXT NOT NULL,
    window_end   TEXT NOT NULL,
    error        TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_provider_started
    ON ingestion_runs (provider, started_at);

CREATE TABLE IF NOT EXISTS checkpoints (
    provider      TEXT PRIMARY KEY,
    checkpoint_at TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
"""


def _fmt(value: datetime) -> str:
    """Format a datetime for storage.

    Parameters
    ----------
    value : datetime
        Datetime to format. Naive values are assumed to be UTC.

    Returns
    -------
    str
        ISO 8601 string in UTC.
    """
    return to_utc(value).isoformat()


def _parse(value: str) -> datetime:
    """Parse a stored datetime.

    Parameters
    ----------
    value : str
        ISO 8601 string written by :func:`_fmt`.

    Returns
    -------
    datetime
        Timezone-aware datetime in UTC.
    """
    return to_utc(datetime.fromisoformat(value))


class SQLiteStore:
    """SQLite-backed :class:`~paper_monitor.storage.base.PaperStore`.

    The connection is opened on first use. The store is also a context
    manager that closes it on exit.

    Parameters
    ----------
    path : str or Path
        Database file. Missing parent directories are created on
        connection.
    clock : callable, optional
        Function returning the current time, replaceable in tests.
    """

    def __init__(
        self,
        path: str | Path,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._path = Path(path)
        self._clock = clock
        self._conn: sqlite3.Connection | None = None

    @property
    def path(self) -> Path:
        """Database file path.

        Returns
        -------
        Path
            Path given at construction.
        """
        return self._path

    def _connect(self) -> sqlite3.Connection:
        """Return the open connection, creating it on first use.

        Returns
        -------
        sqlite3.Connection
            Connection with name-based row access.
        """
        if self._conn is None:
            if self._path.parent and str(self._path.parent) not in ("", "."):
                self._path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(self._path)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
        return self._conn

    def close(self) -> None:
        """Close the connection if it is open."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> SQLiteStore:
        """Enter the context manager.

        Returns
        -------
        SQLiteStore
            This store.
        """
        return self

    def __exit__(self, *exc: object) -> None:
        """Close the connection when leaving the context.

        Parameters
        ----------
        *exc : object
            Exception details, ignored.
        """
        self.close()

    # -- schema ---------------------------------------------------------
    def initialize(self) -> None:
        """Create the schema if it does not exist yet.

        Raises
        ------
        RuntimeError
            If the database was written by a newer schema version.
        """
        conn = self._connect()
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"database schema version {version} is newer than "
                f"supported version {SCHEMA_VERSION}"
            )
        if version < SCHEMA_VERSION:
            conn.executescript(_SCHEMA)
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            conn.commit()
            logger.info("Initialized SQLite schema v%s at %s", SCHEMA_VERSION, self._path)

    def tables_exist(self) -> bool:
        """Check whether the storage schema exists.

        Returns
        -------
        bool
            True when the store has been initialized.
        """
        if not self._path.exists():
            return False
        conn = self._connect()
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM sqlite_master WHERE type='table' AND name='papers'"
        ).fetchone()
        return bool(row and row["n"])

    # -- papers ---------------------------------------------------------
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
        conn = self._connect()
        existing = conn.execute(
            "SELECT * FROM papers WHERE provider=? AND source_id=?",
            (paper.provider, paper.source_id),
        ).fetchone()
        if existing is None:
            conn.execute(
                """INSERT INTO papers
                   (id, provider, source_id, source_version, title, abstract,
                    authors, primary_category, categories, submitted_at,
                    updated_at, retrieved_at, url, pdf_url, doi, journal_ref, extra)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                self._row_params(paper),
            )
            conn.commit()
            return UpsertOutcome.INSERTED
        stored = self._row_to_paper(existing)
        if (
            paper.source_version is not None
            and stored.source_version is not None
            and paper.source_version < stored.source_version
        ):
            return UpsertOutcome.UNCHANGED
        if paper.source_version is not None and stored.source_version is not None:
            if (
                paper.source_version == stored.source_version
                and stored == paper
                or (
                    paper.source_version == stored.source_version
                    and self._same_metadata(stored, paper)
                )
            ):
                return UpsertOutcome.UNCHANGED
        # Preserve the original submission timestamp, never regress it.
        merged = Paper(
            **{
                **paper.__dict__,
                "submitted_at": min(paper.submitted_at, stored.submitted_at),
            }
        )
        conn.execute(
            """UPDATE papers SET source_version=?, title=?, abstract=?, authors=?,
               primary_category=?, categories=?, submitted_at=?, updated_at=?,
               retrieved_at=?, url=?, pdf_url=?, doi=?, journal_ref=?, extra=?
               WHERE provider=? AND source_id=?""",
            (
                merged.source_version,
                merged.title,
                merged.abstract,
                json.dumps(list(merged.authors)),
                merged.primary_category,
                json.dumps(list(merged.categories)),
                _fmt(merged.submitted_at),
                _fmt(merged.updated_at),
                _fmt(merged.retrieved_at),
                merged.url,
                merged.pdf_url,
                merged.doi,
                merged.journal_ref,
                json.dumps(merged.extra),
                merged.provider,
                merged.source_id,
            ),
        )
        conn.commit()
        return UpsertOutcome.UPDATED

    @staticmethod
    def _same_metadata(stored: Paper, incoming: Paper) -> bool:
        """Compare the provider metadata of two papers.

        Internal ids, retrieval times, submission dates, versions and extra
        metadata are ignored.

        Parameters
        ----------
        stored : Paper
            Paper already in the database.
        incoming : Paper
            Newly retrieved paper.

        Returns
        -------
        bool
            True when the compared fields are all equal.
        """
        return (
            stored.title == incoming.title
            and stored.abstract == incoming.abstract
            and stored.authors == incoming.authors
            and stored.primary_category == incoming.primary_category
            and stored.categories == incoming.categories
            and stored.updated_at == incoming.updated_at
            and stored.url == incoming.url
            and stored.pdf_url == incoming.pdf_url
            and stored.doi == incoming.doi
            and stored.journal_ref == incoming.journal_ref
        )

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
        row = (
            self._connect()
            .execute(
                "SELECT * FROM papers WHERE provider=? AND source_id=?",
                (provider, source_id),
            )
            .fetchone()
        )
        return self._row_to_paper(row) if row else None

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
        sql = "SELECT * FROM papers WHERE submitted_at >= ? AND submitted_at < ?"
        params: list[object] = [_fmt(start), _fmt(end)]
        if category:
            sql += " AND (primary_category=? OR categories LIKE ?)"
            params += [category, f'%"{category}"%']
        sql += " ORDER BY submitted_at ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        return [self._row_to_paper(r) for r in self._connect().execute(sql, params).fetchall()]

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
        sql = "SELECT * FROM papers"
        params: list[object] = []
        if category:
            sql += " WHERE primary_category=? OR categories LIKE ?"
            params += [category, f'%"{category}"%']
        sql += " ORDER BY retrieved_at DESC, submitted_at DESC LIMIT ?"
        params.append(limit)
        return [self._row_to_paper(r) for r in self._connect().execute(sql, params).fetchall()]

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
        if category:
            row = (
                self._connect()
                .execute(
                    "SELECT COUNT(*) AS n FROM papers WHERE primary_category=? OR categories LIKE ?",
                    (category, f'%"{category}"%'),
                )
                .fetchone()
            )
        else:
            row = self._connect().execute("SELECT COUNT(*) AS n FROM papers").fetchone()
        return int(row["n"])

    # -- ingestion bookkeeping ------------------------------------------
    def record_ingestion_run(self, record: IngestionRunRecord) -> None:
        """Store the record of an ingestion run.

        Parameters
        ----------
        record : IngestionRunRecord
            Run to store.
        """
        conn = self._connect()
        conn.execute(
            """INSERT INTO ingestion_runs
               (id, provider, started_at, finished_at, status, retrieved,
                inserted, updated, unchanged, failed, window_start, window_end, error)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                record.id,
                record.provider,
                _fmt(record.started_at),
                _fmt(record.finished_at),
                record.status,
                record.retrieved,
                record.inserted,
                record.updated,
                record.unchanged,
                record.failed,
                _fmt(record.window_start),
                _fmt(record.window_end),
                record.error,
            ),
        )
        conn.commit()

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
        sql = "SELECT * FROM ingestion_runs"
        params: list[object] = []
        if provider:
            sql += " WHERE provider=?"
            params.append(provider)
        sql += " ORDER BY started_at DESC LIMIT 1"
        row = self._connect().execute(sql, params).fetchone()
        if not row:
            return None
        return IngestionRunRecord(
            id=row["id"],
            provider=row["provider"],
            started_at=_parse(row["started_at"]),
            finished_at=_parse(row["finished_at"]),
            status=row["status"],
            retrieved=row["retrieved"],
            inserted=row["inserted"],
            updated=row["updated"],
            unchanged=row["unchanged"],
            failed=row["failed"],
            window_start=_parse(row["window_start"]),
            window_end=_parse(row["window_end"]),
            error=row["error"],
        )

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
        if not self.tables_exist():
            return None
        row = (
            self._connect()
            .execute("SELECT checkpoint_at FROM checkpoints WHERE provider=?", (provider,))
            .fetchone()
        )
        return _parse(row["checkpoint_at"]) if row else None

    def set_checkpoint(self, provider: str, checkpoint_at: datetime) -> None:
        """Set the checkpoint of a provider, replacing any previous one.

        Parameters
        ----------
        provider : str
            Provider identifier.
        checkpoint_at : datetime
            New checkpoint.
        """
        conn = self._connect()
        conn.execute(
            """INSERT INTO checkpoints (provider, checkpoint_at, updated_at)
               VALUES (?,?,?)
               ON CONFLICT(provider) DO UPDATE SET
                 checkpoint_at=excluded.checkpoint_at,
                 updated_at=excluded.updated_at""",
            (provider, _fmt(checkpoint_at), _fmt(self._clock())),
        )
        conn.commit()

    # -- helpers --------------------------------------------------------
    @staticmethod
    def _row_params(paper: Paper) -> tuple[object, ...]:
        """Convert a paper to ``INSERT`` parameters.

        Parameters
        ----------
        paper : Paper
            Paper to convert.

        Returns
        -------
        tuple of object
            Values in the column order of the ``INSERT`` statement.
        """
        return (
            paper.id,
            paper.provider,
            paper.source_id,
            paper.source_version,
            paper.title,
            paper.abstract,
            json.dumps(list(paper.authors)),
            paper.primary_category,
            json.dumps(list(paper.categories)),
            _fmt(paper.submitted_at),
            _fmt(paper.updated_at),
            _fmt(paper.retrieved_at),
            paper.url,
            paper.pdf_url,
            paper.doi,
            paper.journal_ref,
            json.dumps(paper.extra),
        )

    @staticmethod
    def _row_to_paper(row: sqlite3.Row) -> Paper:
        """Convert a database row to a paper.

        Parameters
        ----------
        row : sqlite3.Row
            Complete row of the ``papers`` table.

        Returns
        -------
        Paper
            Stored paper.
        """
        return Paper(
            id=row["id"],
            provider=row["provider"],
            source_id=row["source_id"],
            source_version=row["source_version"],
            title=row["title"],
            abstract=row["abstract"],
            authors=tuple(json.loads(row["authors"])),
            primary_category=row["primary_category"],
            categories=tuple(json.loads(row["categories"])),
            submitted_at=_parse(row["submitted_at"]),
            updated_at=_parse(row["updated_at"]),
            retrieved_at=_parse(row["retrieved_at"]),
            url=row["url"],
            pdf_url=row["pdf_url"],
            doi=row["doi"],
            journal_ref=row["journal_ref"],
            extra=json.loads(row["extra"]),
        )

"""Command-line interface.

Date semantics for ``retrieve``:

* ``--start`` / ``--end`` are calendar dates in UTC. ``--start`` is
  inclusive (00:00); ``--end`` is inclusive of that whole day, i.e.
  internally the exclusive bound is midnight of the following day.
* ``--days N`` retrieves ``[now - N days, now)``.
* ``--incremental`` retrieves ``[checkpoint - overlap, now)``; without
  a checkpoint it falls back to ``default_lookback_days``.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any

from paper_monitor.config import Config, load_config
from paper_monitor.models.paper import now_utc
from paper_monitor.retrieval import create_provider
from paper_monitor.services.ingestion import IngestionService
from paper_monitor.storage.sqlite import SQLiteStore

logger = logging.getLogger(__name__)


def _parse_date(value: str) -> date:
    """Parse a command-line date.

    Parameters
    ----------
    value : str
        Date in ISO format (``YYYY-MM-DD``).

    Returns
    -------
    date
        Parsed calendar date.

    Raises
    ------
    argparse.ArgumentTypeError
        If ``value`` is not a valid ISO date.
    """
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid date {value!r}; expected YYYY-MM-DD") from None


def _midnight(d: date) -> datetime:
    """Return the start of a calendar day in UTC.

    Parameters
    ----------
    d : date
        Calendar date.

    Returns
    -------
    datetime
        Midnight UTC at the start of ``d``.
    """
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line argument parser.

    Returns
    -------
    argparse.ArgumentParser
        Parser with the ``retrieve``, ``stats`` and ``list`` subcommands.
    """
    parser = argparse.ArgumentParser(prog="paper-monitor", description=__doc__)
    parser.add_argument("--config", default=None, help="Path to YAML configuration file")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable DEBUG logging")

    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("retrieve", help="Retrieve papers from a provider")
    p.add_argument("--days", type=int, default=None, help="Retrieve the last N days")
    p.add_argument(
        "--start", type=_parse_date, default=None, help="Start date (YYYY-MM-DD, inclusive)"
    )
    p.add_argument("--end", type=_parse_date, default=None, help="End date (YYYY-MM-DD, inclusive)")
    p.add_argument(
        "--incremental", action="store_true", help="Retrieve since last successful ingestion"
    )
    p.add_argument("--categories", nargs="+", default=None, help="Override provider categories")
    p.add_argument(
        "--provider", default=None, help="Provider name (default: configured default_provider)"
    )
    p.add_argument("--limit", type=int, default=None, help="Maximum papers to retrieve")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Retrieve without modifying the database or checkpoints",
    )

    p = sub.add_parser("stats", help="Show database statistics")
    p.add_argument("--provider", default=None, help="Provider for the last-run report")

    p = sub.add_parser("list", help="List recently retrieved papers")
    p.add_argument("--limit", type=int, default=20, help="Maximum papers to show")
    p.add_argument("--category", default=None, help="Only show papers in this category")
    return parser


def _setup_logging(level_name: str, verbose: bool) -> None:
    """Configure the root logger.

    Parameters
    ----------
    level_name : str
        Name of a standard logging level.
    verbose : bool
        Use DEBUG regardless of ``level_name``.
    """
    logging.basicConfig(
        level=logging.DEBUG if verbose else getattr(logging, level_name.upper(), logging.INFO),
        format="%(levelname)s %(name)s: %(message)s",
    )


def _resolve_window(
    args: argparse.Namespace, config: Config, store: SQLiteStore, now: datetime
) -> tuple[datetime, datetime]:
    """Turn the ``retrieve`` arguments into a retrieval window.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed ``retrieve`` arguments.
    config : Config
        Application configuration.
    store : SQLiteStore
        Store holding the checkpoint for incremental runs.
    now : datetime
        Current time, used as the end of relative windows.

    Returns
    -------
    tuple of (datetime, datetime)
        Inclusive start and exclusive end of the window.

    Raises
    ------
    ValueError
        If the window options are missing, contradictory or invalid.
    """
    if args.incremental and (args.days is not None or args.start or args.end):
        raise ValueError("--incremental cannot be combined with --days/--start/--end")
    if args.days is not None and (args.start or args.end):
        raise ValueError("--days cannot be combined with --start/--end")
    if bool(args.start) != bool(args.end):
        raise ValueError("--start and --end must be given together")
    if args.incremental:
        provider_name = args.provider or config.retrieval.default_provider
        checkpoint = store.get_checkpoint(provider_name) if store.tables_exist() else None
        if checkpoint is not None:
            start = checkpoint - timedelta(hours=config.retrieval.overlap_hours)
        else:
            logger.warning(
                "No checkpoint for %s; falling back to default_lookback_days=%s",
                provider_name,
                config.retrieval.default_lookback_days,
            )
            start = now - timedelta(days=config.retrieval.default_lookback_days)
        return start, now
    if args.days is not None:
        if args.days <= 0:
            raise ValueError("--days must be positive")
        return now - timedelta(days=args.days), now
    if args.start and args.end:
        if args.end < args.start:
            raise ValueError("--end must not be before --start")
        return _midnight(args.start), _midnight(args.end) + timedelta(days=1)
    raise ValueError("specify --days, --start/--end, or --incremental")


def _cmd_retrieve(args: argparse.Namespace, config: Config) -> int:
    """Run the ``retrieve`` command.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.
    config : Config
        Application configuration.

    Returns
    -------
    int
        0 on full success, 1 when ingestion was partial or failed.

    Raises
    ------
    ValueError
        If the arguments or the provider are invalid.
    """
    provider_name = args.provider or config.retrieval.default_provider
    store = SQLiteStore(config.storage.path)
    if not args.dry_run:
        store.initialize()
    try:
        now = now_utc()
        start, end = _resolve_window(args, config, store, now)
        filters: dict[str, Any] = {}
        if args.categories:
            filters["categories"] = args.categories
        provider = create_provider(provider_name, config)
        result = IngestionService(provider, store).run(
            start, end, limit=args.limit, provider_filters=filters, dry_run=args.dry_run
        )
    finally:
        store.close()
    prefix = "[dry-run] " if args.dry_run else ""
    print(
        f"{prefix}{result.provider}: {result.status} "
        f"retrieved={result.retrieved} inserted={result.inserted} "
        f"updated={result.updated} unchanged={result.unchanged} failed={result.failed} "
        f"window=[{result.window_start.isoformat()}, {result.window_end.isoformat()}) "
        f"duration={result.duration_seconds:.2f}s"
    )
    if result.error:
        print(f"error: {result.error}", file=sys.stderr)
    return 0 if result.status == "success" else 1


def _cmd_stats(args: argparse.Namespace, config: Config) -> int:
    """Run the ``stats`` command.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.
    config : Config
        Application configuration.

    Returns
    -------
    int
        Always 0.
    """
    store = SQLiteStore(config.storage.path)
    try:
        store.initialize()
        provider_name = args.provider or config.retrieval.default_provider
        print(f"papers: {store.count()}")
        checkpoint = store.get_checkpoint(provider_name)
        print(f"checkpoint[{provider_name}]: {checkpoint.isoformat() if checkpoint else 'none'}")
        last = store.get_latest_ingestion_run(provider_name)
        if last:
            print(
                f"last run[{provider_name}]: {last.status} "
                f"retrieved={last.retrieved} inserted={last.inserted} "
                f"updated={last.updated} unchanged={last.unchanged} failed={last.failed} "
                f"started={last.started_at.isoformat()}"
            )
        else:
            print(f"last run[{provider_name}]: none")
    finally:
        store.close()
    return 0


def _cmd_list(args: argparse.Namespace, config: Config) -> int:
    """Run the ``list`` command.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command-line arguments.
    config : Config
        Application configuration.

    Returns
    -------
    int
        0 on success, 2 when ``--limit`` is not positive.
    """
    if args.limit <= 0:
        print("--limit must be positive", file=sys.stderr)
        return 2
    store = SQLiteStore(config.storage.path)
    try:
        store.initialize()
        papers = store.list_recent(limit=args.limit, category=args.category)
    finally:
        store.close()
    if not papers:
        print("No papers stored yet.")
        return 0
    for paper in papers:
        print(
            f"{paper.submitted_at.date()} [{paper.source_id}"
            f"{f'v{paper.source_version}' if paper.source_version else ''}] {paper.title}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the command-line interface.

    Parameters
    ----------
    argv : list of str or None, optional
        Arguments without the program name. Defaults to ``sys.argv[1:]``.

    Returns
    -------
    int
        Exit code: 0 on success, 1 on partial or failed ingestion or an
        unexpected error, 2 on a usage or configuration error.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _setup_logging(config.logging.level, args.verbose)
    try:
        if args.command == "retrieve":
            return _cmd_retrieve(args, config)
        if args.command == "stats":
            return _cmd_stats(args, config)
        if args.command == "list":
            return _cmd_list(args, config)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # unexpected: keep a meaningful exit code
        logger.exception("Command failed")
        print(f"error: {exc}", file=sys.stderr)
        return 1
    parser.print_help()
    return 2

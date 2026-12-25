from pathlib import Path

import pytest

import paper_monitor.cli as cli
from paper_monitor.config import RetrievalConfig
from tests.conftest import FakeProvider, make_paper, utc


def _config_file(tmp_path: Path, db: Path) -> str:
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"storage:\n  backend: sqlite\n  path: {db}\n")
    return str(cfg)


@pytest.fixture
def fake_provider(monkeypatch: pytest.MonkeyPatch) -> FakeProvider:
    provider = FakeProvider([make_paper()])
    monkeypatch.setattr(cli, "create_provider", lambda name, config: provider)
    return provider


def test_retrieve_by_days(
    tmp_path: Path, fake_provider: FakeProvider, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "papers.db"
    rc = cli.main(["--config", _config_file(tmp_path, db), "retrieve", "--days", "7"])
    assert rc == 0
    assert "inserted=1" in capsys.readouterr().out
    assert fake_provider.requests[0].end - fake_provider.requests[0].start == __import__(
        "datetime"
    ).timedelta(days=7)


def test_retrieve_by_date_range(tmp_path: Path, fake_provider: FakeProvider) -> None:
    db = tmp_path / "papers.db"
    rc = cli.main(
        [
            "--config",
            _config_file(tmp_path, db),
            "retrieve",
            "--start",
            "2026-12-01",
            "--end",
            "2026-12-08",
        ]
    )
    assert rc == 0
    req = fake_provider.requests[0]
    assert req.start == utc(2026, 12, 1)
    assert req.end == utc(2026, 12, 9)  # --end date is inclusive


@pytest.mark.parametrize(
    "argv",
    [
        ["retrieve", "--days", "3", "--start", "2026-12-01"],
        ["retrieve", "--incremental", "--days", "3"],
        ["retrieve", "--start", "2026-12-01"],
        ["retrieve", "--end", "2026-12-08"],
        ["retrieve", "--start", "2026-12-08", "--end", "2026-12-01"],
        ["retrieve", "--days", "0"],
        ["retrieve"],  # no window selector
    ],
)
def test_contradictory_arguments_rejected(
    tmp_path: Path, fake_provider: FakeProvider, argv: list[str]
) -> None:
    assert cli.main(["--config", _config_file(tmp_path, tmp_path / "p.db"), *argv]) == 2


def test_retrieve_categories_override(tmp_path: Path, fake_provider: FakeProvider) -> None:
    db = tmp_path / "papers.db"
    assert (
        cli.main(
            [
                "--config",
                _config_file(tmp_path, db),
                "retrieve",
                "--days",
                "1",
                "--categories",
                "cs.RO",
                "cs.AI",
            ]
        )
        == 0
    )
    assert fake_provider.requests[0].provider_filters == {"categories": ["cs.RO", "cs.AI"]}


def test_incremental_uses_checkpoint_with_overlap(
    tmp_path: Path, fake_provider: FakeProvider
) -> None:
    db = tmp_path / "papers.db"
    config_path = _config_file(tmp_path, db)
    assert cli.main(["--config", config_path, "retrieve", "--days", "1"]) == 0
    first_end = fake_provider.requests[0].end
    assert cli.main(["--config", config_path, "retrieve", "--incremental"]) == 0
    second = fake_provider.requests[1]
    from datetime import timedelta

    assert second.start == first_end - timedelta(hours=RetrievalConfig().overlap_hours)
    assert second.end > first_end


def test_incremental_without_checkpoint_uses_lookback(
    tmp_path: Path, fake_provider: FakeProvider
) -> None:
    db = tmp_path / "papers.db"
    assert cli.main(["--config", _config_file(tmp_path, db), "retrieve", "--incremental"]) == 0
    from datetime import timedelta

    assert fake_provider.requests[0].end - fake_provider.requests[0].start == timedelta(
        days=RetrievalConfig().default_lookback_days
    )


def test_dry_run_creates_no_database(tmp_path: Path, fake_provider: FakeProvider) -> None:
    db = tmp_path / "papers.db"
    assert (
        cli.main(["--config", _config_file(tmp_path, db), "retrieve", "--days", "1", "--dry-run"])
        == 0
    )
    assert not db.exists()


def test_stats_and_list(
    tmp_path: Path, fake_provider: FakeProvider, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "papers.db"
    config_path = _config_file(tmp_path, db)
    cli.main(["--config", config_path, "retrieve", "--days", "1"])
    assert cli.main(["--config", config_path, "stats"]) == 0
    assert "papers: 1" in capsys.readouterr().out
    assert cli.main(["--config", config_path, "list", "--limit", "20"]) == 0
    assert "A Title" in capsys.readouterr().out

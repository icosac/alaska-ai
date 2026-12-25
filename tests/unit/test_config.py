from pathlib import Path

import pytest

from paper_monitor.config import Config, load_config


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "config.yaml"
    p.write_text(text)
    return p


def test_defaults_when_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)  # no config/default.yaml here
    cfg = load_config()
    assert isinstance(cfg, Config)
    assert cfg.storage.backend == "sqlite"
    assert cfg.retrieval.default_provider == "arxiv"
    assert cfg.retrieval.providers["arxiv"].categories == (
        "cs.RO",
        "cs.AI",
        "cs.CV",
        "cs.CL",
        "cs.LG",
    )
    assert cfg.retrieval.providers["arxiv"].request_delay_seconds == 3.0


def test_explicit_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "nope.yaml")


def test_full_example_loads(tmp_path: Path) -> None:
    cfg = load_config(
        _write(
            tmp_path,
            """
storage: {backend: sqlite, path: data/papers.db}
retrieval:
  default_provider: arxiv
  default_lookback_days: 7
  overlap_hours: 48
  providers:
    arxiv:
      enabled: true
      categories: [cs.RO, cs.AI]
      page_size: 50
      request_delay_seconds: 3
      max_retries: 2
logging: {level: DEBUG}
""",
        )
    )
    assert cfg.retrieval.providers["arxiv"].page_size == 50
    assert cfg.logging.level == "DEBUG"


@pytest.mark.parametrize(
    "text",
    [
        "retrieval: {default_lookback_days: 0}\n",
        "retrieval: {overlap_hours: -1}\n",
        "storage: {backend: postgres}\n",
        "logging: {level: SHOUTY}\n",
        "retrieval:\n  providers:\n    arxiv: {page_size: 0}\n",
        "retrieval:\n  providers:\n    arxiv: {categories: [not-a-category]}\n",
        "retrieval:\n  providers:\n    arxiv: {categories: []}\n",
        "retrieval:\n  providers:\n    arxiv: {request_delay_seconds: -1}\n",
        "retrieval:\n  providers:\n    arxiv: {enabled: 'yes'}\n",
        "retrieval: {default_provider: unknown}\n",
    ],
)
def test_invalid_configs_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(ValueError):
        load_config(_write(tmp_path, text))

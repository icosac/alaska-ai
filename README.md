<p align='center'>
    <h1 align="center">ALASKA</h1>
    <h2 align="center">Automated Literature Analysis, Synthesis and Knowledge Augmentation</h2>
</p>

<p align='center'>
<a href="https://www.python.org/" target="_blank">
    <img src="https://img.shields.io/badge/python-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54" target="_blank" />
</a>
</p>

A modular Python framework for automated scientific literature
monitoring, personalized paper recommendation and summarization.
This first phase implements the retrieval half of the pipeline:
fetching paper metadata from arXiv, normalizing and deduplicating it,
and storing it in SQLite. Embeddings, LLM ranking, PDF analysis,
digest delivery, scheduling and feedback are deliberately not
implemented yet; the data model and provider/storage interfaces are
designed so those components can consume them without changes here.

## Index

- [Index](#index)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage](#usage)
- [Architecture](#architecture)
- [Tests](#tests)
- [Development](#development)
- [Known limitations](#known-limitations)

## Installation

Python 3.11+.

```bash
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
# or, with pip:
# python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
```

## Configuration

Copy or edit `config/default.yaml` (defaults apply when no file is
found at that path; an explicitly passed `--config` path that does not
exist is an error). Invalid values (non-positive page size, bad
category, unknown backend/provider, bad log level, …) are rejected at
load time.

```yaml
storage:
  backend: sqlite
  path: data/papers.db

retrieval:
  default_provider: arxiv
  default_lookback_days: 7
  overlap_hours: 168
  providers:
    arxiv:
      enabled: true
      categories: [cs.RO, cs.AI, cs.CV, cs.CL, cs.LG]
      page_size: 100
      request_delay_seconds: 3   # arXiv ToU minimum
      max_retries: 3

logging:
  level: INFO
```

No API keys are required.

## Usage

```bash
paper-monitor retrieve --days 7
paper-monitor retrieve --start 2026-12-01 --end 2026-12-08
paper-monitor retrieve --incremental
paper-monitor retrieve --days 3 --categories cs.RO cs.AI
paper-monitor retrieve --days 1 --dry-run   # writes nothing
paper-monitor stats
paper-monitor list --limit 20
paper-monitor --config other.yaml retrieve --days 1
python -m paper_monitor retrieve --days 1   # equivalent
```

Date semantics: `--start`/`--end` are UTC calendar dates; `--start`
is inclusive, `--end` covers its whole day (internally the exclusive
bound is the next midnight). `--days N` is `[now - N days, now)`.
`--incremental` is `[last successful checkpoint - overlap_hours, now)`
(7 days by default, because arXiv can publish a paper several days after
its submission date), falling back to `default_lookback_days` when no
checkpoint exists.
Contradictory combinations (`--days` with `--start`, `--incremental`
with `--days`, only one of `--start`/`--end`) are rejected with exit
code 2. Exit codes: 0 success, 1 partial/failed ingestion, 2 usage or
configuration error.

## Architecture

```
paper-monitor/
├── config/default.yaml
├── src/paper_monitor/
│   ├── cli.py                 # argparse CLI; window resolution only
│   ├── config.py              # YAML loading + validation (dataclasses)
│   ├── models/paper.py        # Paper + RetrievalRequest (provider-agnostic)
│   ├── retrieval/
│   │   ├── base.py            # PaperProvider Protocol, ProviderError
│   │   └── arxiv.py           # arXiv provider (arxiv package)
│   ├── storage/
│   │   ├── base.py            # PaperStore Protocol, IngestionRunRecord
│   │   └── sqlite.py          # SQLite backend, schema v1 (user_version)
│   └── services/ingestion.py  # orchestration: retrieve -> upsert -> checkpoint
└── tests/                     # unit (mocked) + opt-in live integration
```

Pipeline for a run: CLI resolves the window → `IngestionService`
calls `PaperProvider.retrieve(RetrievalRequest)` → provider yields
normalized `Paper` objects → service upserts each idempotently →
service records an `ingestion_runs` row and advances the checkpoint
**only** on full success. A partial failure keeps stored papers but
not the checkpoint, so re-running the window is safe.

Key decisions:

* **Dataclasses, not Pydantic.** No coercion/serialization requirement
  exists yet; dataclasses keep dependencies to `arxiv` + `PyYAML` and
  make validation explicit in `__post_init__`.
* **Protocol interfaces** (`PaperProvider`, `PaperStore`) — structural
  typing, no inheritance needed for new providers/backends.
* **Deduplication** on `(provider, source_id)`, with the arXiv
  version suffix stripped from the canonical id (`2601.12345v2` →
  `2601.12345`, version 2). Older revisions never overwrite newer
  metadata; the original `submitted_at` is preserved on updates.
  Cross-provider deduplication by DOI is future work.
* **Retrieval window** matches `submittedDate` *or* `lastUpdatedDate`,
  so revisions of older papers are captured incrementally. Long ranges
  are split into 7-day API windows; the `arxiv` client's own
  3-second delay and retries are used, with no second retry loop.
* **Schema versioning** via `PRAGMA user_version`; `initialize()` is
  idempotent and refuses databases from a newer schema.

## Tests

```bash
.venv/bin/python -m pytest -q          # unit tests, no network
RUN_INTEGRATION=1 .venv/bin/python -m pytest tests/integration -q
```

## Development

```bash
# once per clone: check every commit and push
.venv/bin/pre-commit install -c .dev-config/.pre-commit-config.yaml
# run the checks by hand (tracked files)
.venv/bin/pre-commit run -c .dev-config/.pre-commit-config.yaml --all-files
.venv/bin/ruff check --fix . && .venv/bin/ruff format .
.venv/bin/pyright
.venv/bin/pytest
.venv/bin/sphinx-build -W docs docs/_build/html   # then open docs/_build/html/index.html
```

The commit hooks run ruff and pyright from `.venv`, so the environment
must be created there. When ruff changes a file, the commit stops:
review the change, `git add` it and commit again. The push hook runs
pytest and stops the push if a test fails.

Docstrings follow the numpy style. The API pages are regenerated from
them on every documentation build.

## Known limitations

* arXiv only; no keyword/semantic filtering at retrieval (by design —
  filtering is a downstream phase).
* Deduplication is per-provider only; the same paper appearing via
  two providers would be stored twice.
* `query_by_date_range` filters on `submitted_at`; category matching
  includes cross-listed categories via a JSON `LIKE`.
* No scheduling, notifications, GUI, or full-text handling.

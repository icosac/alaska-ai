"""YAML configuration with validation.

Dataclasses again (see ``models/paper.py``): configuration is small,
and explicit validation gives clearer errors than a schema library.
Defaults are merged under the YAML file, so a minimal file is valid.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_CATEGORY_RE = re.compile(r"^[a-z][a-z0-9-]*\.[A-Za-z][A-Za-z0-9-]*$")
_LOG_LEVELS = {"CRITICAL", "DEBUG", "ERROR", "INFO", "WARNING"}


def _require_mapping(value: Any, name: str) -> dict[str, Any]:
    """Check that a configuration section is a mapping.

    Parameters
    ----------
    value : Any
        Raw section value from YAML.
    name : str
        Section name used in the error message.

    Returns
    -------
    dict of str to Any
        The section, unchanged.

    Raises
    ------
    ValueError
        If ``value`` is not a mapping.
    """
    if not isinstance(value, dict):
        raise ValueError(f"config section '{name}' must be a mapping, got {type(value).__name__}")
    return value


def _validate_categories(categories: Any) -> tuple[str, ...]:
    """Validate arXiv categories and drop duplicates.

    Parameters
    ----------
    categories : Any
        Raw category list from YAML.

    Returns
    -------
    tuple of str
        Unique categories in their original order.

    Raises
    ------
    ValueError
        If the value is not a non-empty list or a category is malformed.
    """
    if not isinstance(categories, list) or not categories:
        raise ValueError("categories must be a non-empty list")
    seen: list[str] = []
    for cat in categories:
        if not isinstance(cat, str) or not _CATEGORY_RE.match(cat):
            raise ValueError(f"invalid arXiv category: {cat!r}")
        if cat not in seen:
            seen.append(cat)
    return tuple(seen)


def _as_int(value: Any, name: str) -> int:
    """Check that a value is an integer.

    Parameters
    ----------
    value : Any
        Raw value from YAML. Booleans are rejected.
    name : str
        Option name used in the error message.

    Returns
    -------
    int
        The value, unchanged.

    Raises
    ------
    ValueError
        If ``value`` is not an integer.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {value!r}")
    return value


def _as_number(value: Any, name: str) -> float:
    """Check that a value is a number and convert it to float.

    Parameters
    ----------
    value : Any
        Raw value from YAML. Booleans are rejected.
    name : str
        Option name used in the error message.

    Returns
    -------
    float
        The value as a float.

    Raises
    ------
    ValueError
        If ``value`` is not an integer or float.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, got {value!r}")
    return float(value)


@dataclass(frozen=True)
class StorageConfig:
    """Persistence settings.

    Attributes
    ----------
    backend : str
        Storage backend name. Only ``"sqlite"`` is supported.
    path : str
        Database file path. Relative paths resolve against the current
        working directory.
    """

    backend: str = "sqlite"
    path: str = "data/papers.db"


@dataclass(frozen=True)
class ArxivConfig:
    """Settings of the arXiv provider.

    Attributes
    ----------
    enabled : bool
        Whether the provider may be used.
    categories : tuple of str
        arXiv categories to retrieve.
    page_size : int
        Results fetched per API request.
    request_delay_seconds : float
        Minimum delay between API requests.
    max_retries : int
        Number of retries for a failing API request.
    """

    enabled: bool = True
    categories: tuple[str, ...] = ("cs.RO", "cs.AI", "cs.CV", "cs.CL", "cs.LG")
    page_size: int = 100
    request_delay_seconds: float = 3.0
    max_retries: int = 3


@dataclass(frozen=True)
class RetrievalConfig:
    """Retrieval settings shared by all providers.

    Attributes
    ----------
    default_provider : str
        Provider used when none is given on the command line.
    default_lookback_days : int
        Window length of an incremental run without a checkpoint.
    overlap_hours : int
        Hours re-fetched before the checkpoint in an incremental run.
    providers : dict of str to ArxivConfig
        Provider settings, keyed by provider name.
    """

    default_provider: str = "arxiv"
    default_lookback_days: int = 7
    overlap_hours: int = 168
    providers: dict[str, ArxivConfig] = field(default_factory=lambda: {"arxiv": ArxivConfig()})


@dataclass(frozen=True)
class LoggingConfig:
    """Logging settings.

    Attributes
    ----------
    level : str
        Name of a standard :mod:`logging` level.
    """

    level: str = "INFO"


@dataclass(frozen=True)
class Config:
    """Complete application configuration.

    Attributes
    ----------
    storage : StorageConfig
        Persistence settings.
    retrieval : RetrievalConfig
        Retrieval settings.
    logging : LoggingConfig
        Logging settings.
    """

    storage: StorageConfig = StorageConfig()
    retrieval: RetrievalConfig = RetrievalConfig()
    logging: LoggingConfig = LoggingConfig()

    @classmethod
    def defaults(cls) -> Config:
        """Build the default configuration.

        Returns
        -------
        Config
            Configuration with every option at its default.
        """
        return cls()


def load_config(path: str | Path | None = None) -> Config:
    """Load the YAML configuration, falling back to defaults.

    Parameters
    ----------
    path : str or Path or None, optional
        Configuration file. When None, ``config/default.yaml`` is used if
        it exists, and the built-in defaults otherwise.

    Returns
    -------
    Config
        Validated configuration.

    Raises
    ------
    FileNotFoundError
        If an explicitly given ``path`` does not exist.
    ValueError
        If the file content is not a mapping or an option is invalid.
    yaml.YAMLError
        If the file is not valid YAML.
    """
    explicit = path is not None
    candidate = Path(path) if explicit else Path("config/default.yaml")
    if not candidate.exists():
        if explicit:
            raise FileNotFoundError(f"config file not found: {candidate}")
        return Config.defaults()
    with candidate.open() as fh:
        raw = yaml.safe_load(fh) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"config file {candidate} must contain a YAML mapping")
    return Config(
        storage=_parse_storage(raw.get("storage", {})),
        retrieval=_parse_retrieval(raw.get("retrieval", {})),
        logging=_parse_logging(raw.get("logging", {})),
    )


def _parse_storage(raw: Any) -> StorageConfig:
    """Parse the ``storage`` section.

    Parameters
    ----------
    raw : Any
        Raw section value from YAML.

    Returns
    -------
    StorageConfig
        Validated storage settings.

    Raises
    ------
    ValueError
        If the section, backend or path is invalid.
    """
    data = _require_mapping(raw, "storage")
    backend = data.get("backend", "sqlite")
    if backend != "sqlite":
        raise ValueError(f"unsupported storage backend: {backend!r} (only 'sqlite')")
    path = data.get("path", "data/papers.db")
    if not isinstance(path, str) or not path:
        raise ValueError("storage.path must be a non-empty string")
    return StorageConfig(backend="sqlite", path=path)


def _parse_arxiv(raw: Any) -> ArxivConfig:
    """Parse the ``retrieval.providers.arxiv`` section.

    Parameters
    ----------
    raw : Any
        Raw section value from YAML.

    Returns
    -------
    ArxivConfig
        Validated arXiv settings.

    Raises
    ------
    ValueError
        If the section or one of its options is invalid.
    """
    data = _require_mapping(raw, "retrieval.providers.arxiv")
    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("providers.arxiv.enabled must be a boolean")
    categories = _validate_categories(data.get("categories", list(ArxivConfig().categories)))
    page_size = _as_int(data.get("page_size", 100), "providers.arxiv.page_size")
    if page_size <= 0:
        raise ValueError("providers.arxiv.page_size must be positive")
    delay = _as_number(
        data.get("request_delay_seconds", 3.0), "providers.arxiv.request_delay_seconds"
    )
    if delay < 0:
        raise ValueError("providers.arxiv.request_delay_seconds must be >= 0")
    retries = _as_int(data.get("max_retries", 3), "providers.arxiv.max_retries")
    if retries < 0:
        raise ValueError("providers.arxiv.max_retries must be >= 0")
    return ArxivConfig(
        enabled=enabled,
        categories=categories,
        page_size=page_size,
        request_delay_seconds=delay,
        max_retries=retries,
    )


def _parse_retrieval(raw: Any) -> RetrievalConfig:
    """Parse the ``retrieval`` section.

    Parameters
    ----------
    raw : Any
        Raw section value from YAML.

    Returns
    -------
    RetrievalConfig
        Validated retrieval settings. The arXiv provider gets its default
        settings when it is not configured.

    Raises
    ------
    ValueError
        If the section or one of its options is invalid, or a provider is
        unknown.
    """
    data = _require_mapping(raw, "retrieval")
    default_provider = data.get("default_provider", "arxiv")
    if not isinstance(default_provider, str) or not default_provider:
        raise ValueError("retrieval.default_provider must be a non-empty string")
    lookback = _as_int(data.get("default_lookback_days", 7), "retrieval.default_lookback_days")
    if lookback <= 0:
        raise ValueError("retrieval.default_lookback_days must be positive")
    overlap = _as_int(data.get("overlap_hours", 168), "retrieval.overlap_hours")
    if overlap < 0:
        raise ValueError("retrieval.overlap_hours must be >= 0")
    providers_raw = data.get("providers", {})
    providers: dict[str, ArxivConfig] = {}
    if providers_raw is not None:
        if not isinstance(providers_raw, dict):
            raise ValueError("retrieval.providers must be a mapping")
        for name, pdata in providers_raw.items():
            if name == "arxiv":
                providers["arxiv"] = _parse_arxiv(pdata)
            else:
                raise ValueError(f"unknown provider in configuration: {name!r}")
    if "arxiv" not in providers:
        providers["arxiv"] = ArxivConfig()
    if default_provider not in providers:
        raise ValueError(
            f"default_provider {default_provider!r} has no configuration under retrieval.providers"
        )
    return RetrievalConfig(
        default_provider=default_provider,
        default_lookback_days=lookback,
        overlap_hours=overlap,
        providers=providers,
    )


def _parse_logging(raw: Any) -> LoggingConfig:
    """Parse the ``logging`` section.

    Parameters
    ----------
    raw : Any
        Raw section value from YAML.

    Returns
    -------
    LoggingConfig
        Validated logging settings.

    Raises
    ------
    ValueError
        If the section or the level is invalid.
    """
    data = _require_mapping(raw, "logging")
    level = str(data.get("level", "INFO")).upper()
    if level not in _LOG_LEVELS:
        raise ValueError(f"invalid logging level: {level!r}")
    return LoggingConfig(level=level)

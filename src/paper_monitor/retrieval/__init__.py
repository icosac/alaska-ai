"""Paper retrieval providers."""

from __future__ import annotations

from paper_monitor.config import Config
from paper_monitor.retrieval.arxiv import ArxivProvider
from paper_monitor.retrieval.base import PaperProvider, ProviderError

__all__ = ["ArxivProvider", "PaperProvider", "ProviderError", "create_provider"]


def create_provider(name: str, config: Config | None = None) -> PaperProvider:
    """Build a provider by name from loaded configuration.

    Kept here so the CLI and tests share one construction path.

    Parameters
    ----------
    name : str
        Provider name. Only ``"arxiv"`` is supported.
    config : Config or None, optional
        Application configuration holding the provider settings.

    Returns
    -------
    PaperProvider
        Configured provider.

    Raises
    ------
    ValueError
        If the provider is unknown, disabled or not configured. This
        includes omitting ``config``, which leaves arXiv without
        categories.
    """
    if name == "arxiv":
        if config is None:
            return ArxivProvider()
        arxiv_cfg = config.retrieval.providers.get("arxiv")
        if arxiv_cfg is None:
            raise ValueError("no configuration for provider 'arxiv'")
        if not arxiv_cfg.enabled:
            raise ValueError("provider 'arxiv' is disabled in configuration")
        return ArxivProvider(
            categories=list(arxiv_cfg.categories),
            page_size=arxiv_cfg.page_size,
            request_delay_seconds=arxiv_cfg.request_delay_seconds,
            max_retries=arxiv_cfg.max_retries,
        )
    raise ValueError(f"unknown provider: {name!r}")

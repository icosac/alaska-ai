import os
from datetime import timedelta

import pytest

from paper_monitor.models.paper import RetrievalRequest, now_utc
from paper_monitor.retrieval.arxiv import ArxivProvider

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not os.environ.get("RUN_INTEGRATION"),
        reason="live arXiv test; set RUN_INTEGRATION=1 to enable",
    ),
]


def test_live_arxiv_last_day() -> None:
    provider = ArxivProvider(categories=["cs.RO"], page_size=10)
    end = now_utc()
    papers = list(
        provider.retrieve(RetrievalRequest(start=end - timedelta(days=1), end=end, limit=5))
    )
    assert papers
    assert all(p.provider == "arxiv" for p in papers)

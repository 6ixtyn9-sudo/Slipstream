"""Slipstream configuration and research gates."""
from __future__ import annotations

from dataclasses import dataclass

try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv() -> bool:
        return False

load_dotenv()

GAMMA_BASE = "https://gamma-api.polymarket.com"
CLOB_BASE = "https://clob.polymarket.com"
DATA_BASE = "https://data-api.polymarket.com"

REQUEST_DELAY_SEC = 0.35
REQUEST_TIMEOUT_SEC = 30
MAX_RETRIES = 3

GAMMA_PAGE_SIZE = 100
DATA_PAGE_SIZE = 10_000
DATA_V2_PAGE_SIZE = 1_000
DATA_OFFSET_LIMIT = 10_000


@dataclass(frozen=True)
class Gates:
    """Thresholds used by the walk-forward persistence assay."""

    min_trades_rank: int = 30
    min_trades_test: int = 15
    min_markets: int = 5
    min_wilson_lb: float = 0.52
    min_roi: float = 0.00
    split_date: str = "2026-06-01"
    cohort_top_n: int = 50
    min_cohort_edge: float = 0.02


GATES = Gates()

RESOLVED_PRICES = {"0", "1", "0.0", "1.0"}

EXCLUDE_SLUG_PATTERNS: tuple[str, ...] = (
    "jesus",
    "alien",
    "god-",
)


def is_excluded_slug(slug: object) -> bool:
    value = str(slug or "").lower()
    return any(pattern in value for pattern in EXCLUDE_SLUG_PATTERNS)

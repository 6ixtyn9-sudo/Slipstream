"""Read-only adapters for the public Polymarket APIs."""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from slipstream.config import (
    CLOB_BASE,
    DATA_BASE,
    DATA_OFFSET_LIMIT,
    DATA_PAGE_SIZE,
    GAMMA_BASE,
    GAMMA_PAGE_SIZE,
    MAX_RETRIES,
    REQUEST_DELAY_SEC,
    REQUEST_TIMEOUT_SEC,
)

HEADERS = {"User-Agent": "slipstream-research/0.2 (public API, read-only)"}


def _get(url: str, retries: int = MAX_RETRIES) -> Any:
    """GET a JSON endpoint with bounded retry and polite pacing."""
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SEC) as response:
                payload = json.loads(response.read().decode("utf-8", "replace"))
            time.sleep(REQUEST_DELAY_SEC)
            return payload
        except urllib.error.HTTPError as error:
            last_error = error
            if attempt + 1 == retries:
                raise
            retry_after = error.headers.get("Retry-After") if error.headers else None
            try:
                wait = max(1.5 * (attempt + 1), float(retry_after or 0))
            except (TypeError, ValueError):
                wait = 1.5 * (attempt + 1)
            time.sleep(wait)
        except Exception as error:
            last_error = error
            if attempt + 1 == retries:
                raise
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("request failed") from last_error


def fetch_markets(
    limit: int = GAMMA_PAGE_SIZE,
    closed: bool | None = None,
    offset: int = 0,
    recent_first: bool = True,
) -> list[dict]:
    """Return one Gamma market page.

    Gamma currently caps this listing at 100 rows even when a larger limit is
    requested. Callers must advance by the number of rows actually returned.
    ``endDate`` is retained as the ordering field because it is the stable
    public listing order; boundary analysis uses ``closedTime`` for chronology.
    """
    query: dict[str, str | int] = {"limit": limit, "offset": offset}
    if closed is not None:
        query["closed"] = str(closed).lower()
    if recent_first:
        query["order"] = "endDate"
        query["ascending"] = "false"
    payload = _get(f"{GAMMA_BASE}/markets?{urllib.parse.urlencode(query)}")
    return payload if isinstance(payload, list) else []


def _is_closed(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() == "true"


def resolution_of(market: dict) -> int | None:
    """Return the uniquely winning outcome index or ``None``.

    A market is usable only when it is closed and every outcome price is an
    exact binary settlement value. Fractional, all-zero, malformed, and still
    open rows are deliberately excluded rather than guessed.
    """
    if not _is_closed(market.get("closed")):
        return None
    raw_prices = market.get("outcomePrices")
    try:
        prices = json.loads(raw_prices) if isinstance(raw_prices, str) else raw_prices
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(prices, list) or len(prices) < 2:
        return None

    numeric: list[float] = []
    for value in prices:
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number) or number not in (0.0, 1.0):
            return None
        numeric.append(number)

    winners = [index for index, value in enumerate(numeric) if value == 1.0]
    if len(winners) != 1:
        return None
    return winners[0]


def fetch_trades(
    user: str | None = None,
    limit: int = DATA_PAGE_SIZE,
    offset: int = 0,
    market: str | None = None,
    start: int | None = None,
    end: int | None = None,
    taker_only: bool = False,
) -> list[dict]:
    """Return public trades for a user, market, or the public feed.

    ``taker_only=False`` is intentional: wallet attribution needs maker and
    taker fills, not just taker-side rows. ``start`` and ``end`` are epoch
    seconds and make historical windows explicit instead of relying on the
    endpoint's moving default window. User and market filters are mutually
    exclusive at the API; this adapter rejects that combination locally.
    """
    if user and market:
        raise ValueError("user and market filters are mutually exclusive")
    query: dict[str, str | int | bool] = {
        "limit": limit,
        "offset": offset,
        "takerOnly": str(taker_only).lower(),
    }
    if user:
        query["user"] = user
    if market:
        query["market"] = market
    if start is not None:
        query["start"] = start
    if end is not None:
        query["end"] = end
    payload = _get(f"{DATA_BASE}/trades?{urllib.parse.urlencode(query)}")
    return payload if isinstance(payload, list) else []


def fetch_wallet_history(
    user: str,
    max_trades: int = 10_000,
    start: int | None = 1,
    end: int | None = None,
    taker_only: bool = False,
) -> list[dict]:
    """Page one wallet's history inside an optional timestamp window.

    The Data API has a finite offset budget. A caller that needs more than
    that budget must split the time window and call this function again; the
    function fails loudly instead of silently returning a clipped history.
    """
    if max_trades <= 0:
        return []
    rows: list[dict] = []
    offset = 0
    while len(rows) < max_trades:
        page_limit = min(DATA_PAGE_SIZE, max_trades - len(rows))
        if offset > DATA_OFFSET_LIMIT:
            raise RuntimeError(
                f"wallet history exceeded API offset limit {DATA_OFFSET_LIMIT}; split the time window"
            )
        batch = fetch_trades(
            user=user,
            limit=page_limit,
            offset=offset,
            start=start,
            end=end,
            taker_only=taker_only,
        )
        if not batch:
            break
        rows.extend(batch)
        offset += len(batch)
        if len(batch) < page_limit:
            break
    return rows[:max_trades]


def fetch_market_history(
    market: str,
    max_trades: int = 10_000,
    start: int | None = 1,
    end: int | None = None,
    taker_only: bool = False,
) -> list[dict]:
    """Page trades for one condition ID inside an optional time window."""
    if max_trades <= 0:
        return []
    rows: list[dict] = []
    offset = 0
    while len(rows) < max_trades:
        page_limit = min(DATA_PAGE_SIZE, max_trades - len(rows))
        if offset > DATA_OFFSET_LIMIT:
            raise RuntimeError(
                f"market history exceeded API offset limit {DATA_OFFSET_LIMIT}; split the time window"
            )
        batch = fetch_trades(
            market=market,
            limit=page_limit,
            offset=offset,
            start=start,
            end=end,
            taker_only=taker_only,
        )
        if not batch:
            break
        rows.extend(batch)
        offset += len(batch)
        if len(batch) < page_limit:
            break
    return rows[:max_trades]


def fetch_market_batch_history(
    market_ids: list[str],
    max_trades: int = 10_000,
    start: int | None = 1,
    end: int | None = None,
    taker_only: bool = False,
) -> list[dict]:
    """Return trades for several condition IDs in one Data API query."""
    if not market_ids or max_trades <= 0:
        return []
    rows: list[dict] = []
    offset = 0
    market_filter = ",".join(str(condition_id) for condition_id in market_ids)
    while len(rows) < max_trades:
        page_limit = min(DATA_PAGE_SIZE, max_trades - len(rows))
        if offset > DATA_OFFSET_LIMIT:
            raise RuntimeError(
                f"market batch exceeded API offset limit {DATA_OFFSET_LIMIT}; reduce batch size"
            )
        batch = fetch_trades(
            market=market_filter,
            limit=page_limit,
            offset=offset,
            start=start,
            end=end,
            taker_only=taker_only,
        )
        if not batch:
            break
        rows.extend(batch)
        offset += len(batch)
        if len(batch) < page_limit:
            break
    return rows[:max_trades]


def fetch_book(token_id: str) -> dict:
    """Return the current public order book for one token."""
    return _get(f"{CLOB_BASE}/book?{urllib.parse.urlencode({'token_id': token_id})}") or {}


def fetch_reward_markets(limit: int = 500) -> list[dict]:
    """Return reward-eligible markets from the public CLOB endpoint."""
    payload = _get(f"{CLOB_BASE}/sampling-markets?limit={limit}")
    if isinstance(payload, dict):
        return payload.get("data", []) or []
    return payload if isinstance(payload, list) else []

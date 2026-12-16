"""Read-only adapters for the public Polymarket APIs."""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from typing import Any

from slipstream.config import (
    CLOB_BASE,
    DATA_BASE,
    DATA_PAGE_SIZE,
    DATA_V2_PAGE_SIZE,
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
    """Return one legacy offset-based ``/trades`` page.

    Multi-page wallet and market histories use :func:`fetch_trades_v2_page`;
    this helper remains for one-page feed sampling and explicit offset probes.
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


_V2_TRADE_FIELD_ALIASES = {
    "proxy_wallet": "proxyWallet",
    "condition_id": "conditionId",
    "outcome_index": "outcomeIndex",
    "transaction_hash": "transactionHash",
}


def _condition_filter(condition_ids: str | Sequence[str]) -> str:
    """Normalize the SDK-compatible condition_id filter (maximum 20 IDs)."""
    values = condition_ids.split(",") if isinstance(condition_ids, str) else list(condition_ids)
    distinct: list[str] = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("condition_id values must be non-empty strings")
        normalized = value.strip()
        if normalized not in distinct:
            distinct.append(normalized)
    if not distinct:
        raise ValueError("condition_id must contain at least one ID")
    if len(distinct) > 20:
        raise ValueError("condition_id accepts at most 20 distinct IDs")
    return ",".join(distinct)


def fetch_trades_v2_page(
    user: str | None = None,
    condition_id: str | Sequence[str] | None = None,
    start: int | None = None,
    end: int | None = None,
    taker_only: bool = False,
    cursor: str | None = None,
    limit: int = DATA_V2_PAGE_SIZE,
) -> tuple[list[dict], str | None]:
    """Fetch one validated keyset page from the public Data API ``/v2/trades``.

    Returns normalized trade rows and the opaque server cursor for the next
    page (``None`` means the window is complete). The API's cursor must be
    treated as opaque; do not increment offsets or synthesize cursor values.
    """
    if type(limit) is not int or not 1 <= limit <= DATA_V2_PAGE_SIZE:
        raise ValueError(f"limit must be an integer from 1 to {DATA_V2_PAGE_SIZE}")
    if user is not None and (not isinstance(user, str) or not user.strip()):
        raise ValueError("user must be a non-empty string")
    if user and condition_id is not None:
        raise ValueError("user and condition_id filters are mutually exclusive")
    if type(taker_only) is not bool:
        raise ValueError("taker_only must be a boolean")
    for name, value in (("start", start), ("end", end)):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError(f"{name} must be a non-negative integer epoch timestamp")
    if start is not None and end is not None and start > end:
        raise ValueError("start must be less than or equal to end")
    if cursor is not None and (not isinstance(cursor, str) or not cursor):
        raise ValueError("cursor must be a non-empty string")

    query: dict[str, str | int] = {
        "limit": limit,
        "taker_only": str(taker_only).lower(),
    }
    if user:
        query["user"] = user
    if condition_id is not None:
        query["condition_id"] = _condition_filter(condition_id)
    if start is not None:
        query["start"] = start
    if end is not None:
        query["end"] = end
    if cursor is not None:
        query["cursor"] = cursor

    payload = _get(f"{DATA_BASE}/v2/trades?{urllib.parse.urlencode(query)}")
    if not isinstance(payload, dict):
        raise TypeError("Data API /v2/trades response must be an object")
    data = payload.get("data")
    pagination = payload.get("pagination")
    if not isinstance(data, list) or not isinstance(pagination, dict):
        raise TypeError("Data API /v2/trades requires data and pagination fields")
    has_more = pagination.get("has_more")
    if type(has_more) is not bool or "next_cursor" not in pagination:
        raise RuntimeError("Data API /v2/trades returned invalid pagination metadata")
    next_cursor = pagination["next_cursor"]
    if next_cursor is not None and (not isinstance(next_cursor, str) or not next_cursor):
        raise RuntimeError("Data API /v2/trades returned an invalid next_cursor")
    if has_more != (next_cursor is not None):
        raise RuntimeError("Data API /v2/trades has_more and next_cursor disagree")

    rows: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            raise TypeError("Data API /v2/trades data rows must be objects")
        row = dict(item)
        for source, target in _V2_TRADE_FIELD_ALIASES.items():
            if source in row and target not in row:
                row[target] = row[source]
        rows.append(row)
    return rows, next_cursor


def _fetch_trades_v2_history(
    max_trades: int,
    *,
    user: str | None = None,
    condition_id: str | Sequence[str] | None = None,
    start: int | None = 1,
    end: int | None = None,
    taker_only: bool = False,
) -> list[dict]:
    if type(max_trades) is not int:
        raise ValueError("max_trades must be an integer")
    if max_trades <= 0:
        return []

    rows: list[dict] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    while len(rows) < max_trades:
        page_limit = min(DATA_V2_PAGE_SIZE, max_trades - len(rows))
        batch, next_cursor = fetch_trades_v2_page(
            user=user,
            condition_id=condition_id,
            start=start,
            end=end,
            taker_only=taker_only,
            cursor=cursor,
            limit=page_limit,
        )
        remaining = max_trades - len(rows)
        rows.extend(batch[:remaining])
        if next_cursor is None:
            break
        if not batch:
            raise RuntimeError("Data API /v2/trades returned an empty page with has_more=true")
        if next_cursor in seen_cursors:
            raise RuntimeError("Data API /v2/trades repeated a pagination cursor")
        seen_cursors.add(next_cursor)
        cursor = next_cursor
    return rows


def fetch_wallet_history(
    user: str,
    max_trades: int = 10_000,
    start: int | None = 1,
    end: int | None = None,
    taker_only: bool = False,
) -> list[dict]:
    """Fetch a bounded wallet window through Data API keyset pagination.

    ``start`` and ``end`` are explicit epoch-second bounds. ``taker_only=False``
    preserves both maker and taker fills. Unlike the legacy offset route, this
    path has no client-side offset ceiling; it still stops at ``max_trades``.
    """
    return _fetch_trades_v2_history(
        max_trades,
        user=user,
        start=start,
        end=end,
        taker_only=taker_only,
    )


def fetch_market_history(
    market: str,
    max_trades: int = 10_000,
    start: int | None = 1,
    end: int | None = None,
    taker_only: bool = False,
) -> list[dict]:
    """Fetch bounded trades for one condition ID using opaque keyset cursors."""
    return _fetch_trades_v2_history(
        max_trades,
        condition_id=market,
        start=start,
        end=end,
        taker_only=taker_only,
    )


def fetch_market_batch_history(
    market_ids: list[str],
    max_trades: int = 10_000,
    start: int | None = 1,
    end: int | None = None,
    taker_only: bool = False,
) -> list[dict]:
    """Fetch trades for up to 20 condition IDs in one keyset-paginated query."""
    if not market_ids or max_trades <= 0:
        return []
    return _fetch_trades_v2_history(
        max_trades,
        condition_id=market_ids,
        start=start,
        end=end,
        taker_only=taker_only,
    )


def fetch_book(token_id: str) -> dict:
    """Return the current public order book for one token."""
    return _get(f"{CLOB_BASE}/book?{urllib.parse.urlencode({'token_id': token_id})}") or {}


def fetch_reward_markets(limit: int = 500) -> list[dict]:
    """Return reward-eligible markets from the public CLOB endpoint."""
    payload = _get(f"{CLOB_BASE}/sampling-markets?limit={limit}")
    if isinstance(payload, dict):
        return payload.get("data", []) or []
    return payload if isinstance(payload, list) else []

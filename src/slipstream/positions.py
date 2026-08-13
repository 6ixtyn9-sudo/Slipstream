"""Net raw Polymarket trades into scoreable resolved positions."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any

from slipstream.sources.polymarket import resolution_of

_REQUIRED_SKIP_REASONS = ("flat_or_short", "unresolved", "negative_or_zero_cost")


def _new_group() -> dict[str, Any]:
    return {
        "buy_shares": Decimal("0"),
        "sell_shares": Decimal("0"),
        "buy_cost": Decimal("0"),
        "sell_proceeds": Decimal("0"),
        "slug": "",
    }


def _decimal(value: Any) -> Decimal:
    number = Decimal(str(value))
    if not number.is_finite():
        raise InvalidOperation
    return number


def _outcome_index(value: Any) -> int:
    number = _decimal(value)
    if number != number.to_integral_value():
        raise ValueError("outcomeIndex is not integral")
    return int(number)


def build_positions(
    trades: list[dict],
    resolutions: dict[str, int],
) -> tuple[list[dict], dict[str, int]]:
    """Net trades and settle each surviving outcome group.

    ``trades`` are raw rows from the public Data API. The return value is a
    pair ``(positions, skip_counts)``. Required skip reasons count excluded
    groups; malformed rows are counted under ``invalid_trade`` when present.
    """
    groups: defaultdict[tuple[str, int], dict[str, Any]] = defaultdict(_new_group)
    invalid_trade = 0

    for trade in trades:
        condition_id = trade.get("conditionId")
        raw_index = trade.get("outcomeIndex")
        side = str(trade.get("side", "")).strip().upper()
        try:
            if not condition_id or raw_index is None or side not in {"BUY", "SELL"}:
                raise ValueError("missing trade identity or unsupported side")
            outcome_index = _outcome_index(raw_index)
            size = _decimal(trade.get("size"))
            price = _decimal(trade.get("price"))
            if size < 0 or price < 0 or price > 1:
                raise ValueError("size or price outside the public trade domain")
        except (InvalidOperation, TypeError, ValueError, KeyError):
            invalid_trade += 1
            continue

        condition_id = str(condition_id)
        group = groups[(condition_id, outcome_index)]
        if not group["slug"]:
            group["slug"] = str(trade.get("slug") or condition_id)
        if side == "BUY":
            group["buy_shares"] += size
            group["buy_cost"] += size * price
        else:
            group["sell_shares"] += size
            group["sell_proceeds"] += size * price

    skip_counts = {reason: 0 for reason in _REQUIRED_SKIP_REASONS}
    positions: list[dict] = []

    for (condition_id, outcome_index), group in groups.items():
        net_shares = group["buy_shares"] - group["sell_shares"]
        cost = group["buy_cost"] - group["sell_proceeds"]

        if net_shares <= 0:
            skip_counts["flat_or_short"] += 1
            continue
        if condition_id not in resolutions:
            skip_counts["unresolved"] += 1
            continue
        if cost <= 0:
            skip_counts["negative_or_zero_cost"] += 1
            continue

        won = outcome_index == int(resolutions[condition_id])
        positions.append(
            {
                "slug": group["slug"] or condition_id,
                "conditionId": condition_id,
                "outcomeIndex": outcome_index,
                "shares": float(net_shares),
                "cost": float(cost),
                "payout": float(net_shares if won else Decimal("0")),
                "won": won,
            }
        )

    if invalid_trade:
        skip_counts["invalid_trade"] = invalid_trade
    return positions, skip_counts


def resolutions_for(markets: list[dict]) -> dict[str, int]:
    """Map cleanly resolved condition IDs to their winning indices."""
    resolutions: dict[str, int] = {}
    for market in markets:
        condition_id = market.get("conditionId")
        if not condition_id:
            continue
        winner = resolution_of(market)
        if winner is not None:
            resolutions[str(condition_id)] = winner
    return resolutions

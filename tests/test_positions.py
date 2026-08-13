from slipstream.positions import build_positions, resolutions_for


def test_resolutions_for():
    markets = [
        {"conditionId": "c1", "closed": True, "outcomePrices": '["1", "0"]'},
        {"conditionId": "c2", "closed": True, "outcomePrices": '["0", "1"]'},
        {"conditionId": "c3", "closed": True, "outcomePrices": '["0.5", "0.5"]'},
        {"conditionId": "c4", "closed": False, "outcomePrices": '["1", "0"]'},
    ]
    assert resolutions_for(markets) == {"c1": 0, "c2": 1}


def test_build_positions_winning_buy():
    trades = [
        {
            "conditionId": "c1",
            "outcomeIndex": 0,
            "side": "BUY",
            "size": 10,
            "price": 0.4,
            "slug": "m1",
        }
    ]
    positions, skips = build_positions(trades, {"c1": 0})
    assert skips == {"flat_or_short": 0, "unresolved": 0, "negative_or_zero_cost": 0}
    assert positions == [
        {
            "slug": "m1",
            "conditionId": "c1",
            "outcomeIndex": 0,
            "shares": 10.0,
            "cost": 4.0,
            "payout": 10.0,
            "won": True,
        }
    ]


def test_build_positions_losing_buy():
    positions, _ = build_positions(
        [
            {
                "conditionId": "c1",
                "outcomeIndex": 1,
                "side": "BUY",
                "size": 10,
                "price": 0.4,
                "slug": "m1",
            }
        ],
        {"c1": 0},
    )
    assert positions[0]["payout"] == 0.0
    assert positions[0]["won"] is False


def test_build_positions_partial_sell_reduces_shares_and_cost():
    positions, _ = build_positions(
        [
            {"conditionId": "c1", "outcomeIndex": 0, "side": "BUY", "size": 10, "price": 0.4, "slug": "m1"},
            {"conditionId": "c1", "outcomeIndex": 0, "side": "SELL", "size": 5, "price": 0.6, "slug": "m1"},
        ],
        {"c1": 0},
    )
    assert positions[0]["shares"] == 5.0
    assert positions[0]["cost"] == 1.0
    assert positions[0]["payout"] == 5.0


def test_build_positions_full_sell_is_counted_as_flat():
    positions, skips = build_positions(
        [
            {"conditionId": "c1", "outcomeIndex": 0, "side": "BUY", "size": 10, "price": 0.4},
            {"conditionId": "c1", "outcomeIndex": 0, "side": "SELL", "size": 10, "price": 0.6},
        ],
        {"c1": 0},
    )
    assert positions == []
    assert skips["flat_or_short"] == 1


def test_build_positions_unresolved_is_counted():
    positions, skips = build_positions(
        [{"conditionId": "c2", "outcomeIndex": 0, "side": "BUY", "size": 10, "price": 0.4}],
        {"c1": 0},
    )
    assert positions == []
    assert skips["unresolved"] == 1


def test_build_positions_negative_basis_is_counted():
    positions, skips = build_positions(
        [
            {"conditionId": "c1", "outcomeIndex": 1, "side": "BUY", "size": 10, "price": 0.4},
            {"conditionId": "c1", "outcomeIndex": 1, "side": "SELL", "size": 5, "price": 0.9},
        ],
        {"c1": 1},
    )
    assert positions == []
    assert skips["negative_or_zero_cost"] == 1


def test_build_positions_skip_counts_sum_to_excluded_groups():
    trades = [
        {"conditionId": "c1", "outcomeIndex": 0, "side": "BUY", "size": 10, "price": 0.4},
        {"conditionId": "c1", "outcomeIndex": 0, "side": "SELL", "size": 10, "price": 0.6},
        {"conditionId": "c2", "outcomeIndex": 0, "side": "BUY", "size": 10, "price": 0.4},
        {"conditionId": "c1", "outcomeIndex": 1, "side": "BUY", "size": 10, "price": 0.4},
        {"conditionId": "c1", "outcomeIndex": 1, "side": "SELL", "size": 5, "price": 0.9},
    ]
    _, skips = build_positions(trades, {"c1": 1})
    assert skips["flat_or_short"] == 1
    assert skips["unresolved"] == 1
    assert skips["negative_or_zero_cost"] == 1
    assert sum(skips[reason] for reason in ("flat_or_short", "unresolved", "negative_or_zero_cost")) == 3


def test_invalid_trade_is_reported_without_becoming_a_position():
    positions, skips = build_positions(
        [
            {"conditionId": "c1", "outcomeIndex": 0, "side": "HOLD", "size": 10, "price": 0.4},
            {"conditionId": "c1", "outcomeIndex": 0, "side": "BUY", "size": -1, "price": 0.4},
        ],
        {"c1": 0},
    )
    assert positions == []
    assert skips["invalid_trade"] == 2


def test_missing_slug_uses_condition_id_for_market_count():
    positions, _ = build_positions(
        [{"conditionId": "c1", "outcomeIndex": 0, "side": "BUY", "size": 1, "price": 0.5}],
        {"c1": 0},
    )
    assert positions[0]["slug"] == "c1"

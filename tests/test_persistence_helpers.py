from datetime import timezone

from scripts.test_persistence import (
    analyze_calibration,
    dedupe_trades,
    parse_timestamp,
    resolutions_available_by,
    stake_weighted_roi,
)
from slipstream.assay import WalletScore


def make_score(wallet, n_trades, staked, pnl):
    return WalletScore(
        wallet=wallet,
        n_trades=n_trades,
        n_markets=5,
        wins=3,
        win_rate=0.6,
        wilson_lb=0.4,
        shrunk=0.5,
        roi=pnl / staked if staked else 0.0,
        staked=staked,
        pnl=pnl,
        grade="UNGRADED",
    )


def test_parse_timestamp_normalizes_naive_iso_to_utc():
    parsed = parse_timestamp("2026-08-12 12:00:00")
    assert parsed.tzinfo == timezone.utc


def test_dedupe_trades_removes_only_exact_page_overlap():
    trade = {
        "transactionHash": "tx",
        "proxyWallet": "wallet",
        "conditionId": "condition",
        "outcomeIndex": 0,
        "side": "BUY",
        "size": 1,
        "price": 0.5,
        "timestamp": 1,
    }
    other_fill = {**trade, "size": 2}
    assert len(dedupe_trades([trade, trade, other_fill])) == 2


def test_stake_weighted_roi_uses_all_population_scores():
    scores = [make_score("a", 15, 100, 10), make_score("b", 15, 300, -30)]
    roi, count, staked, pnl = stake_weighted_roi(scores, min_trades=15)
    assert count == 2
    assert staked == 400
    assert pnl == -20
    assert roi == -0.05


def test_period_a_excludes_outcomes_not_resolved_by_split():
    markets = [
        {"conditionId": "old", "closedTime": "2026-05-31 23:00:00+00"},
        {"conditionId": "future", "closedTime": "2026-06-02 00:00:00+00"},
    ]
    result = resolutions_available_by(markets, {"old": 0, "future": 1}, 1780272000)
    assert result == {"old": 0}


def test_calibration_bins_do_not_double_count_last_bin():
    markets = [
        {"conditionId": f"c{i}", "closedTime": "2026-06-01 00:00:00+00"}
        for i in range(20)
    ]
    trades = {
        "wallet": [
            {
                "conditionId": f"c{i}",
                "outcomeIndex": 0,
                "timestamp": 1780185600,
                "price": 0.05,
            }
            for i in range(20)
        ]
    }
    result = analyze_calibration(markets, trades, {f"c{i}": 0 for i in range(20)}, 86400)
    assert result["calibration_status"] == "complete"
    assert sum(item["n"] for item in result["calibration_bins"]) == 20

import json
from datetime import timezone

import pytest

import scripts.test_persistence as persistence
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


def set_checkpoint_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(persistence, "CHECKPOINT_PATH", tmp_path / "progress.jsonl")
    monkeypatch.setattr(persistence, "CHECKPOINT_STATE_PATH", tmp_path / "progress.state.json")


def test_checkpoint_watermark_discards_uncommitted_tail(monkeypatch, tmp_path):
    set_checkpoint_paths(monkeypatch, tmp_path)
    signature = "run-signature"
    record = {"kind": "wallet", "wallet": "wallet-a", "status": "ok"}
    persistence.start_checkpoint(signature)
    persistence.append_checkpoint(record, signature)
    committed_size = json.loads(persistence.CHECKPOINT_STATE_PATH.read_text())["committed_bytes"]

    # Simulate a process stopping after the data append but before state replace.
    with persistence.CHECKPOINT_PATH.open("ab") as handle:
        handle.write(b'{"kind":"wallet","wallet":"uncommitted"}\n')

    assert persistence.load_checkpoint(signature) == {"wallet-a": record}
    assert persistence.CHECKPOINT_PATH.stat().st_size == committed_size
    assert b"uncommitted" not in persistence.CHECKPOINT_PATH.read_bytes()


def test_legacy_checkpoint_migrates_complete_lines_and_drops_torn_tail(monkeypatch, tmp_path):
    set_checkpoint_paths(monkeypatch, tmp_path)
    signature = "old-run"
    metadata = {"kind": "meta", "signature": signature}
    record = {"kind": "wallet", "wallet": "wallet-b", "status": "error"}
    complete = (json.dumps(metadata) + "\n" + json.dumps(record) + "\n").encode()
    persistence.CHECKPOINT_PATH.write_bytes(complete + b'{"kind":"wallet"')

    assert persistence.load_checkpoint(signature) == {"wallet-b": record}
    assert persistence.CHECKPOINT_PATH.read_bytes() == complete
    state = json.loads(persistence.CHECKPOINT_STATE_PATH.read_text())
    assert state["signature"] == signature
    assert state["committed_bytes"] == len(complete)


def test_checkpoint_signature_mismatch_does_not_resume_old_records(monkeypatch, tmp_path):
    set_checkpoint_paths(monkeypatch, tmp_path)
    persistence.start_checkpoint("run-a")
    persistence.append_checkpoint(
        {"kind": "wallet", "wallet": "wallet-a", "status": "ok"}, "run-a"
    )

    assert persistence.load_checkpoint("run-b") == {}
    persistence.start_checkpoint("run-b")
    assert persistence.load_checkpoint("run-b") == {}


def test_checkpoint_rejects_corrupt_committed_record(monkeypatch, tmp_path):
    set_checkpoint_paths(monkeypatch, tmp_path)
    signature = "run-signature"
    persistence.start_checkpoint(signature)
    persistence.append_checkpoint(
        {"kind": "wallet", "wallet": "wallet-a", "status": "ok"}, signature
    )
    data = persistence.CHECKPOINT_PATH.read_bytes()
    # Keep the byte count unchanged while breaking JSON inside the committed region.
    record_line = data.find(b'{"kind":', data.find(b"\n") + 1)
    data = data[:record_line] + b"[" + data[record_line + 1 :]
    persistence.CHECKPOINT_PATH.write_bytes(data)

    with pytest.raises(RuntimeError, match="corrupt committed record"):
        persistence.load_checkpoint(signature)

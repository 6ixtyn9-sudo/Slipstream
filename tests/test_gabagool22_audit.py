"""Offline tests for the Gabagool22 audit's on-chain decoding and cache guards."""

import pytest

pytest.importorskip("Crypto.Hash.keccak", reason="install the audit extra to test Keccak topics")

from scripts import audit_gabagool22_tape as audit


def _word(value):
    return f"{int(value):064x}"


def test_topic_hashes_match_the_event_abis():
    assert audit.T_BATCH == "0x4a39dc06d4c0dbc64b70af90fd698a233a518aa5d07e595d983b8c0526c8f7fb"
    assert audit.T_PAYOUT == "0x2682012a4a4f1973119f1c9b90745d1bd91fa2bab387344f044cb3586864d18d"
    assert audit.T_POSITIONS_MERGE == "0x6f13ca62553fcc2bcd2372180a43949c1e4cebba603901ede2f4e14f36b282ca"


def test_transfer_batch_decoder_reads_parallel_id_and_amount_arrays():
    token_a, token_b = 123, 456
    words = [64, 160, 2, token_a, token_b, 2, 1_250_000, 2_500_000]
    data = "0x" + "".join(_word(value) for value in words)

    assert audit._decode_batch(data) == ([token_a, token_b], [1_250_000, 2_500_000])


def test_payout_redemption_decoder_uses_condition_id_and_payout_data_words():
    condition_int = int("a5" * 32, 16)
    condition = "0x" + f"{condition_int:064x}"
    topics = [
        audit.T_PAYOUT,
        "0x" + audit._pad_addr(audit.WALLET),
        "0x" + audit._pad_addr(audit.USDC_E),
        "0x" + "11" * 32,
    ]
    # Non-indexed data: conditionId, offset(indexSets), payout, indexSets length/value.
    data = "0x" + "".join(_word(value) for value in (condition_int, 96, 1_234_567, 1, 1))

    assert audit._decode_payout({"topics": topics, "data": data}) == (
        condition,
        audit.USDC_E.lower(),
        pytest.approx(1.234567),
    )
    assert audit._decode_payout({"topics": topics[:3], "data": data}) is None


def test_positions_merge_decoder_extracts_collateral_and_pair_amount():
    collateral_int = int(audit.USDC_E, 16)
    topics = [
        audit.T_POSITIONS_MERGE,
        "0x" + audit._pad_addr(audit.WALLET),
        "0x" + "00" * 32,
        "0x" + "22" * 32,
    ]
    # Non-indexed data: collateralToken, offset(partition), amount, partition array.
    data = "0x" + "".join(_word(value) for value in (collateral_int, 96, 2_560_000, 1, 1))

    assert audit._decode_positions_merge({"topics": topics, "data": data}) == (
        audit.USDC_E.lower(),
        pytest.approx(2.56),
    )


def test_old_bad_payout_cache_is_not_reused_but_unchanged_v3_filters_are():
    legacy = {"b0": 10, "b1": 20, "complete": True, "logs": []}
    payout_topics = [audit.T_PAYOUT, "0x" + audit._pad_addr(audit.WALLET)]
    unchanged_topics = [audit.T_BATCH, None, "0x" + audit._pad_addr(audit.WALLET)]

    assert not audit._cache_entry_matches(
        legacy, audit.PAYOUT_CACHE_LABEL, audit.CTF, payout_topics, 10, 20
    )
    assert audit._cache_entry_matches(
        legacy, "ctf-out-batch", audit.CTF, unchanged_topics, 10, 20
    )

    current = {
        **legacy,
        "filter_sha256": audit._filter_fingerprint(audit.CTF, payout_topics),
    }
    assert audit._cache_entry_matches(
        current, audit.PAYOUT_CACHE_LABEL, audit.CTF, payout_topics, 10, 20
    )
    assert not audit._cache_entry_matches(
        current, audit.PAYOUT_CACHE_LABEL, audit.CTF, unchanged_topics, 10, 20
    )


def test_rpc_range_errors_shrink_but_invalid_params_do_not():
    assert audit._is_range_limit_error(RuntimeError("query returned more than 10,000 results"))
    assert audit._is_range_limit_error(audit.RpcHttpError(413, "response too large"))
    assert not audit._is_range_limit_error(RuntimeError("invalid params: bad topic"))
    assert audit._is_rate_limit_error(audit.RpcHttpError(429, "rate limit"))


def test_ctf_cash_linkage_requires_same_transaction_hash():
    linkage = audit._ctf_inflow_linkage(
        {"0x1": 2.0, "0x2": 3.0, "0x3": 4.0},
        {"0x1": 10.0, "0x3": 1.0},
        {"0x1"},
    )

    assert linkage == {
        "ctf_tx_count": 3,
        "ctf_cash": 9.0,
        "burn_linked_tx_count": 2,
        "burn_linked_cash": 6.0,
        "without_burn_tx_count": 1,
        "without_burn_cash": 3.0,
        "ledger_unmatched_tx_count": 2,
        "ledger_unmatched_cash": 7.0,
        "ledger_unmatched_burn_linked_tx_count": 1,
        "ledger_unmatched_burn_linked_cash": 4.0,
    }


def test_rpc_reader_preserves_http_status_and_parses_curl_writeout(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        audit.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout=b'{"jsonrpc":"2.0","id":1,"result":"0x123"}\n200',
            stderr=b"",
        ),
    )
    assert audit._rpc("https://rpc.invalid", "eth_blockNumber", []) == "0x123"

    monkeypatch.setattr(
        audit.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout=b'{"error":"rate limit"}\n429',
            stderr=b"",
        ),
    )
    with pytest.raises(audit.RpcHttpError) as err:
        audit._rpc("https://rpc.invalid", "eth_blockNumber", [])
    assert err.value.status == 429
    assert audit._is_rate_limit_error(err.value)

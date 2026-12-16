from urllib.parse import parse_qs, urlsplit

import pytest

from slipstream.sources import polymarket

WALLET = "0x" + "ab" * 20


def page(rows, cursor=None):
    return {
        "data": rows,
        "pagination": {"has_more": cursor is not None, "next_cursor": cursor},
    }


def test_v2_page_uses_sdk_query_contract_and_normalizes_trade_keys(monkeypatch):
    requested = []
    monkeypatch.setattr(
        polymarket,
        "_get",
        lambda url: requested.append(url)
        or page(
            [
                {
                    "proxy_wallet": WALLET,
                    "condition_id": "0xcondition",
                    "outcome_index": 1,
                    "transaction_hash": "0xtx",
                    "side": "BUY",
                    "size": 2.5,
                    "price": 0.4,
                    "timestamp": 123,
                }
            ],
            "opaque cursor/1",
        ),
    )

    rows, next_cursor = polymarket.fetch_trades_v2_page(
        user=WALLET,
        start=100,
        end=200,
        taker_only=False,
        limit=7,
    )

    parsed = urlsplit(requested[0])
    query = parse_qs(parsed.query)
    assert parsed.path == "/v2/trades"
    assert query == {
        "user": [WALLET],
        "start": ["100"],
        "end": ["200"],
        "taker_only": ["false"],
        "limit": ["7"],
    }
    assert rows[0]["proxyWallet"] == WALLET
    assert rows[0]["conditionId"] == "0xcondition"
    assert rows[0]["outcomeIndex"] == 1
    assert rows[0]["transactionHash"] == "0xtx"
    assert rows[0]["condition_id"] == "0xcondition"  # source field retained
    assert next_cursor == "opaque cursor/1"


def test_wallet_history_follows_cursor_and_honors_row_cap(monkeypatch):
    requested = []
    responses = iter(
        [
            page(
                [
                    {"proxy_wallet": WALLET, "condition_id": "a", "outcome_index": 0},
                    {"proxy_wallet": WALLET, "condition_id": "b", "outcome_index": 1},
                ],
                "cursor-2",
            ),
            page([{"proxy_wallet": WALLET, "condition_id": "c", "outcome_index": 0}]),
        ]
    )

    def fake_get(url):
        requested.append(url)
        return next(responses)

    monkeypatch.setattr(polymarket, "_get", fake_get)
    rows = polymarket.fetch_wallet_history(
        WALLET, max_trades=3, start=10, end=20, taker_only=False
    )

    assert [row["conditionId"] for row in rows] == ["a", "b", "c"]
    first = parse_qs(urlsplit(requested[0]).query)
    second = parse_qs(urlsplit(requested[1]).query)
    assert first["limit"] == ["3"]
    assert "cursor" not in first
    assert second["limit"] == ["1"]
    assert second["cursor"] == ["cursor-2"]
    for query in (first, second):
        assert query["user"] == [WALLET]
        assert query["start"] == ["10"]
        assert query["end"] == ["20"]
        assert query["taker_only"] == ["false"]
        assert "offset" not in query


def test_market_history_uses_condition_id_keyset_filter(monkeypatch):
    requested = []
    monkeypatch.setattr(
        polymarket, "_get", lambda url: requested.append(url) or page([])
    )

    assert polymarket.fetch_market_batch_history(["market-a", "market-b"]) == []
    query = parse_qs(urlsplit(requested[0]).query)
    assert query["condition_id"] == ["market-a,market-b"]
    assert "market" not in query
    assert query["start"] == ["1"]


def test_non_advancing_cursor_fails_instead_of_looping(monkeypatch):
    responses = iter(
        [
            page([{"condition_id": "a"}], "same-cursor"),
            page([{"condition_id": "b"}], "same-cursor"),
        ]
    )
    monkeypatch.setattr(polymarket, "_get", lambda _url: next(responses))

    with pytest.raises(RuntimeError, match="repeated a pagination cursor"):
        polymarket.fetch_wallet_history(WALLET, max_trades=10)


def test_empty_page_with_more_data_fails_loudly(monkeypatch):
    monkeypatch.setattr(polymarket, "_get", lambda _url: page([], "cursor-2"))

    with pytest.raises(RuntimeError, match="empty page with has_more=true"):
        polymarket.fetch_wallet_history(WALLET, max_trades=10)


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"data": []},
        {"data": [], "pagination": {"has_more": True, "next_cursor": None}},
        {"data": [], "pagination": {"has_more": False, "next_cursor": "next"}},
        {"data": ["not-an-object"], "pagination": {"has_more": False, "next_cursor": None}},
    ],
)
def test_malformed_v2_page_fails_loudly(monkeypatch, payload):
    monkeypatch.setattr(polymarket, "_get", lambda _url: payload)

    with pytest.raises((RuntimeError, TypeError)):
        polymarket.fetch_trades_v2_page(user=WALLET)


def test_v2_page_validates_caps_and_mutually_exclusive_filters(monkeypatch):
    with pytest.raises(ValueError, match="limit must be"):
        polymarket.fetch_trades_v2_page(limit=polymarket.DATA_V2_PAGE_SIZE + 1)
    with pytest.raises(ValueError, match="mutually exclusive"):
        polymarket.fetch_trades_v2_page(user=WALLET, condition_id="market")
    with pytest.raises(ValueError, match="at most 20"):
        polymarket.fetch_trades_v2_page(condition_id=[f"market-{i}" for i in range(21)])


def test_nonpositive_history_cap_makes_no_request(monkeypatch):
    def unexpected_request(_url):
        raise AssertionError("no request should be made")

    monkeypatch.setattr(polymarket, "_get", unexpected_request)
    assert polymarket.fetch_wallet_history(WALLET, max_trades=0) == []
    assert polymarket.fetch_market_history("market", max_trades=-1) == []

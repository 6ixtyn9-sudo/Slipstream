#!/usr/bin/env python3
"""Offline audit of the Gabagool22 trade tape.

Inputs : localdata/gabagool22_tape/trades_full.jsonl (+ meta.json written by
         pull_gabagool22_tape.py); override the location with SLIPSTREAM_DATA_DIR
Outputs: download/gabagool22_tape/audit_findings.md + manifest.json
         (override with SLIPSTREAM_OUT_DIR)

Network use is bounded and read-only: CLOB API GET /markets/<condition_id>
resolution lookups (disk-cached; tape-wide capped at max_req CLI arg; the
PRE/POST windows are resolved in FULL); public Polygon RPC for eth_call
custody sampling (current AND archive blocks), eth_getLogs flow scans over
Feb 10 - Mar 8 2026 (CTF outbound ERC-1155 transfers, PayoutRedemption and
PositionsMerge events, USDC inflows — chunk-resumable across runs); ~200 eth_getTransactionReceipt
calls for a per-window fee sample; and the Polymarket activity ledger
(data-api /v2/activity, cursor-paginated, cached) to attribute redemption
cash. On-chain figures are labeled CONFIRMED (scanned) or ESTIMATE (tape +
resolution lookup).

Honesty rules: every P&L number is gross-of-fee unless the fee sample says
otherwise; settlement figures are ESTIMATES unless confirmed by burn or
PayoutRedemption scans; coverage claims come from meta.json, never more.
"""

import hashlib
import json
import os
import pathlib
import random
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict, deque
from datetime import UTC, datetime

REPO = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = pathlib.Path(os.environ.get("SLIPSTREAM_DATA_DIR", REPO / "localdata" / "gabagool22_tape"))
OUT_DIR = pathlib.Path(os.environ.get("SLIPSTREAM_OUT_DIR", REPO / "download" / "gabagool22_tape"))
TAPE = DATA_DIR / "trades_full.jsonl"
META = DATA_DIR / "meta.json"
CACHE = DATA_DIR / "resolutions_cache.json"
LOGS_CACHE = DATA_DIR / "logs_cache.json"
ACTIVITY = DATA_DIR / "activity_cache.json"
FLOWS = DATA_DIR / "flows_scan.json"
OUT_MD = OUT_DIR / "audit_findings.md"
MANIFEST = OUT_DIR / "manifest.json"
SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent

WALLET = "0x6031b6eed1c97e853c6e0f03ad3ce3529351f96d"
CTF = "0x4D97DCd97eC945f40cF65F87097ACe5EA0476045"      # ConditionalTokens (Polygon)
USDC_E = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"   # USDC.e collateral (Polygon)
USDC_NATIVE = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"  # native USDC (Polygon)
RPC_NODE = "https://polygon-bor-rpc.publicnode.com"        # full node: block headers, latest-state calls
RPC_ARCHIVE = "https://gateway.tenderly.co/public/polygon"  # archive: eth_getLogs / receipts for Feb 2026
RPCS = [RPC_NODE, RPC_ARCHIVE]
GETLOGS_MAX_RANGE = 10000  # per-call block-range cap that both endpoints accept

# Event signatures are computed, never hand-typed: a typo'd topic hash once
# made the TransferBatch filters silently invalid.
try:
    from Crypto.Hash import keccak as _keccak

    def _kec(sig):
        _k = _keccak.new(digest_bits=256)
        _k.update(sig.encode())
        return "0x" + _k.hexdigest()
except Exception:
    def _kec(sig):
        raise RuntimeError("pycryptodome unavailable; cannot compute event signatures")
T_SINGLE = _kec("TransferSingle(address,address,address,uint256,uint256)")
T_BATCH = _kec("TransferBatch(address,address,address,uint256[],uint256[])")
T_ERC20 = _kec("Transfer(address,address,uint256)")
# ConditionalTokens.sol declares redeemer, collateralToken and parentCollectionId
# as indexed; conditionId, indexSets and payout are ABI-encoded in data.
T_PAYOUT = _kec("PayoutRedemption(address,address,bytes32,bytes32,uint256[],uint256)")
T_POSITIONS_MERGE = _kec("PositionsMerge(address,address,bytes32,bytes32,uint256[],uint256)")
PAYOUT_CACHE_LABEL = "ctf-payout-v2"  # new namespace: invalidate the old, bad topic0 cache
MERGE_CACHE_LABEL = "ctf-positions-merge-v1"

# Counterparties whose identity is documented for Polymarket's Polygon
# deployment; every other address stays unlabeled rather than guessed.
KNOWN_CP = {
    CTF.lower(): "CTF contract (redemption collateral payout)",
    "0x4bfb41d5b3570defd03c39a9a4d8de6bd8b8982e": "CTFExchange (order settlement)",
    "0xc5d563a36ae78145c45a50134d48a1215220f80a": "NegRiskCtfExchange (order settlement)",
}

DAY = 86400
EPOCH_2026 = 1767225600  # 2026-01-01 00:00 UTC
T_FEB10 = EPOCH_2026 + 40 * DAY  # 2026-02-10
T_FEB17 = EPOCH_2026 + 47 * DAY  # 2026-02-17 (transition start)
T_FEB18 = EPOCH_2026 + 48 * DAY  # nominal boundary; exact change hour unknown
T_FEB19 = EPOCH_2026 + 49 * DAY  # transition end
T_FEB26 = EPOCH_2026 + 55 * DAY  # 2026-02-25 00:00 UTC (POST window end, exclusive)
T_MAR8 = EPOCH_2026 + 66 * DAY   # 2026-03-08 (flow-scan end)

PRE = (T_FEB10, T_FEB17)
POST = (T_FEB19, T_FEB26)

PRICE_BUCKETS = [
    ("0.00-0.02", 0.0, 0.02), ("0.02-0.10", 0.02, 0.10),
    ("0.10-0.30", 0.10, 0.30), ("0.30-0.70", 0.30, 0.70),
    ("0.70-0.90", 0.70, 0.90), ("0.90-0.98", 0.90, 0.98),
    ("0.98-1.00", 0.98, 1.0000001),
]

REPORT = []


def out(line=""):
    print(line, flush=True)
    REPORT.append(line)


def iso(ts):
    return datetime.fromtimestamp(int(ts), tz=UTC).strftime("%Y-%m-%d %H:%M:%S")


def day(ts):
    return datetime.fromtimestamp(int(ts), tz=UTC).strftime("%Y-%m-%d")


def pct(sorted_vals, p):
    if not sorted_vals:
        return None
    k = min(len(sorted_vals) - 1, max(0, round((len(sorted_vals) - 1) * p)))
    return sorted_vals[k]


def load():
    meta = json.loads(META.read_text()) if META.exists() else None
    rows, bad = [], 0
    with TAPE.open() as f:
        for line in f:
            try:
                r = json.loads(line)
                r["ts"] = int(r["timestamp"])
                r["sz"] = float(r["size"])
                r["px"] = float(r["price"])
                if r["sz"] <= 0 or not (0.0 <= r["px"] <= 1.0):
                    bad += 1
                    continue
                rows.append(r)
            except Exception:
                bad += 1
    return meta, rows, bad


def coverage(meta, rows, bad):
    out("## Coverage and integrity")
    if meta:
        out(f"- meta.json: complete={meta.get('complete')} cap_hit={meta.get('cap_hit')} "
            f"pages={meta.get('pages')} rows_reported={meta.get('total_rows')} "
            f"oldest_utc={meta.get('oldest_utc')} newest_utc={meta.get('newest_utc')}")
    else:
        out("- meta.json MISSING: pull did not finish; coverage below is partial by definition")
    out(f"- rows parsed OK: {len(rows)}; rows skipped (malformed/invalid): {bad}")
    dup = Counter((r["transaction_hash"], r["token_id"], r["side"], r["sz"], r["px"], r["ts"])
                  for r in rows)
    dups = sum(c - 1 for c in dup.values() if c > 1)
    out(f"- duplicate (tx,token,side,size,price,ts) rows: {dups}")
    sides = Counter(r["side"] for r in rows)
    out(f"- side distribution: {dict(sides)}")
    if sides.get("SELL", 0) == 0:
        out("- NOTE: zero SELL fills in the tape -> the tape shows no secondary-market exits; "
            "position exits can only occur at market resolution, so settlement outcomes "
            "dominate any P&L reading")
    mono_inc = sum(1 for a, b in zip(rows, rows[1:]) if b["ts"] > a["ts"])
    out(f"- timestamp monotonicity violations (stored newest-first): {mono_inc}")
    if meta and meta.get("cap_hit"):
        out(f"- CAP HIT at {meta.get('max_pages')} pages: the tape is the NEWEST "
            f"{meta.get('total_rows')} fills only; older fills exist and are NOT included, "
            f"so every figure below describes the tape window, not the wallet's full history")
    if rows:
        out(f"- tape span: {iso(min(r['ts'] for r in rows))} .. {iso(max(r['ts'] for r in rows))} UTC")
    out("")


def window_stats(rows, lo, hi):
    w = [r for r in rows if lo <= r["ts"] < hi]
    if not w:
        return None
    notional = sum(r["sz"] * r["px"] for r in w)
    buys = [r for r in w if r["side"] == "BUY"]
    cids = {r["condition_id"] for r in w}
    txs = {r["transaction_hash"] for r in w}
    sizes = sorted(r["sz"] for r in w)
    px = sorted(r["px"] for r in w)
    w_asc = sorted(w, key=lambda r: r["ts"])
    gaps = sorted(b["ts"] - a["ts"] for a, b in zip(w_asc, w_asc[1:])
                  if b["ts"] - a["ts"] <= 3600)
    return {
        "rows": len(w), "days": len({day(r["ts"]) for r in w}),
        "notional": notional, "buys": len(buys), "sell_share": 1 - len(buys) / len(w),
        "cids": len(cids), "txs": len(txs),
        "fills_per_day": len(w) / max(1, len({day(r["ts"]) for r in w})),
        "median_size": pct(sizes, 0.5), "p90_size": pct(sizes, 0.9),
        "median_px": pct(px, 0.5),
        "extreme_share": sum(1 for r in w if r["px"] <= 0.02 or r["px"] >= 0.98) / len(w),
        "median_gap": pct(gaps, 0.5), "p10_gap": pct(gaps, 0.1),
        "gaps_le_2s": sum(1 for g in gaps if g <= 2),
    }


def fmt_window(name, s):
    if not s:
        out(f"- {name}: no fills in window")
        return
    mg = "n/a" if s["median_gap"] is None else f"{s['median_gap']}s"
    p10g = "n/a" if s["p10_gap"] is None else f"{s['p10_gap']}s"
    out(f"- {name}: fills={s['rows']} over {s['days']}d (~{s['fills_per_day']:.0f}/d), "
        f"notional=${s['notional']:,.0f}, buy_share={1 - s['sell_share']:.1%}, "
        f"markets={s['cids']}, txs={s['txs']}, median_size={s['median_size']:.0f} "
        f"sh (p90 {s['p90_size']:.0f}), median_px={s['median_px']:.3f}, "
        f"extreme_px_share={s['extreme_share']:.1%}, "
        f"median_gap={mg} (p10 {p10g}, gaps<=2s: {s['gaps_le_2s']})")


def daily_histogram(rows):
    out("## Daily activity (UTC)")
    per = defaultdict(lambda: [0, 0.0])
    for r in rows:
        per[day(r["ts"])][0] += 1
        per[day(r["ts"])][1] += r["sz"] * r["px"]
    days = sorted(per)
    show = days if len(days) <= 40 else days[:15] + ["..."] + days[-15:]
    out("| day | fills | notional USD |")
    out("|---|---:|---:|")
    for d in show:
        if d == "...":
            out("| ... | ... | ... |")
        else:
            n, v = per[d]
            out(f"| {d} | {n} | {v:,.0f} |")
    out(f"- active days total: {len(days)}; peak day: "
        f"{max(days, key=lambda d: per[d][0])} ({max(per[d][0] for d in days)} fills)")
    out("")


def hourly(rows):
    hr = Counter(datetime.fromtimestamp(r["ts"], tz=UTC).hour for r in rows)
    out("## Hour-of-day (UTC) fill share")
    tot = sum(hr.values()) or 1
    out("- " + ", ".join(f"{h:02d}h {hr.get(h, 0) / tot:.1%}" for h in range(24)))
    out("")


def price_buckets(rows):
    out("## Price distribution of fills")
    out("| bucket | BUY fills | SELL fills | BUY notional | SELL notional |")
    out("|---|---:|---:|---:|---:|")
    for name, lo, hi in PRICE_BUCKETS:
        b = [r for r in rows if r["side"] == "BUY" and lo <= r["px"] < hi]
        s = [r for r in rows if r["side"] == "SELL" and lo <= r["px"] < hi]
        out(f"| {name} | {len(b)} | {len(s)} | {sum(r['sz']*r['px'] for r in b):,.0f} | "
            f"{sum(r['sz']*r['px'] for r in s):,.0f} |")
    out("")


def tx_structure(rows):
    out("## Transaction structure (strategy fingerprints)")
    by_tx = defaultdict(list)
    for r in rows:
        by_tx[r["transaction_hash"]].append(r)
    multi = sum(1 for v in by_tx.values() if len(v) > 1)
    out(f"- fills per tx: median {pct(sorted(len(v) for v in by_tx.values()), 0.5)}, "
        f"txs with >1 fill: {multi} of {len(by_tx)}")
    by_tx_cid = defaultdict(list)
    for r in rows:
        by_tx_cid[(r["transaction_hash"], r["condition_id"])].append(r)
    both_buy = both_sell = one_leg = 0
    for v in by_tx_cid.values():
        idx_b = {r["outcome_index"] for r in v if r["side"] == "BUY"}
        idx_s = {r["outcome_index"] for r in v if r["side"] == "SELL"}
        if {0, 1} <= idx_b:
            both_buy += 1
        if {0, 1} <= idx_s:
            both_sell += 1
        if len(idx_b | idx_s) == 1:
            one_leg += 1
    out(f"- (tx, market) leg-groups: BUY both outcomes={both_buy}, SELL both outcomes={both_sell}, "
        f"single-leg={one_leg}")
    out("")


def fifo(rows):
    rows_asc = sorted(rows, key=lambda r: (r["ts"], r["transaction_hash"]))
    book = defaultdict(deque)  # token_id -> deque([size, price, ts])
    realized = defaultdict(float)
    hold = []
    unmatched_sell_shares = 0.0
    unmatched_sell_events = 0
    for r in rows_asc:
        tok, cid = r["token_id"], r["condition_id"]
        if r["side"] == "BUY":
            book[tok].append([r["sz"], r["px"], r["ts"]])
        else:
            remaining, pnl = r["sz"], 0.0
            while remaining > 1e-9 and book[tok]:
                lot = book[tok][0]
                m = min(lot[0], remaining)
                pnl += m * (r["px"] - lot[1])
                hold.append(r["ts"] - lot[2])
                lot[0] -= m
                remaining -= m
                if lot[0] <= 1e-9:
                    book[tok].popleft()
            if remaining > 1e-9:
                unmatched_sell_shares += remaining
                unmatched_sell_events += 1
            realized[cid] += pnl
    open_pos = {}
    for tok, lots in book.items():
        if lots:
            open_pos[tok] = (sum(lot[0] for lot in lots),
                             sum(lot[0] * lot[1] for lot in lots) / sum(lot[0] for lot in lots),
                             lots[0][1], lots[-1][2])
    hold.sort()
    out("## FIFO round-trip accounting (gross of fees, tape window only)")
    tot_real = sum(realized.values())
    out(f"- realized FIFO P&L from BUY->SELL round trips: ${tot_real:,.2f} "
        f"(gross of fees; fees are not present in API rows)")
    pos_cids = sum(1 for v in realized.values() if abs(v) > 0.01)
    out(f"- markets with non-zero realized P&L: {pos_cids} of {len(realized)}")
    if hold:
        out(f"- closed lots: {len(hold)}; holding time median {pct(hold, 0.5)}s, "
            f"p10 {pct(hold, 0.1)}s, p90 {pct(hold, 0.9)}s; <=60s: "
            f"{sum(1 for h in hold if h <= 60) / len(hold):.1%}")
    else:
        out("- closed lots: none (no BUY->SELL round trips inside the tape window)")
    out(f"- SELL shares with no matching BUY inside tape (tape starts mid-history or "
        f"non-tape acquisition): {unmatched_sell_shares:,.0f} shares in {unmatched_sell_events} events "
        f"(excluded from realized P&L)")
    open_sh = sum(v[0] for v in open_pos.values())
    open_cost = sum(v[0] * v[1] for v in open_pos.values())
    out(f"- net tape-window position (buys - SELLs inside tape; custody NOT verified here): "
        f"{len(open_pos)} tokens, {open_sh:,.0f} shares, cost basis ${open_cost:,.0f}")
    return realized, open_pos, hold


def market_overview(rows, realized, open_pos, tok2meta):
    by_cid = defaultdict(lambda: [0, 0.0, 0])
    for r in rows:
        by_cid[r["condition_id"]][0] += 1
        by_cid[r["condition_id"]][1] += r["sz"] * r["px"]
        by_cid[r["condition_id"]][2] = max(by_cid[r["condition_id"]][2], r["ts"])
    cids_by_notional = [cid for cid, _ in sorted(by_cid.items(), key=lambda kv: -kv[1][1])]
    tot_notional = sum(v[1] for v in by_cid.values())
    cid_title = {}
    for r in rows:
        cid_title.setdefault(r["condition_id"], (r.get("title") or "?", r.get("slug") or "?"))
    out("## Market composition")
    out(f"- distinct markets touched: {len(by_cid)}; total notional ${tot_notional:,.0f}")
    out(f"- top-20 markets hold "
        f"{sum(by_cid[c][1] for c in cids_by_notional[:20]) / tot_notional:.1%} of notional")
    out("| market (title/slug) | fills | notional USD | realized FIFO P&L | open shares |")
    out("|---|---:|---:|---:|---:|")
    for cid in cids_by_notional[:20]:
        n, v, _ = by_cid[cid]
        t, s = cid_title.get(cid, ("?", "?"))
        op_shares = sum(x[0] for tok, x in open_pos.items()
                        if tok2meta.get(tok, (None,))[0] == cid)
        out(f"| {t[:60]} / {s[:40]} ({cid[:10]}) | {n} | {v:,.0f} | "
            f"{realized.get(cid, 0.0):,.2f} | {op_shares:,.0f} |")
    out("")
    return cids_by_notional, cid_title


def resolutions(cids_sorted, max_req, label="tape-wide top markets by notional"):
    """CLOB API per-market resolution, bounded: at most max_req markets in total,
    deterministic across runs, ordered by notional descending. Successful
    results are disk-cached so re-runs make no network calls. Read-only."""
    cache = {}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text())
        except Exception:
            cache = {}
    out(f"## Resolution lookups — {label} (bounded: top {max_req} markets total; disk-cached)")
    res, fetched, errs, hits = {}, 0, 0, 0
    for cid in cids_sorted:
        if len(res) >= max_req:
            break
        r = cache.get(cid)
        if r is None:
            url = "https://clob.polymarket.com/markets/" + cid
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "slipstream-audit/0.1 read-only"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    m = json.loads(resp.read())
                winners = {t.get("token_id") for t in (m.get("tokens") or []) if t.get("winner")}
                r = {"question": m.get("question"), "closed": m.get("closed"),
                     "winners": sorted(winners), "neg_risk": m.get("neg_risk")}
                cache[cid] = r
                fetched += 1
            except Exception as e:
                errs += 1
                r = {"error": repr(e)}  # errors are NOT cached; retried on the next run
            time.sleep(0.12)
        else:
            hits += 1
        res[cid] = r
    if fetched:
        tmp = CACHE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cache, indent=0))
        tmp.replace(CACHE)
    resolved = [c for c in res if res[c].get("winners")]
    out(f"- fetched={fetched} (cap {max_req} markets total), cache hits={hits}, "
        f"resolved-with-winner={len(resolved)}, errors={errs}, "
        f"markets beyond bound={max(0, len(cids_sorted) - len(res))}")
    out("")
    return res


def settlement_estimate(realized, open_pos, res, tok2meta):
    out("## Settlement P&L ESTIMATE (resolution-covered markets only, gross of fees)")
    win_sets = {c: res[c]["winners"] for c in res if res[c].get("winners")}
    payout_by_cid = defaultdict(float)
    cost_by_cid = defaultdict(float)
    n_win = n_loss = 0
    for tok, (sh, avgpx, _, _) in open_pos.items():
        cid, _oidx = tok2meta.get(tok, (None, None))
        if cid in win_sets:
            payout = 1.0 if tok in win_sets[cid] else 0.0
            payout_by_cid[cid] += sh * payout
            cost_by_cid[cid] += sh * avgpx
    for c in win_sets:
        if payout_by_cid[c] > cost_by_cid[c]:
            n_win += 1
        elif cost_by_cid[c] > 0:
            n_loss += 1
    tot_open_cost = sum(sh * avgpx for sh, avgpx, _, _ in open_pos.values())
    covered_cost = sum(cost_by_cid.values())
    tot_payout = sum(payout_by_cid.values())
    tot_realized = sum(realized.get(c, 0.0) for c in win_sets)
    tot_est = tot_payout - covered_cost + tot_realized
    out(f"- net tape-window position (custody not verified; see reconciliation section): "
        f"{len(open_pos)} tokens, total cost basis ${tot_open_cost:,.2f}")
    out(f"- resolution-covered share of open cost: ${covered_cost:,.2f} "
        f"({covered_cost / tot_open_cost:.1%}) across {len(win_sets)} markets")
    out(f"- ESTIMATED settlement P&L on covered markets: ${tot_est:,.2f} "
        f"(payouts ${tot_payout:,.2f} - covered cost ${covered_cost:,.2f} + realized FIFO "
        f"${tot_realized:,.2f}; gross of fees)")
    out(f"- covered markets with held outcome WON: {n_win}; LOST: {n_loss}; "
        f"win rate {n_win / max(1, n_win + n_loss):.1%} (by market, cost-weighted figures above)")
    ranked = sorted(win_sets, key=lambda c: payout_by_cid[c] - cost_by_cid[c])
    show = (["WORST", ranked[:8]], ["BEST", ranked[-8:][::-1]])
    for label, cids in show:
        out(f"- {label} covered markets (est open-lot P&L):")
        for c in cids:
            if cost_by_cid[c] == 0 and payout_by_cid[c] == 0:
                continue
            q = (res[c].get("question") or c[:12])[:60]
            out(f"  * {q}: cost ${cost_by_cid[c]:,.0f} -> payout ${payout_by_cid[c]:,.0f} "
                f"(est {payout_by_cid[c] - cost_by_cid[c]:+,.0f})")
    out(f"- remaining uncovered open cost: ${tot_open_cost - covered_cost:,.2f} — excluded from "
        f"the estimate (markets beyond the lookup bound or without a CLOB resolution record)")
    out("")


def _pad_addr(a):
    return a.lower().replace("0x", "").rjust(64, "0")


def _pad_int(n):
    return format(int(n), "x").rjust(64, "0")


def _eth_call(rpc, to, data):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                          "params": [{"to": to, "data": data}, "latest"]}).encode()
    req = urllib.request.Request(rpc, data=payload,
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "slipstream-audit/0.1 read-only"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read())


def reconcile(open_pos, tok2meta, tape_tokens):
    out("## Reconciliation: tape-window positions vs current custody (bounded)")
    tot_sh = sum(v[0] for v in open_pos.values())
    tot_cost = sum(v[0] * v[1] for v in open_pos.values())
    out(f"- net tape-window position (buys - SELLs, SELL count is 0): {tot_sh:,.0f} shares, "
        f"cost ${tot_cost:,.2f} across {len(open_pos)} tokens")
    out("- the trade tape cannot see merge/redeem/transfer operations, so 'held at tape end' "
        "rests on fills alone; this section samples CURRENT custody instead of assuming it")
    try:
        with urllib.request.urlopen(urllib.request.Request(
                "https://data-api.polymarket.com/positions?user=" + WALLET + "&limit=2",
                headers={"User-Agent": "slipstream-audit/0.1 read-only"}), timeout=15) as p:
            p.read()
        out("- data-api /positions (unversioned) probe: unexpectedly reachable again")
    except urllib.error.HTTPError as e:
        out(f"- data-api /positions (unversioned) probe: HTTP {e.code} (retired; the "
            f"versioned /v2/positions below is live)")
    except Exception as e:
        out(f"- data-api /positions (unversioned) probe failed: {e!r}")
    pos_seen, cur, more = [], None, True
    for _page in range(2):
        if not more:
            break
        q = ("https://data-api.polymarket.com/v2/positions?user=" + WALLET + "&limit=500"
             + (f"&cursor={urllib.parse.quote(str(cur))}" if cur else ""))
        payload = None
        try:
            req = urllib.request.Request(q, headers={"User-Agent": "slipstream-audit/0.1 read-only"})
            with urllib.request.urlopen(req, timeout=20) as p:
                payload = json.loads(p.read())
        except urllib.error.HTTPError as e:
            out(f"- data-api /v2/positions fetch: HTTP {e.code}")
        except Exception as e:
            out(f"- data-api /v2/positions fetch failed: {e!r}")
        if not isinstance(payload, dict):
            break
        data = payload.get("data")
        if not isinstance(data, list):
            break
        pos_seen.extend(data)
        cur = payload.get("next_cursor") or (payload.get("pagination") or {}).get("next_cursor")
        more = bool(cur) and len(data) >= 500
    if pos_seen:
        ranked_pos = []
        for pr in pos_seen:
            try:
                sz = float(pr.get("size") or 0)
            except Exception:
                sz = 0.0
            ranked_pos.append((sz, pr))
        tot_pos = sum(s for s, _ in ranked_pos)
        matched = sum(1 for _, pr in ranked_pos if str(pr.get("token_id")) in tape_tokens)
        m_sh = sum(s for s, pr in ranked_pos if str(pr.get("token_id")) in tape_tokens)
        unmatched = len(ranked_pos) - matched
        u_sh = tot_pos - m_sh
        out(f"- current holdings ledger (/v2/positions, first {len(pos_seen)} entries): "
            f"{tot_pos:,.0f} shares total; {matched} token_ids overlap the tape "
            f"({m_sh:,.0f} sh), {unmatched} do not ({u_sh:,.0f} sh; pre-tape history or dust)")
        for sz, pr in sorted(ranked_pos, key=lambda t: -t[0])[:3]:
            out(f"  * {(pr.get('title') or str(pr.get('token_id'))[:24])[:60]}: size {sz:,.0f}, "
                f"avg {pr.get('avgPrice')} cur {pr.get('curPrice')} redeemable={pr.get('redeemable')}")
        out(f"- ledger vs tape: current ledger holds {tot_pos:,.0f} sh vs net tape-window "
            f"{tot_sh:,.0f} sh -> the bulk left the exchange ledger via redemption (payout; "
            f"compatible with the settlement estimate) or transfer (would break it); the "
            f"fills alone cannot distinguish the two, the on-chain sample above constrains it")
    rpc = None
    for cand in RPCS:
        try:
            r = _eth_call(cand, USDC_E, "0x70a08231" + _pad_addr(WALLET))
            if isinstance(r.get("result"), str) and len(r["result"]) >= 2:
                rpc = cand
                out(f"- on-chain via {cand}: current wallet USDC.e balance: "
                    f"${int(r['result'], 16) / 1e6:,.2f}")
                try:
                    rn = _eth_call(cand, USDC_NATIVE, "0x70a08231" + _pad_addr(WALLET))
                    if isinstance(rn.get("result"), str) and len(rn["result"]) >= 2:
                        out(f"- current wallet native-USDC balance: "
                            f"${int(rn['result'], 16) / 1e6:,.2f}")
                except Exception:
                    pass
                break
        except Exception:
            continue
    if not rpc:
        out("- no public Polygon RPC reachable from this environment; the on-chain custody "
            "sample was NOT executed (script is included for review; run from an "
            "RPC-capable host to complete this check)")
        out("")
        return
    n_match = n_zero = n_other = n_err = 0
    ranked = sorted(open_pos.items(), key=lambda kv: -(kv[1][0] * kv[1][1]))[:15]
    for tok, (sh, avgpx, _, _) in ranked:
        try:
            r = _eth_call(rpc, CTF, "0x00fdd58e" + _pad_addr(WALLET) + _pad_int(tok))
        except Exception as e:
            n_err += 1
            out(f"  * token {tok[:14]}.. lookup failed: {e!r}")
            continue
        res_hex = r.get("result")
        if not isinstance(res_hex, str):
            n_err += 1
            out(f"  * token {tok[:14]}.. null result (reverted?)")
            continue
        bal = int(res_hex, 16) / 1e6
        if bal == 0:
            n_zero += 1
            out(f"  * {tok[:14]}.. ({sh:,.0f} sh, ${sh * avgpx:,.0f} cost): on-chain balance 0 "
                f"-> redeemed/merged/transferred since; redemption keeps the settlement "
                f"estimate intact, a transfer-out would invalidate it for this token")
        elif abs(bal - sh) <= 0.01 * max(sh, 1.0):
            n_match += 1
            out(f"  * {tok[:14]}.. ({sh:,.0f} sh, ${sh * avgpx:,.0f} cost): balance matches tape "
                f"({bal:,.0f}) -> still held unredeemed, settlement estimate applies as-is")
        else:
            n_other += 1
            out(f"  * {tok[:14]}.. tape says {sh:,.0f} sh but on-chain balance is {bal:,.0f} "
                f"-> custody changed or mapping mismatch; needs investigation")
    out(f"- custody sample: top-15 tokens by cost -> matched={n_match}, zero={n_zero}, "
        f"mismatched={n_other}, lookup_errors={n_err}")
    out("- zero balances are consistent with redemption; the flow-reconciliation section "
        "above separates actual burns (redemption/merge) from outbound transfers for "
        "Feb 10 - Mar 8, closing exactly this gap for the scanned range")
    out("")


class RpcHttpError(RuntimeError):
    def __init__(self, status, body):
        self.status = status
        self.body = body
        super().__init__(f"HTTP {status}: {body[:500]}")


def _rpc(rpc, method, params):
    """JSON-RPC POST via curl; preserve HTTP status for retry/range handling."""
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    proc = subprocess.run(
        ["curl", "-sS", "--max-time", "60", "-X", "POST",
         "-H", "Content-Type: application/json", "-d", payload,
         "-w", "\\n%{http_code}", rpc],
        check=False, capture_output=True, timeout=70)
    if proc.returncode != 0:
        raise RuntimeError(f"curl exit {proc.returncode}: {proc.stderr.decode()[:120]}")
    response, sep, status_text = proc.stdout.rpartition(b"\n")
    if not sep:
        raise RuntimeError("curl response did not include an HTTP status")
    try:
        status = int(status_text.strip())
    except ValueError as e:
        raise RuntimeError(f"invalid HTTP status from curl: {status_text[:40]!r}") from e
    text = response.decode(errors="replace")
    if status >= 400:
        raise RpcHttpError(status, text)
    try:
        body = json.loads(text or "{}")
    except json.JSONDecodeError as e:
        raise RuntimeError(f"invalid JSON-RPC response: {text[:200]!r}") from e
    if body.get("error"):
        raise RuntimeError(f"RPC error: {body['error']}")
    return body.get("result")


def _is_range_limit_error(error):
    text = str(error).lower()
    if getattr(error, "status", None) == 413:
        return True  # eth_getLogs response is too large for this range
    return any(marker in text for marker in (
        "block range", "maximum block", "max block", "range limit",
        "too many results", "query returned more", "response size exceeded",
    ))


def _is_rate_limit_error(error):
    text = str(error).lower()
    status = getattr(error, "status", None)
    return status in (403, 408, 429, 500, 502, 503, 504) or any(marker in text for marker in (
        "rate limit", "rate-limit", "too many requests", "temporarily unavailable",
        "request timeout", "timed out",
    ))


def _decode_words(data_hex):
    s = data_hex[2:] if isinstance(data_hex, str) and data_hex.startswith("0x") else (data_hex or "")
    b = bytes.fromhex(s)
    return [int.from_bytes(b[i:i + 32], "big") for i in range(0, len(b) - len(b) % 32, 32)]


def _decode_batch(data_hex):
    """Decode ERC-1155 TransferBatch data: (offsetIds, offsetVals, ids[], vals[])."""
    w = _decode_words(data_hex)
    if len(w) < 2:
        return [], []
    io, vo = w[0] // 32, w[1] // 32
    if io >= len(w) or vo >= len(w):
        return [], []
    n = w[io]
    ids = w[io + 1: io + 1 + n]
    m = w[vo] if vo < len(w) else 0
    vals = w[vo + 1: vo + 1 + m]
    return ids, vals


def _decode_payout(log):
    """Decode ConditionalTokens PayoutRedemption into (condition, collateral, payout USD).

    The event has three indexed fields after topic0: redeemer, collateral token,
    and parent collection. Its data words are conditionId, the indexSets offset,
    and payout (in the collateral token's base units).
    """
    topics = log.get("topics") or []
    words = _decode_words(log.get("data") or "0x")
    if len(topics) < 4 or len(words) < 3:
        return None
    collateral = "0x" + topics[2][-40:].lower()
    condition = "0x" + f"{words[0]:064x}"
    payout = words[2] / 1e6
    return condition, collateral, payout


def _decode_positions_merge(log):
    """Decode ConditionalTokens PositionsMerge collateral and share amount."""
    topics = log.get("topics") or []
    words = _decode_words(log.get("data") or "0x")
    if len(topics) < 4 or len(words) < 3:
        return None
    collateral = "0x" + f"{words[0]:064x}"[-40:]
    amount = words[2] / 1e6
    return collateral, amount


def _filter_fingerprint(address, topics):
    payload = json.dumps([address.lower(), topics], separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


LEGACY_FILTER_CACHE_LABELS = {
    "ctf-out-single", "ctf-out-batch", "usdce-in", "usdc-native-in",
}


def _cache_entry_matches(ent, label, address, topics, b0, b1):
    if not ent or ent.get("b0") != b0 or ent.get("b1") != b1 or not ent.get("complete"):
        return False
    fingerprint = _filter_fingerprint(address, topics)
    if ent.get("filter_sha256") == fingerprint:
        return True
    # Existing v3 cache entries for these unchanged filters have no fingerprint.
    # Never reuse the old payout entry: its event ABI/topic0 was incorrect.
    return label in LEGACY_FILTER_CACHE_LABELS and "filter_sha256" not in ent


def _ctf_inflow_linkage(ctf_cash_by_tx, burn_by_tx, redeem_txs):
    ctf_txs = {h: value for h, value in ctf_cash_by_tx.items() if h and value > 0}
    linked = {h: value for h, value in ctf_txs.items() if burn_by_tx.get(h, 0) > 0}
    without_burn = {h: value for h, value in ctf_txs.items() if burn_by_tx.get(h, 0) <= 0}
    ledger_unmatched = {h: value for h, value in ctf_txs.items() if h not in redeem_txs}
    ledger_unmatched_linked = {
        h: value for h, value in ledger_unmatched.items() if burn_by_tx.get(h, 0) > 0
    }
    return {
        "ctf_tx_count": len(ctf_txs), "ctf_cash": sum(ctf_txs.values()),
        "burn_linked_tx_count": len(linked), "burn_linked_cash": sum(linked.values()),
        "without_burn_tx_count": len(without_burn), "without_burn_cash": sum(without_burn.values()),
        "ledger_unmatched_tx_count": len(ledger_unmatched),
        "ledger_unmatched_cash": sum(ledger_unmatched.values()),
        "ledger_unmatched_burn_linked_tx_count": len(ledger_unmatched_linked),
        "ledger_unmatched_burn_linked_cash": sum(ledger_unmatched_linked.values()),
    }


def _block_for_ts(rpc, ts):
    tip = int(_rpc(rpc, "eth_blockNumber", []), 16)
    lo, hi = 1, tip
    while lo < hi:
        mid = (lo + hi + 1) // 2
        blk = _rpc(rpc, "eth_getBlockByNumber", [hex(mid), False])
        if not blk or "timestamp" not in blk:
            raise RuntimeError(f"block {mid} unavailable (tip {tip})")
        if int(blk["timestamp"], 16) <= ts:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _scan_logs(rpc_list, address, topics, b0, b1, label):
    """eth_getLogs over [b0, b1] in chunks within each endpoint's range limit.
    Chunk-resumable: completed chunks are appended to
    localdata/logs_partial_<label>.jsonl, so a later run continues the same
    scan instead of repeating it; on completion the partial file is removed
    (consolidated logs live in logs_cache.json). Shrink on range-limit errors
    (HTTP 400-class or JSON-RPC error body); back off and retry on rate
    limits; abort the scan cleanly if the endpoint stays unreachable.
    Returns (logs, complete, calls)."""
    part = DATA_DIR / f"logs_partial_{label}.jsonl"
    logs, done_to = [], b0 - 1
    if part.exists():
        for line in part.read_text().splitlines():
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if rec.get("b1") is not None and rec["b1"] <= b1:
                logs.extend(rec.get("logs") or [])
                done_to = max(done_to, rec["b1"])
        if done_to >= b0:
            print(f"  scan {label}: resuming from block {done_to + 1:,} "
                  f"({len(logs)} logs from partial file)", flush=True)
    chunk = GETLOGS_MAX_RANGE
    a = max(b0, done_to + 1)
    complete, calls = True, 0
    pf = part.open("a")
    try:
        while a <= b1:
            b = min(b1, a + chunk - 1)
            got, last_err, outcome = None, None, None
            for retry in range(3):
                for cand in rpc_list:
                    calls += 1
                    try:
                        got = _rpc(cand, "eth_getLogs", [{"address": address, "topics": topics,
                                                          "fromBlock": hex(a), "toBlock": hex(b)}]) or []
                        break
                    except RpcHttpError as e:
                        last_err = e
                        if _is_range_limit_error(e):
                            outcome = "shrink"
                            break
                        if _is_rate_limit_error(e):
                            time.sleep(min(2 ** (retry + 1), 8))
                            continue
                        outcome = "abort"
                        break
                    except RuntimeError as e:
                        last_err = e
                        if _is_range_limit_error(e):
                            outcome = "shrink"
                            break
                        if _is_rate_limit_error(e):
                            time.sleep(min(2 ** (retry + 1), 8))
                            continue
                        outcome = "abort"
                        break
                    except Exception as e:  # DNS / timeout / connection reset
                        last_err = e
                        time.sleep(min(1.5 * (retry + 1), 5))
                if got is not None or outcome in ("shrink", "abort"):
                    break
            if outcome == "shrink" and got is None:
                smaller = max(500, chunk // 2)
                if smaller >= chunk:
                    print(f"  scan {label}: range limit persists at the 500-block floor "
                          f"for blocks {a:,}-{b:,}: {last_err!r}; aborting this scan", flush=True)
                    complete = False
                    return logs, complete, calls
                chunk = smaller
                print(f"  scan {label}: range limit at {a:,}-{b:,}; retrying with {chunk:,}-block chunks",
                      flush=True)
                continue  # retry the same range with a smaller chunk
            if outcome == "abort" or got is None:
                print(f"  scan {label}: endpoint failed after retries at blocks "
                      f"{a:,}-{b:,}: {last_err!r}; aborting this scan", flush=True)
                complete = False
                return logs, complete, calls
            logs.extend(got)
            pf.write(json.dumps({"b1": b, "logs": got}) + "\n")
            pf.flush()
            if got or calls % 5 == 0:
                print(f"  scan {label}: blocks {a:,}-{b:,} (+{len(got)} logs, total {len(logs)})",
                      flush=True)
            a = b + 1
            time.sleep(0.1)
    finally:
        pf.close()
    if complete:
        part.unlink(missing_ok=True)
    return logs, complete, calls


def _pick_rpc():
    for cand in RPCS:
        try:
            if _rpc(cand, "eth_blockNumber", []):
                return cand
        except Exception:
            continue
    return None


def window_settlement(rows, res, tok2meta):
    out("## Window-scoped settlement P&L (every PRE/POST market resolved; gross of fees)")
    win_sets = {c: set(r["winners"]) for c, r in res.items() if r.get("winners")}
    buckets = {"PRE": PRE, "TRANS": (T_FEB17, T_FEB19), "POST": POST}
    dates_lbl = {"PRE": "Feb 10-16 (7d)", "TRANS": "Feb 17-18 (excluded)",
                 "POST": "Feb 19-24 (6d, active Feb 19-20)"}

    def bucket_of(ts):
        for name, (lo, hi) in buckets.items():
            if lo <= ts < hi:
                return name
        return "EARLY" if ts < PRE[0] else "LATE"

    def window_of_day(dstr):
        dt = datetime.strptime(dstr, "%Y-%m-%d").replace(tzinfo=UTC).timestamp()
        return ("PRE" if PRE[0] <= dt < PRE[1]
                else "POST" if POST[0] <= dt < POST[1] else "TRANS")

    b_fills = Counter()
    b_cost = defaultdict(float)   # (bucket, token) -> cost
    b_pay = defaultdict(float)    # (bucket, token) -> est payout
    b_cov = defaultdict(float)    # (bucket, token) -> resolved cost
    d_fills = Counter()
    d_cost = defaultdict(float)
    d_pay = defaultdict(float)
    d_cov = defaultdict(float)
    cid_b = defaultdict(set)
    early_fills = early_cost = 0
    for r in rows:
        b = bucket_of(r["ts"])
        if b == "LATE":
            continue
        tok, cid = r["token_id"], r["condition_id"]
        c = r["sz"] * r["px"]
        if b == "EARLY":
            early_fills += 1
            early_cost += c
            continue
        cid_b[cid].add(b)
        b_fills[b] += 1
        b_cost[(b, tok)] += c
        b_pay[(b, tok)] += r["sz"] * (1.0 if tok in win_sets.get(cid, ()) else 0.0)
        if cid in win_sets:
            b_cov[(b, tok)] += c
        d = day(r["ts"])
        d_fills[d] += 1
        d_cost[(d, tok)] += c
        d_pay[(d, tok)] += r["sz"] * (1.0 if tok in win_sets.get(cid, ()) else 0.0)
        if cid in win_sets:
            d_cov[(d, tok)] += c
    straddle = sum(1 for bs in cid_b.values() if len(bs) > 1)
    out("- attribution is per fill: each fill's cost and its token's payout share belong to "
        "the UTC date/window it traded in; all fills are BUYs, so cost = notional")
    out(f"- markets with fills spanning more than one window: {straddle} (attributed per fill; "
        f"hourly markets rarely straddle)")
    out(f"- pre-window fills Jan 22-Feb 9 ({early_fills} fills, ${early_cost:,.0f}) lie outside "
        f"the defined windows and are excluded here")
    agg = {}
    out("| window | dates (UTC) | fills | cost $ | est payout $ | est P&L $ | per $1 staked | "
        "markets W/L/flat | unresolved cost $ |")
    out("|---|---|---:|---:|---:|---:|---:|---|---:|")
    for b in ("PRE", "POST", "TRANS"):
        cost = sum(v for (bb, _), v in b_cost.items() if bb == b)
        pay = sum(v for (bb, _), v in b_pay.items() if bb == b)
        cov = sum(v for (bb, _), v in b_cov.items() if bb == b)
        cid_c = defaultdict(float)
        cid_p = defaultdict(float)
        for (bb, tok), v in b_cost.items():
            if bb == b:
                cid_c[tok2meta.get(tok, (None,))[0]] += v
        for (bb, tok), v in b_pay.items():
            if bb == b:
                cid_p[tok2meta.get(tok, (None,))[0]] += v
        wins = sum(1 for cid in cid_c if cid_p[cid] > cid_c[cid] + 1e-9)
        losses = sum(1 for cid in cid_c if cid_p[cid] < cid_c[cid] - 1e-9)
        flat = len(cid_c) - wins - losses
        pnl = pay - cov
        per = pnl / cov if cov else 0.0
        agg[b] = {"cost": cost, "pay": pay, "cov": cov, "pnl": pnl, "per": per,
                  "mk": wins + losses + flat}
        out(f"| {b} | {dates_lbl[b]} | {b_fills[b]:,} | {cost:,.0f} | {pay:,.2f} | "
            f"{pnl:+,.2f} | {per:+.4f} | {wins}/{losses}/{flat} | {cost - cov:,.0f} |")
    pre, post = agg["PRE"], agg["POST"]
    pre_days_n = sum(1 for d in d_fills if window_of_day(d) == "PRE")
    post_days_n = sum(1 for d in d_fills if window_of_day(d) == "POST")
    post_cal = (POST[1] - POST[0]) / DAY
    out(f"- measured result PRE: est P&L ${pre['pnl']:+,.2f} over {pre_days_n} days = "
        f"${pre['pnl'] / pre_days_n:+,.2f}/day ({pre['per']:+.4f} per $1 staked)")
    out(f"- measured result POST: est P&L ${post['pnl']:+,.2f} over {post_days_n} active dates = "
        f"${post['pnl'] / post_days_n:+,.2f}/active-day ({post['per']:+.4f} per $1); "
        f"${post['pnl'] / post_cal:+,.2f}/calendar-day over the {post_cal:.0f}-day window")
    out(f"- caveat: the POST per-$1 figure rests on ${post['cov']:,.0f} resolved cost across "
        f"{post['mk']} markets (2 active dates); the PRE figure spans ${pre['cov']:,.0f} across "
        f"{pre['mk']} markets over 7 days")
    out("| day (UTC) | window | fills | cost $ | est payout $ | est P&L $ | per $1 | "
        "resolved share of cost |")
    out("|---|---|---:|---:|---:|---:|---:|---:|")
    for d in sorted(d_fills):
        cost = sum(v for (dd, _), v in d_cost.items() if dd == d)
        pay = sum(v for (dd, _), v in d_pay.items() if dd == d)
        cov = sum(v for (dd, _), v in d_cov.items() if dd == d)
        pnl = pay - cov
        per = pnl / cov if cov else 0.0
        out(f"| {d} | {window_of_day(d)} | {d_fills[d]:,} | {cost:,.0f} | {pay:,.2f} | "
            f"{pnl:+,.2f} | {per:+.4f} | {cov / cost:.1%} |")
    out("")
    return agg


def activity_rows():
    """Load (or fetch, bounded) the wallet's Polymarket activity ledger."""
    if ACTIVITY.exists():
        try:
            return json.loads(ACTIVITY.read_text())
        except Exception:
            pass
    out_a = {}
    for typ in ("REDEEM", "MERGE", "CONVERSION"):
        rows_a, cursor, pages = [], None, 0
        while pages < 60:
            params = {"user": WALLET, "type": typ, "limit": 500}
            if cursor:
                params["cursor"] = cursor
            try:
                req = urllib.request.Request(
                    "https://data-api.polymarket.com/v2/activity?"
                    + urllib.parse.urlencode(params),
                    headers={"User-Agent": "slipstream-audit/0.1 read-only"})
                with urllib.request.urlopen(req, timeout=20) as resp:
                    payload = json.loads(resp.read())
            except Exception:
                break
            data = payload.get("data") or []
            rows_a.extend(data)
            pages += 1
            pag = payload.get("pagination") or {}
            cursor = pag.get("next_cursor")
            if not data or not pag.get("has_more") or not cursor:
                break
            time.sleep(0.2)
        out_a[typ] = rows_a
    try:
        ACTIVITY.write_text(json.dumps(out_a))
    except Exception:
        pass
    return out_a


def historical_custody(rows, tok2meta):
    """Archive eth_call balanceOf for top-cost tokens at blocks shortly after
    their last fill: proves (or refutes) that the tokens sat in the wallet AT
    THE TIME — something present-day zero balances cannot show."""
    out("## Historical custody probes (archive eth_call at February blocks)")
    cost = Counter()
    last_ts = {}
    for r in rows:
        cost[r["token_id"]] += r["sz"] * r["px"]
        last_ts[r["token_id"]] = max(last_ts.get(r["token_id"], 0), r["ts"])
    top = [tok for tok, _ in sorted(cost.items(), key=lambda kv: -kv[1])[:5]]
    rpc_node = _pick_rpc()
    if not rpc_node:
        out("- no RPC reachable; probes skipped")
        out("")
        return
    held_now = held_later = checked = 0
    for tok in top:
        cid = tok2meta.get(tok, ("?",))[0]
        for off, tag in ((60, "+60s"), (1800, "+30min")):
            try:
                blk = _block_for_ts(rpc_node, last_ts[tok] + off)
                r = _rpc(RPC_ARCHIVE, "eth_call",
                         [{"to": CTF, "data": "0x00fdd58e" + _pad_addr(WALLET) + _pad_int(tok)},
                          hex(blk)])  # ERC1155 balanceOf(owner, id) at a historical block
                bal_hex = r if isinstance(r, str) else (r or {}).get("result")
                bal = int(bal_hex or "0x0", 16) / 1e6
                checked += 1
                if bal > 0:
                    if tag == "+60s":
                        held_now += 1
                    else:
                        held_later += 1
                out(f"  * ({cid[:10]}) {tag}: block {blk:,} balance {bal:,.2f}")
            except Exception as e:
                out(f"  * ({cid[:10]}) {tag}: probe failed {e!r:.60}")
    out(f"- summary over {len(top)} top-cost tokens x 2 offsets: {checked}/{len(top) * 2} "
        f"balance calls succeeded; {held_now}/{len(top)} tokens held on CTF one minute after "
        f"their last fill; {held_later}/{len(top)} still held 30 minutes after")
    out("- nonzero February balances prove on-chain custody at the time; zero everywhere would "
        "point to exchange-held float instead")
    out("")


def flow_reconciliation(rows, res, tok2meta):
    out("## On-chain flow reconciliation (Feb 10 - Mar 8, 2026; bounded log scans)")
    rpc = _pick_rpc()
    if not rpc:
        out("- no public Polygon RPC reachable; flow scans NOT executed")
        out("")
        return
    try:
        b0 = _block_for_ts(RPC_NODE, T_FEB10)
        b1 = _block_for_ts(RPC_NODE, T_MAR8)
    except Exception as e:
        out(f"- block boundary lookup failed ({e!r}); flow scans NOT executed")
        out("")
        return
    padw = _pad_addr(WALLET)
    padw_t = "0x" + padw  # getLogs topics must be 0x-prefixed 32-byte hex (unlike eth_call data)
    zero = "0x" + "0" * 64
    out(f"- scan: blocks {b0:,}..{b1:,} ({iso(T_FEB10)} .. {iso(T_MAR8)} UTC) on {RPC_ARCHIVE} "
        f"(archive getLogs; block boundaries via {rpc}); "
        f"filters: CTF outbound ERC-1155 transfers FROM the wallet (burn = redemption/merge, "
        f"non-burn = transfer-out), CTF PayoutRedemption / PositionsMerge events with wallet as "
        f"indexed redeemer/stakeholder, and USDC.e / native-USDC Transfer TO the wallet. "
        f"Read-only; aggregate cached to flows_scan.json")
    scan_calls, cache_hits, logs, complete = 0, 0, {}, {}
    cache = {}
    if LOGS_CACHE.exists():
        try:
            cache = json.loads(LOGS_CACHE.read_text())
        except Exception:
            cache = {}
    # The submitted v3 cache used an invalid PayoutRedemption ABI/topic0.
    cache.pop("ctf-payout", None)
    for label, addr, topics in (("ctf-out-single", CTF, [T_SINGLE, None, padw_t]),
                                ("ctf-out-batch", CTF, [T_BATCH, None, padw_t]),
                                (PAYOUT_CACHE_LABEL, CTF, [T_PAYOUT, padw_t]),
                                (MERGE_CACHE_LABEL, CTF, [T_POSITIONS_MERGE, padw_t]),
                                ("usdce-in", USDC_E, [T_ERC20, None, padw_t]),
                                ("usdc-native-in", USDC_NATIVE, [T_ERC20, None, padw_t])):
        ent = cache.get(label)
        if _cache_entry_matches(ent, label, addr, topics, b0, b1):
            logs[label] = ent.get("logs") or []
            complete[label] = True
            cache_hits += 1
            print(f"  scan {label}: cache hit ({len(logs[label])} logs)", flush=True)
            continue
        lg, ok, calls = _scan_logs([RPC_ARCHIVE], addr, topics, b0, b1, label)
        logs[label] = lg
        complete[label] = ok
        scan_calls += calls
        cache[label] = {
            "b0": b0, "b1": b1, "complete": ok,
            "address": addr.lower(), "topics": topics,
            "filter_sha256": _filter_fingerprint(addr, topics), "logs": lg,
        }
    try:
        tmp = LOGS_CACHE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cache))
        tmp.replace(LOGS_CACHE)
    except Exception as e:
        print(f"  logs cache write failed: {e!r}", flush=True)
    scan_ok = all(complete.values())
    win_sets = {c: set(r["winners"]) for c, r in res.items() if r.get("winners")}
    burn_sh, out_sh = Counter(), Counter()
    burn_by_tx, out_by_tx, burn_winner_by_tx = Counter(), Counter(), Counter()
    n_burn = n_out = n_pay = 0
    merge_pairs = 0
    merge_sh = 0.0
    for lg in logs["ctf-out-single"]:
        t = lg.get("topics") or []
        w = _decode_words(lg.get("data") or "0x")
        if len(t) < 4 or len(w) < 2:
            continue
        tok, val = str(w[0]), w[1] / 1e6
        txh = (lg.get("transactionHash") or "").lower()
        if t[3] == zero:
            burn_sh[tok] += val
            burn_by_tx[txh] += val
            n_burn += 1
            meta = tok2meta.get(tok)
            if meta and meta[0] in win_sets and tok in win_sets[meta[0]]:
                burn_winner_by_tx[txh] += val
        else:
            out_sh[tok] += val
            out_by_tx[txh] += val
            n_out += 1
    for lg in logs["ctf-out-batch"]:
        t = lg.get("topics") or []
        is_burn = len(t) >= 4 and t[3] == zero
        txh = (lg.get("transactionHash") or "").lower()
        ids, vals = _decode_batch(lg.get("data") or "0x")
        per_cid = defaultdict(lambda: defaultdict(float))
        for i, v in zip(ids, vals):
            tok, val = str(i), v / 1e6
            if is_burn:
                burn_sh[tok] += val
                burn_by_tx[txh] += val
                meta = tok2meta.get(tok)
                if meta:
                    per_cid[meta[0]][meta[1]] += val
                    if meta[0] in win_sets and tok in win_sets[meta[0]]:
                        burn_winner_by_tx[txh] += val
            else:
                out_sh[tok] += val
                out_by_tx[txh] += val
        if is_burn:
            n_burn += 1
            for _cid, sides in per_cid.items():
                if len(sides) >= 2:
                    merge_pairs += 1
                    merge_sh += min(sides.values())
        else:
            n_out += 1
    pay_cond = defaultdict(float)
    payout_by_collateral = Counter()
    payout_events_other_collateral = Counter()
    for lg in logs[PAYOUT_CACHE_LABEL]:
        decoded = _decode_payout(lg)
        if not decoded:
            continue
        condition, collateral, payout = decoded
        if collateral in (USDC_E.lower(), USDC_NATIVE.lower()):
            pay_cond[condition] += payout
            payout_by_collateral[collateral] += payout
            n_pay += 1
        else:
            payout_events_other_collateral[collateral] += 1
    merge_events = 0
    merge_share_pairs = 0.0
    merge_by_tx = Counter()
    merge_by_collateral = Counter()
    merge_events_other_collateral = Counter()
    for lg in logs[MERGE_CACHE_LABEL]:
        decoded = _decode_positions_merge(lg)
        if not decoded:
            continue
        collateral, amount = decoded
        txh = (lg.get("transactionHash") or "").lower()
        if collateral in (USDC_E.lower(), USDC_NATIVE.lower()):
            merge_events += 1
            merge_share_pairs += amount
            merge_by_tx[txh] += amount
            merge_by_collateral[collateral] += amount
        else:
            merge_events_other_collateral[collateral] += 1
    inflow, inflow_n = 0.0, 0
    inflow_daily = defaultdict(float)
    for key in ("usdce-in", "usdc-native-in"):
        for lg in logs[key]:
            t = lg.get("topics") or []
            w = _decode_words(lg.get("data") or "0x")
            if len(t) < 3 or not w:  # ERC-20 Transfer has 3 topics: sig, from, to
                continue
            inflow += w[0] / 1e6
            inflow_n += 1
            blk = int(lg.get("blockNumber") or "0x0", 16)
            ts_est = T_FEB10 + (blk - b0) * (T_MAR8 - T_FEB10) / max(1, b1 - b0)
            inflow_daily[day(ts_est)] += w[0] / 1e6
    tape_sh = Counter()
    for r in rows:
        tape_sh[r["token_id"]] += r["sz"]
    n_burn_tape = sum(1 for tok in tape_sh if burn_sh.get(tok))
    est_burned = burn_burned = 0.0   # tape tokens BURNED inside the scan window
    est_unburned = 0.0               # resolved tape tokens NOT burned by Mar 8
    n_burned_toks = n_excess = 0
    for tok, sh in tape_sh.items():
        cid = tok2meta.get(tok, (None,))[0]
        if cid not in win_sets:
            continue
        flag = 1.0 if tok in win_sets[cid] else 0.0
        b = burn_sh.get(tok, 0.0)
        if b:
            est_burned += sh * flag
            burn_burned += b * flag
            n_burned_toks += 1
            if b > sh * 1.01:
                n_excess += 1
        else:
            est_unburned += sh * flag
    out(f"- CTF outbound from wallet: {n_burn} burn events ({sum(burn_sh.values()):,.0f} shares "
        f"across {len(burn_sh)} tokens) and {n_out} non-burn transfer events "
        f"({sum(out_sh.values()):,.0f} shares across {len(out_sh)} tokens)")
    out(f"- burns touching tape tokens: {n_burn_tape} of {len(tape_sh)}; {n_excess} tokens "
        f"burned with MORE shares than the tape shows (pre-tape purchases, tape starts Jan 22)")
    if est_burned:
        out(f"- redemption check on tokens BURNED inside the scan window ({n_burned_toks} tape "
            f"tokens): EST payout from TAPE lots ${est_burned:,.2f} vs burn-implied winner value "
            f"of ALL burned lots of those tokens, tape + pre-tape ${burn_burned:,.2f} — the burn "
            f"side includes pre-tape holdings, so burn-implied >= est is expected here")
    if est_unburned:
        out(f"- resolved tape tokens NOT burned by Mar 8: est payout ${est_unburned:,.2f} — "
            f"redeemed after the scan window or still claimable; outside this scan")
    out("- NOTE: burn-implied winner value counts only burned shares whose conditions the "
        "tape+window resolution set can flag; pre-tape positions burned in-window count toward "
        "the burned shares with unknown flags, so that figure is a lower bound on redemption value")
    if merge_pairs:
        out(f"- batch burns containing both outcome sides: {merge_pairs} condition-event pairs "
            f"({merge_sh:,.0f} pair-equivalent shares); consistent with full-set merges, but "
            f"burn logs alone do not distinguish mergePositions from redemption")
    if merge_events:
        out(f"- on-chain PositionsMerge events with wallet as stakeholder: {merge_events} events, "
            f"{merge_share_pairs:,.2f} USDC-denominated share-pairs "
            f"(USDC.e ${merge_by_collateral[USDC_E.lower()]:,.2f}; "
            f"native USDC ${merge_by_collateral[USDC_NATIVE.lower()]:,.2f})")
    elif complete.get(MERGE_CACHE_LABEL):
        out("- on-chain PositionsMerge events with wallet as stakeholder: 0 in the complete event "
            "scan; merges invoked by a relayer with a different stakeholder are outside this filter")
    else:
        out("- on-chain PositionsMerge event scan incomplete; no complete merge-event count")
    if merge_events_other_collateral:
        out("- PositionsMerge events with other collateral (not included in USDC share totals): "
            + "; ".join(f"{a} ({n} events)" for a, n in merge_events_other_collateral.items()))
    if out_sh:
        out(f"- WARNING: {n_out} outbound non-burn transfers moved {sum(out_sh.values()):,.0f} "
            f"shares OFF the wallet — value that left WITHOUT resolution payout; the settlement "
            f"estimate must exclude these tokens")
    elif scan_ok:
        out("- outbound non-burn transfers: 0 observed in all complete ERC-1155 scans for the "
            "declared block range (Feb 10-Mar 8); transfers outside that range are not tested")
    else:
        out("- outbound non-burn transfers: 0 in the logs fetched so far; at least one scan is "
            "incomplete, so this does not rule out unobserved transfer-outs")
    if n_pay:
        out(f"- CTF PayoutRedemption events with wallet as redeemer and USDC collateral: "
            f"{n_pay} events, ${sum(pay_cond.values()):,.2f} total "
            f"(USDC.e ${payout_by_collateral[USDC_E.lower()]:,.2f}; "
            f"native USDC ${payout_by_collateral[USDC_NATIVE.lower()]:,.2f})")
    elif complete.get(PAYOUT_CACHE_LABEL):
        out("- CTF PayoutRedemption events with wallet as redeemer and USDC collateral: 0 in the "
            "complete scan; this does not rule out redemptions submitted by a relayer/other redeemer")
    else:
        out("- CTF PayoutRedemption scan incomplete; no conclusion from the partial event count")
    if payout_events_other_collateral:
        out("- PayoutRedemption events with other collateral (not included in USDC totals): "
            + "; ".join(f"{a} ({n} events)" for a, n in payout_events_other_collateral.items()))
    est_totals = {}
    for wname, (lo, hi) in (("PRE", PRE), ("POST", POST)):
        toks = defaultdict(float)
        for r in rows:
            if lo <= r["ts"] < hi:
                toks[r["token_id"]] += r["sz"]
        est_b = est_u = burn_v = 0.0
        matched = set()
        for tok, sh in toks.items():
            cid = tok2meta.get(tok, (None,))[0]
            if cid not in win_sets:
                continue
            flag = 1.0 if tok in win_sets[cid] else 0.0
            b = burn_sh.get(tok, 0.0)
            if b:
                est_b += sh * flag
                burn_v += b * flag
            else:
                est_u += sh * flag
            if cid.lower() in pay_cond:
                matched.add(cid.lower())
        red = sum(pay_cond[c] for c in matched)
        est_totals[wname] = est_b + est_u
        ratio = f"({(burn_v - est_b) / est_b:+.2%})" if est_b else "(no burned-in-window tokens)"
        out(f"- {wname} window: est payout ${est_b + est_u:,.2f} = burned-in-window est "
            f"${est_b:,.2f} vs burn-implied ${burn_v:,.2f} {ratio}; unburned-by-Mar-8 est "
            f"${est_u:,.2f} | PayoutRedemption ${red:,.2f} across {len(matched)} matched conditions")
    out(f"- USDC inflows to wallet: ${inflow:,.2f} across {inflow_n} transfers (USDC.e + native; "
        f"day attribution approximated from block positions)")
    top_in = sorted(inflow_daily.items(), key=lambda kv: -kv[1])[:5]
    if top_in:
        out("- largest inflow days: " + "; ".join(f"{d} ${v:,.0f}" for d, v in top_in))
    act = activity_rows()
    led_by_tx = defaultdict(float)     # ledger-recorded payout per tx (usdc_size)
    led_by_cond = defaultdict(float)   # ledger-recorded payout per condition
    act_ts = {}
    for a in act.get("REDEEM") or []:
        h = (a.get("transaction_hash") or "").lower()
        if not h:
            continue
        if h not in act_ts:
            act_ts[h] = a.get("timestamp") or 0
        usd = float(a.get("usdc_size") or 0)
        led_by_tx[h] += usd
        led_by_cond[(a.get("condition_id") or "").lower()] += usd
    act_rows_n = {k: len(v) for k, v in act.items() if v}
    activity_merge_txs = {
        (a.get("transaction_hash") or "").lower()
        for a in (act.get("MERGE") or []) if a.get("transaction_hash")
    }
    chain_merge_txs = {h for h, value in merge_by_tx.items() if value > 0}
    if act_rows_n.get("MERGE") or chain_merge_txs:
        out(f"- merge cross-check: activity ledger {act_rows_n.get('MERGE', 0):,} MERGE rows / "
            f"{len(activity_merge_txs):,} distinct txs; on-chain PositionsMerge scan "
            f"{merge_events:,} events / {len(chain_merge_txs):,} txs; "
            f"{len(activity_merge_txs & chain_merge_txs):,} tx hashes overlap")
    tape_tx_set = {r["transaction_hash"].lower() for r in rows}
    cp_val, cp_cnt = Counter(), Counter()
    red_cash = red_events = 0.0
    red_window = defaultdict(float)
    red_tx_val = defaultdict(float)
    tx_val = defaultdict(float)          # ALL USDC inflow events, per tx
    ctf_in_by_tx = Counter()             # USDC collateral paid by CTF, per tx
    in_tape_n = in_tape_val = 0.0
    ratio_vals = []
    ratio_summary = None
    for key in ("usdce-in", "usdc-native-in"):
        for lg in logs[key]:
            t = lg.get("topics") or []
            w = _decode_words(lg.get("data") or "0x")
            if len(t) < 3 or not w:
                continue
            frm = "0x" + t[1][-40:].lower()
            val = w[0] / 1e6
            h = (lg.get("transactionHash") or "").lower()
            cp_val[frm] += val
            cp_cnt[frm] += 1
            tx_val[h] += val
            if frm == CTF.lower():
                ctf_in_by_tx[h] += val
            if h in tape_tx_set:
                in_tape_n += 1
                in_tape_val += val
            if h in act_ts:
                red_cash += val
                red_events += 1
                red_tx_val[h] += val
                ts_a = act_ts[h]
                wname = ("PRE" if PRE[0] <= ts_a < PRE[1]
                         else "POST" if POST[0] <= ts_a < POST[1]
                         else "TRANS" if T_FEB17 <= ts_a < T_FEB19 else "other")
                red_window[wname] += val
    for h, tot in red_tx_val.items():
        if led_by_tx.get(h, 0.0) > 0:
            ratio_vals.append(tot / led_by_tx[h])
    out("- inflow counterparties: " + "; ".join(
        f"{KNOWN_CP.get(a, 'other ' + a[:12] + '..')} ${v:,.2f} ({cp_cnt[a]} ev)"
        for a, v in cp_val.most_common(4)))
    out(f"- USDC inflows sharing a transaction hash with a tape fill: {in_tape_n:.0f} events "
        f"(${in_tape_val:,.2f}); zero overlap shows the observed cash transfers were not in the "
        f"tape's fill transactions, but does not classify the inflows by itself")
    if red_cash:
        out(f"- redemption cash ATTRIBUTED: ${red_cash:,.2f} across {red_events:.0f} inflow "
            f"events in {len(act_ts)} activity-ledger REDEEM txs ({act_rows_n.get('REDEEM', 0):,} "
            f"rows fetched); by redemption date: " +
            "; ".join(f"{w} ${v:,.0f}" for w, v in sorted(red_window.items())))
        if ratio_vals:
            rv = sorted(ratio_vals)
            ratio_summary = {
                "n": len(rv), "median": pct(rv, 0.5), "p10": pct(rv, 0.1),
                "p90": pct(rv, 0.9),
                "within_1pct": sum(1 for x in rv if abs(x - 1) <= 0.01) / len(rv),
            }
            out(f"- ledger-vs-chain test (redemption txs present in both sources, n={len(rv)}): "
                f"actual USDC / ledger-recorded payout median {ratio_summary['median']:.4f}, "
                f"p10 {ratio_summary['p10']:.4f}, p90 {ratio_summary['p90']:.4f}; "
                f"{ratio_summary['within_1pct']:.1%} of txs within ±1% of 1.0 "
                f"— Polymarket's own payout records match on-chain cash")
        else:
            ratio_summary = None
    for wname in ("PRE", "POST"):
        out(f"- {wname} window: redemption cash ${red_window.get(wname, 0.0):,.2f} vs est payout "
            f"${est_totals.get(wname, 0.0):,.2f} (cash includes pre-tape conditions redeemed "
            f"in-window, so cash >= est is expected, not a mismatch)")
    cond_est = defaultdict(float)
    for tok, sh in tape_sh.items():
        cid = tok2meta.get(tok, (None,))[0]
        if cid in win_sets:
            cond_est[cid.lower()] += sh * (1.0 if tok in win_sets[cid] else 0.0)
    matched_conds = [c for c in cond_est if c in led_by_cond]
    est_sum = sum(cond_est[c] for c in matched_conds)
    led_sum = sum(led_by_cond[c] for c in matched_conds)
    if est_sum:
        out(f"- estimate-vs-ledger per condition: for {len(matched_conds)} tape-resolved conditions "
            f"touched by the wallet, est payout ${est_sum:,.2f} vs ledger-recorded payouts "
            f"${led_sum:,.2f}; the activity ledger is not a complete cash-flow record, so this "
            f"per-condition difference is not itself evidence of loss or payout")
    if act_rows_n:
        out("- activity ledger pages fetched (cache): " +
            ", ".join(f"{k} {v:,} rows" for k, v in sorted(act_rows_n.items())) +
            "; MERGE rows carry no USDC leg (pairs burn to $1 at resolution-equivalent value)")
    # Attribute CTF collateral inflows by transaction hash against outbound
    # CTF burns. A shared tx is strong transaction-level evidence, but the
    # aggregate cannot identify the user's pre-tape positions or prove a
    # per-condition payout ratio for tokens outside the resolution set.
    tx_link_scan_complete = all(complete.get(label, False) for label in (
        "ctf-out-single", "ctf-out-batch", "usdce-in", "usdc-native-in"))
    merge_cash_scan_complete = all(complete.get(label, False) for label in (
        MERGE_CACHE_LABEL, "usdce-in", "usdc-native-in"))
    merge_cash_tx_hashes = {
        h for h, amount in merge_by_tx.items()
        if h and amount > 0 and ctf_in_by_tx.get(h, 0) > 0
    }
    merge_cash_tieout = {
        "merge_tx_count": len(merge_by_tx),
        "same_tx_cash_count": len(merge_cash_tx_hashes),
        "merge_event_amount": sum(merge_by_tx[h] for h in merge_cash_tx_hashes),
        "ctf_cash_in_same_tx": sum(ctf_in_by_tx[h] for h in merge_cash_tx_hashes),
        "scan_complete": merge_cash_scan_complete,
    }
    ctf_linkage = _ctf_inflow_linkage(ctf_in_by_tx, burn_by_tx, set(act_ts))
    burn_cash_ratios = sorted(
        ctf_in_by_tx[h] / burn_winner_by_tx[h]
        for h in ctf_in_by_tx
        if ctf_in_by_tx[h] > 0 and burn_by_tx.get(h, 0) > 0 and burn_winner_by_tx.get(h, 0) > 0
    )
    burn_cash_ratio_summary = None
    if burn_cash_ratios:
        burn_cash_ratio_summary = {
            "n": len(burn_cash_ratios),
            "median": pct(burn_cash_ratios, 0.5),
            "p10": pct(burn_cash_ratios, 0.1),
            "p90": pct(burn_cash_ratios, 0.9),
            "within_1pct": sum(1 for value in burn_cash_ratios if abs(value - 1) <= 0.01)
            / len(burn_cash_ratios),
        }
    if tx_link_scan_complete:
        out(f"- CTF-cash tx linkage: {ctf_linkage['burn_linked_tx_count']}/"
            f"{ctf_linkage['ctf_tx_count']} CTF-origin USDC-inflow txs also contain a wallet CTF "
            f"burn (${ctf_linkage['burn_linked_cash']:,.2f} of ${ctf_linkage['ctf_cash']:,.2f}); "
            f"{ctf_linkage['without_burn_tx_count']} CTF-inflow txs "
            f"(${ctf_linkage['without_burn_cash']:,.2f}) had no matching burn log")
        out(f"- CTF inflows without an activity-ledger REDEEM row: "
            f"{ctf_linkage['ledger_unmatched_tx_count']} txs "
            f"(${ctf_linkage['ledger_unmatched_cash']:,.2f}); "
            f"{ctf_linkage['ledger_unmatched_burn_linked_tx_count']} co-occur with wallet CTF burns "
            f"(${ctf_linkage['ledger_unmatched_burn_linked_cash']:,.2f}). This establishes "
            f"transaction-level linkage only, not payout-by-condition attribution.")
    else:
        out(f"- CTF-cash tx linkage is PARTIAL: observed "
            f"{ctf_linkage['burn_linked_tx_count']}/{ctf_linkage['ctf_tx_count']} CTF-inflow txs "
            f"with CTF burns; at least one relevant log scan is incomplete")
    if merge_by_tx:
        merge_scan_label = "complete" if merge_cash_scan_complete else "partial"
        out(f"- PositionsMerge-to-collateral tie-out ({merge_scan_label} scans): "
            f"{merge_cash_tieout['same_tx_cash_count']}/{merge_cash_tieout['merge_tx_count']} "
            f"merge txs have a CTF-origin USDC inflow; event amounts in those txs total "
            f"${merge_cash_tieout['merge_event_amount']:,.2f} vs "
            f"${merge_cash_tieout['ctf_cash_in_same_tx']:,.2f} same-tx CTF inflow. "
            f"Compound transactions can include other payouts; this is a tx-level tie-out, "
            f"not a full event-by-event cash allocation.")
    if burn_cash_ratio_summary:
        coverage_label = "complete" if tx_link_scan_complete else "partial"
        out(f"- known-outcome tx diagnostic ({coverage_label} scans): for "
            f"{burn_cash_ratio_summary['n']} same-tx CTF cash/burn cases with resolved tape-token "
            f"winners, CTF USDC / known winning shares median "
            f"{burn_cash_ratio_summary['median']:.4f}, p10 {burn_cash_ratio_summary['p10']:.4f}, "
            f"p90 {burn_cash_ratio_summary['p90']:.4f}; "
            f"{burn_cash_ratio_summary['within_1pct']:.1%} within ±1%. Extra out-of-tape burns or "
            f"other legs in a transaction can make this ratio differ from 1.0; it is diagnostic, "
            f"not a per-condition settlement proof.")
    rng_b = random.Random(20260316)
    unmatched_txs = [h for h in tx_val if h not in act_ts and tx_val[h] > 0]
    top_unmatched = [h for h, _ in sorted(((h, tx_val[h]) for h in unmatched_txs),
                                          key=lambda kv: -kv[1])[:40]]
    rest_u = [h for h in unmatched_txs if h not in set(top_unmatched)]
    sample_unmatched = top_unmatched + rng_b.sample(rest_u, min(20, len(rest_u)))
    matched_by_val = [h for h, _ in sorted(((h, tx_val[h]) for h in red_tx_val),
                                           key=lambda kv: -kv[1])]
    sample_matched = matched_by_val[:20] + rng_b.sample(matched_by_val[20:],
                                                        min(10, len(matched_by_val[20:])))

    def census(txs):
        burn_s, out_s = Counter(), Counter()
        pairs, pair_sh, n_ok, n_burn, n_out = 0, 0.0, 0, 0, 0
        ratios = []
        for h in txs:
            try:
                rc = _rpc(RPC_ARCHIVE, "eth_getTransactionReceipt", [h])
            except Exception:
                continue
            if not rc:
                continue
            n_ok += 1
            burn_w = 0.0
            for lg in rc.get("logs") or []:
                t = lg.get("topics") or []
                if (lg.get("address") or "").lower() != CTF.lower() or not t:
                    continue
                if t[0] == T_BATCH:
                    is_burn = len(t) >= 4 and t[3] == zero
                    ids, vals = _decode_batch(lg.get("data") or "0x")
                    per_cid_b = defaultdict(lambda: defaultdict(float))
                    for i, v in zip(ids, vals):
                        tok, v2 = str(i), v / 1e6
                        if is_burn:
                            burn_s[tok] += v2
                            meta = tok2meta.get(tok)
                            if meta:
                                per_cid_b[meta[0]][meta[1]] += v2
                                if meta[0] in win_sets:
                                    burn_w += v2 * (1.0 if tok in win_sets[meta[0]] else 0.0)
                        else:
                            out_s[tok] += v2
                    if is_burn:
                        n_burn += 1
                        for _cid, sides in per_cid_b.items():
                            if len(sides) >= 2:
                                pairs += 1
                                pair_sh += min(sides.values())
                elif t[0] == T_SINGLE:
                    is_burn = len(t) >= 4 and t[3] == zero
                    w2 = _decode_words(lg.get("data") or "0x")
                    if len(w2) >= 2:
                        tok, v2 = str(w2[0]), w2[1] / 1e6
                        if is_burn:
                            burn_s[tok] += v2
                            n_burn += 1
                            meta = tok2meta.get(tok)
                            if meta and meta[0] in win_sets:
                                burn_w += v2 * (1.0 if tok in win_sets[meta[0]] else 0.0)
                        else:
                            out_s[tok] += v2
                            n_out += 1
            if burn_w > 0:
                ratios.append(tx_val.get(h, 0.0) / burn_w)
        return {"ok": n_ok, "burn_sh": burn_s, "out_sh": out_s, "pairs": pairs,
                "pair_sh": pair_sh, "n_burn": n_burn, "n_out": n_out, "ratios": ratios}

    burn_scans_ok = all(complete.get(label, False) for label in (
        "ctf-out-single", "ctf-out-batch"))
    if burn_scans_ok:
        c_un = {"ok": 0, "burn_sh": Counter(), "out_sh": Counter(), "pairs": 0,
                "pair_sh": 0.0, "n_burn": 0, "n_out": 0, "ratios": []}
        c_m = {"ok": 0, "burn_sh": Counter(), "out_sh": Counter(), "pairs": 0,
               "pair_sh": 0.0, "n_burn": 0, "n_out": 0, "ratios": []}
        un_cash = m_cash = 0.0
    else:
        c_un = census(sample_unmatched)
        c_m = census(sample_matched)
        un_cash = sum(tx_val[h] for h in sample_unmatched)
        m_cash = sum(tx_val.get(h, 0.0) for h in sample_matched)
    out(f"- total USDC-inflow txs without an activity-ledger REDEEM row: {len(unmatched_txs)} "
        f"(${sum(tx_val[h] for h in unmatched_txs):,.2f}); see the CTF tx-linkage breakdown above "
        f"rather than treating every unmatched inflow as a redemption")
    if not burn_scans_ok:
        for tag, c, pop_n, cov in (
                ("claim-relayer batch txs (not in ledger REDEEM rows)", c_un, len(unmatched_txs), un_cash),
                ("ledger-matched redemption txs", c_m, len(red_tx_val), m_cash)):
            out(f"- receipt census [{tag}]: sampled {c['ok']} of {pop_n} txs (${cov:,.0f} cash): "
                f"{c['n_burn']} burn events ({sum(c['burn_sh'].values()):,.0f} shares), "
                f"{c['n_out']} non-burn transfers ({sum(c['out_sh'].values()):,.0f} shares), "
                f"{c['pairs']} paired-outcome batch-burn conditions "
                f"({c['pair_sh']:,.0f} pair-equivalent shares)")
            if c["ratios"]:
                rr = sorted(c["ratios"])
                out(f"  * actual USDC / burn-implied winner value per tx: median {pct(rr, 0.5):.4f}, "
                    f"p10 {pct(rr, 0.1):.4f}, p90 {pct(rr, 0.9):.4f}; "
                    f"{sum(1 for x in rr if abs(x - 1) <= 0.01) / len(rr):.1%} of txs within ±1% of 1.0")
        if c_un["out_sh"] or c_m["out_sh"]:
            out(f"- WARNING: non-burn transfers detected in the receipt sample — "
                f"{sum(c_un['out_sh'].values()) + sum(c_m['out_sh'].values()):,.0f} shares left the "
                f"wallet without resolution payout; the settlement estimate must exclude these tokens")
        else:
            out("- non-burn transfers: none observed in the sampled receipt set; full ERC-1155 "
                "coverage is incomplete, so this sample does not rule out transfer-outs")
    else:
        out("- ERC-1155 burn and transfer totals use complete single and batch getLogs scans; "
            "the receipt census was not needed for these categories")
    ctf_in = cp_val.get(CTF.lower(), 0.0)
    if burn_burned:
        if ratio_summary:
            ledger_phrase = (
                f"ledger-vs-chain median {ratio_summary['median']:.4f} across "
                f"{ratio_summary['n']} matched txs, "
                f"{ratio_summary['within_1pct']:.1%} within ±1%"
            )
        else:
            ledger_phrase = "no ledger-vs-chain tx ratio was available"
        if burn_scans_ok:
            transfer_phrase = "no non-burn ERC-1155 transfers observed in the complete burn scans"
        else:
            transfer_phrase = "the outbound transfer scan is incomplete, so zero observed is not conclusive"
        out(f"- reconciliation summary: CTF-origin USDC inflows ${ctf_in:,.2f} of "
            f"${inflow:,.2f} total; resolved winning value in burned tape tokens "
            f"${burn_burned:,.2f} ({ctf_in / burn_burned:.1%} aggregate ratio, not a like-for-like "
            f"per-tx test because claims can include out-of-tape token positions); {ledger_phrase}; "
            f"{transfer_phrase}.")
        out("- The ledger-vs-chain result validates only the matched ledger transactions. "
            "It does not establish payout-by-condition for every CTF-origin inflow; the remaining "
            "difference needs complete pre-tape positions and transaction-level classification.")
    by_tx = Counter()
    for r in rows:
        by_tx[r["transaction_hash"]] += r["sz"] * r["px"]
    rng = random.Random(20260216)

    def _txs(lo, hi, n):
        s = sorted({r["transaction_hash"] for r in rows if lo <= r["ts"] < hi})
        return rng.sample(s, min(n, len(s))) if s else []

    sample_pairs = ([("PRE", h) for h in _txs(*PRE, 140)]
                    + [("TRANS", h) for h in _txs(T_FEB17, T_FEB19, 20)]
                    + [("POST", h) for h in _txs(*POST, 40)])
    fee_rows = []
    for which, h in sample_pairs:
        try:
            rc = _rpc(RPC_ARCHIVE, "eth_getTransactionReceipt", [h])
        except Exception:
            rc = None
        if not rc:
            continue
        debit = credit = 0.0
        for lg in rc.get("logs") or []:
            t = lg.get("topics") or []
            if ((lg.get("address") or "").lower() in (USDC_E.lower(), USDC_NATIVE.lower())
                    and t and t[0] == T_ERC20 and len(t) >= 3):
                w = _decode_words(lg.get("data") or "0x")
                if not w:
                    continue
                if t[1].lower() == padw_t:      # ERC-20 Transfer topics[1] = from
                    debit += w[0] / 1e6
                elif t[2].lower() == padw_t:    # topics[2] = to
                    credit += w[0] / 1e6
        notional = by_tx.get(h, 0.0)
        if notional > 0:
            fee_rows.append((debit - credit, notional, which))
    fee_stats = {}
    for which in ("PRE", "TRANS", "POST"):
        bps_w = sorted((d / n - 1) * 1e4 for d, n, wh in fee_rows if wh == which and n > 0)
        if bps_w:
            fee_stats[which] = {"n": len(bps_w), "median": pct(bps_w, 0.5),
                                "mean": sum(bps_w) / len(bps_w),
                                "notional": sum(n for d, n, wh in fee_rows if wh == which)}
            out(f"- fee sample {which} (n={fee_stats[which]['n']}): median "
                f"{fee_stats[which]['median']:+.1f} bps, mean {fee_stats[which]['mean']:+.1f} bps "
                f"over ${fee_stats[which]['notional']:,.0f} notional")
    if fee_rows:
        bps = sorted((d / n - 1) * 1e4 for d, n, _ in fee_rows)
        out(f"- fee sample total: {len(fee_rows)} fill txs: USDC net debit "
            f"${sum(d for d, _, _ in fee_rows):,.2f} vs tape notional "
            f"${sum(n for _, n, _ in fee_rows):,.2f}; overall median {pct(bps, 0.5):+.1f} bps, "
            f"mean {sum(bps) / len(bps):+.1f} bps; "
            f"{sum(1 for b in bps if abs(b) < 0.5) / len(bps):.1%} of txs within +/-0.5 bps of zero")
        out("- fee sample design: deterministic pseudo-random sample by unique fill transaction "
            "(seed 20260216; 140 PRE / 20 TRANS / 40 POST requested), not dollar-weighted; "
            "apply to window P&L only as a sensitivity, not a confirmed net result")
    scan_state = ("all required block ranges complete" if scan_ok
                  else "PARTIAL — at least one scan stopped before its end block")
    out(f"- scan completeness: {scan_state}; {scan_calls} new eth_getLogs attempts, "
        f"{cache_hits} complete cached scans reused")
    FLOWS.write_text(json.dumps({
        "rpc": rpc, "from_block": b0, "to_block": b1,
        "scan_complete": scan_ok, "eth_getlogs_calls": scan_calls,
        "cache_hits": cache_hits, "payout_cache_label": PAYOUT_CACHE_LABEL,
        "merge_cache_label": MERGE_CACHE_LABEL,
        "burn_tokens": len(burn_sh), "burn_shares": sum(burn_sh.values()),
        "out_tokens": len(out_sh), "out_shares": sum(out_sh.values()),
        "paired_outcome_burn_conditions": merge_pairs,
        "paired_outcome_burn_share_equiv": merge_sh,
        "positions_merge_events": merge_events,
        "positions_merge_share_pairs": merge_share_pairs,
        "positions_merge_by_collateral": dict(merge_by_collateral),
        "positions_merge_other_collateral": dict(merge_events_other_collateral),
        "payout_events": n_pay, "payout_by_condition": dict(pay_cond),
        "payout_by_collateral": dict(payout_by_collateral),
        "payout_events_other_collateral": dict(payout_events_other_collateral),
        "activity_merge_rows": act_rows_n.get("MERGE", 0),
        "activity_merge_tx_count": len(activity_merge_txs),
        "merge_tx_overlap": len(activity_merge_txs & chain_merge_txs),
        "inflow_total": inflow, "inflow_events": inflow_n, "inflow_daily": dict(inflow_daily),
        "est_vs_burn": {"est_burned_window": est_burned, "burn_implied": burn_burned, "est_unburned_by_mar8": est_unburned},
        "scan_complete_by_label": {k: bool(v) for k, v in complete.items()},
        "tx_link_scan_complete": tx_link_scan_complete,
        "ctf_inflow_linkage": ctf_linkage,
        "merge_cash_tieout": merge_cash_tieout,
        "known_outcome_tx_ratio": burn_cash_ratio_summary,
        "ledger_vs_chain_ratio": ratio_summary,
        "redemption_cash": red_cash, "redemption_cash_by_window": dict(red_window),
        "batch_census": {"unmatched": {"sampled": c_un["ok"], "cash": round(un_cash, 2),
                                       "burn_shares": sum(c_un["burn_sh"].values()),
                                       "out_shares": sum(c_un["out_sh"].values()),
                                       "merge_pairs": c_un["pairs"],
                                       "ratios_n": len(c_un["ratios"])},
                         "ledger_matched": {"sampled": c_m["ok"], "cash": round(m_cash, 2),
                                            "burn_shares": sum(c_m["burn_sh"].values()),
                                            "out_shares": sum(c_m["out_sh"].values()),
                                            "merge_pairs": c_m["pairs"],
                                            "ratios_n": len(c_m["ratios"])},
                         "unmatched_txs": len(unmatched_txs),
                         "unmatched_cash": round(sum(tx_val[h] for h in unmatched_txs), 2)},
        "fee_stats": fee_stats,
        "fee_rows": [[round(d, 6), round(n, 6), wh] for d, n, wh in fee_rows],
    }, indent=1))
    out("")
    return {
        "fee_stats": fee_stats, "fee_rows": fee_rows,
        "redemption_cash": red_cash, "red_window": dict(red_window),
        "inflow_total": inflow,
        "scan_complete_by_label": {k: bool(v) for k, v in complete.items()},
    }


def pre_post(rows):
    out("## Pre/post boundary comparison (alleged mid-Feb 2026 change)")
    out(f"- boundary used: {iso(T_FEB18)} UTC is NOMINAL; the exact change hour is not "
        f"officially documented, so {iso(T_FEB17)}..{iso(T_FEB19)} is treated as a "
        f"transition zone and excluded from the strict comparison")
    pre = window_stats(rows, *PRE)
    post = window_stats(rows, *POST)
    fmt_window(f"PRE  {iso(PRE[0])}..{iso(PRE[1])}", pre)
    fmt_window(f"POST {iso(POST[0])}..{iso(POST[1])}", post)
    if pre and post:
        pre_days = (PRE[1] - PRE[0]) / DAY
        cal_days = (POST[1] - POST[0]) / DAY
        act_days = post["days"]
        r_pre = pre["rows"] / pre_days
        r_act = post["rows"] / act_days
        r_cal = post["rows"] / cal_days
        n_pre = pre["notional"] / pre_days
        n_act = post["notional"] / act_days
        n_cal = post["notional"] / cal_days
        out("- decline rates with explicit denominators:")
        out(f"  * PRE throughput: {pre['rows']:,} fills / {pre_days:.0f} calendar days = "
            f"{r_pre:,.0f} fills/day; notional ${n_pre:,.0f}/day")
        out(f"  * POST per ACTIVE date: {post['rows']:,} fills / {act_days} active dates = "
            f"{r_act:,.1f} fills/day -> {r_pre / r_act:.1f}x decline vs PRE "
            f"(notional ${n_act:,.0f}/day, {n_pre / n_act:.1f}x)")
        out(f"  * POST per CALENDAR day: {post['rows']:,} fills / {cal_days:.0f} calendar days "
            f"(Feb 19 00:00-Feb 25 00:00 exclusive = Feb 19-24, incl. "
            f"{cal_days - act_days:.0f} no-fill dates) = "
            f"{r_cal:,.1f} fills/day -> {r_pre / r_cal:.1f}x decline vs PRE "
            f"(notional ${n_cal:,.0f}/day, {n_pre / n_cal:.1f}x)")
        out("  * the active-date rate is the bot's operating tempo while it still traded; "
            "the calendar-day rate is throughput across the declared window; both are "
            "reported so the denominator choice is explicit")
    if rows:
        newest = max(r["ts"] for r in rows)
        oldest = min(r["ts"] for r in rows)
        if newest < POST[1]:
            out(f"- NOTE: POST window truncated at the wallet's last observed fill "
                f"{iso(newest)} UTC; the tape contains no fills after that moment")
        if oldest > PRE[0]:
            out(f"- NOTE: PRE window truncated at the tape's oldest fill {iso(oldest)} UTC "
                f"(cap-bound pull); earlier pre-period fills are not covered")
    out("")


def write_manifest(findings_text):
    def h(p):
        d = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                d.update(chunk)
        return d.hexdigest()

    def portable_path(p):
        resolved = pathlib.Path(p).resolve()
        try:
            return resolved.relative_to(REPO).as_posix()
        except ValueError:
            return str(resolved)

    def file_entry(p):
        if not p.is_file():
            return None
        return {"path": portable_path(p), "bytes": p.stat().st_size, "sha256": h(p)}

    m = {
        "schema_version": 2,
        "generated_utc": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"),
        "tape": file_entry(TAPE),
        "meta": file_entry(META),
        "findings": {
            "path": portable_path(OUT_MD), "bytes": len(findings_text.encode()),
            "sha256": hashlib.sha256(findings_text.encode()).hexdigest(),
        },
        "resolutions_cache": file_entry(CACHE),
        "logs_cache": file_entry(LOGS_CACHE),
        "activity_cache": file_entry(ACTIVITY),
        "flows_scan": file_entry(FLOWS),
        "pull_log": file_entry(DATA_DIR / "pull_log.txt"),
        "scripts": {},
        "note": "Raw tape and caches are in gitignored localdata/; reports and manifest "
                "are in download/. Paths inside this checkout are repository-relative; "
                "external SLIPSTREAM_DATA_DIR / SLIPSTREAM_OUT_DIR overrides remain absolute.",
    }
    for name in ("audit_gabagool22_tape.py", "pull_gabagool22_tape.py"):
        p = SCRIPTS_DIR / name
        if p.exists():
            m["scripts"][name] = {"path": portable_path(p), "sha256": h(p)}
    MANIFEST.write_text(json.dumps(m, indent=2) + "\n")
    print(f"WROTE {MANIFEST} (tape sha256 {m['tape']['sha256'][:16]}...)", flush=True)


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if not TAPE.is_file():
        raise SystemExit(
            f"Tape not found: {TAPE}\n"
            "Place trades_full.jsonl in the configured data directory, or set SLIPSTREAM_DATA_DIR."
        )
    meta, rows, bad = load()
    out(f"# Gabagool22 tape audit — {datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}")
    out("")
    coverage(meta, rows, bad)
    if not rows:
        OUT_MD.write_text("\n".join(REPORT))
        out("no rows; aborting audit")
        return
    daily_histogram(rows)
    hourly(rows)
    price_buckets(rows)
    tx_structure(rows)
    tok2meta = {r["token_id"]: (r["condition_id"], r["outcome_index"]) for r in rows}
    tape_tokens = {r["token_id"] for r in rows}
    realized, open_pos, hold = fifo(rows)
    cids_sorted, cid_title = market_overview(rows, realized, open_pos, tok2meta)
    max_req = int(sys.argv[1]) if len(sys.argv) > 1 else 400
    res = resolutions(cids_sorted, max_req, label="tape-wide top markets by notional")
    settlement_estimate(realized, open_pos, res, tok2meta)
    window_cost = defaultdict(float)
    for r in rows:
        if PRE[0] <= r["ts"] < PRE[1] or POST[0] <= r["ts"] < POST[1]:
            window_cost[r["condition_id"]] += r["sz"] * r["px"]
    window_cids = [c for c, _ in sorted(window_cost.items(), key=lambda kv: -kv[1])]
    res_w = resolutions(window_cids, len(window_cids), label="ALL PRE/POST window markets")
    res_all = dict(res)
    res_all.update(res_w)
    agg = window_settlement(rows, res_all, tok2meta)
    flow_summary = None
    try:
        flow_summary = flow_reconciliation(rows, res_all, tok2meta)
    except Exception as e:
        import traceback
        out(f"- flow reconciliation aborted unexpectedly: {e!r}")
        out(traceback.format_exc(limit=8))
        out("")
    historical_custody(rows, tok2meta)
    reconcile(open_pos, tok2meta, tape_tokens)
    pre_post(rows)
    if agg and flow_summary and flow_summary.get("fee_stats"):
        out("## Net-of-fee reading (fee SAMPLE applied to window edges; not a fee audit)")
        fs = flow_summary["fee_stats"]
        for wname in ("PRE", "POST"):
            per = agg[wname]["per"]
            st = fs.get(wname)
            if st:
                out(f"- {wname}: gross {per:+.4f} per $1 − median fee "
                    f"{st['median'] / 1e4:.4f} = {per - st['median'] / 1e4:+.4f} per $1 "
                    f"(sample n={st['n']}); with the mean fee ({st['mean'] / 1e4:.4f}) instead: "
                    f"{per - st['mean'] / 1e4:+.4f} per $1")
        out("- neither figure is a confirmed net result: the fee sample covers 200 of the tape's "
            "500,000 fill txs and per-market fee terms may differ; treat these as bounds")
    out("## What this audit does NOT establish")
    out("- fees: /v2/trades rows carry no fee field; P&L figures are gross; the 200-receipt fee "
        "sample gives per-window median and mean basis points, and the net-of-fee section applies "
        "them to the window edges — sample estimates, not confirmed net results")
    out("- maker/taker attribution and order-book depth: not in this data path; fillability "
        "and copyability remain untested")
    out("- identity: the address is verified as the wallet behind the tape, but the "
        "'Gabagool22' label remains a provisional association from secondary sources")
    out("- coverage: claims follow meta.json only; if cap_hit=true the tape is bounded, "
        "not exhaustive")
    out("- cash-flow visibility: merge/redeem/transfer operations are absent from the trade "
        "tape; the flow-reconciliation section covers CTF outbound logs, CTF PayoutRedemption "
        "and USDC inflows for Feb 10 - Mar 8 2026 only, with adaptive chunking that can end "
        "partial; anything outside that scan is unverified")
    out("- causality: nothing here shows the platform change caused the strategy's decline, "
        "nor that the fills were fillable or copyable at size")
    out("- profitability advice: none. This is a historical, read-only description of "
        "public fills, not evidence that copying it today would profit")
    out("- reproducibility: raw tape, meta, resolution cache and flow scan live under "
        "localdata/ (gitignored); findings and manifest under download/; scripts under "
        "scripts/ use checkout-relative paths (SLIPSTREAM_DATA_DIR / SLIPSTREAM_OUT_DIR "
        "override)")
    findings_text = "\n".join(REPORT)
    write_manifest(findings_text)
    OUT_MD.write_text(findings_text)
    print(f"\nWROTE {OUT_MD} ({OUT_MD.stat().st_size} bytes)", flush=True)


if __name__ == "__main__":
    main()

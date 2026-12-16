#!/usr/bin/env python3
"""Run the walk-forward wallet persistence falsification test."""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import os
import random
import tempfile
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable

from slipstream.assay import WalletScore, score_wallet
from slipstream.config import GATES, is_excluded_slug
from slipstream.positions import build_positions, resolutions_for
from slipstream.sources.polymarket import (
    fetch_market_batch_history,
    fetch_market_history,
    fetch_markets,
    fetch_trades,
    fetch_wallet_history,
)

REPORT_PATH = Path("localdata/persistence_report.json")
CHECKPOINT_PATH = Path("localdata/persistence_progress.jsonl")
CHECKPOINT_STATE_PATH = Path("localdata/persistence_progress.state.json")
WALLET_SAMPLE_PATH = Path("localdata/persistence_wallets.json")
PAGE_LIMIT = 10_000


def parse_timestamp(value: object) -> datetime:
    """Parse epoch seconds or ISO-8601 into an aware UTC datetime."""
    if isinstance(value, bool):
        raise ValueError(f"invalid timestamp: {value!r}")
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str):
        text = value.strip()
        try:
            if text and all(character in "0123456789.-+" for character in text):
                return datetime.fromtimestamp(float(text), tz=timezone.utc)
        except (OverflowError, ValueError, OSError):
            pass
        normalized = text.replace(" ", "T")
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        if normalized.endswith("+00"):
            normalized = normalized[:-3] + "+00:00"
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    raise ValueError(f"invalid timestamp: {value!r}")


def epoch(value: datetime) -> int:
    return int(value.timestamp())


def parse_date(value: str) -> date:
    return date.fromisoformat(value)


def trade_key(trade: dict) -> tuple:
    return (
        trade.get("transactionHash"),
        trade.get("proxyWallet"),
        trade.get("conditionId"),
        trade.get("outcomeIndex"),
        trade.get("side"),
        trade.get("size"),
        trade.get("price"),
        trade.get("timestamp"),
    )


def dedupe_trades(trades: Iterable[dict]) -> list[dict]:
    seen: set[tuple] = set()
    result: list[dict] = []
    for trade in trades:
        key = trade_key(trade)
        if key in seen:
            continue
        seen.add(key)
        result.append(trade)
    return result


def fetch_complete_window(
    wallet: str,
    start: int,
    end: int,
    max_trades: int,
    depth: int = 0,
) -> tuple[list[dict], bool]:
    """Fetch a complete user window, splitting when the API page cap is hit.

    Returns rows and a truncation flag. The flag is never hidden from the
    caller: a clipped window is not allowed to masquerade as a scorecard.
    """
    if start > end:
        return [], False
    try:
        rows = fetch_wallet_history(
            wallet,
            max_trades=min(max_trades, PAGE_LIMIT),
            start=start,
            end=end,
            taker_only=False,
        )
    except RuntimeError:
        rows = []

    request_cap = min(max_trades, PAGE_LIMIT)
    if len(rows) < request_cap:
        return dedupe_trades(rows), False
    if max_trades < PAGE_LIMIT or depth >= 12 or end - start <= 1:
        return dedupe_trades(rows[:max_trades]), True

    midpoint = (start + end) // 2
    left, left_truncated = fetch_complete_window(wallet, start, midpoint, max_trades, depth + 1)
    right, right_truncated = fetch_complete_window(wallet, midpoint + 1, end, max_trades, depth + 1)
    combined = dedupe_trades(left + right)
    if len(combined) > max_trades:
        return combined[:max_trades], True
    return combined, left_truncated or right_truncated


def sample_wallets(min_wallets: int) -> tuple[set[str], int]:
    wallets: set[str] = set()
    ordered_wallets: list[str] = []
    offset = 0
    pages = 0
    while len(ordered_wallets) < min_wallets:
        batch = fetch_trades(
            limit=500,
            offset=offset,
            start=1,
            taker_only=False,
        )
        if not batch:
            break
        for trade in batch:
            wallet = trade.get("proxyWallet")
            if wallet and wallet not in wallets:
                wallets.add(str(wallet))
                ordered_wallets.append(str(wallet))
                if len(ordered_wallets) >= min_wallets:
                    break
        pages += 1
        offset += len(batch)
        if len(batch) < 500:
            break
    return set(ordered_wallets[:min_wallets]), pages


def load_or_sample_wallets(args: argparse.Namespace) -> tuple[set[str], int, bool]:
    if WALLET_SAMPLE_PATH.exists():
        try:
            saved = json.loads(WALLET_SAMPLE_PATH.read_text())
            saved_args = saved.get("parameters", {})
            expected = {
                "min_wallets": args.min_wallets,
                "split": args.split,
                "data_source": args.data_source,
            }
            if saved_args == expected and saved.get("wallets"):
                return set(saved["wallets"]), int(saved.get("pages", 0)), True
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
    wallets, pages = sample_wallets(args.min_wallets)
    WALLET_SAMPLE_PATH.parent.mkdir(parents=True, exist_ok=True)
    WALLET_SAMPLE_PATH.write_text(
        json.dumps(
            {
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
                "parameters": {
                    "min_wallets": args.min_wallets,
                    "split": args.split,
                    "data_source": args.data_source,
                },
                "wallets": sorted(wallets),
                "pages": pages,
            },
            indent=2,
        )
        + "\n"
    )
    return wallets, pages, False


def resolution_market_pages(max_markets: int = 5_000) -> tuple[list[dict], str | None]:
    markets: list[dict] = []
    offset = 0
    stop_reason: str | None = None
    while len(markets) < max_markets:
        try:
            batch = fetch_markets(
                limit=100,
                closed=True,
                offset=offset,
                recent_first=True,
            )
        except Exception as error:
            stop_reason = f"{type(error).__name__}: {error}"
            break
        if not batch:
            stop_reason = "empty page"
            break
        markets.extend(batch)
        offset += len(batch)
    unique: dict[str, dict] = {}
    for market in markets:
        condition_id = market.get("conditionId")
        if condition_id:
            unique[str(condition_id)] = market
    return list(unique.values()), stop_reason


def market_closed_epoch(market: dict) -> int | None:
    value = market.get("closedTime")
    if not value:
        return None
    try:
        return epoch(parse_timestamp(value))
    except (ValueError, TypeError, OSError):
        return None


def resolutions_available_by(
    markets: list[dict],
    resolutions: dict[str, int],
    cutoff: int,
) -> dict[str, int]:
    resolution_times = {
        str(market["conditionId"]): market_closed_epoch(market)
        for market in markets
        if market.get("conditionId")
    }
    return {
        condition_id: winner
        for condition_id, winner in resolutions.items()
        if resolution_times.get(condition_id) is not None
        and resolution_times[condition_id] < cutoff
    }


def choose_backfill_markets(
    markets: list[dict],
    start: int,
    end: int,
    count: int,
) -> list[dict]:
    candidates = [
        market
        for market in markets
        if start <= (market_closed_epoch(market) or -1) < end
    ]
    candidates.sort(key=lambda market: float(market.get("volume") or 0.0), reverse=True)
    return candidates[:count]


def collect_market_pool(
    markets: list[dict],
    wallet_filter: set[str] | None,
    max_trades_per_market: int,
    start: int,
    end: int,
) -> tuple[dict[str, list[dict]], int, int]:
    pool: defaultdict[str, list[dict]] = defaultdict(list)
    raw_rows = 0
    clipped_markets = 0
    for index, market in enumerate(markets, 1):
        condition_id = market.get("conditionId")
        if not condition_id:
            continue
        rows = fetch_market_history(
            str(condition_id),
            max_trades=max_trades_per_market,
            start=start,
            end=end,
            taker_only=False,
        )
        filtered_rows: list[dict] = []
        for trade in rows:
            try:
                timestamp = epoch(parse_timestamp(trade.get("timestamp")))
            except (TypeError, ValueError, OSError, OverflowError):
                continue
            if start <= timestamp <= end:
                filtered_rows.append(trade)
        rows = filtered_rows
        raw_rows += len(rows)
        if len(rows) >= max_trades_per_market:
            clipped_markets += 1
        for trade in rows:
            wallet = trade.get("proxyWallet")
            if not wallet or (wallet_filter is not None and wallet not in wallet_filter):
                continue
            pool[str(wallet)].append(trade)
        if index % 25 == 0:
            print(f"  market backfill {index}/{len(markets)} markets; {raw_rows} rows")
    return dict(pool), raw_rows, clipped_markets


def fetch_market_batch_complete(
    condition_ids: list[str],
    start: int,
    end: int,
    max_trades: int,
    depth: int = 0,
) -> tuple[list[dict], int, int]:
    try:
        rows = fetch_market_batch_history(
            condition_ids,
            max_trades=max_trades,
            start=start,
            end=end,
            taker_only=False,
        )
    except Exception:
        if len(condition_ids) == 1 or depth >= 8:
            return [], 0, 1
        midpoint = len(condition_ids) // 2
        left, left_clipped, left_errors = fetch_market_batch_complete(
            condition_ids[:midpoint], start, end, max_trades, depth + 1
        )
        right, right_clipped, right_errors = fetch_market_batch_complete(
            condition_ids[midpoint:], start, end, max_trades, depth + 1
        )
        return (
            dedupe_trades(left + right),
            left_clipped + right_clipped,
            left_errors + right_errors,
        )
    rows = dedupe_trades(rows)
    if len(rows) < max_trades:
        return rows, 0, 0
    if len(condition_ids) == 1 or depth >= 8:
        return rows, 1, 0
    midpoint = len(condition_ids) // 2
    left, left_clipped, left_errors = fetch_market_batch_complete(
        condition_ids[:midpoint], start, end, max_trades, depth + 1
    )
    right, right_clipped, right_errors = fetch_market_batch_complete(
        condition_ids[midpoint:], start, end, max_trades, depth + 1
    )
    return (
        dedupe_trades(left + right),
        left_clipped + right_clipped,
        left_errors + right_errors,
    )


def collect_market_pool_batched(
    markets: list[dict],
    wallet_filter: set[str] | None,
    max_trades_per_batch: int,
    start: int,
    end: int,
    batch_size: int = 20,
) -> tuple[dict[str, list[dict]], int, int, int]:
    pool: defaultdict[str, list[dict]] = defaultdict(list)
    condition_ids = [str(market["conditionId"]) for market in markets if market.get("conditionId")]
    raw_rows = 0
    clipped_batches = 0
    failed_batches = 0
    for offset in range(0, len(condition_ids), batch_size):
        batch_ids = condition_ids[offset : offset + batch_size]
        rows, clipped, errors = fetch_market_batch_complete(
            batch_ids, start, end, max_trades_per_batch
        )
        clipped_batches += clipped
        failed_batches += errors
        filtered_rows: list[dict] = []
        for trade in rows:
            try:
                timestamp = epoch(parse_timestamp(trade.get("timestamp")))
            except (TypeError, ValueError, OSError, OverflowError):
                continue
            if start <= timestamp <= end:
                filtered_rows.append(trade)
        raw_rows += len(filtered_rows)
        for trade in filtered_rows:
            wallet = trade.get("proxyWallet")
            if not wallet or (wallet_filter is not None and wallet not in wallet_filter):
                continue
            pool[str(wallet)].append(trade)
        print(
            f"  market batch {min(offset + batch_size, len(condition_ids))}/"
            f"{len(condition_ids)} markets; {raw_rows} rows",
            flush=True,
        )
    return dict(pool), raw_rows, clipped_batches, failed_batches


def score_market_pools(
    wallets: set[str],
    pool_a: dict[str, list[dict]],
    pool_b: dict[str, list[dict]],
    resolutions_a: dict[str, int],
    resolutions_b: dict[str, int],
) -> tuple[list[tuple[WalletScore, WalletScore]], dict[str, int]]:
    scored: list[tuple[WalletScore, WalletScore]] = []
    skips: defaultdict[str, int] = defaultdict(int)
    for wallet in wallets:
        positions_a, skips_a = build_positions(pool_a.get(wallet, []), resolutions_a)
        positions_b, skips_b = build_positions(pool_b.get(wallet, []), resolutions_b)
        for key, value in skips_a.items():
            skips[key] += value
        for key, value in skips_b.items():
            skips[key] += value
        scored.append(
            (
                score_wallet(wallet, positions_a, min_n=GATES.min_trades_rank),
                score_wallet(wallet, positions_b, min_n=GATES.min_trades_test),
            )
        )
    return scored, dict(skips)


def invert_trades(trades: list[dict]) -> list[dict]:
    """Construct a frictionless binary fade of each wallet trade.

    BUY outcome i becomes BUY outcome 1-i; SELL outcome i becomes SELL
    outcome 1-i. The price is the binary complement 1-price. This is a gross
    research transform, not an executable fill model.
    """
    inverted: list[dict] = []
    for trade in trades:
        try:
            outcome_index = int(trade["outcomeIndex"])
            price = float(trade["price"])
        except (KeyError, TypeError, ValueError):
            continue
        if outcome_index not in (0, 1) or not 0 <= price <= 1:
            continue
        copy = dict(trade)
        copy["outcomeIndex"] = 1 - outcome_index
        copy["price"] = 1.0 - price
        inverted.append(copy)
    return inverted


def score_fade_pools(
    wallets: set[str],
    pool_a: dict[str, list[dict]],
    pool_b: dict[str, list[dict]],
    resolutions_a: dict[str, int],
    resolutions_b: dict[str, int],
) -> tuple[dict[str, tuple[WalletScore, WalletScore]], dict[str, int]]:
    scores: dict[str, tuple[WalletScore, WalletScore]] = {}
    skips: defaultdict[str, int] = defaultdict(int)
    for wallet in wallets:
        positions_a, skips_a = build_positions(
            invert_trades(pool_a.get(wallet, [])), resolutions_a
        )
        positions_b, skips_b = build_positions(
            invert_trades(pool_b.get(wallet, [])), resolutions_b
        )
        for key, value in skips_a.items():
            skips[key] += value
        for key, value in skips_b.items():
            skips[key] += value
        scores[wallet] = (
            score_wallet(wallet, positions_a, min_n=GATES.min_trades_rank),
            score_wallet(wallet, positions_b, min_n=GATES.min_trades_test),
        )
    return scores, dict(skips)


def score_windows(
    wallet: str,
    resolutions_a: dict[str, int],
    resolutions_b: dict[str, int],
    start: int,
    split: int,
    end: int,
    max_history_trades: int,
) -> tuple[WalletScore, WalletScore, dict[str, int], bool]:
    trades_a, truncated_a = fetch_complete_window(
        wallet, start, split - 1, max_history_trades
    )
    trades_b, truncated_b = fetch_complete_window(
        wallet, split, end, max_history_trades
    )
    positions_a, skips_a = build_positions(trades_a, resolutions_a)
    positions_b, skips_b = build_positions(trades_b, resolutions_b)
    skips: defaultdict[str, int] = defaultdict(int)
    for key, value in skips_a.items():
        skips[key] += value
    for key, value in skips_b.items():
        skips[key] += value
    return (
        score_wallet(wallet, positions_a, min_n=GATES.min_trades_rank),
        score_wallet(wallet, positions_b, min_n=GATES.min_trades_test),
        dict(skips),
        truncated_a or truncated_b,
    )


def stake_weighted_roi(
    scores: Iterable[WalletScore],
    min_trades: int,
) -> tuple[float | None, int, float, float]:
    staked = 0.0
    pnl = 0.0
    wallets = 0
    for score in scores:
        if score.n_trades < min_trades:
            continue
        staked += score.staked
        pnl += score.pnl
        wallets += 1
    return (pnl / staked if staked > 0 else None, wallets, staked, pnl)


def checkpoint_signature(args: argparse.Namespace, wallets: set[str]) -> str:
    payload = {
        "min_wallets": args.min_wallets,
        "split": args.split,
        "max_history_trades": args.max_history_trades,
        "data_source": args.data_source,
        "wallets": sorted(wallets),
    }
    encoded = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _fsync_directory(path: Path) -> None:
    """Best-effort directory sync after atomic replacement."""
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _atomic_replace(path: Path, payload: bytes) -> None:
    """Write and fsync a sibling temp file before atomically replacing ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        _fsync_directory(path.parent)
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass


def _write_checkpoint_state(signature: str, committed_bytes: int) -> None:
    state = {
        "kind": "state",
        "signature": signature,
        "committed_bytes": committed_bytes,
    }
    _atomic_replace(
        CHECKPOINT_STATE_PATH,
        (json.dumps(state, sort_keys=True) + "\n").encode("utf-8"),
    )


def _read_checkpoint_records(payload: bytes) -> tuple[str, dict[str, dict]]:
    if not payload or not payload.endswith(b"\n"):
        raise RuntimeError("persistence checkpoint ends in an uncommitted partial line")
    try:
        lines = payload.decode("utf-8").splitlines()
        metadata = json.loads(lines[0])
    except (UnicodeDecodeError, json.JSONDecodeError, IndexError) as error:
        raise RuntimeError("persistence checkpoint metadata is corrupt") from error
    if not isinstance(metadata, dict) or metadata.get("kind") != "meta":
        raise RuntimeError("persistence checkpoint metadata is invalid")
    signature = metadata.get("signature")
    if not isinstance(signature, str) or not signature:
        raise RuntimeError("persistence checkpoint has no run signature")

    records: dict[str, dict] = {}
    for line in lines[1:]:
        try:
            record = json.loads(line)
        except json.JSONDecodeError as error:
            message = "persistence checkpoint contains a corrupt committed record"
            raise RuntimeError(message) from error
        if not isinstance(record, dict):
            raise TypeError("persistence checkpoint records must be objects")
        if record.get("kind") == "wallet" and record.get("wallet"):
            records[str(record["wallet"])] = record
    return signature, records


def _truncate_checkpoint(size: int) -> None:
    with CHECKPOINT_PATH.open("r+b") as handle:
        handle.truncate(size)
        handle.flush()
        os.fsync(handle.fileno())


def load_checkpoint(signature: str) -> dict[str, dict]:
    """Load only committed JSONL records and discard any uncommitted tail.

    The sidecar's byte watermark is replaced atomically after each durable
    append. A missing sidecar denotes a pre-watermark checkpoint and is
    migrated using its complete newline-terminated records.
    """
    if not CHECKPOINT_PATH.exists():
        return {}
    try:
        payload = CHECKPOINT_PATH.read_bytes()
    except OSError as error:
        raise RuntimeError("could not read persistence checkpoint") from error

    if CHECKPOINT_STATE_PATH.exists():
        try:
            state = json.loads(CHECKPOINT_STATE_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError("persistence checkpoint state is corrupt") from error
        if (
            not isinstance(state, dict)
            or state.get("kind") != "state"
            or not isinstance(state.get("signature"), str)
            or type(state.get("committed_bytes")) is not int
            or state["committed_bytes"] <= 0
        ):
            raise RuntimeError("persistence checkpoint state is invalid")
        if state["signature"] != signature:
            return {}
        committed_bytes = state["committed_bytes"]
        if committed_bytes > len(payload):
            raise RuntimeError("persistence checkpoint is shorter than its committed watermark")
        committed = payload[:committed_bytes]
        if not committed.endswith(b"\n"):
            raise RuntimeError("persistence checkpoint watermark is not at a record boundary")
        if committed_bytes < len(payload):
            _truncate_checkpoint(committed_bytes)
        stored_signature, records = _read_checkpoint_records(committed)
        if stored_signature != signature:
            raise RuntimeError("persistence checkpoint state and metadata signatures disagree")
        return records

    # Upgrade the earlier JSONL-only format. A crash may have left only the
    # final record incomplete; retain every complete record before that tail.
    complete_bytes = payload.rfind(b"\n") + 1
    if complete_bytes == 0:
        return {}
    if complete_bytes < len(payload):
        _truncate_checkpoint(complete_bytes)
    stored_signature, records = _read_checkpoint_records(payload[:complete_bytes])
    if stored_signature != signature:
        return {}
    _write_checkpoint_state(signature, complete_bytes)
    return records


def start_checkpoint(signature: str) -> None:
    metadata = {
        "kind": "meta",
        "signature": signature,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    payload = (json.dumps(metadata, sort_keys=True) + "\n").encode("utf-8")
    _atomic_replace(CHECKPOINT_PATH, payload)
    _write_checkpoint_state(signature, len(payload))


def append_checkpoint(record: dict, signature: str) -> None:
    """Durably append one record, then atomically advance its byte watermark."""
    if not CHECKPOINT_PATH.exists() or not CHECKPOINT_STATE_PATH.exists():
        raise RuntimeError("persistence checkpoint must be initialized before appending")
    try:
        state = json.loads(CHECKPOINT_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError("persistence checkpoint state is corrupt") from error
    if (
        not isinstance(state, dict)
        or state.get("kind") != "state"
        or state.get("signature") != signature
        or type(state.get("committed_bytes")) is not int
        or state["committed_bytes"] <= 0
    ):
        raise RuntimeError("persistence checkpoint state does not match this run")

    committed_bytes = state["committed_bytes"]
    line = (json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
    with CHECKPOINT_PATH.open("r+b") as handle:
        handle.seek(0, 2)
        if handle.tell() < committed_bytes:
            raise RuntimeError("persistence checkpoint is shorter than its committed watermark")
        handle.seek(committed_bytes)
        handle.truncate()
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
    _write_checkpoint_state(signature, committed_bytes + len(line))


def analyze_fade(
    eligible: list[tuple[WalletScore, WalletScore]],
    fade_scores: dict[str, tuple[WalletScore, WalletScore]],
    cohort_n: int,
    seed: int,
) -> dict:
    if not fade_scores:
        return {
            "fade_status": "unavailable",
            "fade_error": "no fade score pool was built",
        }
    bottom = sorted(
        eligible,
        key=lambda pair: (pair[0].wilson_lb, pair[0].roi, pair[0].wallet),
    )
    bottom = bottom[: min(cohort_n, len(bottom))]
    population = [pair for pair in eligible if pair[0].wallet in fade_scores]
    if len(bottom) < 2 or len(population) < 2:
        return {
            "fade_status": "underpowered_A",
            "fade_cohort_size": len(bottom),
            "fade_population_size": len(population),
        }

    bottom_direct_roi, bottom_direct_n, _, _ = stake_weighted_roi(
        [pair[1] for pair in bottom], GATES.min_trades_test
    )
    fade_population_scores = [fade_scores[pair[0].wallet][1] for pair in population]
    fade_cohort_scores = [fade_scores[pair[0].wallet][1] for pair in bottom]
    fade_cohort_roi, fade_cohort_b_n, fade_cohort_staked, fade_cohort_pnl = stake_weighted_roi(
        fade_cohort_scores, GATES.min_trades_test
    )
    fade_population_roi, fade_population_b_n, fade_population_staked, fade_population_pnl = stake_weighted_roi(
        fade_population_scores, GATES.min_trades_test
    )
    if fade_cohort_roi is None or fade_population_roi is None:
        return {
            "fade_status": "underpowered_B",
            "fade_cohort_size": len(bottom),
            "fade_population_size": len(population),
            "fade_direct_bottom_roi_B": bottom_direct_roi,
            "fade_cohort_n_B": fade_cohort_b_n,
            "fade_population_n_B": fade_population_b_n,
        }

    fade_edge = fade_cohort_roi - fade_population_roi
    rng = random.Random(seed)
    null_edges: list[float] = []
    for _ in range(20):
        shuffled = population[:]
        rng.shuffle(shuffled)
        random_scores = [fade_scores[pair[0].wallet][1] for pair in shuffled[: len(bottom)]]
        random_roi, _, _, _ = stake_weighted_roi(random_scores, GATES.min_trades_test)
        if random_roi is not None:
            null_edges.append(random_roi - fade_population_roi)
    null_mean = sum(null_edges) / len(null_edges) if null_edges else None
    null_sd = (
        sum((value - null_mean) ** 2 for value in null_edges) / len(null_edges)
    ) ** 0.5 if null_edges and null_mean is not None else None
    is_noise = (
        null_mean is not None
        and null_sd is not None
        and abs(fade_edge - null_mean) <= null_sd
    )
    if fade_edge >= GATES.min_cohort_edge:
        base = "FADE THESIS SUPPORTED"
    elif fade_edge < 0:
        base = "FADE THESIS REJECTED"
    else:
        base = "FADE WEAK / INCONCLUSIVE"
    verdict = f"{base} — NOISE-INDISTINGUISHABLE" if is_noise else base
    return {
        "fade_status": "complete",
        "fade_cohort_size": len(bottom),
        "fade_population_size": len(population),
        "fade_cohort_n_B": fade_cohort_b_n,
        "fade_population_n_B": fade_population_b_n,
        "fade_cohort_staked_B": fade_cohort_staked,
        "fade_population_staked_B": fade_population_staked,
        "fade_cohort_pnl_B": fade_cohort_pnl,
        "fade_population_pnl_B": fade_population_pnl,
        "fade_direct_bottom_roi_B": bottom_direct_roi,
        "fade_cohort_roi_B": fade_cohort_roi,
        "fade_population_roi_B": fade_population_roi,
        "fade_edge": fade_edge,
        "fade_null_mean": null_mean,
        "fade_null_sd": null_sd,
        "fade_null_iterations": len(null_edges),
        "fade_is_noise": is_noise,
        "fade_verdict": verdict,
        "fade_rank_definition": "lowest Period-A Wilson lower bound, then lowest gross ROI",
        "fade_price_model": "binary complement price 1-p; gross frictionless research transform",
    }


def markout_scores(
    pool: dict[str, list[dict]],
    horizon_seconds: int,
) -> dict[str, dict]:
    all_trades = dedupe_trades(
        trade
        for trades in pool.values()
        for trade in trades
    )
    price_points: defaultdict[tuple[str, int], list[tuple[int, float]]] = defaultdict(list)
    for trade in all_trades:
        try:
            condition_id = str(trade["conditionId"])
            outcome_index = int(trade["outcomeIndex"])
            timestamp = epoch(parse_timestamp(trade["timestamp"]))
            price = float(trade["price"])
        except (KeyError, TypeError, ValueError, OSError, OverflowError):
            continue
        if outcome_index not in (0, 1) or not 0 <= price <= 1:
            continue
        price_points[(condition_id, outcome_index)].append((timestamp, price))
    for points in price_points.values():
        points.sort()

    scores: defaultdict[str, dict] = defaultdict(
        lambda: {
            "n_events": 0,
            "n_markets": set(),
            "notional": 0.0,
            "pnl": 0.0,
        }
    )
    for wallet, trades in pool.items():
        for trade in trades:
            try:
                condition_id = str(trade["conditionId"])
                outcome_index = int(trade["outcomeIndex"])
                timestamp = epoch(parse_timestamp(trade["timestamp"]))
                price = float(trade["price"])
                size = float(trade["size"])
                side = str(trade["side"]).upper()
            except (KeyError, TypeError, ValueError, OSError, OverflowError):
                continue
            if outcome_index not in (0, 1) or side not in {"BUY", "SELL"}:
                continue
            points = price_points.get((condition_id, outcome_index), [])
            times = [point[0] for point in points]
            index = bisect.bisect_left(times, timestamp + horizon_seconds)
            if index >= len(points):
                continue
            future_price = points[index][1]
            signed_move = future_price - price if side == "BUY" else price - future_price
            item = scores[wallet]
            item["n_events"] += 1
            item["n_markets"].add(condition_id)
            item["notional"] += abs(size * price)
            item["pnl"] += size * signed_move
    result: dict[str, dict] = {}
    for wallet, item in scores.items():
        result[wallet] = {
            "n_events": item["n_events"],
            "n_markets": len(item["n_markets"]),
            "notional": item["notional"],
            "pnl": item["pnl"],
            "roi": item["pnl"] / item["notional"] if item["notional"] > 0 else 0.0,
        }
    return result


def weighted_markout(scores: list[dict], min_events: int) -> tuple[float | None, int, float, float]:
    notional = 0.0
    pnl = 0.0
    wallets = 0
    for score in scores:
        if score["n_events"] < min_events:
            continue
        notional += score["notional"]
        pnl += score["pnl"]
        wallets += 1
    return (pnl / notional if notional > 0 else None, wallets, notional, pnl)


def analyze_markout(
    pool_a: dict[str, list[dict]],
    pool_b: dict[str, list[dict]],
    horizon_seconds: int,
    cohort_n: int,
    seed: int,
) -> dict:
    scores_a = markout_scores(pool_a, horizon_seconds)
    scores_b = markout_scores(pool_b, horizon_seconds)
    eligible = [
        (wallet, score)
        for wallet, score in scores_a.items()
        if score["n_events"] >= GATES.min_trades_rank
        and score["n_markets"] >= GATES.min_markets
        and wallet in scores_b
    ]
    eligible.sort(key=lambda item: (-item[1]["roi"], item[0]))
    cohort = eligible[: min(cohort_n, len(eligible))]
    population = eligible
    if len(cohort) < 2 or len(population) < 2:
        return {
            "markout_status": "underpowered_A",
            "markout_horizon_seconds": horizon_seconds,
            "markout_eligible_A": len(eligible),
            "markout_cohort_size": len(cohort),
        }
    cohort_scores_b = [scores_b[wallet] for wallet, _ in cohort]
    population_scores_b = [scores_b[wallet] for wallet, _ in population]
    cohort_roi, cohort_n_b, cohort_notional, cohort_pnl = weighted_markout(
        cohort_scores_b, GATES.min_trades_test
    )
    population_roi, population_n_b, population_notional, population_pnl = weighted_markout(
        population_scores_b, GATES.min_trades_test
    )
    if cohort_roi is None or population_roi is None:
        return {
            "markout_status": "underpowered_B",
            "markout_horizon_seconds": horizon_seconds,
            "markout_eligible_A": len(eligible),
            "markout_cohort_size": len(cohort),
            "markout_cohort_n_B": cohort_n_b,
            "markout_population_n_B": population_n_b,
        }
    edge = cohort_roi - population_roi
    rng = random.Random(seed)
    null_edges: list[float] = []
    for _ in range(20):
        shuffled = population[:]
        rng.shuffle(shuffled)
        random_scores = [scores_b[wallet] for wallet, _ in shuffled[: len(cohort)]]
        random_roi, _, _, _ = weighted_markout(random_scores, GATES.min_trades_test)
        if random_roi is not None:
            null_edges.append(random_roi - population_roi)
    null_mean = sum(null_edges) / len(null_edges) if null_edges else None
    null_sd = (
        sum((value - null_mean) ** 2 for value in null_edges) / len(null_edges)
    ) ** 0.5 if null_edges and null_mean is not None else None
    is_noise = (
        null_mean is not None
        and null_sd is not None
        and abs(edge - null_mean) <= null_sd
    )
    if edge >= GATES.min_cohort_edge:
        base = "MARKOUT THESIS SUPPORTED"
    elif edge < 0:
        base = "MARKOUT THESIS REJECTED"
    else:
        base = "MARKOUT WEAK / INCONCLUSIVE"
    verdict = f"{base} — NOISE-INDISTINGUISHABLE" if is_noise else base
    return {
        "markout_status": "complete",
        "markout_horizon_seconds": horizon_seconds,
        "markout_eligible_A": len(eligible),
        "markout_cohort_size": len(cohort),
        "markout_cohort_n_B": cohort_n_b,
        "markout_population_n_B": population_n_b,
        "markout_cohort_notional_B": cohort_notional,
        "markout_population_notional_B": population_notional,
        "markout_cohort_pnl_B": cohort_pnl,
        "markout_population_pnl_B": population_pnl,
        "markout_cohort_roi_B": cohort_roi,
        "markout_population_roi_B": population_roi,
        "markout_edge": edge,
        "markout_null_mean": null_mean,
        "markout_null_sd": null_sd,
        "markout_null_iterations": len(null_edges),
        "markout_is_noise": is_noise,
        "markout_verdict": verdict,
        "markout_price_definition": "next same-market same-outcome trade at or after the horizon",
        "markout_fee_note": "gross trade-markout proxy; spread, fees, and follower latency are not modeled",
    }


def calibration_observations(
    markets: list[dict],
    pool: dict[str, list[dict]],
    resolutions: dict[str, int],
    horizon_seconds: int,
) -> list[tuple[float, int]]:
    market_trades: defaultdict[str, list[dict]] = defaultdict(list)
    for trades in pool.values():
        for trade in trades:
            condition_id = trade.get("conditionId")
            if condition_id:
                market_trades[str(condition_id)].append(trade)
    observations: list[tuple[float, int]] = []
    for market in markets:
        condition_id = market.get("conditionId")
        close_time = market_closed_epoch(market)
        if not condition_id or close_time is None or condition_id not in resolutions:
            continue
        cutoff = close_time - horizon_seconds
        latest: dict[int, tuple[int, float]] = {}
        for trade in market_trades.get(str(condition_id), []):
            try:
                timestamp = epoch(parse_timestamp(trade.get("timestamp")))
                outcome_index = int(trade.get("outcomeIndex"))
                price = float(trade.get("price"))
            except (TypeError, ValueError, OSError, OverflowError):
                continue
            if outcome_index not in (0, 1) or not 0 <= price <= 1 or timestamp > cutoff:
                continue
            if outcome_index not in latest or timestamp > latest[outcome_index][0]:
                latest[outcome_index] = (timestamp, price)
        if 0 in latest:
            probability = latest[0][1]
        elif 1 in latest:
            probability = 1.0 - latest[1][1]
        else:
            continue
        winner = 1 if int(resolutions[str(condition_id)]) == 0 else 0
        observations.append((max(0.0, min(1.0, probability)), winner))
    return observations


def analyze_calibration(
    markets: list[dict],
    pool: dict[str, list[dict]],
    resolutions: dict[str, int],
    horizon_seconds: int,
) -> dict:
    market_trades: defaultdict[str, list[dict]] = defaultdict(list)
    for trades in pool.values():
        for trade in trades:
            condition_id = trade.get("conditionId")
            if condition_id:
                market_trades[str(condition_id)].append(trade)

    observations: list[tuple[float, int]] = []
    for market in markets:
        condition_id = market.get("conditionId")
        close_time = market_closed_epoch(market)
        if not condition_id or close_time is None or condition_id not in resolutions:
            continue
        cutoff = close_time - horizon_seconds
        latest: dict[int, tuple[int, float]] = {}
        for trade in market_trades.get(str(condition_id), []):
            try:
                timestamp = epoch(parse_timestamp(trade.get("timestamp")))
                outcome_index = int(trade.get("outcomeIndex"))
                price = float(trade.get("price"))
            except (TypeError, ValueError, OSError, OverflowError):
                continue
            if outcome_index not in (0, 1) or not 0 <= price <= 1 or timestamp > cutoff:
                continue
            if outcome_index not in latest or timestamp > latest[outcome_index][0]:
                latest[outcome_index] = (timestamp, price)
        if 0 in latest:
            probability = latest[0][1]
        elif 1 in latest:
            probability = 1.0 - latest[1][1]
        else:
            continue
        winner = 1 if int(resolutions[str(condition_id)]) == 0 else 0
        observations.append((max(0.0, min(1.0, probability)), winner))

    result: dict = {
        "calibration_horizon_seconds": horizon_seconds,
        "calibration_n": len(observations),
    }
    if len(observations) < 20:
        result["calibration_status"] = "underpowered"
        return result

    probabilities = [item[0] for item in observations]
    outcomes = [item[1] for item in observations]
    brier = sum((p - y) ** 2 for p, y in observations) / len(observations)
    logloss = sum(
        -y * math.log(max(p, 1e-6)) - (1 - y) * math.log(max(1 - p, 1e-6))
        for p, y in observations
    ) / len(observations)
    result.update(
        calibration_status="complete",
        calibration_mean_probability=sum(probabilities) / len(probabilities),
        calibration_observed_rate=sum(outcomes) / len(outcomes),
        calibration_bias=sum(y - p for p, y in observations) / len(observations),
        calibration_brier=brier,
        calibration_naive_brier=0.25,
        calibration_brier_lift=0.25 - brier,
        calibration_logloss=logloss,
    )
    bins = []
    for lower in [i / 10 for i in range(10)]:
        upper = lower + 0.1
        members = [
            item
            for item in observations
            if lower <= item[0] < upper
            or (upper == 1.0 and lower <= item[0] <= upper)
        ]
        if not members:
            continue
        bins.append(
            {
                "lower": lower,
                "upper": upper,
                "n": len(members),
                "mean_probability": sum(p for p, _ in members) / len(members),
                "observed_rate": sum(y for _, y in members) / len(members),
            }
        )
    result["calibration_bins"] = bins
    return result


def analyze_calibration_correction(
    observations_a: list[tuple[float, int]],
    observations_b: list[tuple[float, int]],
    min_edge: float,
    cost_bps: float,
    seed: int,
) -> dict:
    if len(observations_a) < 50 or len(observations_b) < 50:
        return {
            "correction_status": "underpowered",
            "correction_A_n": len(observations_a),
            "correction_B_n": len(observations_b),
        }

    n_bins = 5

    def bin_index(probability: float) -> int:
        return min(n_bins - 1, int(probability * n_bins))

    a_bins: list[list[tuple[float, int]]] = [[] for _ in range(n_bins)]
    for observation in observations_a:
        a_bins[bin_index(observation[0])].append(observation)

    def fit_corrections(outcome_bins: list[list[int]]) -> list[float]:
        corrections: list[float] = []
        for index, members in enumerate(a_bins):
            if len(members) < 20:
                corrections.append(0.0)
                continue
            probabilities = [probability for probability, _ in members]
            outcomes = outcome_bins[index]
            corrections.append(
                sum(outcome - probability for probability, outcome in zip(probabilities, outcomes))
                / len(members)
            )
        return corrections

    observed_outcome_bins = [[outcome for _, outcome in members] for members in a_bins]
    fitted_corrections = fit_corrections(observed_outcome_bins)
    cost_rate = cost_bps / 10_000

    def simulate(corrections: list[float]) -> dict:
        trades = 0
        notional = 0.0
        gross_pnl = 0.0
        net_pnl = 0.0
        for probability, outcome in observations_b:
            corrected = max(
                0.001,
                min(0.999, probability + corrections[bin_index(probability)]),
            )
            if corrected - probability >= min_edge:
                stake = probability
                gross = outcome - probability
            elif probability - corrected >= min_edge:
                stake = 1.0 - probability
                gross = probability - outcome
            else:
                continue
            if stake <= 0:
                continue
            trades += 1
            notional += stake
            gross_pnl += gross
            net_pnl += gross - cost_rate * stake
        return {
            "trades": trades,
            "notional": notional,
            "gross_pnl": gross_pnl,
            "net_pnl": net_pnl,
            "gross_roi": gross_pnl / notional if notional else None,
            "net_roi": net_pnl / notional if notional else None,
        }

    actual = simulate(fitted_corrections)

    def brier(corrections: list[float]) -> float:
        return sum(
            (max(0.001, min(0.999, probability + corrections[bin_index(probability)])) - outcome) ** 2
            for probability, outcome in observations_b
        ) / len(observations_b)

    raw_brier = sum((probability - outcome) ** 2 for probability, outcome in observations_b) / len(observations_b)
    corrected_brier = brier(fitted_corrections)
    brier_improvement = raw_brier - corrected_brier
    rng = random.Random(seed)
    null_net_rois: list[float] = []
    null_brier_improvements: list[float] = []
    for _ in range(1000):
        shuffled_outcomes = [outcome for _, outcome in observations_a]
        rng.shuffle(shuffled_outcomes)
        shuffled_bins = [[] for _ in range(n_bins)]
        for (probability, _), outcome in zip(observations_a, shuffled_outcomes):
            shuffled_bins[bin_index(probability)].append(outcome)
        null_corrections = fit_corrections(shuffled_bins)
        simulated = simulate(null_corrections)
        if simulated["net_roi"] is not None:
            null_net_rois.append(simulated["net_roi"])
        null_brier_improvements.append(raw_brier - brier(null_corrections))
    null_mean = sum(null_net_rois) / len(null_net_rois) if null_net_rois else None
    null_sd = (
        sum((value - null_mean) ** 2 for value in null_net_rois) / len(null_net_rois)
    ) ** 0.5 if null_net_rois and null_mean is not None else None
    brier_null_mean = sum(null_brier_improvements) / len(null_brier_improvements)
    brier_null_sd = (
        sum((value - brier_null_mean) ** 2 for value in null_brier_improvements)
        / len(null_brier_improvements)
    ) ** 0.5
    brier_supported = brier_improvement > brier_null_mean + brier_null_sd
    trade_null_degenerate = null_sd is None or null_sd <= 1e-12
    is_noise = (
        actual["net_roi"] is None
        or null_mean is None
        or null_sd is None
        or trade_null_degenerate
        or abs(actual["net_roi"] - null_mean) <= null_sd
    )
    if actual["net_roi"] is None or actual["trades"] < 20:
        verdict = "CALIBRATION CORRECTION UNDERPOWERED"
    elif brier_supported and trade_null_degenerate:
        verdict = "CALIBRATION CORRECTION DESCRIPTIVELY SUPPORTED; TRADING NULL DEGENERATE"
    elif actual["net_roi"] >= GATES.min_cohort_edge and not is_noise:
        verdict = "CALIBRATION CORRECTION SUPPORTED"
    elif actual["net_roi"] < 0 and not is_noise:
        verdict = "CALIBRATION CORRECTION REJECTED"
    else:
        verdict = "CALIBRATION CORRECTION WEAK / NOISE"
    return {
        "correction_status": "complete",
        "correction_A_n": len(observations_a),
        "correction_B_n": len(observations_b),
        "correction_fit_bins": n_bins,
        "correction_bin_corrections": fitted_corrections,
        "correction_min_edge": min_edge,
        "correction_cost_bps": cost_bps,
        "correction_trades_B": actual["trades"],
        "correction_notional_B": actual["notional"],
        "correction_gross_pnl_B": actual["gross_pnl"],
        "correction_net_pnl_B": actual["net_pnl"],
        "correction_gross_roi_B": actual["gross_roi"],
        "correction_net_roi_B": actual["net_roi"],
        "correction_raw_brier_B": raw_brier,
        "correction_corrected_brier_B": corrected_brier,
        "correction_brier_improvement_B": brier_improvement,
        "correction_brier_null_mean": brier_null_mean,
        "correction_brier_null_sd": brier_null_sd,
        "correction_brier_supported": brier_supported,
        "correction_null_mean_net_roi": null_mean,
        "correction_null_sd_net_roi": null_sd,
        "correction_trade_null_degenerate": trade_null_degenerate,
        "correction_null_iterations": len(null_net_rois),
        "correction_is_noise": is_noise,
        "correction_verdict": verdict,
        "correction_price_model": "last trade at fixed horizon before close; binary complement for outcome 1",
    }


def write_report(payload: dict) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(payload, indent=2) + "\n")


def base_report(split: str, boundary: dict, sampled: int, pages: int) -> dict:
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "split_date": split,
        "boundary_min_date": boundary.get("recommended_min_date"),
        "wallets_sampled": sampled,
        "sample_pages": pages,
        "eligible_A": 0,
        "cohort_size": 0,
        "cohort_n_B": 0,
        "population_n_B": 0,
        "cohort_staked_B": 0.0,
        "population_staked_B": 0.0,
        "cohort_roi_B": None,
        "population_roi_B": None,
        "edge": None,
        "null_mean": None,
        "null_sd": None,
        "null_iterations": 0,
        "is_noise": None,
        "verdict": None,
        "status": "started",
        "sampling_bias_note": "The public feed is recency ordered and is not a random wallet sample.",
        "data_source": "wallet",
        "roi_basis": "gross_before_fees_and_rebates",
        "actionability_note": "Net fees, rebates, and post-trade latency are not modeled by the public trade rows.",
    }


def print_summary(report: dict) -> None:
    print("\n" + "=" * 64)
    print("PERSISTENCE FALSIFICATION REPORT")
    print("=" * 64)
    print(f"  Split date          : {report['split_date']}")
    print(f"  Wallets sampled     : {report['wallets_sampled']}")
    print(f"  Sample pages        : {report['sample_pages']}")
    print(f"  Eligible in A       : {report['eligible_A']}")
    print(f"  Cohort size         : {report['cohort_size']}")
    print(f"  Cohort B wallets    : {report['cohort_n_B']}  (staked: ${report['cohort_staked_B']:.2f})")
    print(f"  Population B wallets: {report['population_n_B']}  (staked: ${report['population_staked_B']:.2f})")
    print(f"  Cohort ROI (B)      : {report['cohort_roi_B']!s}")
    print(f"  Population ROI (B)  : {report['population_roi_B']!s}")
    print(f"  Edge                : {report['edge']!s}")
    print(f"  Null mean (20x shuf): {report['null_mean']!s}  SD: {report['null_sd']!s}")
    print(f"  Verdict             : {report['verdict']!s}")
    if report.get("noise_caveat"):
        print(f"  Noise caveat        : {report['noise_caveat']}")
    if report.get("fade_status"):
        print("  Fade analysis       :")
        print(f"    status            : {report.get('fade_status')}")
        print(f"    direct bottom B   : {report.get('fade_direct_bottom_roi_B')}")
        print(f"    fade cohort ROI   : {report.get('fade_cohort_roi_B')}")
        print(f"    fade population   : {report.get('fade_population_roi_B')}")
        print(f"    fade edge         : {report.get('fade_edge')}")
        print(f"    fade verdict      : {report.get('fade_verdict')}")
    if report.get("markout_status"):
        print("  Markout analysis   :")
        print(f"    status            : {report.get('markout_status')}")
        print(f"    cohort ROI        : {report.get('markout_cohort_roi_B')}")
        print(f"    population ROI    : {report.get('markout_population_roi_B')}")
        print(f"    edge              : {report.get('markout_edge')}")
        print(f"    verdict           : {report.get('markout_verdict')}")
    if report.get("calibration_A_status") or report.get("calibration_B_status"):
        print("  Calibration        :")
        print(f"    A status          : {report.get('calibration_A_status')}")
        print(f"    B status          : {report.get('calibration_B_status')}")
        print(f"    Brier B           : {report.get('calibration_B_brier')}")
        print(f"    naive Brier B     : {report.get('calibration_B_naive_brier')}")
        print(f"    bias B            : {report.get('calibration_B_bias')}")
    if report.get("correction_status"):
        print("  Correction         :")
        print(f"    status            : {report.get('correction_status')}")
        print(f"    trades B          : {report.get('correction_trades_B')}")
        print(f"    net ROI B         : {report.get('correction_net_roi_B')}")
        print(f"    Brier improvement : {report.get('correction_brier_improvement_B')}")
        print(f"    null mean         : {report.get('correction_null_mean_net_roi')}")
        print(f"    null SD           : {report.get('correction_null_sd_net_roi')}")
        print(f"    verdict           : {report.get('correction_verdict')}")
    if report.get("status") != "complete":
        print(f"  Status              : {report['status']}")
    print("=" * 64)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--min-wallets", type=int, default=300)
    parser.add_argument("--split", default=GATES.split_date)
    parser.add_argument("--max-history-trades", type=int, default=50_000)
    parser.add_argument("--data-source", choices=("wallet", "market", "market_batch"), default="wallet")
    parser.add_argument("--backfill-markets", type=int, default=300)
    parser.add_argument("--max-market-trades", type=int, default=5_000)
    parser.add_argument("--market-batch-size", type=int, default=20)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--cohort-top-n", type=int, default=GATES.cohort_top_n)
    parser.add_argument("--analyze-fade", action="store_true")
    parser.add_argument("--fade-cohort-n", type=int, default=GATES.cohort_top_n)
    parser.add_argument("--analyze-markout", action="store_true")
    parser.add_argument("--markout-horizon", type=int, default=3600)
    parser.add_argument("--markout-cohort-n", type=int, default=GATES.cohort_top_n)
    parser.add_argument("--analyze-calibration", action="store_true")
    parser.add_argument("--calibration-horizon", type=int, default=86400)
    parser.add_argument("--analyze-correction", action="store_true")
    parser.add_argument("--correction-min-edge", type=float, default=0.02)
    parser.add_argument("--correction-cost-bps", type=float, default=200.0)
    args = parser.parse_args()

    boundary_path = Path("localdata/history_boundary.json")
    if not boundary_path.exists():
        print(f"ERROR: {boundary_path} not found. Run find_history_boundary.py first.")
        return 1
    boundary = json.loads(boundary_path.read_text())
    recommended = boundary.get("recommended_min_date")
    report = base_report(args.split, boundary, 0, 0)
    report["data_source"] = args.data_source
    if (args.analyze_fade or args.analyze_markout or args.analyze_calibration or args.analyze_correction) and args.data_source != "market_batch":
        report.update(
            status="invalid_mode",
            error="analysis flags require --data-source market_batch",
        )
        write_report(report)
        print("ERROR: analysis flags require --data-source market_batch")
        return 1
    if not recommended:
        report.update(status="invalid_boundary", error="recommended_min_date is missing")
        write_report(report)
        print("ERROR: history boundary has no recommended_min_date")
        return 1

    try:
        boundary_day = parse_date(recommended)
        split_day = parse_date(args.split)
    except ValueError as error:
        report.update(status="invalid_date", error=str(error))
        write_report(report)
        print(f"ERROR: invalid date: {error}")
        return 1
    if split_day < boundary_day:
        report.update(status="split_before_boundary", error="split date precedes usable resolution history")
        write_report(report)
        print(f"ERROR: split date {args.split!r} is before usable history boundary {recommended!r}.")
        print("Period A would contain markets with unrecoverable resolution truth.")
        return 1

    split_dt = datetime.combine(split_day, datetime.min.time(), tzinfo=timezone.utc)
    start_dt = datetime.combine(boundary_day, datetime.min.time(), tzinfo=timezone.utc)
    end_dt = datetime.now(timezone.utc)
    if split_dt >= end_dt:
        report.update(status="future_split", error="period B would be empty")
        write_report(report)
        print(f"ERROR: split date {args.split!r} is not in the past.")
        return 1

    print(f"Split date : {args.split}  (boundary: {recommended})")
    print(f"Sampling at least {args.min_wallets} wallets from the public feed...")
    try:
        wallets, pages, sample_resumed = load_or_sample_wallets(args)
    except Exception as error:
        report.update(status="sampling_failed", error=f"{type(error).__name__}: {error}")
        write_report(report)
        print(f"ERROR: wallet sampling failed: {error}")
        return 1
    report.update(
        wallets_sampled=len(wallets),
        sample_pages=pages,
        wallet_sample_path=str(WALLET_SAMPLE_PATH),
        sample_resumed=sample_resumed,
    )
    print(f"Collected {len(wallets)} wallets in {pages} pages.")
    print("NOTE: this is a recency-biased public-feed sample.")

    print("Fetching closed markets and resolution truth...")
    try:
        markets, market_stop = resolution_market_pages()
        excluded_markets = [market for market in markets if is_excluded_slug(market.get("slug"))]
        scoring_markets = [market for market in markets if not is_excluded_slug(market.get("slug"))]
        resolutions = resolutions_for(scoring_markets)
    except Exception as error:
        report.update(status="resolution_failed", error=f"{type(error).__name__}: {error}")
        write_report(report)
        print(f"ERROR: resolution map failed: {error}")
        return 1
    split_epoch = epoch(split_dt)
    resolutions_a = resolutions_available_by(scoring_markets, resolutions, split_epoch)
    print(
        f"Fetched {len(markets)} unique markets, excluded {len(excluded_markets)}, "
        f"and retained {len(resolutions)} clean resolutions."
    )
    print(f"Rankable A resolutions before split: {len(resolutions_a)}")
    if market_stop:
        print(f"Resolution paging stopped at API boundary: {market_stop}")

    scored: list[tuple[WalletScore, WalletScore]] = []
    aggregate_skips: defaultdict[str, int] = defaultdict(int)
    truncated_wallets = 0
    failures = 0
    market_rows_a = 0
    market_rows_b = 0
    clipped_markets_a = 0
    clipped_markets_b = 0
    market_errors_a = 0
    market_errors_b = 0
    fade_scores: dict[str, tuple[WalletScore, WalletScore]] = {}
    fade_skips: dict[str, int] = {}
    markout_report: dict = {}
    calibration_report: dict = {}
    correction_report: dict = {}
    checkpoint_records: dict[str, dict] = {}
    checkpoint_sig: str | None = None
    resumed_wallets = 0

    if args.data_source == "wallet":
        checkpoint_sig = checkpoint_signature(args, wallets)
        checkpoint_records = load_checkpoint(checkpoint_sig)
        if not checkpoint_records:
            start_checkpoint(checkpoint_sig)
        for record in checkpoint_records.values():
            if record.get("status") == "ok":
                scored.append(
                    (
                        WalletScore(**record["score_a"]),
                        WalletScore(**record["score_b"]),
                    )
                )
            for reason, count in record.get("skips", {}).items():
                aggregate_skips[reason] += count
            if record.get("truncated"):
                truncated_wallets += 1
            if record.get("status") == "error":
                failures += 1
        resumed_wallets = sum(
            1 for record in checkpoint_records.values() if record.get("status") == "ok"
        )
        report.update(
            checkpoint_path=str(CHECKPOINT_PATH),
            resumed_wallets=resumed_wallets,
        )

    if args.data_source in {"market", "market_batch"}:
        a_markets = choose_backfill_markets(
            scoring_markets, epoch(start_dt), epoch(split_dt), args.backfill_markets
        )
        b_markets = choose_backfill_markets(
            scoring_markets, epoch(split_dt), epoch(end_dt) + 1, args.backfill_markets
        )
        report.update(
            data_source=args.data_source,
            backfill_markets_A=len(a_markets),
            backfill_markets_B=len(b_markets),
        )
        print(
            f"Market backfill: {len(a_markets)} A markets and {len(b_markets)} B markets "
            f"selected by volume."
        )
        collector = (
            collect_market_pool_batched
            if args.data_source == "market_batch"
            else collect_market_pool
        )
        if args.data_source == "market_batch":
            pool_a, market_rows_a, clipped_markets_a, market_errors_a = collector(
                a_markets,
                None,
                args.max_market_trades,
                epoch(start_dt),
                epoch(split_dt) - 1,
                args.market_batch_size,
            )
        else:
            pool_a, market_rows_a, clipped_markets_a = collector(
                a_markets,
                None,
                args.max_market_trades,
                epoch(start_dt),
                epoch(split_dt) - 1,
            )
        historical_wallets = set(pool_a)
        if args.data_source == "market_batch":
            pool_b, market_rows_b, clipped_markets_b, market_errors_b = collector(
                b_markets,
                historical_wallets,
                args.max_market_trades,
                epoch(split_dt),
                epoch(end_dt),
                args.market_batch_size,
            )
        else:
            pool_b, market_rows_b, clipped_markets_b = collector(
                b_markets,
                historical_wallets,
                args.max_market_trades,
                epoch(split_dt),
                epoch(end_dt),
            )
        scored, aggregate_skips = score_market_pools(
            historical_wallets, pool_a, pool_b, resolutions_a, resolutions
        )
        if args.analyze_fade:
            fade_scores, fade_skips = score_fade_pools(
                historical_wallets, pool_a, pool_b, resolutions_a, resolutions
            )
        if args.analyze_markout:
            markout_report = analyze_markout(
                pool_a,
                pool_b,
                args.markout_horizon,
                args.markout_cohort_n,
                args.seed,
            )
        if args.analyze_calibration:
            calibration_report = {}
            for label, selected_markets, selected_pool, selected_resolutions in (
                ("A", a_markets, pool_a, resolutions_a),
                ("B", b_markets, pool_b, resolutions),
            ):
                values = analyze_calibration(
                    selected_markets,
                    selected_pool,
                    selected_resolutions,
                    args.calibration_horizon,
                )
                for key, value in values.items():
                    suffix = key.removeprefix("calibration_")
                    calibration_report[f"calibration_{label}_{suffix}"] = value
        if args.analyze_correction:
            observations_a = calibration_observations(
                a_markets, pool_a, resolutions_a, args.calibration_horizon
            )
            observations_b = calibration_observations(
                b_markets, pool_b, resolutions, args.calibration_horizon
            )
            correction_report = analyze_calibration_correction(
                observations_a,
                observations_b,
                args.correction_min_edge,
                args.correction_cost_bps,
                args.seed,
            )
        report.update(
            wallets_from_market_backfill=len(historical_wallets),
            market_rows_A=market_rows_a,
            market_rows_B=market_rows_b,
            clipped_markets_A=clipped_markets_a,
            clipped_markets_B=clipped_markets_b,
            market_batch_errors_A=market_errors_a,
            market_batch_errors_B=market_errors_b,
            market_selection_note=(
                "Market-first backfill is a non-random high-volume sample; rows are capped when "
                "market or batch clipping is nonzero."
            ),
            market_batch_size=args.market_batch_size if args.data_source == "market_batch" else None,
        )
    else:
        wallet_list = sorted(wallets)
        for index, wallet in enumerate(wallet_list, 1):
            if wallet in checkpoint_records and checkpoint_records[wallet].get("status") == "ok":
                continue
            if index == 1 or index % 10 == 0:
                print(f"  fetching wallet {index}/{len(wallet_list)}...", flush=True)
            try:
                score_a, score_b, skips, truncated = score_windows(
                    wallet,
                    resolutions_a,
                    resolutions,
                    epoch(start_dt),
                    epoch(split_dt),
                    epoch(end_dt),
                    args.max_history_trades,
                )
            except Exception as error:
                failures += 1
                append_checkpoint(
                    {
                        "kind": "wallet",
                        "wallet": wallet,
                        "status": "error",
                        "error": f"{type(error).__name__}: {error}",
                    },
                    checkpoint_sig,
                )
                print(f"  wallet {index}/{len(wallet_list)} failed: {wallet[:12]}... {error}")
                continue
            for reason, count in skips.items():
                aggregate_skips[reason] += count
            if checkpoint_records.get(wallet, {}).get("status") == "error":
                failures = max(0, failures - 1)
            append_checkpoint(
                {
                    "kind": "wallet",
                    "wallet": wallet,
                    "status": "ok",
                    "score_a": score_a.to_dict(),
                    "score_b": score_b.to_dict(),
                    "skips": skips,
                    "truncated": truncated,
                },
                checkpoint_sig,
            )
            checkpoint_records[wallet] = {
                "kind": "wallet",
                "wallet": wallet,
                "status": "ok",
                "score_a": score_a.to_dict(),
                "score_b": score_b.to_dict(),
                "skips": skips,
                "truncated": truncated,
            }
            if truncated:
                truncated_wallets += 1
                continue
            scored.append((score_a, score_b))
            if index % 25 == 0:
                print(f"  {index} / {len(wallet_list)} wallets processed...")

    eligible = [
        pair
        for pair in scored
        if pair[0].n_trades >= GATES.min_trades_rank
        and pair[0].n_markets >= GATES.min_markets
    ]
    eligible.sort(key=lambda pair: (-pair[0].wilson_lb, pair[0].wallet))
    cohort_size = min(args.cohort_top_n, len(eligible))
    report.update(
        eligible_A=len(eligible),
        cohort_size=cohort_size,
        aggregate_skip_counts=dict(aggregate_skips),
        truncated_wallets=truncated_wallets,
        wallet_failures=failures,
        resolution_markets=len(markets),
        excluded_markets=len(excluded_markets),
        resolvable_condition_ids=len(resolutions),
        rankable_A_resolutions=len(resolutions_a),
        ranking_resolution_cutoff=f"{args.split}T00:00:00Z",
        checkpointed_wallets=len(checkpoint_records),
    )

    if cohort_size == 0 or len(eligible) < 2:
        report.update(
            status="insufficient_overlap",
            error="fewer than two complete wallets cleared the period-A gates",
        )
        write_report(report)
        print(f"Eligible in A: {len(eligible)}")
        print("ERROR: there is not enough complete period-A overlap to run a comparison.")
        print("No verdict was manufactured from an empty or clipped sample.")
        print(f"Written: {REPORT_PATH}")
        return 1

    cohort = eligible[:cohort_size]
    cohort_scores_b = [score_b for _, score_b in cohort]
    population_scores_b = [score_b for _, score_b in eligible]
    cohort_roi, cohort_n, cohort_staked, cohort_pnl = stake_weighted_roi(
        cohort_scores_b, GATES.min_trades_test
    )
    population_roi, population_n, population_staked, population_pnl = stake_weighted_roi(
        population_scores_b, GATES.min_trades_test
    )
    if cohort_roi is None or population_roi is None:
        report.update(
            status="insufficient_period_b",
            error="period B has no stake for the cohort or population",
            cohort_n_B=cohort_n,
            population_n_B=population_n,
            cohort_staked_B=cohort_staked,
            population_staked_B=population_staked,
        )
        write_report(report)
        print("ERROR: period B has no scoreable stake for the comparison.")
        print(f"Written: {REPORT_PATH}")
        return 1

    edge = cohort_roi - population_roi
    rng = random.Random(args.seed)
    null_edges: list[float] = []
    for _ in range(20):
        shuffled = eligible[:]
        rng.shuffle(shuffled)
        random_cohort = [score_b for _, score_b in shuffled[:cohort_size]]
        random_roi, _, _, _ = stake_weighted_roi(random_cohort, GATES.min_trades_test)
        if random_roi is not None:
            null_edges.append(random_roi - population_roi)
    null_mean = sum(null_edges) / len(null_edges) if null_edges else None
    null_sd = (
        sum((value - null_mean) ** 2 for value in null_edges) / len(null_edges)
    ) ** 0.5 if null_edges and null_mean is not None else None
    is_noise = (
        null_mean is not None
        and null_sd is not None
        and abs(edge - null_mean) <= null_sd
    )

    if edge >= GATES.min_cohort_edge:
        base_verdict = "THESIS SUPPORTED"
    elif edge >= 0:
        base_verdict = "WEAK / INCONCLUSIVE"
    else:
        base_verdict = "THESIS REJECTED"
    noise_caveat = None
    verdict = base_verdict
    if is_noise:
        noise_caveat = (
            f"real edge {edge:+.4f} is within one shuffled standard deviation "
            f"of {null_mean:+.4f} ± {null_sd:.4f}; treat the result as noise"
        )
        verdict = f"{base_verdict} — NOISE-INDISTINGUISHABLE"
    underpowered_b = cohort_n < 2 or population_n < 2
    if underpowered_b:
        verdict = "WEAK / INCONCLUSIVE — PERIOD B SAMPLE TOO SMALL"
        report_status = "underpowered_period_b"
    elif args.data_source in {"market", "market_batch"} and (
        clipped_markets_a or clipped_markets_b or market_errors_a or market_errors_b
    ):
        verdict = "WEAK / INCONCLUSIVE — MARKET HISTORY CLIPPED"
        report_status = "exploratory_clipped"
    else:
        report_status = "complete"

    report.update(
        status=report_status,
        base_verdict=base_verdict,
        cohort_n_B=cohort_n,
        population_n_B=population_n,
        cohort_staked_B=cohort_staked,
        population_staked_B=population_staked,
        cohort_pnl_B=cohort_pnl,
        population_pnl_B=population_pnl,
        cohort_roi_B=cohort_roi,
        population_roi_B=population_roi,
        edge=edge,
        null_mean=null_mean,
        null_sd=null_sd,
        null_iterations=len(null_edges),
        is_noise=is_noise,
        underpowered_period_b=underpowered_b,
        verdict=verdict,
        noise_caveat=noise_caveat,
        population_definition="all eligible-A wallets with at least min_trades_test resolved positions in B",
        random_seed=args.seed,
    )
    if args.analyze_fade:
        report.update(analyze_fade(eligible, fade_scores, args.fade_cohort_n, args.seed))
    if args.analyze_markout:
        report.update(markout_report)
    if args.analyze_calibration:
        report.update(calibration_report)
    if args.analyze_correction:
        report.update(correction_report)
    write_report(report)
    print_summary(report)
    print(f"Written: {REPORT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

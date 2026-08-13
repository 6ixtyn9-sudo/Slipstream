# Slipstream

Slipstream is a read-only Polymarket research lab. It ranks traders rather
than outcomes and tests whether a wallet cohort selected in one period remains
profitable in the next period.

No credentials, capital, wallet key, order placement, or execution code is
needed. The adapters use public Gamma, Data API, and CLOB endpoints only.

## Current status

The code base is no longer a skeleton. The deterministic position assay and
API probe are green. The persistence experiment is deliberately adversarial:
it writes a diagnostic JSON report and refuses to manufacture a verdict when
the sampled wallet history does not intersect the resolved-market universe.

The default wallet-first sample is recency biased. A separate market-first
backfill mode is available for research when the live wallet feed has no
historical overlap. That mode is not random and reports per-market clipping;
its result must not be presented as a clean population estimate.

## Quickstart

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export PYTHONPATH=src
python -m pytest -q
python scripts/probe_polymarket.py
python scripts/find_history_boundary.py
python scripts/test_persistence.py --min-wallets 300 --split 2026-06-01
```

The final command requires `localdata/history_boundary.json` and writes
`localdata/persistence_report.json`. It uses server-side historical windows,
includes maker and taker fills, prevents unresolved-by-split outcomes from
leaking into Period A, uses the all-eligible population baseline, and records
clipping or insufficient overlap instead of silently treating missing data as
bad performance. Wallet-first scoring checkpoints completed wallets in
`localdata/persistence_progress.jsonl` and freezes the wallet sample in
`localdata/persistence_wallets.json` so an interrupted run can resume the same
sample.

For a resolved-market backfill experiment using batched market queries:

```bash
export PYTHONPATH=src
python scripts/test_persistence.py --min-wallets 300 --split 2026-06-01 --data-source market_batch --backfill-markets 600 --max-market-trades 10000 --market-batch-size 20 --cohort-top-n 50
```

To run the separately labeled bottom-tail fade diagnostic on the same market
universe:

```bash
export PYTHONPATH=src
python scripts/test_persistence.py --min-wallets 300 --split 2026-06-01 --data-source market_batch --backfill-markets 600 --max-market-trades 10000 --market-batch-size 20 --cohort-top-n 50 --analyze-fade --fade-cohort-n 50
```

To test whether wallets are timely rather than correct at settlement:

```bash
export PYTHONPATH=src
python scripts/test_persistence.py --min-wallets 300 --split 2026-06-01 --data-source market_batch --backfill-markets 600 --max-market-trades 10000 --market-batch-size 20 --cohort-top-n 50 --analyze-markout --markout-horizon 3600 --markout-cohort-n 50
```

To test fixed-horizon market-price calibration:

```bash
export PYTHONPATH=src
python scripts/test_persistence.py --min-wallets 300 --split 2026-06-01 --data-source market_batch --backfill-markets 600 --max-market-trades 10000 --market-batch-size 20 --cohort-top-n 50 --analyze-calibration --calibration-horizon 86400
```

To fit a Period-A calibration correction and test it in Period B with costs:

```bash
export PYTHONPATH=src
python scripts/test_persistence.py --min-wallets 300 --split 2026-06-01 --data-source market_batch --backfill-markets 600 --max-market-trades 10000 --market-batch-size 20 --cohort-top-n 50 --analyze-correction --calibration-horizon 86400 --correction-min-edge 0.02 --correction-cost-bps 200
```

This is slower and biased toward high-volume closed markets. Read the report's
`data_source`, `clipped_markets_A`, `clipped_markets_B`, and
`market_selection_note` before interpreting it.

## Layout

```
src/slipstream/config.py
src/slipstream/assay.py
src/slipstream/positions.py
src/slipstream/sources/polymarket.py
scripts/probe_polymarket.py
scripts/find_history_boundary.py
scripts/test_persistence.py
tests/
```

## Non-negotiable method

- Wilson lower bound, never raw hit rate, for ranking.
- Walk-forward only: rank on period A and measure on period B.
- ROI alongside hit rate.
- Small n is `UNGRADED`, never inflated.
- Unresolved, flat, short, non-positive-basis, and malformed input are
  countable exclusions.
- No execution layer is built until the measurement instrument has real
  historical overlap.

## Documents

- `HANDOVER.md` records the research constraints and dated findings.
- `AGENT_BRIEF.md` is the short current baton; `HANDOVER.md` remains the single source of truth.
- `operator_commands.sh` contains the operator run sequence without shell
  comment lines.

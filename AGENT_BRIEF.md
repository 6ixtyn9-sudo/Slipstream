# Slipstream — Current Agent Brief

Date: 2026-12-16

Read `HANDOVER.md` before changing code. `HANDOVER.md` is the single source
of truth for the thesis, dated findings, API constraints, repair history, and
open questions. This file is only the current baton for the next agent; it does
not duplicate the handover.

## Current state

- The repository has been repaired and is read-only research code.
- No credentials, wallet key, capital, order placement, or execution code is
  permitted.
- `.venv/bin/python -m pytest -q` passes 42 offline tests.
- The last live public probe passed 6/6 on 2026-08-13; it predates the new
  `/v2/trades` history adapter and does **not** validate that route.
- The live resolution boundary is `2025-10-01` from the latest boundary scan.
- `localdata/persistence_report.json` is diagnostic evidence, not proof of
  wallet skill.

## What the repair fixed

- Explicit historical Data API windows with recursive splitting at the page
  cap.
- Explicit maker and taker attribution.
- Actual-row pagination and loud offset-limit handling.
- All-eligible population ROI baseline rather than complement baseline.
- Honest JSON diagnostics when overlap or period-B data is insufficient.
- Decimal position netting, malformed-trade counts, exact skip rules, and
  conditionId market fallback.
- Period A outcome-resolution cutoff at the split to prevent look-ahead.
- Configured oracle-market exclusions are applied to the scoring universe.
- ROI is explicitly labeled gross before fees and rebates.
- Explicit market-first backfill mode with clipping and selection-bias fields.
- Public wallet and market history now uses Data API `/v2/trades` keyset
  pagination (1,000-row page cap); the legacy `/trades` offset helper remains
  for the one-page feed sampler. The new route still needs a bounded live probe.
- Wallet scoring checkpoints use an atomic sidecar byte watermark for
  `localdata/persistence_progress.jsonl`; resume truncates uncommitted tail
  bytes. `localdata/persistence_wallets.json` freezes the sampled wallet list.

## Run sequence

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

The market-first mode is an exploratory fallback, not a clean population test:

```bash
python scripts/test_persistence.py --min-wallets 300 --split 2026-06-01 --data-source market_batch --backfill-markets 600 --max-market-trades 10000 --market-batch-size 20 --cohort-top-n 50
```

Use `--analyze-fade` for the separate bottom-tail complement test,
`--analyze-markout --markout-horizon 3600` for the one-hour timeliness test,
or `--analyze-calibration --calibration-horizon 86400` for fixed-horizon
market-price calibration. Use `--analyze-correction` only to test an A-fitted
correction with an explicit cost assumption and a non-degenerate null.

## Interpretation rules

- `insufficient_overlap` means the instrument or sample cannot answer the
  question. It is not `THESIS REJECTED`.
- `underpowered_period_b`, `exploratory_clipped`, or a noise caveat means no
  thesis-support claim is allowed.
- A clean result must have complete historical windows, enough A and B wallets,
  no material clipping, and an edge outside the shuffled null band.
- Do not build a capture layer, follower, dashboard, notifier, sync, or
  execution system until persistence is measured cleanly.

## Operator files

- `operator_commands.sh` contains shell commands with no comment lines.
- `localdata/history_boundary.json` and
  `localdata/persistence_report.json` are runtime artifacts and remain
  uncommitted.

## Mandatory preflight for future agents

Do not begin a long network run from the task list alone. Treat repository
claims, old API observations, and proposed architecture as hypotheses until
they pass this gate.

1. State the research question, the unit of analysis, the decision the result
will support, and the exact stop conditions.
2. Audit the current live API before coding: endpoint fields, pagination caps,
filters, ordering, maker/taker semantics, date-window behavior, error and rate
limit behavior.
3. Prove sample intersection with a small dry run. Do not scale a wallet-first
or market-first design until the sample contains enough scoreable A and B
observations.
4. Prove temporal validity. No Period A ranking may use an outcome unresolved
at the split. Identify cross-period inventory and declare its treatment.
5. Estimate request count, rate-limit cost, memory, and wall-clock time. A run
that cannot checkpoint and resume is not ready for hundreds of wallets.
6. Freeze the sample, parameters, split dates, resolution snapshot, and code
revision. Save raw response metadata and every failed or clipped page.
7. Run a bounded pilot. Promote it to a full run only if completeness,
overlap, and runtime gates pass.
8. Classify the outcome as `instrument_incomplete`, `underpowered`, `noise`,
`thesis_rejected`, or `thesis_supported`. Never convert an instrument failure
into a thesis verdict.

The architecture decision tree is: wallet-first only when historical windows
are complete and overlap is high; otherwise use the batched resolved-market
route as a separately labeled, selection-biased experiment. Never switch
routes, gates, or split dates after seeing the result without recording a new
experiment.

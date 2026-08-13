set -euo pipefail
cd "$(dirname "$0")"
PYTHON_BIN="${PYTHON_BIN:-python3}"
if [ -x .venv/bin/python ]; then PYTHON_BIN=.venv/bin/python; fi
if [ ! -x .venv/bin/python ]; then "$PYTHON_BIN" -m venv .venv; fi
PYTHON_BIN=.venv/bin/python
"$PYTHON_BIN" -m pip install -r requirements.txt
export PYTHONPATH="$PWD/src"
export PYTHONUNBUFFERED=1
"$PYTHON_BIN" -m pytest -q
"$PYTHON_BIN" scripts/probe_polymarket.py
"$PYTHON_BIN" scripts/find_history_boundary.py
DATA_SOURCE="${DATA_SOURCE:-wallet}"
MIN_WALLETS="${MIN_WALLETS:-300}"
SPLIT="${SPLIT:-2026-06-01}"
MAX_HISTORY_TRADES="${MAX_HISTORY_TRADES:-50000}"
BACKFILL_MARKETS="${BACKFILL_MARKETS:-100}"
MAX_MARKET_TRADES="${MAX_MARKET_TRADES:-5000}"
MARKET_BATCH_SIZE="${MARKET_BATCH_SIZE:-20}"
COHORT_TOP_N="${COHORT_TOP_N:-50}"
FADE_COHORT_N="${FADE_COHORT_N:-50}"
MARKOUT_HORIZON="${MARKOUT_HORIZON:-3600}"
MARKOUT_COHORT_N="${MARKOUT_COHORT_N:-50}"
CALIBRATION_HORIZON="${CALIBRATION_HORIZON:-86400}"
CORRECTION_MIN_EDGE="${CORRECTION_MIN_EDGE:-0.02}"
CORRECTION_COST_BPS="${CORRECTION_COST_BPS:-200}"
FADE_FLAG=""
MARKOUT_FLAG=""
CALIBRATION_FLAG=""
CORRECTION_FLAG=""
if [ "${ANALYZE_FADE:-0}" = "1" ]; then FADE_FLAG=--analyze-fade; fi
if [ "${ANALYZE_MARKOUT:-0}" = "1" ]; then MARKOUT_FLAG=--analyze-markout; fi
if [ "${ANALYZE_CALIBRATION:-0}" = "1" ]; then CALIBRATION_FLAG=--analyze-calibration; fi
if [ "${ANALYZE_CORRECTION:-0}" = "1" ]; then CORRECTION_FLAG=--analyze-correction; fi
"$PYTHON_BIN" scripts/test_persistence.py --min-wallets "$MIN_WALLETS" --split "$SPLIT" --max-history-trades "$MAX_HISTORY_TRADES" --data-source "$DATA_SOURCE" --backfill-markets "$BACKFILL_MARKETS" --max-market-trades "$MAX_MARKET_TRADES" --market-batch-size "$MARKET_BATCH_SIZE" --cohort-top-n "$COHORT_TOP_N" --fade-cohort-n "$FADE_COHORT_N" --markout-horizon "$MARKOUT_HORIZON" --markout-cohort-n "$MARKOUT_COHORT_N" --calibration-horizon "$CALIBRATION_HORIZON" --correction-min-edge "$CORRECTION_MIN_EDGE" --correction-cost-bps "$CORRECTION_COST_BPS" $FADE_FLAG $MARKOUT_FLAG $CALIBRATION_FLAG $CORRECTION_FLAG

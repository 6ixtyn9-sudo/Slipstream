# Local audit data (never commit raw files)

`localdata/` is the ignored storage area for raw tapes, API caches, RPC logs, and other generated research data. Keep Gabagool22 inputs in `localdata/gabagool22_tape/`; `.gitignore` excludes everything there. This README is the only tracked file under `localdata/`.

## Expected Gabagool22 files

- `trades_full.jsonl` — tape, expected 229,425,563 bytes, SHA-256 `660aded6a4bb2962cad5cabb6d7ffe7276847c529c8f8883cdbca544877bd9c4`
- `meta.json` — pull metadata, expected SHA-256 `7cf073db11b69b8f9f02af290068e48a70fda0925fe378b494f31d66a9c214df`
- `resolutions_cache.json` — expected SHA-256 `24caa23e343be5f7616b1d90e94dee1d89073d1ae73cf89fcef63135b93265ad`
- `logs_cache.json` — submitted v3 SHA-256 `06e5fd2445c5bfe0feb21bd53019c2a27604de5186c119200c74d7b0a785040e`; the corrected audit invalidates the old `ctf-payout` cache key and re-fetches that event scan under `ctf-payout-v2`
- `flows_scan.json` — submitted v3 SHA-256 `f94a5cd871485c9c1860093cab205ed4158ef2b6db7ad46822585f6f18936e1f`
- `activity_cache.json` — used by the submitted run, but its v3 manifest did not record a hash; the corrected audit manifest records one
- `pull_log.txt` — optional capture of the pull script's stdout/stderr

Those hashes are copied from the supplied manifest; **none has been verified against local files here**. The tape, caches, and pull log were not included in the current upload set and are not present in this checkout. Do not use `git add -f` for anything under `localdata/`.

## Re-run

From the repository root, install the audit extra and use the scripts in `scripts/`:

```sh
python -m pip install -e '.[audit]'
mkdir -p localdata/gabagool22_tape download/gabagool22_tape
set -o pipefail
python scripts/audit_gabagool22_tape.py 400 2>&1 | tee download/gabagool22_tape/run_log.txt
```

`400` bounds the tape-wide top-market lookup; the script separately resolves every market in the PRE/POST windows. The audit makes bounded, read-only API/RPC requests and can reuse resolution, activity, and transaction-log caches. It requires `curl` on `PATH`. To choose another data/output location, set `SLIPSTREAM_DATA_DIR` and/or `SLIPSTREAM_OUT_DIR`.

Run `scripts/pull_gabagool22_tape.py` only if intentionally fetching a new tape; it overwrites `trades_full.jsonl` and is capped at 500,000 rows. Preserve the submitted snapshot under `download/gabagool22_tape/submitted/` as a run record, not as a substitute for the missing raw inputs or a reproduced result.

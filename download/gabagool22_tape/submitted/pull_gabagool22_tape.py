#!/usr/bin/env python3
"""Pull the complete public trade tape for one verified Polymarket wallet
(0x6031b6eed1c97e853c6e0f03ad3ce3529351f96d, associated with "Gabagool22")
via Data API /v2/trades with full-history semantics (start=1) and signed
cursor pagination.

Bounded: at most MAX_PAGES requests of 1000 rows (hard cap 500k fills).
Read-only, unauthenticated. Saves compact JSONL rows + meta.json under
localdata/gabagool22_tape/ (gitignored; override with SLIPSTREAM_DATA_DIR).
429/5xx -> exponential backoff, then abort and record partial status honestly.
"""

import json
import os
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime

BASE = "https://data-api.polymarket.com"
WALLET = "0x6031b6eed1c97e853c6e0f03ad3ce3529351f96d"
REPO = pathlib.Path(__file__).resolve().parent.parent
OUT = pathlib.Path(os.environ.get("SLIPSTREAM_DATA_DIR", REPO / "localdata" / "gabagool22_tape"))
OUT.mkdir(parents=True, exist_ok=True)
TAPE = OUT / "trades_full.jsonl"
META = OUT / "meta.json"
MAX_PAGES = 500
LIMIT = 1000
KEEP = ("timestamp", "side", "size", "price", "condition_id", "outcome",
        "outcome_index", "token_id", "transaction_hash", "slug", "title")

BASE_PARAMS = {"user": WALLET, "limit": LIMIT, "start": 1}


def iso(ts):
    return datetime.fromtimestamp(int(ts), tz=UTC).strftime("%Y-%m-%d %H:%M:%S")


def fetch(params):
    url = BASE + "/v2/trades?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "slipstream-tape-pull/0.1 read-only"})
    last_err = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                wait = 2 ** (attempt + 1)
                print(f"page err HTTP {e.code}, backoff {wait}s", flush=True)
                time.sleep(wait)
                last_err = f"HTTP {e.code}"
                continue
            return e.code, None
        except Exception as e:  # network hiccup
            wait = 2 ** (attempt + 1)
            print(f"page err {e!r}, backoff {wait}s", flush=True)
            time.sleep(wait)
            last_err = repr(e)
    return None, last_err


def main():
    if META.exists():
        meta = json.loads(META.read_text())
        if meta.get("complete"):
            print("tape already complete; nothing to do")
            return
    cursor = None
    total = 0
    newest = oldest = None
    pages = 0
    cap_hit = False
    complete = False
    t_start = time.time()
    with TAPE.open("w") as f:
        while True:
            params = dict(BASE_PARAMS)
            if cursor:
                params["cursor"] = cursor
            status, payload = fetch(params)
            if status != 200 or not isinstance(payload, dict):
                print(f"ABORT: page {pages + 1} status={status} err={payload}", flush=True)
                break
            rows = payload.get("data") or []
            pag = payload.get("pagination") or {}
            has_more = pag.get("has_more")
            cursor = pag.get("next_cursor") if has_more else None
            if not isinstance(rows, list):
                print("ABORT: malformed page", flush=True)
                break
            for r in rows:
                rec = {k: r.get(k) for k in KEEP}
                f.write(json.dumps(rec, separators=(",", ":")) + "\n")
            f.flush()
            pages += 1
            total += len(rows)
            for r in rows:
                ts = r.get("timestamp")
                if isinstance(ts, int):
                    newest = ts if newest is None else max(newest, ts)
                    oldest = ts if oldest is None else min(oldest, ts)
            if pages % 10 == 0 or not has_more:
                print(f"page {pages:>4} rows={total:>7} newest={iso(newest)} oldest={iso(oldest)} "
                      f"elapsed={time.time() - t_start:.0f}s", flush=True)
            if not has_more:
                complete = True
                break
            if pages >= MAX_PAGES:
                cap_hit = True
                print(f"CAP HIT at {MAX_PAGES} pages ({total} rows); has_more still true", flush=True)
                break
            time.sleep(0.35)

    meta = {
        "wallet": WALLET,
        "complete": complete,
        "cap_hit": cap_hit,
        "max_pages": MAX_PAGES,
        "pages": pages,
        "total_rows": total,
        "newest_ts": newest, "newest_utc": iso(newest) if newest else None,
        "oldest_ts": oldest, "oldest_utc": iso(oldest) if oldest else None,
        "elapsed_seconds": round(time.time() - t_start, 1),
        "finished_utc": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"),
        "endpoint": BASE + "/v2/trades",
        "params": BASE_PARAMS,
        "note": "rows are compact subset of API fields; gross fills only, no fee field exists in API rows",
    }
    tmp = META.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, indent=2))
    os.replace(tmp, META)
    print("META:", json.dumps(meta, indent=2), flush=True)


if __name__ == "__main__":
    main()

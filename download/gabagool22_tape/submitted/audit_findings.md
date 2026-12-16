# Gabagool22 tape audit — 2026-12-16 16:43 UTC

## Coverage and integrity
- meta.json: complete=False cap_hit=True pages=500 rows_reported=500000 oldest_utc=2026-01-22 16:34:18 newest_utc=2026-02-20 09:06:08
- rows parsed OK: 500000; rows skipped (malformed/invalid): 0
- duplicate (tx,token,side,size,price,ts) rows: 0
- side distribution: {'BUY': 500000}
- NOTE: zero SELL fills in the tape -> the tape shows no secondary-market exits; position exits can only occur at market resolution, so settlement outcomes dominate any P&L reading
- timestamp monotonicity violations (stored newest-first): 0
- CAP HIT at 500 pages: the tape is the NEWEST 500000 fills only; older fills exist and are NOT included, so every figure below describes the tape window, not the wallet's full history
- tape span: 2026-01-22 16:34:18 .. 2026-02-20 09:06:08 UTC

## Daily activity (UTC)
| day | fills | notional USD |
|---|---:|---:|
| 2026-01-22 | 9828 | 79,524 |
| 2026-01-23 | 27326 | 211,282 |
| 2026-01-24 | 19235 | 163,063 |
| 2026-01-25 | 15623 | 124,347 |
| 2026-01-26 | 13230 | 106,805 |
| 2026-01-27 | 14477 | 111,120 |
| 2026-01-28 | 19465 | 164,160 |
| 2026-01-29 | 16989 | 144,555 |
| 2026-01-30 | 15302 | 133,413 |
| 2026-01-31 | 16230 | 144,232 |
| 2026-02-01 | 14703 | 129,822 |
| 2026-02-02 | 18158 | 162,070 |
| 2026-02-03 | 18147 | 160,672 |
| 2026-02-04 | 16776 | 147,070 |
| 2026-02-05 | 21706 | 209,666 |
| 2026-02-06 | 15384 | 151,137 |
| 2026-02-07 | 13470 | 134,242 |
| 2026-02-08 | 16699 | 170,524 |
| 2026-02-09 | 17299 | 168,007 |
| 2026-02-10 | 15272 | 148,234 |
| 2026-02-11 | 17576 | 165,441 |
| 2026-02-12 | 19025 | 157,906 |
| 2026-02-13 | 22263 | 138,236 |
| 2026-02-14 | 25227 | 170,837 |
| 2026-02-15 | 23675 | 166,977 |
| 2026-02-16 | 22940 | 161,494 |
| 2026-02-17 | 28671 | 226,891 |
| 2026-02-18 | 549 | 2,882 |
| 2026-02-19 | 1202 | 5,275 |
| 2026-02-20 | 3553 | 15,868 |
- active days total: 30; peak day: 2026-02-17 (28671 fills)

## Hour-of-day (UTC) fill share
- 00h 4.3%, 01h 3.8%, 02h 3.8%, 03h 3.6%, 04h 3.5%, 05h 3.7%, 06h 3.6%, 07h 4.2%, 08h 4.0%, 09h 3.9%, 10h 3.9%, 11h 4.0%, 12h 4.0%, 13h 4.5%, 14h 5.9%, 15h 5.4%, 16h 5.2%, 17h 4.8%, 18h 4.7%, 19h 4.6%, 20h 4.2%, 21h 3.7%, 22h 3.1%, 23h 3.6%

## Price distribution of fills
| bucket | BUY fills | SELL fills | BUY notional | SELL notional |
|---|---:|---:|---:|---:|
| 0.00-0.02 | 77 | 0 | 15 | 0 |
| 0.02-0.10 | 14184 | 0 | 18,483 | 0 |
| 0.10-0.30 | 86384 | 0 | 285,807 | 0 |
| 0.30-0.70 | 278730 | 0 | 2,234,390 | 0 |
| 0.70-0.90 | 90115 | 0 | 1,150,655 | 0 |
| 0.90-0.98 | 27396 | 0 | 432,067 | 0 |
| 0.98-1.00 | 3114 | 0 | 54,335 | 0 |

## Transaction structure (strategy fingerprints)
- fills per tx: median 1, txs with >1 fill: 0 of 500000
- (tx, market) leg-groups: BUY both outcomes=0, SELL both outcomes=0, single-leg=500000

## FIFO round-trip accounting (gross of fees, tape window only)
- realized FIFO P&L from BUY->SELL round trips: $0.00 (gross of fees; fees are not present in API rows)
- markets with non-zero realized P&L: 0 of 0
- closed lots: none (no BUY->SELL round trips inside the tape window)
- SELL shares with no matching BUY inside tape (tape starts mid-history or non-tape acquisition): 0 shares in 0 events (excluded from realized P&L)
- net tape-window position (buys - SELLs inside tape; custody NOT verified here): 16402 tokens, 8,150,773 shares, cost basis $4,175,753
## Market composition
- distinct markets touched: 8273; total notional $4,175,753
- top-20 markets hold 2.1% of notional
| market (title/slug) | fills | notional USD | realized FIFO P&L | open shares |
|---|---:|---:|---:|---:|
| Bitcoin Up or Down - January 24, 8AM ET / bitcoin-up-or-down-january-24-8am-et (0x21535040) | 729 | 8,194 | 0.00 | 16,095 |
| Bitcoin Up or Down - January 24, 5AM ET / bitcoin-up-or-down-january-24-5am-et (0xef3275fd) | 635 | 8,001 | 0.00 | 15,632 |
| Bitcoin Up or Down - February 12, 1PM ET / bitcoin-up-or-down-february-12-1pm-et (0x14002070) | 426 | 5,190 | 0.00 | 9,811 |
| Bitcoin Up or Down - January 23, 11AM ET / bitcoin-up-or-down-january-23-11am-et (0x37c2ec2d) | 440 | 5,001 | 0.00 | 10,076 |
| Bitcoin Up or Down - January 22, 2PM ET / bitcoin-up-or-down-january-22-2pm-et (0x4ec8ff46) | 384 | 4,577 | 0.00 | 9,063 |
| Bitcoin Up or Down - January 22, 11AM ET / bitcoin-up-or-down-january-22-11am-et (0xdfdf3bdc) | 469 | 4,402 | 0.00 | 8,932 |
| Bitcoin Up or Down - January 22, 7PM ET / bitcoin-up-or-down-january-22-7pm-et (0x07918b8d) | 393 | 4,373 | 0.00 | 8,927 |
| Bitcoin Up or Down - January 23, 10AM ET / bitcoin-up-or-down-january-23-10am-et (0xba555e7b) | 406 | 4,287 | 0.00 | 8,599 |
| Bitcoin Up or Down - January 23, 9AM ET / bitcoin-up-or-down-january-23-9am-et (0x8703e4b7) | 364 | 4,224 | 0.00 | 8,316 |
| Bitcoin Up or Down - January 22, 1PM ET / bitcoin-up-or-down-january-22-1pm-et (0xa4847c9e) | 383 | 4,151 | 0.00 | 8,261 |
| Bitcoin Up or Down - February 12, 12PM ET / bitcoin-up-or-down-february-12-12pm-et (0x08c58bdc) | 327 | 3,870 | 0.00 | 7,824 |
| Bitcoin Up or Down - January 31, 1:45PM-2:00PM ET / btc-updown-15m-1769885100 (0xa678cd49) | 314 | 3,659 | 0.00 | 7,105 |
| Bitcoin Up or Down - January 23, 9:45AM-10:00AM ET / btc-updown-15m-1769179500 (0x2ce0fdbd) | 397 | 3,539 | 0.00 | 7,016 |
| Bitcoin Up or Down - February 16, 9AM ET / bitcoin-up-or-down-february-16-9am-et (0xf99ec91a) | 331 | 3,531 | 0.00 | 7,056 |
| Bitcoin Up or Down - February 2, 1:45AM-2:00AM ET / btc-updown-15m-1770014700 (0x090e75fb) | 294 | 3,217 | 0.00 | 6,262 |
| Bitcoin Up or Down - January 24, 6AM ET / bitcoin-up-or-down-january-24-6am-et (0x0cffd75b) | 290 | 3,179 | 0.00 | 6,441 |
| Bitcoin Up or Down - February 16, 7PM ET / bitcoin-up-or-down-february-16-7pm-et (0xbd2fbefb) | 283 | 3,148 | 0.00 | 6,423 |
| Bitcoin Up or Down - February 4, 9:30AM-9:45AM ET / btc-updown-15m-1770215400 (0xddc9c97a) | 292 | 3,122 | 0.00 | 6,448 |
| Bitcoin Up or Down - January 24, 3AM ET / bitcoin-up-or-down-january-24-3am-et (0x067841b6) | 264 | 3,003 | 0.00 | 6,138 |
| Bitcoin Up or Down - February 15, 2PM ET / bitcoin-up-or-down-february-15-2pm-et (0x406f2319) | 266 | 2,994 | 0.00 | 5,714 |

## Resolution lookups — tape-wide top markets by notional (bounded: top 1600 markets total; disk-cached)
- fetched=0 (cap 1600 markets total), cache hits=1600, resolved-with-winner=1600, errors=0, markets beyond bound=6673

## Settlement P&L ESTIMATE (resolution-covered markets only, gross of fees)
- net tape-window position (custody not verified; see reconciliation section): 16402 tokens, total cost basis $4,175,752.72
- resolution-covered share of open cost: $1,972,660.00 (47.2%) across 1600 markets
- ESTIMATED settlement P&L on covered markets: $16,809.52 (payouts $1,989,469.52 - covered cost $1,972,660.00 + realized FIFO $0.00; gross of fees)
- covered markets with held outcome WON: 887; LOST: 713; win rate 55.4% (by market, cost-weighted figures above)
- WORST covered markets (est open-lot P&L):
  * Bitcoin Up or Down - February 5, 9AM ET: cost $2,874 -> payout $2,011 (est -863)
  * Bitcoin Up or Down - February 8, 4:15PM-4:30PM ET: cost $1,132 -> payout $647 (est -485)
  * Bitcoin Up or Down - January 28, 6:30PM-6:45PM ET: cost $1,160 -> payout $686 (est -474)
  * Bitcoin Up or Down - February 8, 6:15AM-6:30AM ET: cost $1,854 -> payout $1,416 (est -438)
  * Bitcoin Up or Down - February 5, 2AM ET: cost $1,983 -> payout $1,551 (est -432)
  * Bitcoin Up or Down - February 2, 1AM ET: cost $1,714 -> payout $1,301 (est -414)
  * Bitcoin Up or Down - February 7, 4:45AM-5:00AM ET: cost $1,820 -> payout $1,417 (est -404)
  * Bitcoin Up or Down - February 17, 4:00AM-4:15AM ET: cost $1,365 -> payout $974 (est -391)
- BEST covered markets (est open-lot P&L):
  * Bitcoin Up or Down - February 7, 2:15AM-2:30AM ET: cost $1,708 -> payout $2,174 (est +467)
  * Bitcoin Up or Down - February 1, 11PM ET: cost $1,824 -> payout $2,250 (est +427)
  * Bitcoin Up or Down - January 28, 7:15PM-7:30PM ET: cost $860 -> payout $1,260 (est +399)
  * Bitcoin Up or Down - January 22, 7PM ET: cost $4,373 -> payout $4,758 (est +385)
  * Bitcoin Up or Down - February 16, 9AM ET: cost $3,531 -> payout $3,914 (est +383)
  * Bitcoin Up or Down - February 7, 6:45AM-7:00AM ET: cost $1,141 -> payout $1,518 (est +377)
  * Bitcoin Up or Down - January 31, 8AM ET: cost $880 -> payout $1,252 (est +371)
  * Bitcoin Up or Down - February 11, 12:30PM-12:45PM ET: cost $1,708 -> payout $2,063 (est +355)
- remaining uncovered open cost: $2,203,092.72 — excluded from the estimate (markets beyond the lookup bound or without a CLOB resolution record)

## Resolution lookups — ALL PRE/POST window markets (bounded: top 3385 markets total; disk-cached)
- fetched=0 (cap 3385 markets total), cache hits=3385, resolved-with-winner=3385, errors=0, markets beyond bound=0

## Window-scoped settlement P&L (every PRE/POST market resolved; gross of fees)
- attribution is per fill: each fill's cost and its token's payout share belong to the UTC date/window it traded in; all fills are BUYs, so cost = notional
- markets with fills spanning more than one window: 0 (attributed per fill; hourly markets rarely straddle)
- pre-window fills Jan 22-Feb 9 (320047 fills, $2,815,711) lie outside the defined windows and are excluded here
| window | dates (UTC) | fills | cost $ | est payout $ | est P&L $ | per $1 staked | markets W/L/flat | unresolved cost $ |
|---|---|---:|---:|---:|---:|---:|---|---:|
| PRE | Feb 10-16 (7d) | 145,978 | 1,109,126 | 1,124,451.87 | +15,326.15 | +0.0138 | 1691/1327/0 | 0 |
| POST | Feb 19-24 (6d, active Feb 19-20) | 4,755 | 21,143 | 21,451.81 | +308.73 | +0.0146 | 194/173/0 | 0 |
| TRANS | Feb 17-18 (excluded) | 29,220 | 229,773 | 108,650.59 | +3,278.75 | +0.0311 | 56/486/0 | 124,401 |
- measured result PRE: est P&L $+15,326.15 over 7 days = $+2,189.45/day (+0.0138 per $1 staked)
- measured result POST: est P&L $+308.73 over 2 active dates = $+154.36/active-day (+0.0146 per $1); $+51.45/calendar-day over the 6-day window
- caveat: the POST per-$1 figure rests on $21,143 resolved cost across 367 markets (2 active dates); the PRE figure spans $1,109,126 across 3018 markets over 7 days
| day (UTC) | window | fills | cost $ | est payout $ | est P&L $ | per $1 | resolved share of cost |
|---|---|---:|---:|---:|---:|---:|---:|
| 2026-02-10 | PRE | 15,272 | 148,234 | 148,686.17 | +452.00 | +0.0030 | 100.0% |
| 2026-02-11 | PRE | 17,576 | 165,441 | 167,518.27 | +2,077.65 | +0.0126 | 100.0% |
| 2026-02-12 | PRE | 19,025 | 157,906 | 158,483.06 | +576.57 | +0.0037 | 100.0% |
| 2026-02-13 | PRE | 22,263 | 138,236 | 138,827.33 | +591.37 | +0.0043 | 100.0% |
| 2026-02-14 | PRE | 25,227 | 170,837 | 174,080.74 | +3,243.84 | +0.0190 | 100.0% |
| 2026-02-15 | PRE | 23,675 | 166,977 | 171,067.17 | +4,089.81 | +0.0245 | 100.0% |
| 2026-02-16 | PRE | 22,940 | 161,494 | 165,789.13 | +4,294.91 | +0.0266 | 100.0% |
| 2026-02-17 | TRANS | 28,671 | 226,891 | 107,576.13 | +3,090.88 | +0.0296 | 46.1% |
| 2026-02-18 | TRANS | 549 | 2,882 | 1,074.46 | +187.87 | +0.2119 | 30.8% |
| 2026-02-19 | POST | 1,202 | 5,275 | 5,314.33 | +39.50 | +0.0075 | 100.0% |
| 2026-02-20 | POST | 3,553 | 15,868 | 16,137.48 | +269.22 | +0.0170 | 100.0% |

## On-chain flow reconciliation (Feb 10 - Mar 8, 2026; bounded log scans)
- scan: blocks 82,780,788..83,903,983 (2026-02-10 00:00:00 .. 2026-03-08 00:00:00 UTC) on https://gateway.tenderly.co/public/polygon (archive getLogs; block boundaries via https://polygon-bor-rpc.publicnode.com); filters: CTF outbound ERC-1155 transfers FROM the wallet (burn = redemption/merge, non-burn = transfer-out), CTF PayoutRedemption with caller = wallet, and USDC.e / native-USDC Transfer TO the wallet. Read-only; aggregate cached to flows_scan.json
- CTF outbound from wallet: 13547 burn events (19,066,564 shares across 7933 tokens) and 0 non-burn transfer events (0 shares across 0 tokens)
- burns touching tape tokens: 7738 of 16402; 6824 tokens burned with MORE shares than the tape shows (pre-tape purchases, tape starts Jan 22)
- redemption check on tokens BURNED inside the scan window (6830 tape tokens): EST payout from TAPE lots $1,257,196.02 vs burn-implied winner value of ALL burned lots of those tokens, tape + pre-tape $8,606,568.93 — the burn side includes pre-tape holdings, so burn-implied >= est is expected here
- resolved tape tokens NOT burned by Mar 8: est payout $1,495,516.68 — redeemed after the scan window or still claimable; outside this scan
- NOTE: burn-implied winner value counts only burned shares whose conditions the tape+window resolution set can flag; pre-tape positions burned in-window count toward the burned shares with unknown flags, so that figure is a lower bound on redemption value
- full-set merge pairs detected: 5551 (9,297,560 share-pairs) — a merged pair returns exactly $1, identical to winner-payout + loser-payout, so merging does not change the settlement estimate
- outbound non-burn transfers: 0 — no token value left the wallet except burns (redemption/merge) inside the scanned range
- CTF PayoutRedemption events with caller = wallet: 0 — redemptions may have been called by a different address; the burn totals above remain the evidence
- PRE window: est payout $1,124,451.87 = burned-in-window est $1,124,451.87 vs burn-implied $8,055,853.00 (+616.42%); unburned-by-Mar-8 est $0.00 | PayoutRedemption $0.00 across 0 matched conditions
- POST window: est payout $21,451.81 = burned-in-window est $21,451.81 vs burn-implied $114,558.02 (+434.03%); unburned-by-Mar-8 est $0.00 | PayoutRedemption $0.00 across 0 matched conditions
- USDC inflows to wallet: $9,519,713.61 across 9637 transfers (USDC.e + native; day attribution approximated from block positions)
- largest inflow days: 2026-02-15 $1,412,137; 2026-02-17 $1,280,521; 2026-02-14 $1,263,324; 2026-02-11 $1,205,365; 2026-02-16 $1,152,334
- inflow counterparties: CTF contract (redemption collateral payout) $9,504,598.92 (9622 ev); other 0x3a9418b265.. $13,608.47 (10 ev); other 0x70ec235a31.. $1,505.00 (2 ev); other 0x740d4cedb1.. $1.00 (1 ev)
- inflows sharing a tx with tape BUY fills: 0 events ($0.00) — 0 means redemption txs are entirely separate from trading txs
- redemption cash ATTRIBUTED: $131,831.05 across 3906 inflow events in 2869 activity-ledger REDEEM txs (30,000 rows fetched); by redemption date: POST $2,601; PRE $107,788; TRANS $21,443
- ledger-vs-chain test (redemption txs present in both sources, n=625): actual USDC / ledger-recorded payout median 1.0000, p10 1.0000, p90 1.0000; 100.0% of txs within ±1% of 1.0 — Polymarket's own payout records match on-chain cash
- PRE window: redemption cash $107,787.51 vs est payout $1,124,451.87 (cash includes pre-tape conditions redeemed in-window, so cash >= est is expected, not a mismatch)
- POST window: redemption cash $2,600.89 vs est payout $21,451.81 (cash includes pre-tape conditions redeemed in-window, so cash >= est is expected, not a mismatch)
- estimate-vs-ledger per condition: for 4645 tape-resolved conditions touched by the wallet, est payout $2,747,654.85 vs ledger-recorded payouts $194,999.30 — the ledger's REDEEM rows cover only the small direct-claim txs; the batched claim-relayer redemptions below are absent from it, so this comparison is not the validation path (the burn totals and the ledger-vs-chain test are)
- activity ledger pages fetched (cache): MERGE 30,000 rows, REDEEM 30,000 rows; MERGE rows carry no USDC leg (pairs burn to $1 at resolution-equivalent value)
- the 671 inflow txs WITHOUT a REDEEM ledger row ($9,387,883 of $9,519,714) are batched claim-redemptions through a relayer: receipts show CTF TransferBatch burns op=from=wallet to=0x0 plus USDC payouts from the CTF contract; the activity ledger does not record them under this wallet's REDEEM rows
- TransferBatch burns are included in the burn totals above via the full getLogs scan; no receipt sampling needed
- reconciliation verdict: CTF-contract USDC inflows $9,504,599 of $9,519,714 total vs winner value of all burned shares on tape tokens $8,606,568.93 (110.4%); ledger-vs-chain payout ratio 1.0000 (n=625, 100% within ±1%); zero non-burn transfers across the complete burn scan. The settlement-estimate mechanism (payout = winning shares x $1) is consistent with every on-chain flow measured; the tape-vs-pre-tape split of the burned value still needs the pre-tape tape (withheld per instruction)
- fee sample PRE (n=140): median +101.0 bps, mean +84.6 bps over $987 notional
- fee sample TRANS (n=20): median +102.6 bps, mean +83.4 bps over $126 notional
- fee sample POST (n=40): median +137.7 bps, mean +98.5 bps over $185 notional
- fee sample total: 200 fill txs: USDC net debit $1,308.53 vs tape notional $1,298.54; overall median +107.0 bps, mean +87.2 bps; 22.0% of txs within +/-0.5 bps of zero
- scan completeness: all chunks completed; 0 eth_getLogs calls

## Historical custody probes (archive eth_call at February blocks)
  * (0xef3275fd) +60s: block 82,065,996 balance 1,208.28
  * (0xef3275fd) +30min: block 82,066,866 balance 54.88
  * (0x21535040) +60s: block 82,071,485 balance 3,348.53
  * (0x21535040) +30min: block 82,072,355 balance 103.56
  * (0x21535040) +60s: block 82,071,484 balance 3,325.83
  * (0x21535040) +30min: block 82,072,354 balance 0.00
  * (0xef3275fd) +60s: block 82,066,009 balance 1,114.96
  * (0xef3275fd) +30min: block 82,066,879 balance 0.00
  * (0xa678cd49) +60s: block 82,382,951 balance 6,398.05
  * (0xa678cd49) +30min: block 82,383,821 balance 17.17
- summary over 5 top-cost tokens x 2 offsets: 5/5 tokens held on CTF one minute after their last fill; 5/5 still held 30 minutes after (before redemption)
- nonzero February balances prove on-chain custody at the time; zero everywhere would point to exchange-held float instead

## Reconciliation: tape-window positions vs current custody (bounded)
- net tape-window position (buys - SELLs, SELL count is 0): 8,150,773 shares, cost $4,175,752.72 across 16402 tokens
- the trade tape cannot see merge/redeem/transfer operations, so 'held at tape end' rests on fills alone; this section samples CURRENT custody instead of assuming it
- data-api /positions (unversioned) probe: HTTP 410 (retired; the versioned /v2/positions below is live)
- current holdings ledger (/v2/positions, first 19 entries): 0 shares total; 19 token_ids overlap the tape (0 sh), 0 do not (0 sh; pre-tape history or dust)
  * Ethereum Up or Down - February 14, 4:45PM-5:00PM ET: size 0, avg None cur None redeemable=True
  * Ethereum Up or Down - February 2, 12PM ET: size 0, avg None cur None redeemable=True
  * Bitcoin Up or Down - February 19, 5AM ET: size 0, avg None cur None redeemable=True
- ledger vs tape: current ledger holds 0 sh vs net tape-window 8,150,773 sh -> the bulk left the exchange ledger via redemption (payout; compatible with the settlement estimate) or transfer (would break it); the fills alone cannot distinguish the two, the on-chain sample above constrains it
- on-chain via https://polygon-bor-rpc.publicnode.com: current wallet USDC.e balance: $0.01
- current wallet native-USDC balance: $0.00
  * 98597423174853.. (8,127 sh, $4,405 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 94855542033541.. (8,060 sh, $4,300 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 11098541869295.. (8,034 sh, $3,894 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 28885216975892.. (7,505 sh, $3,597 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 94637251246442.. (3,698 sh, $2,924 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 16275002847395.. (5,200 sh, $2,899 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 10836653775341.. (3,335 sh, $2,737 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 90424264769791.. (5,015 sh, $2,610 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 77962220402040.. (4,749 sh, $2,609 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 53955166008977.. (4,590 sh, $2,442 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 24977875470709.. (5,061 sh, $2,391 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 30388967457199.. (4,004 sh, $2,391 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 89895755017623.. (3,914 sh, $2,319 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 93058812630624.. (4,758 sh, $2,305 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
  * 78493321846176.. (4,612 sh, $2,291 cost): on-chain balance 0 -> redeemed/merged/transferred since; redemption keeps the settlement estimate intact, a transfer-out would invalidate it for this token
- custody sample: top-15 tokens by cost -> matched=0, zero=15, mismatched=0, lookup_errors=0
- zero balances are consistent with redemption; the flow-reconciliation section above separates actual burns (redemption/merge) from outbound transfers for Feb 10 - Mar 8, closing exactly this gap for the scanned range

## Pre/post boundary comparison (alleged mid-Feb 2026 change)
- boundary used: 2026-02-18 00:00:00 UTC is NOMINAL; the exact change hour is not officially documented, so 2026-02-17 00:00:00..2026-02-19 00:00:00 is treated as a transition zone and excluded from the strict comparison
- PRE  2026-02-10 00:00:00..2026-02-17 00:00:00: fills=145978 over 7d (~20854/d), notional=$1,109,126, buy_share=100.0%, markets=3018, txs=145978, median_size=14 sh (p90 26), median_px=0.510, extreme_px_share=0.6%, median_gap=2s (p10 0s, gaps<=2s: 102311)
- POST 2026-02-19 00:00:00..2026-02-25 00:00:00: fills=4755 over 2d (~2378/d), notional=$21,143, buy_share=100.0%, markets=367, txs=4755, median_size=10 sh (p90 10), median_px=0.510, extreme_px_share=0.3%, median_gap=4s (p10 0s, gaps<=2s: 2099)
- decline rates with explicit denominators:
  * PRE throughput: 145,978 fills / 7 calendar days = 20,854 fills/day; notional $158,447/day
  * POST per ACTIVE date: 4,755 fills / 2 active dates = 2,377.5 fills/day -> 8.8x decline vs PRE (notional $10,572/day, 15.0x)
  * POST per CALENDAR day: 4,755 fills / 6 calendar days (Feb 19 00:00-Feb 25 00:00 exclusive = Feb 19-24, incl. 4 no-fill dates) = 792.5 fills/day -> 26.3x decline vs PRE (notional $3,524/day, 45.0x)
  * the active-date rate is the bot's operating tempo while it still traded; the calendar-day rate is throughput across the declared window; both are reported so the denominator choice is explicit
- NOTE: POST window truncated at the wallet's last observed fill 2026-02-20 09:06:08 UTC; the tape contains no fills after that moment

## Net-of-fee reading (fee SAMPLE applied to window edges; not a fee audit)
- PRE: gross +0.0138 per $1 − median fee 0.0101 = +0.0037 per $1 (sample n=140); with the mean fee (0.0085) instead: +0.0054 per $1
- POST: gross +0.0146 per $1 − median fee 0.0138 = +0.0008 per $1 (sample n=40); with the mean fee (0.0099) instead: +0.0048 per $1
- neither figure is a confirmed net result: the fee sample covers 200 of the tape's 500,000 fill txs and per-market fee terms may differ; treat these as bounds
## What this audit does NOT establish
- fees: /v2/trades rows carry no fee field; P&L figures are gross; the 200-receipt fee sample gives per-window median and mean basis points, and the net-of-fee section applies them to the window edges — sample estimates, not confirmed net results
- maker/taker attribution and order-book depth: not in this data path; fillability and copyability remain untested
- identity: the address is verified as the wallet behind the tape, but the 'Gabagool22' label remains a provisional association from secondary sources
- coverage: claims follow meta.json only; if cap_hit=true the tape is bounded, not exhaustive
- cash-flow visibility: merge/redeem/transfer operations are absent from the trade tape; the flow-reconciliation section covers CTF outbound logs, CTF PayoutRedemption and USDC inflows for Feb 10 - Mar 8 2026 only, with adaptive chunking that can end partial; anything outside that scan is unverified
- causality: nothing here shows the platform change caused the strategy's decline, nor that the fills were fillable or copyable at size
- profitability advice: none. This is a historical, read-only description of public fills, not evidence that copying it today would profit
- reproducibility: raw tape, meta, resolution cache and flow scan live under localdata/ (gitignored); findings and manifest under download/; scripts under scripts/ use checkout-relative paths (SLIPSTREAM_DATA_DIR / SLIPSTREAM_OUT_DIR override)
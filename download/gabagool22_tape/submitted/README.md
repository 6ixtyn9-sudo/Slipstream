# Submitted v4 snapshot (provenance, not a reproduced run)

These files preserve the attachments supplied for this handoff. SHA-256 checks performed in this checkout:

- `audit_gabagool22_tape.py`: `911d2fd941e365337c6bddebd2abb6e1d544bacbf526982841623fa837965ec2`
- `pull_gabagool22_tape.py`: `8de835b439d7254a2ff1745323315b19244a84f3ef9e82d1ee000d45c9af9d8b`
- `audit_findings.md`: 25,997 bytes, `9982f6e99f5b9cc425b3b7fc9cdb60e7f13d19bbd04e2c6796ac38eb37ad3a73`

All three values match the attached manifest. `audit_findings.md` was reconstructed from `run_log.txt` by omitting the five cache-progress lines that were printed to stdout but not included in the report buffer. The tape and cache hashes remain unverified because those files were not attached and are absent from this checkout.

## Known invalid output in this snapshot

The submitted audit script computes the wrong CTF event signature:

- submitted: `PayoutRedemption(address,bytes32,uint256,uint256)`
- ConditionalTokens ABI: `PayoutRedemption(address,address,bytes32,bytes32,uint256[],uint256)`

It also decodes the event as though `topics[2]` were the condition ID and the first data word were the payout. In the canonical ABI, `topics[2]` is the indexed collateral token; `conditionId` is data word 0 and `payout` is data word 2. Consequently, the snapshot's “zero PayoutRedemption events” and condition-matched payout amounts are invalid. The supplied `logs_cache.json` hash is unavailable here, but the run used the same bad filter; the corrected working script deliberately reads a new `ctf-payout-v2` cache key.

The final “reconciliation verdict” in the submitted script also hardcodes the ledger test as `1.0000 (n=625, 100%)`, and asserts all unmatched inflows are relayer redemptions without checking every inflow transaction hash against a burn. The working script computes the ledger ratio from observed rows and adds a complete-scan tx-hash linkage check. Those revised findings need a fresh run with the actual tape and caches before being treated as verified.

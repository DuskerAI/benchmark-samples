# Customs Declaration Reconciliation

## Task Metadata

- **Author:** dusker-ai (aditya.maurya@dusker.ai)
- **Category:** `Operations`
- **Tags:** <code>customs</code> <code>outturn</code> <code>document-reconciliation</code> <code>preferential-duty</code> <code>post-clearance-audit</code>
- **Expert time:** 32 hours
- **Agent timeout:** 8 hours
- **CPUs:** 2
- **Memory:** 4 GB

See [instruction.md](instruction.md) for the full task instruction. Additional information on the task environment and verifier can be found in [task.toml](task.toml).

## Change Log

- [#06](task.toml) `4.0.1` Clarified the broker's file, process and time limits in the incident file. The records, rules and accounting checks are unchanged.
- [#06](task.toml) `4.0.0` Packaged the landing, transit and broker checks with a standalone verifier and a copy of the public customs books.

## Difficulty explanation
After a flood at South Quay, the agent must match pallets to discharge receipts, reconstruct their inland movements and settle duty at each filing. A shift dispute can move a pallet to a different slot, so reading every digit correctly still need not produce the right match. A revised quantity can change the tariff band for other lines, and several ways of assigning guarantees can support the same claim. Counting those assignments as separate declarations would overstate the customer's options.

## Solution explanation
The oracle reads the load sheets with digit templates, applies transcribed shift findings and uses corner markers to align each survey with the corrected load plan. It then reviews recorder rolls and scale tickets and uses the clerks' writing samples to read the cold-store books. For the independent transit return it traces road graphs, reads seal impressions and packing diagrams, and classifies each stand from the witness accounts.

`close.py` selects the notices in force at each filing, apportions freight and insurance by largest remainder, and computes duty and return credits with integer arithmetic. A dynamic program minimizes net duty and then changes to existing claims. It groups equivalent guarantee bookings, counts optimal declarations by the advice they print and computes the cost of forcing each permit choice. Finally it applies credits and cash to outstanding debits and accrues late charges day by day.

## Verification explanation
Harbor transfers only `/app/output` to a separate offline verifier. The flat, read-only submission contains `landings.json`, `transit.json` and up to 32 Python files including `close.py`, at most 4 MiB total. The verifier uses the same digest-pinned Python 3.13 image as the agent, with NumPy 2.3.5 and Pillow 12.2.0 locked at build time.

The grader checks both ledgers against the reference records. It replaces incorrect observations with verified facts **only for broker calls**, so a transcription error still fails the ledger but does not obscure accounting errors. It joins the facts to `/app/desk/books.json` and also tests unseen books and amendments. Each call exchanges one JSON object in each direction in a fresh working directory (60 seconds per call, 900 seconds total). Every filing row and summary must match exactly. The grader writes `ctrf.json` and awards 1 only if all checks pass.

## Relevant experience
Useful skills include reading scanned registers, reconciling conflicting evidence, implementing exact financial rounding and using dynamic programming to count constrained choices.

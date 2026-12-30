# South Quay · incident file 41 / bonded controllers

## Filing instructions

Use `/app/work` for scratch work and put all three deliverables in `/app/output`.

1. **`landings.json`**: attest every pallet in `/app/desk/`, not just flagged lines. Apply the sheet and handover rules below, then [APPEALS.md](APPEALS.md) and [COLDSTORE.md](COLDSTORE.md). Use the recorder rolls, scale tickets and handwritten store books too. They can change the entry day, custody, loss treatment and quantity.
2. **`transit.json`**: for the same register IDs report the route, seal, returnable packing tally and both external statistics for each stand. Follow [TRANSIT.md](TRANSIT.md) and its three exhibit guides. Use the signed depositions as well as the drawings. Neither ledger requires a reusable image reader.
3. **`close.py`**: rebuild the entries, preference claims, customer advice, returns and adjustments at each filing under [BROKER.md](BROKER.md) and [ACCOUNTS.md](ACCOUNTS.md). Use the supplied facts, not stored answers. To close a desk book, add a `facts` object containing only that book's landing rows from your ledger. The grader checks each attestation separately and substitutes verified observations for mistakes before calling the broker. It also sends other books and amended notices, but no unseen images or prose to interpret. Try `/app/example.json` against `/app/example-close.json`.

## Broker runtime

Submit two UTF-8 JSON ledgers and up to 32 regular `.py` files directly in the output directory, 4 MiB combined. No symlinks or subdirectories (`__pycache__` ignored). Only these read-only artifacts travel to the offline verifier. Each call runs `python3 -E -s -B /app/output/close.py` as a fresh unprivileged user in an empty writable directory. Read one UTF-8 JSON object from stdin, write one to stdout (at most 4 MiB), and exit zero. No duplicate keys, non-integer numbers or extra fields. JSON object order is immaterial.

Python 3.13, Pillow 12.2.0 and NumPy 2.3.5 are available. Each call has no supplementary groups. `HOME` is the working directory, `PATH=/usr/local/bin:/usr/bin:/bin`, `LC_ALL=C.UTF-8` and `OPENBLAS_NUM_THREADS=OMP_NUM_THREADS=1`. Remaining processes in the call's process group are stopped on exit. Limits: 2 CPUs, 4 GiB RAM, 60 seconds per call and 900 seconds total for up to 48 calls. A scratch file or stderr may not exceed 4 MiB plus one byte (4,194,305 bytes); core dumps are disabled.

## Source records

`desk/books.json` is a list of entries. Each sailing has its own file in `desk/paper/`: a master's load sheet (`-L.png`) and the inspector's outturn survey (`-S.png`). The prefix is the sailing ID. `desk/handover.txt` contains the findings on disputed lifts. The importer's `draft` on each line is an unverified EDI extraction, in the same format as the required row. It never prevails, even when the importer did not mark `query`. Repeated pallet numbers and survey receipts across sailings are normal.

## Read the two sheets separately

The load sheet shows the **initial** position of each pallet. Columns A–F run left to right, rows 1–4 top to bottom. The large number is the pallet serial. The smaller pair under it are alternative unit counts. Use the number **not struck through**, even when the first tally stands. Counts travel with the pallet. The corner posts, not the page edges or the wharf, are fixed to the barge. The survey can be drawn from either face and from any end: register all four numbered posts against the load sheet. Grids are rigid (no individual mirrored rows). Read each sheet's text upright as printed.

On both sheets a check mark means yes. An X is a cancelled mark, hence no, as is an empty box. Do not treat coloured ink by itself as a yes. Outlines on the survey follow cell boundaries, independent of the checks. Use the cell **inside** the outline, not both sides of its stroke. Separate enclosed islands count; a nested inner outline cuts a hole. Apply each colour independently. A cell can be in neither, either or both.

## Rehandles

The eight printed stubs A through H correspond to `turns` in that sailing. Their marks are the starting record: **L**ift made (winch), **M**ate witnessed, **V**oid. The prose findings are final except where explicitly described as a request, proposal, report of the uncorrected sheet or an unconfirmed allegation. Apply only their stated changes, in narrative order. A correction of one mark does not change the other two. A transfer of a mark clears the source and sets the destination. Exchanging marks swaps their previous states, including blanks. A positive void cancels a lift even if it was witnessed. A lifted void restores eligibility, not missing signatures. When a finding says a ticket was fully cleared it sets L and M and removes V; 'voided' alone sets V only. Ranges are inclusive. Findings on a ticket never move stock themselves.

Replay in **ticket order A to H**, not the order the evidence arrived. Only L and M with no V executes. Each `turns` route is a cycle of fixed load-sheet **addresses**: send the current occupant of the first address to the second, the second to the third, etc., and the last back to the first, simultaneously. The survey observes the final occupants. Nothing in the draft or a later commercial notice can change physical outturn.

## Outturn and attestation

The large survey number is the inspector's receipt, unique on that sailing. Four boxes are marked:

* `+` — second shift, add one calendar day to the sailing's `day`; otherwise use `day`.
* `W` — wet. `D` — sent for destruction. Only D **inside the amber destruction perimeter** has a customs witness: classify `X` (destroyed), even when W is marked. Any other D, or W, gives `W` (salvage); otherwise `C` (clear). The perimeter alone is not authority to destroy.
* `B` — original seal broken. A broken seal is cured only **inside the blue resealing perimeter** and only on the first shift. Record seal `1` for an intact or cured seal and `0` otherwise, including on destroyed pallets.

These are **preliminary** assessments. Keep the B check and blue membership distinct until you have applied [appeal order 52](APPEALS.md) to the corrected entry and custody record. The three supplemental files per sailing are in `desk/paper/` alongside the two original sheets.

After the appeals, write one JSON object keyed by the full register ID `sailing/serial`, with each value `[receipt, units, landing_day, condition, seal]` in that order, e.g. `[347, 12, 18, "W", 1]`. Only condition is a string. All five facts are independently required even for lines that ultimately owe nothing. There are no unlisted pallets.

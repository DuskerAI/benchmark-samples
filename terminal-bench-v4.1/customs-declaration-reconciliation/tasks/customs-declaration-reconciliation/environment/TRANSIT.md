# Inland transit return · port notice 61

The reconciliation also closed the transit register for this consignment. This is a separate return to the transit office, not a second correction of the merchandise valuation. A pallet travels under the same register ID even when it goes to the destruction shed. Its reusable steel transport stand ('frame', 'carrier' or 'rack' in the testimony), any loose packing, and the goods themselves are separate property. Each register ID identifies exactly one stand movement. Include every line, even where customs condition is X.

Submit `/app/output/transit.json`, one JSON object keyed by the same full IDs as `landings.json`. Each value is an object with exactly these **five** fields:

* `roads`: trace the local movement on the port interchange per [ROADS](ROADS.md).
* `seals`: identify the transit stamp per [SEALS](SEALS.md). This is not the merchandise seal.
* `tally`: count returnable packing per [TALLY](TALLY.md), not the steel stand or the goods.
* `business` and `border`: two **integer** statistical codes for the stand movement described below.

Use the **position of the three-digit pallet serial in ascending order on its own sailing**, starting at 1. The roster is the set of full IDs in `desk/books.json`. For example if a sailing starts with serials 125, 182, 220 and 319, its third position is 220 regardless of survey receipt and shifting. The same roster indexes the three exhibits and the testimony. They are separate findings: do not use a local gate to infer how the stand crossed the external frontier, a brand to infer ownership, or the price of the goods to price the stand. Each field is assessed independently. Do not send these findings to the broker.

## Commercial hearing: the steel stands

`desk/paper/<sailing>-COURT.png` is the signed account for each sailing. The typists put disputed readings together in a box. **Discard the word with the red strike, including any punctuation attached to that word.** Read the surviving word in its place. Amber highlighting is a query, not a cancellation. For example, if the alternatives are “before” and “after” with the latter struck, read only “before”.

The record covers six files, A (positions 1–4), B (5–8), C (9–12), D (13–16), E (17–20), F (21–24). Within a file the first through fourth are in this same order. A number from 1 through 24 on its own is the sailing position, **not** a serial or local file index. The testimony gives actual facts and distinguishes them from plans, invoice descriptions and unaccepted proposals. Apply each stated exception only to the facts it changes. The legal point in time is the stand's physical crossing of the reporting frontier, not arrival at the quay or the hearing date. Unless a different reference point is stated, relative dates such as “yesterday” refer to the crossing day.

### Nature of business

Classify the stand in front of you, not its counterpart, its contents or the invoice title. The following tests apply in order. Charges for transport, insurance, labour and parts, fully refundable security, customs values and accounting entries are not a price or fee for using a stand.

1. **21** — the stand itself goes back to the supplier (or its appointed receiving agent) on rescission or surrender of a defective item, not to be returned as that same stand after work. Whether a substitute has moved is immaterial to this leg.
2. A **different stand supplied permanently without a new purchase price** in satisfaction of a defect claim is a replacement. **22** if by the crossing the defective original has been taken back into the possession of the supplier or its appointed receiving agent; otherwise **23**. Actual acceptance at the instant of crossing counts. Merely agreeing to take back, collecting by an ordinary haulier, receiving photos or agreeing to destruction in the customer's hands does not. Return after crossing is too late. An independent recycler takes possession for the supplier only if appointed to accept the return on its behalf. A separately purchased substitute, even against a trade-in credit, is a new sale.
3. **41** — the same stand is sent for work (inspection, cleaning, repair or alteration) to come back to its owner. **42** — the return of that same stand after that job, including a finding that nothing needed doing. The relevant identity is the main frame, not removable parts. A mere loan of a substitute while work is done is not itself a repair or permanent replacement.
4. **11** — binding purchase or outright exchange for consideration by the crossing, including an exercised purchase option or instalment sale. **12** — placed on approval or for resale, with the price owed only if kept or sold on and no such commitment yet. The mere existence of an unexercised purchase option on a hire or loan does not make it approval stock.
5. **31** — subject to a duty to replenish with an equivalent stand rather than this very frame (including a pool or a return in discharge of that duty), even with a usage charge. A voluntary same-serial return does not change the obligation. For temporary use with an obligation to return the **same** frame, including that return leg, use **33** if use itself bears a fee, **32** if not.
6. **91** — outright free transfer outside a defect claim, with no duty to account for or return the frame.

### Effective frontier mode

Use the conveyance physically carrying the stand across the specified reporting frontier, not the longest leg or a transport document. **1** sea (including seagoing ferry), **2** rail, **3** road, **4** air, **8** inland water. Ports and crossings are fictional; the testimony identifies the water service. If the load is transferred just before the line, the new carrier counts. A transfer just after it has no effect.

There is one accompanied-road exception. If a complete powered road vehicle drives on and off a water or rail carrier, **the same power unit stays attached to the load throughout the ride and the same road driver travels aboard and drives off**, report **3**. A separate cabin on that carrier counts. A detached or unaccompanied trailer, a replacement driver, a power unit uncoupled even for part of the ride, or a driver travelling separately on another service defeats the exception. A replacement after driving off does not. A booking or through road note is not proof.

Example: the supplier sends a new frame under warranty. It took the old one back an hour *after* crossing. A road carrier booked it through, but a tractor collected only the unpowered trailer at the far end of a sea ferry that crossed the line. Report `business: 23`, `border: 1`. Had the supplier's appointed agent accepted the original at crossing, with the same driver aboard and the complete truck driving on and off unchanged, the pair would instead be 22 and 3.

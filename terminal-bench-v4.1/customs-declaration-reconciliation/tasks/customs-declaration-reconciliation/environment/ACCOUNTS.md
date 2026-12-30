# South Quay · preference desk and treasury

## Returns are not negative purchases

A live `return` instrument names a `line`, ordinal interval `lo` to `hi`, export day `out` and a `mode`. Count only `export` or `recall`, on or after landing, on or before the filing, and no later than 14 days after landing. A broken uncured seal needs `recall`. Destruction X gets no return credit. Otherwise take the **union** of qualifying ranges within landed ordinals. A replacement can move or retract a previous return. Never shrink the declared quantity, valuation, classification group or permit usage for a return.

## Claim book

A pallet can decline, or take **one** permitted, eligible strip. A strip always covers the first `min(units, lot, limit)` units, even when some have returned. Neither shorter strips nor two permits on one pallet are legal. Sum of strip lengths on a permit cannot exceed its `cap` across **all sailings and shifts**. A zero-saving claim is allowed. Declining uses zero units.

**Third-party guarantees.** A line marked `"bonded": true` must also have a guarantor for a K or R claim. Each live `bond` notice is **one** guarantee card identified by its instrument key. Its `covers` object maps eligible full line IDs to the labels it supports on that line (`"K"`, `"R"` or `"KR"`). Apply the authority rules in BROKER before considering the cards. These instruments have no further date or rank test. Multiple distinct keys with identical terms are separate cards. Supersession can remove a beneficiary.

A card can back just **one** strip in the book, regardless of length. The proposed claims must admit some simultaneous assignment of distinct cards to all the bonded claims; an individually supported claim need not fit in the proposed combination. Fully refunded strips still need a card. Declines and lines without the mark need none. At each filing the broker may reassign cards freely, including when computing each exposure. A choice vector counts **once** even if many card assignments certify it. Do not output cards; card changes do not count toward churn and never break ties.

For example, K for A can use either of two cards, while R for B needs the first. K for A with R for B is lawful by reserving the first for B. K for A with B declining is one choice vector, not two. A third claim requiring either of those cards cannot join the first two.

For strip length s with n landed units and taxable amount T, the strip takes round(T × s/n), the ordinary tail takes the **remaining** amount. Charge each nonempty portion separately: round(portion amount × rate / 10000). The strip rate is the line's ordinary basis points less that permit's `cut`, floored at zero; tail rate is ordinary. Sum the two charges for `duty`. For each portion of length m charged d, the first j units **within it** own round(d × j/m) cumulatively. Refund exactly the increments for the returned ordinals. Restart the rounding sequence at the strip boundary. Do not refund a proportional percentage of the final net.

Choose the legal book-wide assignment by these priorities, applied in order:

1. Lowest total `net` after refunds.
2. Fewest individual units changing permit label since the **actual preceding filing**. Each ordinal has label K, R or ordinary. Initially all ordinary. A change K→R counts once, not twice. Returned units still count. Report this number as `churn`.
3. **Preserve flexibility after the customer advice goes out.** Each line may specify `print`, a three-character string giving the advice symbol for K, R and decline, respectively. Default `"KR-"`. A single symbol is printed for every line. For example `"PP-"` means the customer sees whether there is a claim, but not which permit. `"XXX"` reveals nothing. The message is the complete ID-to-symbol map; symbols on different IDs are not interchangeable. Neither card identities nor amounts are printed. Partition **only** the vectors tied through priority 2 by identical message. Prefer a vector in the **largest** class: that gives the port the most choices without having to reissue any customer advice.
4. Among all vectors still tied, in increasing `(landing day, sailing ID, receipt, full ID)` order, take the first assignment in dictionary order of choices with **K before R before decline**. Do not order by the printed message or prefer shorter strips. Only this actual vector becomes the next filing's prior.

Report `ways`: number of different assignment vectors tied through priority 2, *before* priority 3. Do not count unused capacity or bookkeeping paths as assignments. `used` is `[total K units, total R units]` on the selected assignment.

Record `advice` as five integers computed on that same partition: `[number of distinct messages, number supported by just one vector, largest class size, number of classes of that largest size, number of unordered pairs of different vectors sharing a message]`. A class of size s contributes s×(s−1)/2 pairs. Example: three lines A, B, C in priority order, exactly one K, one R and one decline in every tied declaration, all six permutations otherwise tied. A prints `"KNN"` and B and C each print `"XXX"`. Then `ways` is 6 and `advice` is `[2,0,4,1,7]`. The declaration selected is R,K,decline, not K,R,decline: the message NXX leaves four options. With only one assignment `advice` is `[1,1,1,1,0]`.

Treasury needs the cost of insisting on a particular remedy. On every row report `exposure` as three entries, in order **K, R, decline**. For each, fix that row's choice alone and allow every other row to switch. Report the best achievable whole-book net **minus** the unforced optimum, or null if impossible. Use only priority 1 here. Do not carry these hypothetical decisions to the next filing.

## Adjustment account

Run one account over calendar days through the final filing, initially empty. Cash receipts `[day, amount]` can arrive early, more than once in a day and out of order. Keep debits as separate open lots `[full ID, day raised, unpaid amount]` in creation order, plus general cash on deposit. On each day in this order:

1. Add all receipts for the day to deposit. On a filing day apply all negative `change`s first. Each reduces still-open debits of **that same line**, newest first, even if already overdue. Any remainder becomes general deposit. Then append positive changes as new debits, in the filing's priority-4 row order. No new lot for a zero change.
2. Apply deposit to all open debits oldest first (creation order even within a day), deleting fully paid lots. Do this even on non-filing days. Never undo earlier cash allocations or accrue below zero.
3. At end of day add to the running late charge **once per account**: round(7 × sum of unpaid amounts whose raising day is at least three days ago / 10000). A day-10 debit first qualifies at end of day 13. Prior charges stand even when a later price correction eliminates the principal. Charges are reported, not financed or paid from deposit.

## Filing envelope

Write exactly `{"filings": [...]}` with a record per requested day in order. Each record has exactly `day`, `rows`, `churn`, `ways`, `advice`, `used`, `totals`, `open`, `deposit`, `late`. `totals` is the array of sums across the current rows in this order: `[border, taxable, duty, refund, net, change]`. `open` lists the remaining debit lots in creation order **after** that day's operations. `late` is cumulative through that day. Report zeros and empty arrays explicitly. All quantities and amounts (including ways) are JSON integers, not strings, booleans or decimals.

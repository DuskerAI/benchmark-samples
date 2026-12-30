# Irrevocable dispatch and reserve books

When `reserve` is present, also return a `reserve` object. Here `futures` has the same meaning as in HEARINGS.md: separate snapshots of the original ledger, each with its own amendments, inclusive cutoff and slack. This exercise is independent of the original releases, migration, review and any hearing on the same request.

## What may be promised?

A book is an array of full publication strings, **one per future in input order**, with all bits in original public order. Input `reserve` has:

- `dispatch`: list of public IDs to answer irrevocably now. These bits must be identical in all rows of a book. Their string in **public order** (not list order) is its heading. An empty heading is `""`.
- `channels`: map for **every other public ID** to a list of signals available before answering that question. Each signal is `[gate, bit, readings]`. A null gate means always open (ignore bit). Otherwise open only if the dispatch answer for the gate ID equals bit. The gate belongs to the same office as the target question. `readings` is an array of integer codes in scenario order. For any two futures, the target bit must agree if the readings of **all open signals for that question** agree. With no open signals it is fixed across all futures. Different readings allow, but do not require, different answers. The desk sees no other signals, later answers, private owners or scenario IDs for this decision. Signals do not have errors here.
- `pins`: list of row IDs. To support a book choose one legal history per future, producing that row of the book. Every pinned row must have **one identical transaction-day owner code** across this entire tuple of histories. Agreement only after a later merger is insufficient. No other owners must agree. Slack tests are simultaneous: each history's excess (its absolute cost less its future's unrestricted optimum) must be within that future's slack. Do not rebase optima after pinning. Do not substitute a different pinned owner for different excess coordinates.
- `tickets`: a list of objects `{low,high,index,alternate}` as defined below. All four numbers are nonnegative integers, `low <= high`.

A lawful book obeys dispatch and channel restrictions and has at least one supporting tuple. Distinct books are distinct arrays of strings, **not** histories, response rules on unobserved readings, or paths to a tuple. Pins bind within one book, not between two different books. Its **front** is the sorted list of all distinct nondominated excess vectors among supporting tuples. Discard a vector if another is no greater in every coordinate and strictly less in at least one. Sort vectors lexicographically in scenario order. A book can have several incomparable vectors. Do not replace the front with its coordinatewise minimum.

## Return values

Group lawful books by heading. The multiplicity of a heading is its number of distinct lawful books. Do not include headings with no support. A reserve pair consists of two **different books with the same heading**; swapping the books does not produce another pair.

Return `reserve` with exactly:

- `fronts`: sorted rows `[front,count]` counting distinct lawful books by their entire front, not just one vector. Sort lexicographically by front (sequence order; a proper prefix comes first).
- `capacity`: sorted rows `[multiplicity,count]`, counting **headings** by their multiplicity. Both here and in `fronts` omit zero counts.
- `changes`: length `2**W` for W futures, including zero entries. For every reserve pair increment the entry whose integer mask has bit `1 << w` exactly when the two books' full publication strings in future w differ. Entry 0 is always zero. Count each pair once and use zero-based scenario indices.
- `picks`: one result per ticket in input order. Restrict to headings with multiplicity in `[low,high]` inclusive. Pick the heading at zero-based `index` in ascending string order, **one ticket position per heading**, not per book. If none, the result is null. Otherwise return `{heading,count,backup}` where `count` is its multiplicity. Within just this heading, sort all reserve pairs by the smaller book, then by the larger book. Compare books by the whole first string, then the whole second string, etc.; strings use `0 < 1`. `backup` is the pair at zero-based `alternate`, or null if out of range. Represent the selected pair as two objects `{book,front}`, smaller book first, with the corresponding complete fronts. Never sort by front or change mask.

With no support return empty `fronts` and `capacity`, all zero `changes` and all null `picks`. There are 2–4 futures for reserves, up to 6 signals per channel and up to 8 tickets. At most 4,096 distinct positive multiplicities and 4,096 distinct fronts occur per request. Exact counts, ranks and even individual multiplicities can be much larger than 64 bits. There is no relationship between public, dispatch, office, owner and scenario order.

## Example

Add the following fields to `practice.json`. With both tied and split histories required in different futures, the pin on x still allows both answers for Q1. With that answer fixed, both other bits follow. There is only one book per heading.

```json
"futures":[{"through":3,"log":[],"slack":0},{"through":4,"log":[],"slack":0}],
"reserve":{"dispatch":["Q1"],"channels":{"Q0":[[null,0,[0,1]]],"Q2":[[null,0,[1,0]]]},"pins":["x"],"tickets":[{"low":1,"high":1,"index":1,"alternate":0}]}
```

```json
"reserve":{"fronts":[[[[0,0]],2]],"capacity":[[1,2]],"changes":[0,0,0,0],"picks":[{"heading":"1","count":1,"backup":null}]}
```

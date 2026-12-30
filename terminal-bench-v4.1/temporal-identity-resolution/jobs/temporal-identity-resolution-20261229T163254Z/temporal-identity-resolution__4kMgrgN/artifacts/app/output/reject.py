"""Counting minimal rejection certificates by boundary costs.

Track the cost message and the collection of messages for deleting one
question. Only the hardest of the latter are necessary. If a deletion
leaves the message unchanged, this set cannot contribute to a minimal
certificate in any context.
"""


class Overflow(Exception):
    pass


def solve(s, word, max_pairs=5000000):
    d = s.d
    n = len(d.public)
    shift = n+1
    names = sorted(d.qindex)
    marks = {q:1 << (n-1-j) for j,q in enumerate(names)}
    identity = (1, 0, 1, 0)

    def record(table, key, value):
        if key in table:
            count, price, w, mask = table[key]
            a, b, c, e = value
            if b < price:
                price, w, mask = b, c, e
            elif b == price:
                w += c
                mask = max(mask, e)
            value = count+a, price, w, mask
        table[key] = value

    def mul(a,b):
        if a is identity:
            return b
        if b is identity:
            return a
        return a[0]*b[0], a[1]+b[1], a[2]*b[2], a[3]|b[3]

    # Lanes of five bits hold the reduced costs, with 7 meaning impossible.
    def insert(out, x, guard):
        for y in out:
            if ((y+guard-x) & guard) == guard:
                return
        j = 0
        for y in out:
            if ((x+guard-y) & guard) != guard:
                out[j] = y
                j += 1
        del out[j:]
        out.append(x)

    tables = []
    work = 0
    for i, children in enumerate(d.children):
        A = len(s.states[i])
        P = len(s.moves[i])
        unit = ((1 << (5*A))-1)//31
        guard = unit << 4
        sat = unit*7
        outguard = (((1 << (5*P))-1)//31) << 4
        cap = [0]*A
        rules = []
        for p,budget in s.avail[i].items():
            choices = []
            for a, cost in s.moves[i][p]:
                cap[a] = max(cap[a],budget-cost+1)
                choices.append((5*a,cost))
            rules.append((5*p,budget,choices))
        offset = guard-sum(x << (5*a) for a,x in enumerate(cap))

        def clip(x):
            bad = (x+offset) & guard
            sel = bad - (bad >> 4)
            return x ^ ((sat ^ x) & sel)

        qs = d.questions[i]
        local = {}
        for code in range(1 << len(qs)):
            forced = [q for j,q in enumerate(qs) if code>>j & 1]
            mask = sum(1 << q for q in forced)
            main = 0
            changes = {}
            for a, label in enumerate(s.labels[i]):
                diff = (label ^ word) & mask
                if diff:
                    main |= 7 << (5*a)
                    if not (diff & (diff-1)):
                        changes[diff] = changes.get(diff,0) | (7 << (5*a))
            if len(changes) != len(forced):
                continue
            key = (main,tuple(sorted(main^v for v in changes.values())))
            value = identity
            if forced:
                fee = sum(d.public[q]['fee'] for q in forced)
                ids = sum(marks[d.public[q]['id']] for q in forced)
                value = (1 << (len(forced)*shift), fee, 1, ids)
            record(local,key,value)

        def join(left, right):
            joined = {}
            for (x, changes),v in left.items():
                for (y, edits),w in right.items():
                    z = clip(x+y)
                    out = []
                    for a in changes:
                        b = clip(a+y)
                        if b == z:
                            break
                        insert(out,b,guard)
                    else:
                        for a in edits:
                            b = clip(a+x)
                            if b == z:
                                break
                            insert(out,b,guard)
                        else:
                            record(joined,(z,tuple(sorted(out))),mul(v,w))
                            if len(joined) > 300000:
                                raise Overflow
            return joined
        parts = sorted([local]+[tables[c] for c in children], key=len)
        table = parts[0]
        for part in parts[1:]:
            work += len(table)*len(part)
            if work > max_pairs:
                raise Overflow
            table = join(table, part)
        memo = {}
        empty = 7*(((1 << (5*P))-1)//31)
        def message(z):
            if z in memo:
                return memo[z]
            r = empty
            for j, budget, options in rules:
                m = 7
                for k, cost in options:
                    v = ((z >> k)&7)+cost
                    if v < m:
                        m = v
                if m <= budget:
                    r ^= (7-m) << j
            memo[z] = r
            return r
        result = {}
        for (x, edits),value in table.items():
            y = message(x)
            out = []
            for z in edits:
                a = message(z)
                if a == y:
                    break
                insert(out, a, outguard)
            else:
                record(result,(y,tuple(sorted(out))),value)
        tables.append(result)
        for c in children:
            tables[c] = None
    final = {}
    for (y, _),value in tables[-1].items():
        if y == 7:
            record(final,y,value)
    poly, price, ways, ids = final[7]
    sizes = [[j,k] for j in range(n+1) if (k := (poly >> (j*shift)) & ((1<<shift)-1))]
    return dict(sizes=sizes, fee=price, ways=ways, ids=[q for q in names if ids & marks[q]])

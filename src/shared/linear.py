"""Linear integer arithmetic, as a HELPER. It picks the hypotheses of a goal and the invariants of a loop.

Nothing is ever proved by this module: whatever it says, the answer counts only once AnTT has accepted the goal's
proof (prove.py). If it is wrong, a proof is missed or AnTT refuses one.

A term is Lin(const, ((atom, factor), ..)). An atom is
  ("n", id) or ("z", id)      an unknown natural number or integer
  ("quot", a, b), ("rem", a, b), ("and", a, m), ("mul", a, b)     Python's //, %, & and * of terms
A formula is ("le", t): t <= 0, ("eq", t): t == 0, ("ne", t): t != 0, or ("prop", name).
"""
from math import gcd


class Work(Exception):
    """The budget is used up. It counts questions and not seconds, so the same function always gets the same answer."""


class Meter:
    left = 10 ** 9


class Lin(tuple):
    def __new__(cls, const, parts=()):
        return tuple.__new__(cls, (const, tuple(sorted([x for x in dict(parts).items() if x[1]]))))

    const = property(lambda t: t[0])
    parts = property(lambda t: t[1])

    def __add__(a, b):
        b = lin(b)
        d = dict(a.parts)
        for x, k in b.parts:
            d[x] = d.get(x, 0) + k
        return Lin(a.const + b.const, d)

    def __mul__(a, k):
        return Lin(a.const * k, {x: j * k for x, j in a.parts})

    def __neg__(a):
        return a * -1

    def __sub__(a, b):
        return a + -lin(b)

    def atoms(t):
        """All atoms, those inside other atoms too."""
        if "_atoms" in t.__dict__:
            return t._atoms
        out = set()
        for a, _ in t.parts:
            out.add(a)
            for x in a[1:]:
                if isinstance(x, Lin):
                    out |= x.atoms()
        t._atoms = frozenset(out)
        return t._atoms

    def put(t, env):
        """Replace atoms by terms, inside other atoms too."""
        out = Lin(t.const)
        for a, k in t.parts:
            if a in env:
                out += env[a] * k
            elif a[0] in ("n", "z"):
                out += Lin(0, {a: k})
            else:
                out += make(a[0], *(x.put(env) if isinstance(x, Lin) else x for x in a[1:])) * k
        return out


def lin(x):
    return x if isinstance(x, Lin) else Lin(x)


def atom(*a):
    return Lin(0, {a: 1})


def make(op, a, b):
    """The term for Python's operation; computed only where both sides are numbers."""
    if op == "mul":
        if not a.parts or not b.parts:
            return b * a.const if not a.parts else a * b.const
        return atom("mul", *sorted((a, b)))
    if not a.parts and not b.parts and not (b.const == 0 and op in ("quot", "rem")):
        return Lin({"quot": lambda x, y: x // y, "rem": lambda x, y: x % y, "and": lambda x, y: x & y}[op](a.const, b.const))
    return atom(op, a, b)


def inside(found):
    """These atoms and the ones in their terms, the inner ones first."""
    out = []

    def go(a):
        for t in a[1:]:
            if isinstance(t, Lin):
                for x in t.atoms():
                    go(x)
        if a not in out:
            out.append(a)
    for a in found:
        go(a)
    return out


def negate(f):
    """The formulas of which one holds if f does not."""
    kind, t = f
    return {"le": [("le", -t + 1)], "eq": [("ne", t)], "ne": [("eq", t)]}[kind]


def atoms(f):
    return f[1].atoms() if isinstance(f[1], Lin) else {f}


def facts(found):
    """What is known of the atoms themselves. Each has its lemma in antt/src/Floor.antt."""
    out, todo, seen = [], list(found), set()
    while todo:
        a = todo.pop()
        if a in seen:
            continue
        seen.add(a)
        if a[0] == "n":
            out.append(Lin(0, {a: -1}))
            continue
        if a[0] in ("z", "prop", "mul"):
            continue
        x = atom(*a)
        if a[0] in ("quot", "rem"):
            p, q = a[1:]
            if not q.parts and q.const:
                z = atom("quot", p, q)
                todo += [k for k, _ in z.parts] + [k for k, _ in p.parts]
                m, u = (q.const, p) if q.const > 0 else (-q.const, -p)
                out += [z * m - u, u - z * m - (m - 1)]
                if a[0] == "rem":
                    r = p - z * q.const
                    out += [x - r, r - x]
        elif a[0] == "and":
            out += [-x, x - a[2]]
    return out


def corners(found, cons):
    """[(rule, atom, u, v)]: the rules about p * q and p // q that the bounds of p and q allow, inner atoms first. A rule is one of the
    lemmas of antt/src/Floor.antt, so that the helper here never knows more of a product than the kernel can be shown: u and v are the
    bounds of p and of q that it is used with."""
    muls = [a for a in found if a[0] == "mul" or a[0] == "quot" and a[2].parts]
    if not muls:
        return []
    low, high = {}, {}
    for c in cons:                                             # k * x + const <= 0
        if len(c.parts) == 1:
            (x, k), = c.parts
            if k > 0:
                high[x] = min(high.get(x, -c.const // k), -c.const // k)
            else:
                low[x] = max(low.get(x, -(-c.const // -k)), -(-c.const // -k))

    def between(t):
        lo = hi = t.const
        for x, k in t.parts:
            a, b = (low.get(x), high.get(x)) if k > 0 else (high.get(x), low.get(x))
            lo = None if lo is None or a is None else lo + k * a
            hi = None if hi is None or b is None else hi + k * b
        return lo, hi

    out = []
    for a in muls:
        p, q = a[1:]
        (l, h), (m, n) = between(p), between(q)
        if a[0] == "quot":
            if l is not None and l >= 0 and m is not None and m >= 1:
                out.append(("quotient-within", a, None, None))
                low[a] = 0
                if h is not None:
                    high[a] = h
            continue
        out += [(rule, a, u, v) for rule, u, v in (("corner-ll", l, m), ("corner-hh", h, n), ("corner-lh", l, n), ("corner-hl", h, m)) if u is not None and v is not None]
        if None not in (l, h, m, n):                           # so that a product of a product has its ends too
            ends = [u * v for u in (l, h) for v in (m, n)]
            low[a], high[a] = max(low.get(a, min(ends)), min(ends)), min(high.get(a, max(ends)), max(ends))
    return out


def products(found, cons):
    """What the rules of corners() say, as constraints."""
    out = []
    for rule, a, u, v in corners(found, cons):
        p, q, x = a[1], a[2], atom(*a)
        if rule == "quotient-within":
            out += [-x, x - p]
        elif rule in ("corner-ll", "corner-hh"):
            out.append(p * v + q * u - x - u * v)
        else:
            out.append(x - p * v - q * u + u * v)
    return out


def tight(d, c):
    """(parts, const) of sum + c <= 0 in lowest terms: the parts are whole numbers, so the constant is rounded up.
    None if it always holds, False if it never does."""
    g = 0
    for k in d.values():
        g = gcd(g, k)
        if g == 1:
            return tuple(sorted(d.items())), c
    if not g:
        return None if c <= 0 else False
    return tuple(sorted([(a, k // g) for a, k in d.items()])), -((-c) // g)


def feasible(cons, limit=160):
    """False if no integers satisfy all t <= 0 (by Fourier and Motzkin, with rounding). True may mean: gave up."""
    best = {}

    def put(table, row):
        if row is None:
            return True
        if row is False:
            return False
        if table.get(row[0], row[1] - 1) < row[1]:
            table[row[0]] = row[1]
        return True
    Meter.left -= 1 + len(cons) // 8
    if Meter.left < 0:
        raise Work
    rows, same = set(cons), {}                                  # x - y == 0: one name for both, all in one pass

    def name(a):
        while a in same:
            a = same[a]
        return a
    for t in rows:
        if not t.const and len(t.parts) == 2 and t.parts[0][1] == -t.parts[1][1] and abs(t.parts[0][1]) == 1 and -t in rows:
            x, y = name(t.parts[0][0]), name(t.parts[1][0])
            if x != y:
                same[max(x, y)] = min(x, y)
    for t in rows:
        d = {}
        for a, k in t.parts:
            a = name(a) if same else a
            d[a] = d.get(a, 0) + k
        if not put(best, tight({a: k for a, k in d.items() if k}, t.const)):
            return False
    while best:                                                 # equations first: one unknown less, and no more rows
        for p, c in best.items():
            other = best.get(tuple((a, -k) for a, k in p))
            if other is not None and c + other > 0:
                return False
            if other is not None and c + other == 0:
                one = next(((a, k) for a, k in p if k in (1, -1)), None)
                if one:
                    break
        else:
            break
        a, k = one
        new = {}
        for q, e in best.items():
            d = dict(q)
            j = d.pop(a, 0)
            if j:
                for x, i in p:
                    if x != a:
                        v = d.get(x, 0) - i * k * j
                        if v:
                            d[x] = v
                        else:
                            d.pop(x, None)
                if not put(new, tight(d, e - c * k * j)):
                    return False
            else:
                put(new, (q, e))
        best = new
    while best:
        ups, downs = {}, {}
        for parts in best:
            for a, k in parts:
                (ups if k > 0 else downs).setdefault(a, []).append(parts)
        free = {a for a in ups if a not in downs} | {a for a in downs if a not in ups}
        if free:                                                # bounded on one side only: such a row says nothing
            best = {p: c for p, c in best.items() if not any(a in free for a, _ in p)}
            continue
        a = min(ups, key=lambda a: (len(ups[a]) * len(downs[a]) - len(ups[a]) - len(downs[a]), a))
        us, ds = ups[a], downs[a]
        gone = {*us, *ds}
        new = {p: c for p, c in best.items() if p not in gone}
        if len(new) + len(us) * len(ds) > limit:
            return True
        for u in us:
            du = dict(u)
            i = du.pop(a)
            for d in ds:
                dd = dict(d)
                j = -dd.pop(a)
                row = {x: k * j for x, k in du.items()}
                for x, k in dd.items():
                    v = row.get(x, 0) + k * i
                    if v:
                        row[x] = v
                    else:
                        row.pop(x, None)
                if not put(new, tight(row, best[u] * j + best[d] * i)):
                    return False
        best = new
    return True


CACHE = {}


def clash(fs, splits=6):
    """Do these formulas contradict each other?"""
    key = frozenset(fs), splits
    if key not in CACHE:
        if len(CACHE) > 50_000:
            CACHE.clear()
        CACHE[key] = clash1(fs, splits)
    return CACHE[key]


def clash1(fs, splits):
    cons, odd, props = [], [], set()
    for f in fs:
        if f[0] == "le":
            cons.append(f[1])
        elif f[0] == "eq":
            cons += [f[1], -f[1]]
        elif f[0] == "ne":
            odd.append(f[1])
    found = set().union(*(atoms(f) for f in fs)) if fs else set()
    cons += facts(sorted(found, key=repr))               # the order decides where the search gives up
    cons += products(inside(found), cons)
    for again in (False, True):
        if not feasible(cons):
            return True
        for t in odd[:splits]:                                  # not 0, so on one side of it
            less, more = not feasible(cons + [t + 1]), not feasible(cons + [-t + 1])
            if less and more:
                return True
            if less or more:
                cons.append(-t + 1 if less else t + 1)
        for a in found if not again else ():
            if a[0] == "rem" and a[2].parts and not feasible(cons + [a[2]]):     # the divisor is positive
                cons += [-atom(*a), atom(*a) - a[2] + 1]
    for i, t in enumerate(odd[:splits]):                        # one true case split, then the others once more
        rest = [("ne", u) for u in odd[:i] + odd[i + 1:]]
        if splits > 1 and len(odd) <= 3 and rest and \
                all(clash([("le", c) for c in cons] + rest + [("le", u)], 1) for u in (t + 1, -t + 1)):
            return True
    return False


def relevant(hyps, goal):
    """The hypotheses that share an unknown with the goal, or with one that does."""
    seen, left, out = atoms(goal), list(hyps), []
    more = True
    while more:
        more, rest = False, []
        for h in left:
            xs = atoms(h[0])
            if xs & seen or not xs:
                seen |= xs
                out.append(h)
                more = True
            else:
                rest.append(h)
        left = rest
    return out


def follows(hyps, goal):
    """Is there a proof, in this module's opinion?"""
    if goal[0] == "prop":
        return any(h[0] == goal for h in hyps)
    hs = relevant([h for h in hyps if h[0][0] != "prop"], goal)
    return clash([h[0] for h in hs] + negate(goal))


def core(hyps, goal, weight):
    """Hypotheses (formula, ..) that are enough for the goal, as few as dropping them in ever smaller groups gives,
    the heaviest first. None if this module finds no proof."""
    if goal[0] == "prop":
        return next(([h] for h in sorted(hyps, key=weight) if h[0] == goal), None)
    if not follows(hyps, goal):
        return None
    return fewest(relevant([h for h in hyps if h[0][0] != "prop"], goal), negate(goal), weight)


def never(hyps, weight, most=60):
    """Hypotheses that contradict each other, as few as that: no run comes to a place where they hold, so whatever is asked there is so.
    None if they do not, or if there are too many to look at. `core` does not see it where they speak of other numbers than the goal.
    What was only asked of a value ("asked"), and what a loop keeps, which may rest on that, do not count: if it was not so, the mistakes
    that come after would not be told."""
    hs = [h for h in hyps if h[0][0] != "prop" and h[2] != "asked" and not isinstance(h[2], tuple)]
    return fewest(hs, [], weight) if len(hs) <= most and clash([h[0] for h in hs]) else None


def fewest(hs, no, weight):
    hs = sorted(hs, key=weight, reverse=True)
    size = max(1, len(hs) // 2)
    while True:
        i = 0
        while i < len(hs):
            rest = hs[:i] + hs[i + size:]
            if clash([x[0] for x in rest] + no):
                hs = rest
            else:
                i += size
        if size == 1:
            return hs
        size //= 2

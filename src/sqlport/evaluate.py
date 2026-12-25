"""The reference evaluator: what a tree means, with SQLite's semantics for the subset. Each rule below was checked
against SQLite (harness.py, `corners`), none is assumed.

Scalars
  * a value is a Python int in [-2**63, 2**63), a str, or None for NULL
  * + - * and unary minus that leave the 64 bits: SQLite gives a REAL. Floats are outside the subset, so the
    evaluator raises Overflow, and the harness then checks that SQLite did not give an integer either
  * / truncates toward zero, % has the sign of the dividend, a zero divisor gives NULL for both;
    MIN / -1 overflows (a REAL in SQLite), MIN % -1 is 0
  * a comparison with NULL is NULL; AND, OR, NOT are three-valued; x IN (list) is true on a match, else NULL if x
    or an item is NULL, else false
  * both operands are always evaluated: nothing in the subset has an effect, and an overflow is then met whichever
    order a rewrite puts the tests in

Relations
  * a row is a tuple; a relation is a list. The order of the list means something only above a Sort, and only
    through Project and Limit: everything else forgets it (`keys` of the Result is then None)
  * Sort: NULL first when ascending; rows with equal keys in any order (`admits` accepts each)
  * Limit keeps the first n of its input list. When the order is not complete, SQLite may keep others: `pre`
    remembers the whole input so that `admits` can say which answers are allowed
  * a filter and an ON keep a row when the condition is true, i.e. not 0 and not NULL
  * DISTINCT, GROUP BY: NULL equals NULL
"""
from collections import Counter

from . import planted
from .algebra import (MAX, MIN, Aggregate, And, Bin, Cmp, Col, Distinct, Filter, In, IndexScan, IsNull, Join, Limit, Lit,
                      Neg, Not, Or, Project, Scan, Sort, width)


class Overflow(Exception):
    """An integer result outside 64 bits: SQLite turns it into a REAL (or, in SUM, raises an error)."""


def arith(op, l, r):
    if op == "div":
        if r == 0:
            return None
        if planted.ACTIVE == "floor division":
            return l // r
        q = abs(l) // abs(r)
        v = q if (l < 0) == (r < 0) else -q
    elif op == "mod":
        if r == 0:
            return None
        if planted.ACTIVE == "mod sign of divisor":
            return l % r
        m = abs(l) % abs(r)
        v = -m if l < 0 else m
    else:
        v = l + r if op == "add" else l - r if op == "sub" else l * r
    if not MIN <= v <= MAX:
        raise Overflow(op)
    return v


COMPARE = {"eq": lambda a, b: a == b, "ne": lambda a, b: a != b, "lt": lambda a, b: a < b, "le": lambda a, b: a <= b,
           "gt": lambda a, b: a > b, "ge": lambda a, b: a >= b}


def ev(e, row):
    """The value of an expression on a row."""
    t = type(e)
    if t is Col:
        return row[e.i]
    if t is Lit:
        return e.v
    if t is Cmp:
        l, r = ev(e.l, row), ev(e.r, row)
        return None if l is None or r is None else int(COMPARE[e.op](l, r))
    if t is And:
        l, r = ev(e.l, row), ev(e.r, row)
        if planted.ACTIVE == "and is two-valued":
            return int(bool(l) and bool(r))
        return 0 if l == 0 or r == 0 else None if l is None or r is None else 1
    if t is Or:
        l, r = ev(e.l, row), ev(e.r, row)
        return 1 if l or r else None if l is None or r is None else 0
    if t is Not:
        v = ev(e.e, row)
        if v is None:
            return 1 if planted.ACTIVE == "not null is true" else None
        return int(v == 0)
    if t is Bin:
        l, r = ev(e.l, row), ev(e.r, row)
        return None if l is None or r is None else arith(e.op, l, r)
    if t is Neg:
        v = ev(e.e, row)
        if v == MIN:
            raise Overflow("neg")
        return None if v is None else -v
    if t is IsNull:
        return int(ev(e.e, row) is None)
    if t is In:
        v = ev(e.e, row)
        items = [ev(i, row) for i in e.items]
        if planted.ACTIVE == "in ignores null":
            return None if v is None else int(v in items)
        if v is None:
            return None
        return 1 if v in items else None if None in items else 0
    raise TypeError(e)


class Result:
    """rows: the answer the evaluator picked. keys: None, or the sort key of each row (the order is then part of
    the answer). pre: None, or (rows, keys, n) of the list that a Limit cut to n."""

    def __init__(self, rows, keys=None, pre=None):
        self.rows, self.keys, self.pre = rows, keys, pre


def index_rows(n, sch, rows):
    t = sch.table(n.table)
    ps = [t.pos(c) for c in t.index(n.index).columns]
    out = []
    for r in rows:
        if any(r[p] != v for p, v in zip(ps, n.eq)):
            continue
        if n.lo is not None or n.hi is not None:
            v = r[ps[len(n.eq)]]
            if v is None or n.lo is not None and (v < n.lo[0] or v == n.lo[0] and not n.lo[1]) \
                    or n.hi is not None and (v > n.hi[0] or v == n.hi[0] and not n.hi[1]):
                continue
        out.append(r)
    return out


def aggregate(a, rows):
    if a.arg is None:
        return len(rows)
    vs = [v for v in (ev(a.arg, r) for r in rows) if v is not None]
    if a.fn == "count":
        return len(vs)
    if not vs:
        return 0 if a.fn == "sum" and planted.ACTIVE == "sum of nothing is 0" else None
    if a.fn == "sum":
        # SQLite adds in the order it meets the rows and raises on the first overflow: refuse whenever some order has one
        if not MIN <= sum(v for v in vs if v < 0) or not sum(v for v in vs if v > 0) <= MAX:
            raise Overflow("sum")
        return sum(vs)
    return min(vs) if a.fn == "min" else max(vs)


def sort_key(v):
    if planted.ACTIVE == "nulls sort last":
        return (1,) if v is None else (0, v)
    return (0,) if v is None else (1, v)


def run(n, db, sch, memo=None):
    """The Result of a tree on db: {table name: list of rows}. memo: a dict that keeps the Result of every subtree
    (the planner evaluates many trees that share most of their parts)."""
    if memo is None:
        return _run(n, db, sch, None)
    if n not in memo:
        memo[n] = _run(n, db, sch, memo)
    return memo[n]


def _run(n, db, sch, memo):
    t = type(n)
    if t is Scan:
        return Result(list(db[n.table]))
    if t is IndexScan:
        return Result(index_rows(n, sch, db[n.table]))
    if t is Join:
        left, right = run(n.left, db, sch, memo).rows, run(n.right, db, sch, memo).rows
        pad = (None,) * width(n.right, sch)
        out = []
        for l in left:
            hit = [l + r for r in right if ev(n.on, l + r)]
            out += hit if hit or n.kind == "inner" or planted.ACTIVE == "left join drops" else [l + pad]
        return Result(out)
    c = run(n.child, db, sch, memo)
    if t is Filter:
        return Result([r for r in c.rows if ev(n.pred, r)])
    if t is Project:
        f = lambda rows: [tuple(ev(e, r) for e in n.exprs) for r in rows]
        return Result(f(c.rows), c.keys, c.pre and (f(c.pre[0]), c.pre[1], c.pre[2]))
    if t is Aggregate:
        groups = {}
        for r in c.rows:
            groups.setdefault(tuple(ev(k, r) for k in n.keys), []).append(r)
        if not n.keys and not groups and planted.ACTIVE != "no row for no input":
            groups[()] = []
        return Result([k + tuple(aggregate(a, rows) for a in n.aggs) for k, rows in groups.items()])
    if t is Sort:
        rows = list(c.rows)
        for k, desc in reversed(n.keys):
            rows.sort(key=lambda r: sort_key(ev(k, r)), reverse=desc)
        return Result(rows, [tuple(ev(k, r) for k, _ in n.keys) for r in rows])
    if t is Limit:
        pre = (c.rows, c.keys, n.n) if c.pre is None else (c.pre[0], c.pre[1], min(n.n, c.pre[2]))
        return Result(c.rows[:n.n], c.keys and c.keys[:n.n], pre)
    if t is Distinct:
        if planted.ACTIVE == "distinct nulls differ":
            seen, out = set(), []
            for r in c.rows:
                if None in r or r not in seen:
                    out.append(r)
                seen.add(r)
            return Result(out)
        return Result(list(dict.fromkeys(c.rows)))
    raise TypeError(n)


def admits(res, cand):
    """Is the list `cand` an answer that the tree of `res` allows? Rows with equal sort keys may come in any
    order, and a Limit may keep any of the rows that tie at its border. With no Sort and no Limit: the same bag."""
    rows, keys, n = res.pre if res.pre else (res.rows, res.keys, len(res.rows))
    k = min(n, len(rows))
    if len(cand) != k:
        return False
    s = 0
    while s < len(rows) and s < k:
        e = s + 1
        if keys is None:
            e = len(rows)
        else:
            while e < len(rows) and keys[e] == keys[s]:
                e += 1
        have, want = Counter(cand[s:min(e, k)]), Counter(rows[s:e])
        if have != want if e <= k else any(c > want[r] for r, c in have.items()):
            return False
        s = e
    return True


def explain(res, cand):
    """A short text of how cand differs from what res allows."""
    return f"expected {res.rows[:6]}{' (order matters)' if res.keys is not None else ''}{' limit of ' + str(len(res.pre[0])) if res.pre else ''}, got {cand[:6]} ({len(res.rows)} and {len(cand)} rows)"

"""The planner's rewrite rules. Each rule is a CLAIM: on every database of the schema, every answer that the
rewritten tree allows is an answer that the original tree allows (and, where `exact`, the other way round too).

A rule is a function (node, schema) -> the trees it may put in place of that node; `applications` tries it at every
operator of a tree. A rule has side conditions (stated in its text and checked by its code), a test (ruletest.py:
wherever it matches on random queries, the rows before and after, in the evaluator and in SQLite), and a status:

    tested    random testing only
    proved    AnTT accepted a proof of the rule over a small model: lists for relations, any type for rows, a
              function for an expression (sqlport/antt/Rules.antt, the theorem named in `proof`). The step from the
              model to this code (that Filter here is `keep` there, and so on) is tested, not proved

Every rule starts as "tested". `read_proofs` raises a rule to "proved" only if (1) all of its claim is covered by
the theorems it names, (2) sqlport/antt/accepted.json, which antt/check.sh writes after a run of AnTT, says
`accepted` and lists every one of them, and (3) that record's SHA-256 is that of Rules.antt as it is now. A rule
with `partly` set names theorems for a part of its claim and stays "tested".

faults.py plants a wrong variant into some rules through planted.ACTIVE; ruletest.py must then fail.
"""
import hashlib
import json
import pathlib
from dataclasses import dataclass

from . import planted
from .algebra import (FALSE, TRUE, Agg, Aggregate, And, Bin, Cmp, Col, Distinct, Filter, In, IndexScan, IsNull, Join, Limit,
                      Lit, Neg, Not, Or, Project, Scan, Sort, children, conj, conjuncts, emap, parts, positions, remap, replace,
                      subst, used, width)
from .evaluate import Overflow, ev


# ---- what the side conditions need
def keys(n, sch):
    """Sets of column positions on which no two rows of n agree, NULL counted as equal to NULL. The empty set says:
    at most one row."""
    t = type(n)
    if t in (Scan, IndexScan):
        return sch.table(n.table).keys()
    if t in (Filter, Sort, Limit):
        return keys(n.child, sch)
    if t is Distinct:
        return keys(n.child, sch) + [frozenset(range(width(n, sch)))]
    if t is Project:
        out = []
        for k in keys(n.child, sch):
            where = {c: n.exprs.index(Col(c)) for c in k if Col(c) in n.exprs}
            if len(where) == len(k):
                out.append(frozenset(where.values()))
        return out
    if t is Aggregate:
        return [frozenset(range(len(n.keys)))]
    if t is Join:
        nl = width(n.left, sch)
        kl, kr = keys(n.left, sch), [frozenset(c + nl for c in k) for k in keys(n.right, sch)]
        out = [a | b for a in kl for b in kr]
        if one_match(n, sch):
            out += kl
        return out
    raise TypeError(n)


def one_match(n, sch):
    """Does every left row of the join meet at most one right row? Yes if the ON has, for each column of some key of
    the right side, a conjunct `that column = an expression of left columns only`."""
    nl = width(n.left, sch)
    bound = set()
    for c in conjuncts(n.on):
        if isinstance(c, Cmp) and c.op == "eq":
            for a, b in ((c.l, c.r), (c.r, c.l)):
                if isinstance(a, Col) and a.i >= nl and all(i < nl for i in used(b)):
                    bound.add(a.i - nl)
    return any(k <= bound for k in keys(n.right, sch))


def notnull(n, sch):
    """Column positions of n that are never NULL."""
    t = type(n)
    if t in (Scan, IndexScan):
        return {i for i, c in enumerate(sch.table(n.table).columns) if c.notnull}
    if t in (Filter, Sort, Limit, Distinct):
        return notnull(n.child, sch)
    if t is Project:
        below = notnull(n.child, sch)
        return {j for j, e in enumerate(n.exprs) if isinstance(e, Col) and e.i in below or isinstance(e, Lit) and e.v is not None}
    if t is Aggregate:
        below = notnull(n.child, sch)
        return {j for j, e in enumerate(n.keys) if isinstance(e, Col) and e.i in below} | \
               {len(n.keys) + j for j, a in enumerate(n.aggs) if a.fn == "count"}
    if t is Join:
        nl = width(n.left, sch)
        return notnull(n.left, sch) | ({i + nl for i in notnull(n.right, sch)} if n.kind == "inner" else set())
    raise TypeError(n)


def when_null(e, nulls):
    """What e is when the columns `nulls` are NULL, whatever the others are: "null", "false" (0), "true" (another
    integer), "nt" (NULL or 0: not true), or "any"."""
    t = type(e)
    if t is Lit:
        return "null" if e.v is None else "any" if type(e.v) is str else "true" if e.v else "false"
    if t is Col:
        return "null" if e.i in nulls else "any"
    vs = [when_null(p, nulls) for p in parts(e)]
    if t in (Bin, Neg, Cmp):
        return "null" if "null" in vs else "any"
    if t is And:
        if "false" in vs:
            return "false"
        if vs == ["true", "true"]:
            return "true"
        if "null" in vs and all(v in ("null", "true") for v in vs):
            return "null"
        return "nt" if "null" in vs or "nt" in vs else "any"
    if t is Or:
        if "true" in vs:
            return "true"
        if vs == ["false", "false"]:
            return "false"
        if all(v in ("null", "false") for v in vs):
            return "null"
        return "nt" if all(v in ("null", "false", "nt") for v in vs) else "any"
    if t is Not:
        return {"null": "null", "false": "true", "true": "false"}.get(vs[0], "any")
    if t is IsNull:
        return {"null": "true", "true": "false", "false": "false"}.get(vs[0], "any")
    if t is In:
        return "null" if vs[0] == "null" else "any"
    raise TypeError(e)


def fold(e):
    """Constant folding of one node whose parts are folded already."""
    ps = parts(e)
    if planted.ACTIVE == "a = a is true" and isinstance(e, Cmp) and e.op == "eq" and e.l == e.r:
        return TRUE
    if ps and all(isinstance(p, Lit) for p in ps):
        try:
            return Lit(ev(e, ()))
        except Overflow:
            return e                                  # SQLite gives a REAL there: outside the subset, left alone
    if isinstance(e, And) and FALSE in ps:
        return FALSE                                  # 0 AND x is 0, also for x NULL
    if isinstance(e, Or) and any(isinstance(p, Lit) and type(p.v) is int and p.v != 0 for p in ps):
        return TRUE                                   # 1 OR x is 1, also for x NULL
    return e


def map_exprs(n, fn):
    """fn on the expressions of a Filter, Project or Join; other operators are left alone (a constant must not
    become a GROUP BY or ORDER BY term: SQLite would read an integer there as a column number)."""
    if isinstance(n, Filter):
        return Filter(fn(n.pred), n.child)
    if isinstance(n, Project):
        return Project(tuple(fn(e) for e in n.exprs), n.child)
    if isinstance(n, Join):
        return Join(n.kind, n.left, n.right, fn(n.on))
    return n


def on_of(cs):
    return conj([c for c in cs if c != TRUE])


# ---- the rules
def filter_merge(n, sch):
    if isinstance(n, Filter) and isinstance(n.child, Filter):
        return [Filter(And(n.child.pred, n.pred), n.child.child)]


def filter_split(n, sch):
    if isinstance(n, Filter) and isinstance(n.pred, And):
        return [Filter(n.pred.r, Filter(n.pred.l, n.child))]


def filter_true(n, sch):
    if isinstance(n, Filter) and isinstance(n.pred, Lit) and type(n.pred.v) is int and n.pred.v != 0:
        return [n.child]


def filter_through_project(n, sch):
    if isinstance(n, Filter) and isinstance(n.child, Project):
        return [Project(n.child.exprs, Filter(subst(n.pred, n.child.exprs), n.child.child))]


def push_filter_join(n, sch):
    if not (isinstance(n, Filter) and isinstance(n.child, Join)):
        return None
    j, out = n.child, []
    nl, cols = width(j.left, sch), used(n.pred)
    if all(i < nl for i in cols):
        out.append(Join(j.kind, Filter(n.pred, j.left), j.right, j.on))
    if cols and all(i >= nl for i in cols) and (j.kind == "inner" or planted.ACTIVE == "push right filter through left join"):
        out.append(Join(j.kind, j.left, Filter(remap(n.pred, lambda i: i - nl), j.right), j.on))
    return out


def push_on_join(n, sch):
    if not isinstance(n, Join):
        return None
    nl, cs, out = width(n.left, sch), conjuncts(n.on), []
    for k, c in enumerate(cs):
        cols, rest = used(c), on_of(cs[:k] + cs[k + 1:])
        if cols and all(i >= nl for i in cols):
            out.append(Join(n.kind, n.left, Filter(remap(c, lambda i: i - nl), n.right), rest))
        if cols and all(i < nl for i in cols) and (n.kind == "inner" or planted.ACTIVE == "push left ON through left join"):
            out.append(Join(n.kind, Filter(c, n.left), n.right, rest))
    return out


def filter_into_join(n, sch):
    if isinstance(n, Filter) and isinstance(n.child, Join) and n.child.kind == "inner":
        j = n.child
        return [Join("inner", j.left, j.right, on_of(conjuncts(j.on) + [n.pred]))]


def left_to_inner(n, sch):
    if isinstance(n, Filter) and isinstance(n.child, Join) and n.child.kind == "left":
        j = n.child
        nl = width(j.left, sch)
        if when_null(n.pred, set(range(nl, nl + width(j.right, sch)))) in ("null", "false", "nt"):
            return [Filter(n.pred, Join("inner", j.left, j.right, j.on))]


def project_merge(n, sch):
    if isinstance(n, Project) and isinstance(n.child, Project):
        return [Project(tuple(subst(e, n.child.exprs) for e in n.exprs), n.child.child)]


def project_identity(n, sch):
    if isinstance(n, Project) and n.exprs == tuple(Col(i) for i in range(width(n.child, sch))):
        return [n.child]


def project_prune(n, sch):
    if not (isinstance(n, Project) and isinstance(n.child, Join)):
        return None
    j = n.child
    nl, nr = width(j.left, sch), width(j.right, sch)
    need = set(used(j.on))
    for e in n.exprs:
        need |= used(e)
    keep_l = sorted(i for i in need if i < nl) or [0]         # SQL has no row without columns
    keep_r = sorted(i - nl for i in need if i >= nl) or [0]
    if len(keep_l) == nl and len(keep_r) == nr:
        return None
    left = j.left if len(keep_l) == nl else Project(tuple(Col(i) for i in keep_l), j.left)
    right = j.right if len(keep_r) == nr else Project(tuple(Col(i) for i in keep_r), j.right)
    new = {i: k for k, i in enumerate(keep_l)} | {i + nl: k + len(keep_l) for k, i in enumerate(keep_r)}
    f = lambda i: new[i]
    return [Project(tuple(remap(e, f) for e in n.exprs), Join(j.kind, left, right, remap(j.on, f)))]


def join_commute(n, sch):
    if isinstance(n, Join) and n.kind == "inner":
        nl, nr = width(n.left, sch), width(n.right, sch)
        swapped = Join("inner", n.right, n.left, remap(n.on, lambda i: i + nr if i < nl else i - nl))
        return [Project(tuple(Col(nr + i) for i in range(nl)) + tuple(Col(i) for i in range(nr)), swapped)]


def join_assoc(n, sch):
    if not (isinstance(n, Join) and n.kind == "inner"):
        return None
    out = []
    low = n.left                                              # (A join B) join C  ->  A join (B join C)
    if isinstance(low, Join) and (low.kind == "inner" or planted.ACTIVE == "associate across a left join"):
        na = width(low.left, sch)
        inner = [c for c in conjuncts(n.on) if used(c) and all(i >= na for i in used(c))]
        outer = conjuncts(low.on) + [c for c in conjuncts(n.on) if c not in inner]
        out.append(Join(low.kind, low.left, Join("inner", low.right, n.right, on_of([remap(c, lambda i: i - na) for c in inner])),
                        on_of(outer)))
    low = n.right                                             # A join (B join C)  ->  (A join B) join C
    if isinstance(low, Join) and low.kind == "inner":
        na, nb = width(n.left, sch), width(low.left, sch)
        inner = [c for c in conjuncts(n.on) if used(c) and all(i < na + nb for i in used(c))]
        outer = [c for c in conjuncts(n.on) if c not in inner] + [remap(c, lambda i: i + na) for c in conjuncts(low.on)]
        out.append(Join("inner", Join("inner", n.left, low.left, on_of(inner)), low.right, on_of(outer)))
    return out


def const_fold(n, sch):
    new = map_exprs(n, lambda e: emap(e, fold))
    return [new] if new != n else None


def in_single(n, sch):
    one = lambda e: Cmp("eq", e.e, e.items[0]) if isinstance(e, In) and len(e.items) == 1 else e
    if planted.ACTIVE == "drop NULL from an IN list":
        one = lambda e: In(e.e, tuple(i for i in e.items if i != Lit(None))) \
            if isinstance(e, In) and Lit(None) in e.items and len(set(e.items)) > 1 else e
    new = map_exprs(n, lambda e: emap(e, one))
    return [new] if new != n else None


def distinct_key(n, sch):
    if isinstance(n, Distinct) and (keys(n.child, sch) or planted.ACTIVE == "DISTINCT removed without a key"):
        return [n.child]


def count_notnull(n, sch):
    if isinstance(n, Aggregate):
        nn = notnull(n.child, sch)
        ok = lambda a: a.fn == "count" and isinstance(a.arg, Col) and (a.arg.i in nn or planted.ACTIVE == "COUNT(col) as COUNT(*)")
        new = Aggregate(n.keys, tuple(Agg("count", None) if ok(a) else a for a in n.aggs), n.child)
        return [new] if new != n else None


FLIP = {"lt": "gt", "le": "ge", "gt": "lt", "ge": "le", "eq": "eq"}


def index_scan(n, sch):
    if not (isinstance(n, Filter) and isinstance(n.child, Scan)):
        return None
    t, cs, out = sch.table(n.child.table), conjuncts(n.pred), []
    tests = {}                                                 # column position -> [(op, value, conjunct number)]
    for k, c in enumerate(cs):
        if isinstance(c, Cmp) and c.op in FLIP:
            for a, b, op in ((c.l, c.r, c.op), (c.r, c.l, FLIP[c.op])):
                if isinstance(a, Col) and isinstance(b, Lit) and b.v is not None:
                    tests.setdefault(a.i, []).append((op, b.v, k))
    for ix in t.indexes:
        eq, taken, lo, hi = [], set(), None, None
        for name in ix.columns:
            found = [x for x in tests.get(t.pos(name), []) if x[0] == "eq"]
            if not found:
                for op, v, k in tests.get(t.pos(name), []):
                    if op in ("gt", "ge") and lo is None:
                        lo = (v, op == "ge" or planted.ACTIVE == "index range includes its bound")
                        taken.add(k)
                    if op in ("lt", "le") and hi is None:
                        hi = (v, op == "le" or planted.ACTIVE == "index range includes its bound")
                        taken.add(k)
                break
            eq.append(found[0][1])
            taken.add(found[0][2])
        if taken:
            scan = IndexScan(t.name, ix.name, tuple(eq), lo, hi)
            rest = [c for k, c in enumerate(cs) if k not in taken]
            out.append(Filter(conj(rest), scan) if rest else scan)
    return out


def limit_pushdown(n, sch):
    if not isinstance(n, Limit):
        return None
    c = n.child
    if isinstance(c, Project):
        return [Project(c.exprs, Limit(n.n, c.child))]
    if isinstance(c, Limit):
        return [Limit(min(n.n, c.n), c.child)]
    if isinstance(c, Filter) and planted.ACTIVE == "LIMIT pushed below a filter":
        return [Filter(c.pred, Limit(n.n, c.child))]


def limit_left_join(n, sch):
    if not isinstance(n, Limit):
        return None
    c = n.child
    if isinstance(c, Join) and c.kind == "left" and one_match(c, sch):
        return [Join("left", Limit(n.n, c.left), c.right, c.on)]
    if isinstance(c, Sort) and isinstance(c.child, Join) and c.child.kind == "left" and one_match(c.child, sch):
        j = c.child
        nl = width(j.left, sch)
        if all(i < nl for k, _ in c.keys for i in used(k)):
            return [Sort(c.keys, Join("left", Limit(n.n, Sort(c.keys, j.left)), j.right, j.on))]
    return None


@dataclass
class Rule:
    name: str
    fn: object
    claim: str
    conditions: str
    exact: bool = True       # False: the rewritten tree allows FEWER answers (a LIMIT that picks its rows earlier)
    status: str = "tested"
    proof: str = ""          # the theorems of sqlport/antt/src/Rules.antt that model the rule, if any
    partly: str = ""         # if not empty: the part of the claim that the theorems do NOT cover


RULES = {r.name: r for r in [
    Rule("filter_merge", filter_merge, "Filter(p, Filter(q, X)) = Filter(q AND p, X)", "none", proof="where-where"),
    Rule("filter_split", filter_split, "Filter(a AND b, X) = Filter(b, Filter(a, X))", "none", proof="where-where"),
    Rule("filter_true", filter_true, "Filter(c, X) = X", "c is an integer literal other than 0", proof="keep-all"),
    Rule("filter_through_project", filter_through_project, "Filter(p, Project(es, X)) = Project(es, Filter(p[es], X))",
         "none (p[es]: p with each column replaced by its expression; expressions have no effects)", proof="keep-map"),
    Rule("push_filter_join", push_filter_join,
         "Filter(p, Join(L, R, on)) = Join(Filter(p, L), R, on), or = Join(L, Filter(p, R), on)",
         "into L: p reads only L's columns, inner or left join. Into R: p reads only R's columns (at least one), and "
         "the join is INNER", proof="keep-join-left, keep-join-right, keep-left_join-left"),
    Rule("push_on_join", push_on_join, "Join(L, R, c AND rest) = Join(L, Filter(c, R), rest), or = Join(Filter(c, L), R, rest)",
         "c is a conjunct of the ON that reads at least one column. Into R: c reads only R's columns, inner or LEFT "
         "join. Into L: c reads only L's columns, and the join is INNER"),
    Rule("filter_into_join", filter_into_join, "Filter(p, Join(inner, L, R, on)) = Join(inner, L, R, on AND p)", "the join is INNER"),
    Rule("left_to_inner", left_to_inner, "Filter(p, Join(left, L, R, on)) = Filter(p, Join(inner, L, R, on))",
         "p is not true when all of R's columns are NULL (found by `when_null`, a sound approximation)"),
    Rule("project_merge", project_merge, "Project(es, Project(fs, X)) = Project(es[fs], X)", "none", proof="map-map"),
    Rule("project_identity", project_identity, "Project(#0, .., #n-1, X) = X", "the list is exactly X's columns in order", proof="map-id"),
    Rule("project_prune", project_prune, "Project(es, Join(L, R, on)) = Project(es', Join(Project(used, L), Project(used, R), on'))",
         "the columns kept on each side are those that es or on read (the first column if none: SQL has no empty row); "
         "applies when a side loses a column"),
    Rule("join_commute", join_commute, "Join(inner, L, R, on) = Project(L's columns then R's, Join(inner, R, L, on'))", "the join is INNER"),
    Rule("join_assoc", join_assoc, "Join(inner, Join(inner, A, B, p), C, q) = Join(inner, A, Join(inner, B, C, q1), p AND q2), and back",
         "BOTH joins are INNER. q1: the conjuncts that read only B and C (at least one column), q2: the others"),
    Rule("const_fold", const_fold, "an operator on literals = its value; 0 AND x = 0; c OR x = 1 for an integer literal c other than 0",
         "in Filter, Project and ON only (not in ORDER BY or GROUP BY terms); not folded when the value leaves 64 bits",
         proof="and3-false, or3-true", partly="the value of an operator on literals (computed by the evaluator itself)"),
    Rule("in_single", in_single, "a IN (x) = (a = x)", "the list has one item", proof="in3-single"),
    Rule("distinct_key", distinct_key, "Distinct(X) = X",
         "X has a key (`keys`): from a PRIMARY KEY or UNIQUE index whose columns are all NOT NULL, kept through "
         "Filter, Sort, Limit, Project (if its columns survive), Join (both sides' keys; one side's if `one_match`), GROUP BY"),
    Rule("count_notnull", count_notnull, "COUNT(c) = COUNT(*)", "c is a column that is never NULL in the input (`notnull`)"),
    Rule("index_scan", index_scan, "Filter(p, Scan(t)) = Filter(rest, IndexScan(t, index, eq, lo, hi))",
         "p's conjuncts hold `column = literal` for a prefix of the index's columns and/or < <= > >= against literals "
         "for the next column; no literal is NULL; those conjuncts leave p, the rest stay in a Filter"),
    Rule("limit_pushdown", limit_pushdown,
         "Limit(n, Project(es, X)) = Project(es, Limit(n, X)); Limit(n, Limit(m, X)) = Limit(min(n, m), X)",
         "none. Never through a Filter, DISTINCT or GROUP BY", proof="take-map, take-take"),
    Rule("limit_left_join", limit_left_join,
         "Limit(n, Join(left, L, R, on)) -> Join(left, Limit(n, L), R, on); "
         "Limit(n, Sort(k, Join(left, L, R, on))) -> Sort(k, Join(left, Limit(n, Sort(k, L)), R, on))",
         "it is a LEFT join, every left row meets at most one right row (`one_match`: the ON equates a whole key of R "
         "with expressions of L), and for the sorted form the sort keys read only L's columns. Never an inner join",
         exact=False),
]}


def read_proofs(folder=None):
    """Raise the status of the rules that AnTT's recorded run covers. Returns a line that says what was found."""
    folder = pathlib.Path(folder or pathlib.Path(__file__).parent / "antt")
    for r in RULES.values():
        r.status = "tested"
    try:
        rec = json.loads((folder / "accepted.json").read_text())
        now = hashlib.sha256((folder / "src" / "Rules.antt").read_bytes()).hexdigest()
    except (OSError, ValueError):
        return "no record of an AnTT run: every rule is `tested`"
    if rec.get("verdict") != "accepted" or rec.get("sha256") != now:
        return "the record of AnTT's run is not `accepted` for Rules.antt as it is now: every rule is `tested`"
    for r in RULES.values():
        names = [n.strip() for n in r.proof.split(",") if n.strip()]
        if names and not r.partly and all(n in rec["theorems"] for n in names):
            r.status = "proved"
    return f"AnTT ({rec.get('checker', '?')}) accepted {len(rec['theorems'])} theorems of Rules.antt"


PROOFS = read_proofs()


def applications(tree, sch, rules=None):
    """Every (rule name, path, number of the alternative, rewritten tree)."""
    for path, n in positions(tree):
        for r in (rules or RULES.values()):
            for k, new in enumerate(r.fn(n, sch) or ()):
                yield r.name, path, k, replace(tree, path, new)


def apply(tree, sch, step):
    """One step (rule name, path, alternative) on a tree, or None if the rule does not apply there (any more)."""
    name, path, k = step
    n = tree
    for i in path:
        cs = children(n)
        if i >= len(cs):
            return None
        n = cs[i]
    got = RULES[name].fn(n, sch) if name in RULES else None
    return replace(tree, tuple(path), got[k]) if got and k < len(got) else None

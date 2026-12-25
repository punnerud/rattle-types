"""The relational tree of sqlport: a schema record, scalar expressions with SQLite's three-valued logic, and eight
relational operators (nine with the index scan that only the planner writes). It stands BESIDE `shared/tree.py`, not
on it: that tree is statements and expressions of an imperative function, with Python-shaped meanings (a `Cmp`
chain, a `Logic` that returns an operand), and DESIGN.md section 2 asks that every choice that differs has a name of
its own. `=` under NULL and a bag of rows are such choices, so no class is shared. The serialisation and the hash
follow `shared/hashing.py` (a format tag, then one text of the tree, SHA-256).

Columns are positions, never names: `Col(i)` is the i-th column of the operator's input (for a join: the left
columns, then the right ones). Table aliases and output names therefore do not exist in the tree.
"""
import hashlib
from dataclasses import dataclass, fields

from . import planted

FORMAT = "rattle-types/sqlport/rel-1"
DIALECT = "sqlite"
MAX, MIN = 2 ** 63 - 1, -2 ** 63


class Refused(Exception):
    """The query is outside the subset. `what` is the short name of the reason, the same for every query refused
    for it; `detail` says where."""

    def __init__(self, what, detail=""):
        self.what, self.detail = what, detail
        super().__init__(f"{what}: {detail}" if detail else what)


# ---- the schema
@dataclass(frozen=True)
class Column:
    name: str
    type: str            # int: declared INTEGER; text: declared TEXT. Nothing else
    notnull: bool


@dataclass(frozen=True)
class Index:
    name: str
    columns: tuple       # column names, in order
    unique: bool


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple
    pk: tuple            # column names, or ()
    indexes: tuple

    def pos(self, name):
        return [c.name for c in self.columns].index(name)

    def index(self, name):
        return next(i for i in self.indexes if i.name == name)

    def keys(self):
        """Sets of column positions that no two rows share and that are never NULL. A PRIMARY KEY counts only if
        its columns are NOT NULL: SQLite lets a primary key that is no rowid hold NULLs, any number of them."""
        out = []
        for cols in [self.pk] + [i.columns for i in self.indexes if i.unique]:
            if cols and (all(self.columns[self.pos(c)].notnull for c in cols)
                         or planted.ACTIVE == "a key that may be NULL counts as a key"):
                out.append(frozenset(self.pos(c) for c in cols))
        return out


def table(name, columns, pk=(), indexes=()):
    """A Table, normalised: names in lower case, and the one column of an INTEGER PRIMARY KEY marked NOT NULL (it is
    the rowid: SQLite never stores a NULL there)."""
    cols = [Column(c.name.lower(), c.type, c.notnull) for c in columns]
    pk = tuple(p.lower() for p in pk)
    for c in cols:
        if c.type not in ("int", "text"):
            raise Refused("column type", f"{name}.{c.name}: only INTEGER and TEXT")
    if len(pk) == 1:
        cols = [Column(c.name, c.type, True) if c.name == pk[0] and c.type == "int" else c for c in cols]
    return Table(name.lower(), tuple(cols), pk,
                 tuple(sorted((Index(i.name.lower(), tuple(c.lower() for c in i.columns), i.unique) for i in indexes),
                              key=lambda i: i.name)))


@dataclass(frozen=True)
class Schema:
    tables: tuple        # sorted by name

    def table(self, name):
        for t in self.tables:
            if t.name == name:
                return t
        raise Refused("unknown table", name)


def schema(tables):
    return Schema(tuple(sorted(tables, key=lambda t: t.name)))


# ---- scalar expressions. Every value is an integer, a text or NULL; a truth value is the integer 1 or 0
@dataclass(frozen=True)
class Lit:
    v: object            # int, str or None


@dataclass(frozen=True)
class Col:
    i: int


@dataclass(frozen=True)
class Bin:               # add sub mul div mod: integers; div truncates, div and mod by zero give NULL
    op: str
    l: object
    r: object


@dataclass(frozen=True)
class Neg:
    e: object


@dataclass(frozen=True)
class Cmp:               # eq ne lt le gt ge; NULL if a side is NULL
    op: str
    l: object
    r: object


@dataclass(frozen=True)
class And:
    l: object
    r: object


@dataclass(frozen=True)
class Or:
    l: object
    r: object


@dataclass(frozen=True)
class Not:
    e: object


@dataclass(frozen=True)
class IsNull:
    e: object


@dataclass(frozen=True)
class In:
    e: object
    items: tuple         # not empty


@dataclass(frozen=True)
class Agg:               # only inside Aggregate.aggs. count with arg None is COUNT(*)
    fn: str              # count sum min max
    arg: object


# ---- relational operators. The value of each is a list of rows; the order means something only as evaluate.py says
@dataclass(frozen=True)
class Scan:
    table: str


@dataclass(frozen=True)
class IndexScan:         # the rows of `table` whose first index columns equal `eq`, and whose next index column lies
    table: str           # within lo and hi: each None or (value, inclusive). No value is NULL. Written by rules only
    index: str
    eq: tuple
    lo: object
    hi: object


@dataclass(frozen=True)
class Filter:            # the rows where pred is true: not 0 and not NULL
    pred: object
    child: object


@dataclass(frozen=True)
class Project:
    exprs: tuple
    child: object


@dataclass(frozen=True)
class Join:              # inner or left. Columns: left's, then right's
    kind: str
    left: object
    right: object
    on: object


@dataclass(frozen=True)
class Aggregate:         # columns: the keys, then the aggregates. No keys: exactly one row, also for no input
    keys: tuple
    aggs: tuple
    child: object


@dataclass(frozen=True)
class Sort:              # keys: (expression, descending). NULL is the smallest value
    keys: tuple
    child: object


@dataclass(frozen=True)
class Limit:
    n: int
    child: object


@dataclass(frozen=True)
class Distinct:          # NULL equals NULL here
    child: object


EXPRS = (Lit, Col, Bin, Neg, Cmp, And, Or, Not, IsNull, In)
RELS = (Scan, IndexScan, Filter, Project, Join, Aggregate, Sort, Limit, Distinct)
TRUE, FALSE, NULL = Lit(1), Lit(0), Lit(None)


# ---- text and hash
def text(x, out=None):
    top = out is None
    out = [] if top else out
    if isinstance(x, EXPRS + RELS + (Agg, Column, Index, Table, Schema)):
        out.append(type(x).__name__ + "(")
        for f in fields(x):
            text(getattr(x, f.name), out)
            out.append(",")
        out.append(")")
    elif isinstance(x, tuple):
        out.append("[")
        for y in x:
            text(y, out)
            out.append(",")
        out.append("]")
    elif x is None or type(x) in (int, str, bool):
        out.append(f"{type(x).__name__}:{x!r}")
    else:
        raise TypeError(f"not part of a tree: {x!r}")
    return "".join(out) if top else out


def _h(tag, s):
    return hashlib.sha256(f"{FORMAT}/{DIALECT}/{tag}\0{s}".encode("utf-8", "surrogatepass")).hexdigest()


def tree_hash(node):
    return _h("tree", text(node))


def schema_hash(sch):
    return _h("schema", text(sch))


def key(sch, node):
    """What a stored plan or validation is looked up by: the schema and the tree, both exact."""
    return _h("key", schema_hash(sch) + "\0" + tree_hash(node))


# ---- walking expressions
def parts(e):
    """The sub-expressions of an expression."""
    if isinstance(e, (Bin, Cmp, And, Or)):
        return (e.l, e.r)
    if isinstance(e, (Neg, Not, IsNull)):
        return (e.e,)
    if isinstance(e, In):
        return (e.e,) + e.items
    return ()


def rebuild(e, ps):
    if isinstance(e, (Bin, Cmp)):
        return type(e)(e.op, ps[0], ps[1])
    if isinstance(e, (And, Or)):
        return type(e)(ps[0], ps[1])
    if isinstance(e, (Neg, Not, IsNull)):
        return type(e)(ps[0])
    if isinstance(e, In):
        return In(ps[0], tuple(ps[1:]))
    return e


def emap(e, fn):
    """fn on every sub-expression, innermost first."""
    return fn(rebuild(e, [emap(p, fn) for p in parts(e)]))


def used(e):
    """The column positions that an expression reads."""
    if isinstance(e, Col):
        return {e.i}
    out = set()
    for p in parts(e):
        out |= used(p)
    return out


def remap(e, f):
    return emap(e, lambda x: Col(f(x.i)) if isinstance(x, Col) else x)


def subst(e, exprs):
    return emap(e, lambda x: exprs[x.i] if isinstance(x, Col) else x)


def conjuncts(e):
    return conjuncts(e.l) + conjuncts(e.r) if isinstance(e, And) else [e]


def conj(es):
    """Left-nested AND of a list, as the parser nests `a AND b AND c`; TRUE for none."""
    if not es:
        return TRUE
    out = es[0]
    for e in es[1:]:
        out = And(out, e)
    return out


# ---- types: int, text, or null (the literal NULL, which fits either)
def fits(a, b):
    return a == b or "null" in (a, b)


def etype(e, cols):
    """The type of an expression over input columns of the types `cols`, or Refused. This is where the subset keeps
    SQLite's type affinity out: both sides of a comparison have the same storage class, arithmetic and truth
    values are integers, so no value is ever converted."""
    if isinstance(e, Lit):
        return "null" if e.v is None else "int" if type(e.v) is int else "text"
    if isinstance(e, Col):
        return cols[e.i]
    ts = [etype(p, cols) for p in parts(e)]
    if isinstance(e, (Bin, Neg, And, Or, Not)):
        if "text" in ts:
            raise Refused("text as a number", "arithmetic or a truth value of a text (SQLite would convert it)")
        return "int"
    if isinstance(e, (Cmp, In)):
        if any(not fits(ts[0], t) for t in ts[1:]):
            raise Refused("affinity", "a comparison of an integer with a text (SQLite would convert one side)")
        return "int"
    if isinstance(e, IsNull):
        return "int"
    raise TypeError(e)


def children(n):
    if isinstance(n, Join):
        return (n.left, n.right)
    return () if isinstance(n, (Scan, IndexScan)) else (n.child,)


def with_children(n, cs):
    if isinstance(n, Join):
        return Join(n.kind, cs[0], cs[1], n.on)
    if isinstance(n, Filter):
        return Filter(n.pred, cs[0])
    if isinstance(n, Project):
        return Project(n.exprs, cs[0])
    if isinstance(n, Aggregate):
        return Aggregate(n.keys, n.aggs, cs[0])
    if isinstance(n, Sort):
        return Sort(n.keys, cs[0])
    if isinstance(n, Limit):
        return Limit(n.n, cs[0])
    if isinstance(n, Distinct):
        return Distinct(cs[0])
    return n


def cols(n, sch):
    """The column types of an operator's rows. Checks every expression on the way."""
    if isinstance(n, (Scan, IndexScan)):
        return tuple(c.type for c in sch.table(n.table).columns)
    cs = [cols(c, sch) for c in children(n)]
    if isinstance(n, Filter):
        truth(n.pred, cs[0])
        return cs[0]
    if isinstance(n, Project):
        return tuple(etype(e, cs[0]) for e in n.exprs)
    if isinstance(n, Join):
        both = cs[0] + cs[1]
        truth(n.on, both)
        return both
    if isinstance(n, Aggregate):
        out = [etype(k, cs[0]) for k in n.keys]
        for a in n.aggs:
            t = "int" if a.arg is None else etype(a.arg, cs[0])
            if a.fn == "sum" and t == "text":
                raise Refused("text as a number", "SUM of a text")
            out.append(t if a.fn in ("min", "max") else "int")
        return tuple(out)
    if isinstance(n, Sort):
        for k, _ in n.keys:
            etype(k, cs[0])
    return cs[0]


def truth(e, cs):
    if etype(e, cs) == "text":
        raise Refused("text as a number", "a text where a truth value is expected")


def width(n, sch):
    if isinstance(n, (Scan, IndexScan)):
        return len(sch.table(n.table).columns)
    if isinstance(n, Project):
        return len(n.exprs)
    if isinstance(n, Join):
        return width(n.left, sch) + width(n.right, sch)
    if isinstance(n, Aggregate):
        return len(n.keys) + len(n.aggs)
    return width(n.child, sch)


# ---- walking trees
def positions(n, path=()):
    """(path, node) of every operator; a path is the child numbers from the root."""
    yield path, n
    for i, c in enumerate(children(n)):
        yield from positions(c, path + (i,))


def at(n, path):
    for i in path:
        n = children(n)[i]
    return n


def replace(n, path, new):
    if not path:
        return new
    cs = list(children(n))
    cs[path[0]] = replace(cs[path[0]], path[1:], new)
    return with_children(n, cs)


def show(n, depth=0):
    """A tree as indented text, for people."""
    pad = "  " * depth
    if isinstance(n, RELS):
        own = ", ".join(show(getattr(n, f.name)) for f in fields(n) if not isinstance(getattr(n, f.name), RELS))
        return f"{pad}{type(n).__name__}({own})" + "".join("\n" + show(c, depth + 1) for c in children(n))
    if isinstance(n, tuple):
        return "[" + ", ".join(show(x) for x in n) + "]"
    if isinstance(n, Lit):
        return "NULL" if n.v is None else repr(n.v)
    if isinstance(n, Col):
        return f"#{n.i}"
    if isinstance(n, Agg):
        return f"{n.fn}({'*' if n.arg is None else show(n.arg)})"
    if isinstance(n, EXPRS):
        op = getattr(n, "op", type(n).__name__.lower())
        return f"{op}(" + ", ".join(show(p) for p in parts(n)) + ")"
    return repr(n)

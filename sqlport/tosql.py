"""A tree back to SQLite SQL, so that SQLite can run any tree, also one that a rewrite rule made and that no query
text ever had. Operators are packed into one SELECT while SQLite's clause order allows it and become a subquery in
FROM otherwise. An IndexScan is printed with INDEXED BY, which makes SQLite fail if the index cannot serve the
condition. Also the schema as CREATE statements.

Only the order of the outermost operators (Sort under Project and Limit) reaches the answer, as in evaluate.py; when
such a chain must be wrapped, the sort keys travel as extra columns k0, k1.. so that the outer SELECT can order by them.
"""
import re

from .algebra import (Aggregate, And, Bin, Cmp, Col, Distinct, Filter, In, IndexScan, IsNull, Join, Limit, Lit,
                      Neg, Not, Or, Project, Refused, Scan, Sort, used)

OPS = {"add": "+", "sub": "-", "mul": "*", "div": "/", "mod": "%", "eq": "=", "ne": "<>", "lt": "<", "le": "<=",
       "gt": ">", "ge": ">="}
CONSTANT = re.compile(r"\(?-?\d+\)?$|NULL$|'")


def lit(v):
    if v is None:
        return "NULL"
    if type(v) is int:
        return str(v) if v >= 0 else f"({v})"       # -9223372036854775808 is an integer literal to SQLite
    return "'" + v.replace("'", "''") + "'"


def expr(e, names):
    """Fully parenthesised, so that no precedence is relied on."""
    t = type(e)
    if t is Lit:
        return lit(e.v)
    if t is Col:
        return names[e.i]
    if t in (Bin, Cmp):
        return f"({expr(e.l, names)} {OPS[e.op]} {expr(e.r, names)})"
    if t is And:
        return f"({expr(e.l, names)} AND {expr(e.r, names)})"
    if t is Or:
        return f"({expr(e.l, names)} OR {expr(e.r, names)})"
    if t is Not:
        return f"(NOT {expr(e.e, names)})"
    if t is Neg:
        return f"(- {expr(e.e, names)})"
    if t is IsNull:
        return f"({expr(e.e, names)} IS NULL)"
    if t is In:
        return f"({expr(e.e, names)} IN ({', '.join(expr(i, names) for i in e.items)}))"
    raise TypeError(e)


class Block:
    """One SELECT being built: FROM src, WHERE, GROUP BY, the output columns, DISTINCT, ORDER BY, LIMIT."""

    def __init__(self, src, cols, single=False):
        self.src, self.cols, self.single = src, cols, single
        self.where, self.group, self.isagg = [], None, [False] * len(cols)
        self.distinct, self.order, self.limit = False, [], None

    def plain(self):
        return self.group is None and not self.distinct and self.limit is None

    def pure(self):
        return self.plain() and not self.where and not self.order

    def render(self, keys=False):
        cols = [f"{c} AS c{i}" for i, c in enumerate(self.cols)]
        if keys:
            cols += [f"{k} AS k{i}" for i, (k, _) in enumerate(self.order)]
        s = f"SELECT {'DISTINCT ' if self.distinct else ''}{', '.join(cols)} FROM {self.src}"
        if self.where:
            s += " WHERE " + " AND ".join(self.where)
        if self.group:
            s += " GROUP BY " + ", ".join(self.group)
        if self.order and (not keys or self.limit is not None):
            s += " ORDER BY " + ", ".join(k + (" DESC" if d else "") for k, d in self.order)
        if self.limit is not None:
            s += f" LIMIT {self.limit}"
        return s


class Printer:
    def __init__(self, sch):
        self.sch, self.n = sch, 0

    def fresh(self):
        self.n += 1
        return f"t{self.n}"

    def wrap(self, b):
        """The block as a subquery; its order goes on as the order of the new block."""
        a = self.fresh()
        out = Block(f"({b.render(keys=True)}) AS {a}", [f"{a}.c{i}" for i in range(len(b.cols))])
        out.order = [(f"{a}.k{i}", d) for i, (_, d) in enumerate(b.order)]
        return out

    def table(self, name, extra=""):
        a = self.fresh()
        return Block(f'"{name}" AS {a}{extra}', [f'{a}."{c.name}"' for c in self.sch.table(name).columns], single=True)

    def block(self, n):
        t = type(n)
        if t is Scan:
            return self.table(n.table)
        if t is IndexScan:
            tab = self.sch.table(n.table)
            b = self.table(n.table, f' INDEXED BY "{n.index}"')
            cs = [b.cols[tab.pos(c)] for c in tab.index(n.index).columns]
            b.where = [f"{c} = {lit(v)}" for c, v in zip(cs, n.eq)]
            if n.lo is not None:
                b.where.append(f"{cs[len(n.eq)]} {'>=' if n.lo[1] else '>'} {lit(n.lo[0])}")
            if n.hi is not None:
                b.where.append(f"{cs[len(n.eq)]} {'<=' if n.hi[1] else '<'} {lit(n.hi[0])}")
            return b
        if t is Join:
            l, r = self.block(n.left), self.block(n.right)
            if not l.pure():
                l = self.wrap(l)
                l.order = []
            if not (r.pure() and r.single):
                r = self.wrap(r)
            cols = l.cols + r.cols
            b = Block(f"{l.src} {'LEFT JOIN' if n.kind == 'left' else 'JOIN'} {r.src} ON {expr(n.on, cols)}", cols)
            return b
        b = self.block(n.child)
        if t is Filter:
            if not b.plain():
                b = self.wrap(b)
            b.where.append(expr(n.pred, b.cols))
        elif t is Project:
            lost = b.group == [] and not any(b.isagg[i] for e in n.exprs for i in used(e))
            if b.distinct or lost:
                b = self.wrap(b)
            b.isagg = [any(b.isagg[i] for i in used(e)) for e in n.exprs]
            b.cols = [expr(e, b.cols) for e in n.exprs]
        elif t is Aggregate:
            if not b.plain() or any(CONSTANT.match(b.cols[i]) for k in n.keys for i in used(k)):
                b = self.wrap(b)
            b.order = []
            for k in n.keys:
                if not used(k):
                    raise Refused("ordering", "a constant GROUP BY term cannot be printed")
            b.group = [expr(k, b.cols) for k in n.keys]
            aggs = ["COUNT(*)" if a.arg is None else f"{a.fn.upper()}({expr(a.arg, b.cols)})" for a in n.aggs]
            b.cols, b.isagg = b.group + aggs, [False] * len(b.group) + [True] * len(aggs)
        elif t is Sort:
            if b.limit is not None or any(CONSTANT.match(b.cols[i]) for k, _ in n.keys for i in used(k)):
                b = self.wrap(b)
            for k, _ in n.keys:
                if not used(k):
                    raise Refused("ordering", "a constant ORDER BY term cannot be printed")
            b.order = [(expr(k, b.cols), d) for k, d in n.keys]
        elif t is Limit:
            if b.limit is not None:
                b = self.wrap(b)
            b.limit = n.n
        elif t is Distinct:
            if b.limit is not None:
                b = self.wrap(b)
            b.order, b.distinct = [], True
        else:
            raise TypeError(n)
        return b


def sql(n, sch):
    return Printer(sch).block(n).render()


def ddl(sch):
    """The CREATE statements of a schema."""
    out = []
    for t in sch.tables:
        cols = [f'"{c.name}" {"INTEGER" if c.type == "int" else "TEXT"}{" NOT NULL" if c.notnull else ""}' for c in t.columns]
        if t.pk:
            cols.append("PRIMARY KEY (" + ", ".join(f'"{c}"' for c in t.pk) + ")")
        out.append(f'CREATE TABLE "{t.name}" ({", ".join(cols)})')
        for i in t.indexes:
            out.append(f'CREATE {"UNIQUE " if i.unique else ""}INDEX "{i.name}" ON "{t.name}" ('
                       + ", ".join(f'"{c}"' for c in i.columns) + ")")
    return out

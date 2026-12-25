"""Random schemas, random data with NULLs and duplicates, and random queries as SQL text, for the harnesses.
Everything comes from one `random.Random`, so a seed names a case."""
from .algebra import Column, Index, schema, table

TEXTS = ["", "a", "A", "b", "ab", "a b", "10", "9", "é", "o'k"]
BIG = [2 ** 62, -2 ** 62, 2 ** 63 - 1, -2 ** 63, 3037000500]


def keys_of(t):
    """A table's keys as they really are, also while faults.py plants a fault into Table.keys: the generator must
    write the same queries with and without the fault."""
    from . import planted
    was, planted.ACTIVE = planted.ACTIVE, None
    try:
        return t.keys()
    finally:
        planted.ACTIVE = was


class Gen:
    def __init__(self, r, big=0.01, spelling=None):
        """r decides the query; `spelling` (another Random) decides only how it is written: alias names, optional
        keywords, the two spellings of = and <>, doubled parentheses, case and white space. Two generators with the
        same r and different spellings write the same query twice."""
        self.r, self.big, self.sp = r, big, spelling or __import__("random").Random(r.random())
        self.ap, self.op = "x", "y"

    def hascol(self, s):
        return any(f"{self.ap}{i}." in s for i in range(4))

    # ---- schema and data
    def schema(self):
        r, tables = self.r, []
        for ti in range(r.randint(1, 4)):
            name = f"t{ti}"
            cols = [Column(f"{'abcdef'[ci]}{ti if r.random() < 0.5 else ''}", r.choice(["int", "int", "text"]), r.random() < 0.35)
                    for ci in range(r.randint(1, 5))]
            names = [c.name for c in cols]
            pk = ()
            if r.random() < 0.6:
                pk = tuple(r.sample(names, min(len(names), r.choice([1, 1, 1, 2]))))
                if r.random() < 0.6:            # most keys are declared NOT NULL; the others may hold NULLs
                    cols = [Column(c.name, c.type, True) if c.name in pk else c for c in cols]
            indexes = [Index(f"i{ti}_{k}", tuple(r.sample(names, min(len(names), r.choice([1, 1, 2])))), r.random() < 0.3)
                       for k in range(r.choice([0, 1, 1, 2]))]
            tables.append(table(name, cols, pk, indexes))
        return schema(tables)

    def value(self, typ, nullable=True):
        r = self.r
        if nullable and r.random() < 0.2:
            return None
        if typ == "text":
            return r.choice(TEXTS)
        return r.choice(BIG) if r.random() < self.big else r.randint(-2, 4)

    def data(self, sch):
        """{table: rows}, obeying NOT NULL and the unique sets (where SQLite does: NULLs never clash, except in the
        rowid, which is never NULL)."""
        db = {}
        for t in sch.tables:
            uniques = [[t.pos(c) for c in cols] for cols in [t.pk] + [i.columns for i in t.indexes if i.unique] if cols]
            seen, rows = [set() for _ in uniques], []
            for _ in range(self.r.choice([0, 1, 3, 5, 8, 12, 16, 20, 6, 10])):
                row = tuple(self.value(c.type, not c.notnull) for c in t.columns)
                if self.r.random() < 0.25 and rows:
                    row = self.r.choice(rows)           # a duplicate row, if the keys let it in
                ks = [tuple(row[p] for p in u) for u in uniques]
                if any(None not in k and k in s for k, s in zip(ks, seen)):
                    continue
                for k, s in zip(ks, seen):
                    s.add(k)
                rows.append(row)
            db[t.name] = rows
        return db

    # ---- queries
    def query(self, sch):
        """One SELECT of the subset as text. Every sub-expression is parenthesised (precedence has its own check)."""
        r, sp = self.r, self.sp
        self.ap, self.op = sp.choice(["x", "q_", "T", "x"]), sp.choice(["y", "out", "y"])
        if r.random() < 0.06:
            got = self.limited_left_join(sch)
            if got:
                return got
        tabs = [r.choice(sch.tables) for _ in range(r.choice([1, 1, 1, 2, 2, 3]))]
        scope, sql_from = [], ""
        for i, t in enumerate(tabs):
            alias = f"{self.ap}{i}"
            new = [(f"{alias}.{c.name}", c.type) for c in t.columns]
            ref = f"{t.name} {sp.choice(['AS ', ''])}{alias}"
            if i == 0:
                sql_from = ref
            else:
                base = r.choice([",", "JOIN", "JOIN", "LEFT JOIN", "LEFT JOIN"])
                kind = sp.choice({",": [",", "CROSS JOIN", "JOIN", "INNER JOIN"], "JOIN": ["JOIN", "INNER JOIN"],
                                  "LEFT JOIN": ["LEFT JOIN", "LEFT OUTER JOIN"]}[base])
                if base == "," or r.random() < 0.05:
                    sql_from += f"{' ' if kind != ',' else ''}{kind} {ref}"
                else:
                    sql_from += f" {kind} {ref} ON {self.on(scope, new, t)}"
            scope += new
        self.scope = scope
        c = r.random()
        where = f" WHERE {self.pred(2)}" if c < 0.45 else "" if c < 0.7 else \
            " WHERE " + " AND ".join(self.simple() for _ in range(r.choice([1, 1, 2, 3])))
        distinct = r.random() < 0.2
        grouped = r.random() < 0.3
        outs = []                                    # (text, alias or None)
        group = ""
        if grouped:
            keys = [self.any_expr(1) for _ in range(r.choice([0, 1, 1, 2]))]
            keys = [k for k in keys if self.hascol(k)]          # no constant GROUP BY term
            if keys:
                group = " GROUP BY " + ", ".join(keys)
            for _ in range(r.randint(1, 4)):
                c = r.random()
                if keys and c < 0.4:
                    outs.append(r.choice(keys))
                elif c < 0.85 or not keys:
                    outs.append(self.agg())
                else:
                    outs.append(f"({self.agg(True)} {r.choice('+-*')} {r.choice([self.agg(True), '2'])})")
        elif r.random() < 0.15:
            outs = [r.choice(["*", f"{self.ap}0.*"])]
        else:
            outs = [self.any_expr(2) for _ in range(r.randint(1, 4))]
        items, aliases = [], []
        for k, o in enumerate(outs):
            if "*" != o[-1:] and r.random() < 0.3:
                aliases.append(f"{self.op}{k}")
                items.append(f"{o} {sp.choice(['AS ', ''])}{self.op}{k}")
            else:
                aliases.append(None)
                items.append(o)
        order = ""
        if r.random() < 0.5:
            pool = [a or o for a, o in zip(aliases, outs) if "*" != o[-1:] and self.hascol(o)]
            if not distinct and not grouped:
                pool += [self.any_expr(1) for _ in range(2)]
                pool = [p for p in pool if p in aliases or self.hascol(p)]
            if grouped and not distinct:
                pool.append(self.agg())
            if pool:
                terms = r.sample(pool, min(len(pool), r.randint(1, 3)))
                if r.random() < 0.4:                 # all the output columns: the order is then complete
                    terms = [a or o for a, o in zip(aliases, outs) if "*" != o[-1:] and self.hascol(o)]
                if terms:
                    order = " ORDER BY " + ", ".join(t + (" DESC" if r.random() < 0.3 else sp.choice(["", " ASC"])) for t in terms)
        limit = f" LIMIT {r.choice([0, 1, 2, 3, 5, 9])}" if r.random() < 0.3 else ""
        sql = f"SELECT {'DISTINCT ' if distinct else ''}{', '.join(items)} FROM {sql_from}{where}{group}{order}{limit}"
        return self.respell(sql) if sp.random() < 0.3 else sql

    def limited_left_join(self, sch):
        """SELECT .. FROM a LEFT JOIN b ON (a whole key of b = columns of a) [ORDER BY a's columns] LIMIT n: the shape
        that a LIMIT may be pushed through, which the general generator seldom writes."""
        r = self.r
        keyed = [t for t in sch.tables if keys_of(t)]
        if not keyed:
            return None
        a, b = r.choice(sch.tables), r.choice(keyed)
        old = [(f"{self.ap}0.{c.name}", c.type) for c in a.columns]
        new = [(f"{self.ap}1.{c.name}", c.type) for c in b.columns]
        terms = []
        for pos in sorted(r.choice(keys_of(b))):
            left = [n for n, t in old if t == new[pos][1]]
            if not left:
                return None
            terms.append(f"{new[pos][0]} = {r.choice(left)}")
        self.scope = old + new
        items = "*" if r.random() < 0.4 else ", ".join(self.any_expr(1) for _ in range(r.randint(1, 3)))
        order = ""
        if r.random() < 0.6:
            order = " ORDER BY " + ", ".join(n + r.choice(["", " DESC"]) for n, _ in r.sample(old, min(len(old), r.choice([1, 1, 2]))))
        return (f"SELECT {items} FROM {a.name} {self.ap}0 LEFT JOIN {b.name} {self.ap}1 ON {' AND '.join(terms)}"
                f"{order} LIMIT {r.choice([1, 2, 3, 5])}")

    def respell(self, sql):
        """Another spelling of the same query: case of the keywords, more white space."""
        r, out = self.sp, []
        for part in sql.split("'"):                     # never inside a text literal
            if len(out) % 2 == 0:
                part = " ".join(w.lower() if w.isupper() and r.random() < 0.5 else w for w in part.split(" "))
                part = part.replace(" ", r.choice([" ", "  ", "\n", " /* c */ "]))
            out.append(part)
        return "'".join(out)

    def on(self, old, new, t):
        r = self.r
        pairs = [(a, b) for a, ta in old for b, tb in new if ta == tb]
        self.scope = old + new
        if keys_of(t) and r.random() < 0.4:            # a whole key of the new table against columns to its left
            terms = []
            for pos in sorted(r.choice(keys_of(t))):
                left = [a for a, ta in old if ta == new[pos][1]]
                if left:
                    terms.append(r.choice([f"{new[pos][0]} = {r.choice(left)}", f"{r.choice(left)} = {new[pos][0]}"]))
            if terms:
                return " AND ".join(terms)
        if pairs and r.random() < 0.8:
            a, b = r.choice(pairs)
            s = f"{a} = {b}"
            if r.random() < 0.3:
                s += f" AND {self.pred(1)}"
            return s
        return self.pred(1)

    def col(self, typ):
        cs = [n for n, t in self.scope if t == typ]
        return self.r.choice(cs) if cs else None

    def int_expr(self, depth):
        r = self.r
        c = r.random()
        if depth <= 0 or c < 0.45:
            col = self.col("int")
            if col and r.random() < 0.7:
                return col
            if r.random() < 0.06:
                return "NULL"
            v = r.choice(BIG) if r.random() < self.big else r.randint(-2, 5)
            return str(v) if v >= 0 else self.sp.choice([f"({v})", str(v), f"(- {-v})", f"-({-v})"])
        if c < 0.9:
            return f"({self.int_expr(depth - 1)} {r.choice(['+', '-', '*', '/', '%', '+', '-'])} {self.int_expr(depth - 1)})"
        if c < 0.95:
            return f"(- {self.int_expr(depth - 1)})"
        return f"({self.pred(depth - 1)})"

    def text_expr(self):
        col = self.col("text")
        if col and self.r.random() < 0.7:
            return col
        return "'" + self.r.choice(TEXTS).replace("'", "''") + "'"

    def any_expr(self, depth):
        return self.text_expr() if self.r.random() < 0.3 and self.col("text") else self.int_expr(depth)

    def pred(self, depth):
        r = self.r
        c = r.random()
        if depth > 0 and c < 0.3:
            return f"({self.pred(depth - 1)} {r.choice(['AND', 'AND', 'OR'])} {self.pred(depth - 1)})"
        if depth > 0 and c < 0.4:
            return self.paren(f"NOT {self.pred(depth - 1)}")
        text = r.random() < 0.3
        e = (lambda: self.text_expr()) if text else (lambda: self.int_expr(depth))
        c = r.random()
        if c < 0.5:
            op = r.choice(['=', '<>', '<', '<=', '>', '>=', '=', '='])
            op = self.sp.choice({"=": ["=", "=="], "<>": ["<>", "!="]}.get(op, [op]))
            return self.paren(f"{e()} {op} {e()}")
        if c < 0.62:
            return f"({e()} IS {r.choice(['', 'NOT '])}NULL)"
        if c < 0.8:
            items = [e() if r.random() < 0.9 else "NULL" for _ in range(r.choice([1, 1, 2, 3]))]
            return f"({e()} {r.choice(['', 'NOT '])}IN ({', '.join(items)}))"
        if c < 0.92:
            return f"({e()} {r.choice(['', 'NOT '])}BETWEEN {e()} AND {e()})"
        return self.int_expr(depth)

    def simple(self):
        """A test of one column against literals: what an index can serve."""
        r = self.r
        col, typ = r.choice(self.scope)
        v = lambda: ("'" + r.choice(TEXTS).replace("'", "''") + "'") if typ == "text" else str(r.randint(-2, 5))
        c = r.random()
        if c < 0.4:
            return f"{col} = {v()}"
        if c < 0.5:
            return f"{v()} {r.choice(['=', '<', '>='])} {col}"
        if c < 0.75:
            return f"{col} {r.choice(['<', '<=', '>', '>='])} {v()}"
        if c < 0.87:
            return f"{col} BETWEEN {v()} AND {v()}"
        return f"{col} IN ({v()})"

    def paren(self, s):
        return f"(({s}))" if self.sp.random() < 0.2 else f"({s})"

    def agg(self, number=False):
        r = self.r
        c = r.random() * (0.7 if number else 1)
        if c < 0.25:
            return "COUNT(*)"
        if c < 0.45:
            return f"COUNT({self.any_expr(1)})"
        if c < 0.7:
            return f"SUM({self.int_expr(1)})"
        return f"{r.choice(['MIN', 'MAX'])}({self.any_expr(1)})"

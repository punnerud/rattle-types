"""SQL text to the relational tree, for a stated subset of SQLite's SELECT. Hand-written, standard library only.

    lower(sql, schema) -> (tree, names of the output columns)

The subset
    SELECT [DISTINCT | ALL] item, ..          item: *  |  alias.*  |  expr [[AS] name]
    FROM table [[AS] alias]
         { , table | [INNER | CROSS] JOIN table [ON expr] | LEFT [OUTER] JOIN table [ON expr] }
    [WHERE expr] [GROUP BY expr, ..] [ORDER BY expr [ASC | DESC], ..] [LIMIT integer]

    expr: integer and text literals, NULL, TRUE, FALSE, columns (name or alias.name), ( ),
          unary - +, * / %, + -, < <= > >=, = == != <>, IS [NOT] NULL, [NOT] IN (expr, ..),
          [NOT] BETWEEN a AND b, NOT, AND, OR, and COUNT(*) COUNT(e) SUM(e) MIN(e) MAX(e)

Precedence is SQLite's, which is not the usual one: `=`, `IN`, `BETWEEN` and `IS` bind LOOSER than `<`, so
`a = b < c` is `a = (b < c)`; NOT binds looser than all of them; and `x BETWEEN a AND b < c` takes `b < c` as its
upper bound. harness.py checks it against SQLite on expressions without parentheses.

Everything else is refused with a name (`Refused.what`); REFUSALS lists the names.
"""
from .algebra import (MAX, Agg, Aggregate, And, Bin, Cmp, Col, Distinct, Filter, In, IsNull, Join, Limit, Lit, Neg, Not,
                      Or, Project, Refused, Scan, Sort, TRUE, etype, parts, rebuild, truth, used)
from . import planted

REFUSALS = {
    "subquery": "a SELECT inside a query, in FROM or in an expression",
    "compound select": "UNION, INTERSECT, EXCEPT, VALUES",
    "CTE": "WITH",
    "window function": "OVER, FILTER",
    "collation": "COLLATE",
    "float": "a literal with a point or an exponent",
    "literal": "a hex or blob literal, an integer beyond 64 bits, a parameter",
    "function": "any function but COUNT, SUM, MIN, MAX with one argument; DISTINCT inside one",
    "operator": "|| & | << >> ~ LIKE GLOB REGEXP MATCH CASE CAST EXISTS, IS with anything but NULL, ISNULL, NOTNULL, -> ->>",
    "join": "NATURAL, USING, RIGHT, FULL; an ON that names a table to its right",
    "HAVING": "HAVING",
    "OFFSET": "OFFSET, LIMIT a, b, a LIMIT that is no plain integer literal >= 0",
    "ordering": "NULLS FIRST or LAST; a constant as an ORDER BY or GROUP BY term (SQLite reads an integer as a position); "
                "with DISTINCT or after aggregation, a term that is no output expression; an alias used twice",
    "bare column": "in an aggregate query, a column outside aggregates that is no GROUP BY expression",
    "aggregate": "an aggregate inside an aggregate, or in WHERE, ON or GROUP BY",
    "affinity": "a comparison of an integer with a text",
    "text as a number": "arithmetic on a text, a text as a truth value, SUM of a text",
    "empty IN": "x IN ()",
    "unknown column": "a name that is no column in scope (SQLite would also try output aliases in WHERE)",
    "ambiguous column": "a name that two tables in scope have",
    "unknown table": "a table that the schema does not have, or an alias used twice",
    "identifier": "`name` or [name] quoting; a column named rowid, oid or _rowid_",
    "syntax": "anything else that the grammar above does not have",
}

KEYWORDS = {"select", "distinct", "all", "from", "as", "join", "inner", "cross", "left", "outer", "on", "where", "group",
            "by", "order", "asc", "desc", "limit", "and", "or", "not", "is", "null", "in", "between", "true", "false",
            # refused by name
            "union", "intersect", "except", "values", "with", "over", "filter", "collate", "like", "glob", "regexp",
            "match", "case", "cast", "exists", "isnull", "notnull", "natural", "using", "right", "full", "having",
            "offset", "nulls", "escape", "when", "then", "else", "end", "window", "recursive"}
REFUSE_WORD = {"union": "compound select", "intersect": "compound select", "except": "compound select",
               "values": "compound select", "with": "CTE", "recursive": "CTE", "over": "window function",
               "filter": "window function", "window": "window function", "collate": "collation", "like": "operator",
               "glob": "operator", "regexp": "operator", "match": "operator", "case": "operator", "cast": "operator",
               "exists": "operator", "isnull": "operator", "notnull": "operator", "escape": "operator",
               "natural": "join", "using": "join", "right": "join", "full": "join", "having": "HAVING",
               "offset": "OFFSET", "nulls": "ordering", "select": "subquery"}
SYMBOLS = ("<=", ">=", "<>", "!=", "==", "||", "<<", ">>", "->>", "->", "(", ")", ",", ".", ";", "*", "/", "%", "+", "-",
           "<", ">", "=", "&", "|", "~", "?", ":", "@", "$")
AGGS = ("count", "sum", "min", "max")
IDENT0 = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_"
DIGITS = "0123456789"


def tokens(s):
    """[(kind, value)]: kw, id, int, str, sym, end. Keywords and unquoted names are lowered: SQLite compares both
    without case (for ASCII, and the subset has only ASCII names)."""
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c in " \t\r\n\f":
            i += 1
        elif s.startswith("--", i):
            j = s.find("\n", i)
            i = n if j < 0 else j
        elif s.startswith("/*", i):
            j = s.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c in IDENT0:
            j = i
            while j < n and s[j] in IDENT0 + DIGITS:
                j += 1
            w = s[i:j].lower()
            if j < n and s[j] == "'" and w == "x":
                raise Refused("literal", "a blob literal")
            out.append(("kw" if w in KEYWORDS else "id", w))
            i = j
        elif c in DIGITS or c == "." and i + 1 < n and s[i + 1] in DIGITS:
            j = i
            while j < n and s[j] in DIGITS:
                j += 1
            if j < n and s[j] in "xX" and s[i:j] == "0":
                raise Refused("literal", "a hex literal")
            if j < n and (s[j] in ".eE_" or s[j] in IDENT0):
                raise Refused("float" if s[j] in ".eE" else "syntax", f"the number at {s[i:j + 3]!r}")
            out.append(("int", int(s[i:j])))
            i = j
        elif c == "'":
            j, buf = i + 1, []
            while True:
                k = s.find("'", j)
                if k < 0:
                    raise Refused("syntax", "a text literal without its end")
                buf.append(s[j:k])
                if s.startswith("''", k):
                    buf.append("'")
                    j = k + 2
                else:
                    break
            if "\0" in "".join(buf):
                raise Refused("literal", "a text with a NUL character")
            out.append(("str", "".join(buf)))
            i = k + 1
        elif c == '"':
            k = s.find('"', i + 1)
            if k < 0 or s.startswith('""', k) or not s[i + 1:k] or any(ch not in IDENT0 + DIGITS for ch in s[i + 1:k]):
                raise Refused("identifier", "a quoted name with other characters than letters, digits and _")
            out.append(("id", s[i + 1:k].lower()))      # a name in double quotes that is no column is a TEXT to SQLite:
            i = k + 1                                   # here an unknown name is always refused
        elif c in "`[":
            raise Refused("identifier", f"{c} quoting")
        else:
            for sym in SYMBOLS:
                if s.startswith(sym, i):
                    out.append(("sym", sym))
                    i += len(sym)
                    break
            else:
                raise Refused("syntax", f"the character {c!r}")
    out.append(("end", None))
    return out


class Parser:
    """Text to a syntax tree of tuples: ("lit", v), ("col", alias or None, name), ("agg", fn, arg or None),
    ("bin", op, l, r), ("neg", e), ("cmp", op, l, r), ("and", l, r), ("or", l, r), ("not", e), ("isnull", e),
    ("in", e, items)."""

    def __init__(self, sql):
        self.t, self.i = tokens(sql), 0

    def peek(self, kind, value=None):
        k, v = self.t[self.i]
        return k == kind and (value is None or v == value)

    def take(self, kind, value=None):
        if self.peek(kind, value):
            self.i += 1
            return self.t[self.i - 1][1]
        return None

    def kw(self, *words):
        """All the words in a row, or nothing."""
        if all(self.t[min(self.i + j, len(self.t) - 1)] == ("kw", w) for j, w in enumerate(words)):
            self.i += len(words)
            return True
        return False

    def need(self, kind, value=None):
        if not self.peek(kind, value):
            self.fail(f"expected {value or kind}")
        self.i += 1
        return self.t[self.i - 1][1]

    def fail(self, why):
        k, v = self.t[self.i]
        if k == "kw" and v in REFUSE_WORD:
            raise Refused(REFUSE_WORD[v], v.upper())
        if k == "sym" and v in ("||", "&", "|", "<<", ">>", "~", "->", "->>"):
            raise Refused("operator", v)
        if k == "sym" and v in ("?", ":", "@", "$"):
            raise Refused("literal", "a parameter")
        raise Refused("syntax", f"{why}, found {v!r}" if k != "end" else f"{why}, found the end")

    # ---- expressions: operator precedence as SQLite's grammar declares it (a yacc-style table, so a finished
    # `x IN (..)` or `x IS NULL` may be the left side of ANY operator that follows: `a IN (1) < 2` is `(a IN (1)) < 2`)
    LEVEL = {"or": 1, "and": 2, "=": 4, "==": 4, "!=": 4, "<>": 4, "<": 5, "<=": 5, ">": 5, ">=": 5, "+": 8, "-": 8,
             "*": 9, "/": 9, "%": 9}
    NOT, EQUAL, UNARY = 3, 4, 12
    NAME = {"=": "eq", "==": "eq", "!=": "ne", "<>": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge", "+": "add",
            "-": "sub", "*": "mul", "/": "div", "%": "mod"}

    def expr(self, least=0):
        """An expression whose operators all bind at least as tightly as `least`."""
        if self.kw("not"):
            e = ("not", self.expr(self.NOT))
        elif self.take("sym", "-"):
            if self.peek("int") and self.t[self.i][1] == MAX + 1:      # only here is 9223372036854775808 an integer
                self.i += 1
                e = ("lit", -MAX - 1)
            else:
                e = ("neg", self.expr(self.UNARY))
        elif self.take("sym", "+"):
            e = self.expr(self.UNARY)
        else:
            e = self.atom()
        while True:
            k, v = self.t[self.i]
            level = self.LEVEL.get(v) if k in ("kw", "sym") else None
            if level is not None:
                if planted.ACTIVE == "equality binds like comparison" and level == 4:
                    level = 5                                          # the usual precedence, which is not SQLite's
                if level < least:
                    return e
                self.i += 1
                right = self.expr(level + 1)
                e = (v, e, right) if k == "kw" else ("bin" if level >= 8 else "cmp", self.NAME[v], e, right)
                continue
            neg = k == "kw" and v == "not" and self.t[self.i + 1] in (("kw", "in"), ("kw", "between"))
            word = self.t[self.i + neg]
            if word not in (("kw", "is"), ("kw", "in"), ("kw", "between")):
                if k == "kw" and v == "not" and self.t[self.i + 1] == ("kw", "null"):
                    raise Refused("operator", "the postfix NOT NULL")
                return e
            if self.EQUAL < least:
                return e
            self.i += 1 + neg
            if word[1] == "is":
                neg = self.kw("not")
                if not self.kw("null"):
                    raise Refused("operator", "IS with something else than NULL")
                if self.t[self.i][0] == "sym" and self.LEVEL.get(self.t[self.i][1], 0) > self.EQUAL:
                    # SQLite's rule is `expr IS expr`: in `a IS NULL < b` the right side is `NULL < b`
                    raise Refused("operator", "IS with something else than NULL: an operator after IS NULL binds to the NULL")
                e = ("isnull", e)
            elif word[1] == "in":
                self.need("sym", "(")
                if self.peek("kw", "select"):
                    raise Refused("subquery", "IN (SELECT ..)")
                if self.take("sym", ")"):
                    raise Refused("empty IN")
                items = [self.expr()]
                while self.take("sym", ","):
                    items.append(self.expr())
                self.need("sym", ")")
                e = ("in", e, tuple(items))
            else:
                lo = self.expr(self.NOT)                 # up to the AND, as the grammar's table has it
                if not self.kw("and"):
                    self.fail("expected the AND of BETWEEN")
                e = ("and", ("cmp", "ge", e, lo), ("cmp", "le", e, self.expr(self.EQUAL + 1)))
            e = ("not", e) if neg else e

    def atom(self):
        k, v = self.t[self.i]
        if k == "int":
            if v > MAX:
                raise Refused("literal", "an integer beyond 64 bits (SQLite reads a REAL)")
            self.i += 1
            return ("lit", v)
        if k == "str":
            self.i += 1
            return ("lit", v)
        if k == "sym" and v == "(":
            self.i += 1
            if self.peek("kw", "select"):
                raise Refused("subquery", "a SELECT in an expression")
            e = self.expr()
            if self.peek("sym", ","):
                raise Refused("operator", "a row value")
            self.need("sym", ")")
            return e
        if k == "kw" and v in ("null", "true", "false"):
            self.i += 1
            return ("lit", {"null": None, "true": 1, "false": 0}[v])
        if k == "id":
            self.i += 1
            if self.take("sym", "("):
                if v not in AGGS:
                    raise Refused("function", v)
                if self.kw("distinct"):
                    raise Refused("function", f"{v}(DISTINCT ..)")
                if self.take("sym", "*"):
                    if v != "count":
                        raise Refused("syntax", f"{v}(*)")
                    arg = None
                else:
                    if self.peek("sym", ")"):
                        raise Refused("function", f"{v}()")
                    arg = self.expr()
                    if self.peek("sym", ","):
                        raise Refused("function", f"{v} with two arguments is no aggregate")
                self.need("sym", ")")
                if self.peek("kw", "over") or self.peek("kw", "filter"):
                    raise Refused("window function", v)
                return ("agg", v, arg)
            if self.take("sym", "."):
                return ("col", v, self.need("id"))
            return ("col", None, v)
        self.fail("expected an expression")

    # ---- the statement
    def table_ref(self):
        if self.peek("sym", "("):
            raise Refused("subquery", "a subquery or a parenthesised join in FROM")
        name = self.need("id")
        if self.peek("sym", ".") or self.peek("sym", "("):
            raise Refused("syntax", "a schema-qualified table or a table function")
        alias = self.need("id") if self.kw("as") else self.take("id")
        if self.peek("id"):
            raise Refused("syntax", "INDEXED BY and other words after a table")
        return name, alias or name

    def select(self):
        if self.peek("kw", "with") or self.peek("kw", "values"):
            self.fail("")
        self.need("kw", "select")
        distinct = self.kw("distinct")
        if not distinct:
            self.kw("all")
        items = []
        while True:
            if self.take("sym", "*"):
                items.append(("star", None))
            elif self.peek("id") and self.t[self.i + 1] == ("sym", ".") and self.t[self.i + 2] == ("sym", "*"):
                items.append(("star", self.t[self.i][1]))
                self.i += 3
            else:
                e = self.expr()
                name = self.need("id") if self.kw("as") else self.take("id")
                items.append(("expr", e, name))
            if not self.take("sym", ","):
                break
        self.need("kw", "from")
        froms = [("first", *self.table_ref(), None)]
        while True:
            if self.take("sym", ","):
                froms.append(("inner", *self.table_ref(), None))
                continue
            if self.kw("left"):
                self.kw("outer")
                kind = "left"
            elif self.kw("inner") or self.kw("cross") or self.peek("kw", "join"):
                kind = "inner"
            else:
                break
            self.need("kw", "join")
            ref = self.table_ref()
            froms.append((kind, *ref, self.expr() if self.kw("on") else None))
        where = self.expr() if self.kw("where") else None
        group = []
        if self.kw("group"):
            self.need("kw", "by")
            group.append(self.expr())
            while self.take("sym", ","):
                group.append(self.expr())
        order = []
        if self.kw("order"):
            self.need("kw", "by")
            while True:
                e = self.expr()
                desc = self.kw("desc")
                if not desc:
                    self.kw("asc")
                order.append((e, desc))
                if not self.take("sym", ","):
                    break
        limit = None
        if self.kw("limit"):
            if not self.peek("int"):
                raise Refused("OFFSET", "a LIMIT that is no integer literal >= 0")
            limit = self.need("int")
            if self.peek("sym", ","):
                raise Refused("OFFSET", "LIMIT a, b")
            if not (self.peek("end") or self.peek("sym", ";") or self.peek("kw", "offset")):
                raise Refused("OFFSET", "a LIMIT that is no integer literal >= 0")
        self.take("sym", ";")
        if not self.peek("end"):
            self.fail("expected the end of the query")
        return {"distinct": distinct, "items": items, "from": froms, "where": where, "group": group, "order": order,
                "limit": limit}


RESERVED_COLUMNS = ("rowid", "oid", "_rowid_")


def scalar(a, scope, aggs_ok=False):
    """A syntax tree to an expression over `scope`: [(alias, column name, type)]. An aggregate becomes an Agg node in
    the expression, which `over_groups` then replaces; it is refused where aggs_ok is False."""
    k = a[0]
    if k == "lit":
        return Lit(a[1])
    if k == "col":
        if a[2] in RESERVED_COLUMNS:
            raise Refused("identifier", f"{a[2]}: the rowid is not part of the subset")
        hits = [i for i, (al, name, _) in enumerate(scope) if name == a[2] and a[1] in (None, al)]
        if not hits:
            raise Refused("unknown column", ".".join(x for x in a[1:] if x))
        if len(hits) > 1:
            raise Refused("ambiguous column", a[2])
        return Col(hits[0])
    if k == "agg":
        if not aggs_ok:
            raise Refused("aggregate", f"{a[1]} in WHERE, ON, GROUP BY or inside another aggregate")
        return Agg(a[1], None if a[2] is None else scalar(a[2], scope))
    sub = [scalar(x, scope, aggs_ok) for x in a[1:] if isinstance(x, tuple) and x and isinstance(x[0], str)]
    if k == "bin":
        return Bin(a[1], sub[0], sub[1])
    if k == "cmp":
        return Cmp(a[1], sub[0], sub[1])
    if k == "neg":
        return Lit(-sub[0].v) if isinstance(sub[0], Lit) and type(sub[0].v) is int and sub[0].v > 0 else Neg(sub[0])
    if k in ("and", "or", "not", "isnull"):
        return {"and": And, "or": Or, "not": Not, "isnull": IsNull}[k](*sub)
    if k == "in":
        return In(scalar(a[1], scope, aggs_ok), tuple(scalar(x, scope, aggs_ok) for x in a[2]))
    raise TypeError(a)


def has_agg(e):
    return isinstance(e, Agg) or any(has_agg(p) for p in parts(e))


def over_groups(e, keys, aggs):
    """An expression over the input, with Agg nodes, to one over the output of Aggregate(keys, aggs)."""
    if isinstance(e, Agg):
        if e not in aggs:
            aggs.append(e)
        return Col(len(keys) + aggs.index(e))
    if e in keys:
        return Col(keys.index(e))
    if isinstance(e, Col):
        raise Refused("bare column", "a column that is neither inside an aggregate nor a GROUP BY expression")
    return rebuild(e, [over_groups(p, keys, aggs) for p in parts(e)])


def lower(sql, sch):
    """(tree, output names). The names are not part of the tree."""
    q = Parser(sql).select()
    scope, node, seen = [], None, set()
    for kind, name, alias, on in q["from"]:
        t = sch.table(name)
        if alias in seen:
            raise Refused("unknown table", f"the alias {alias} twice")
        seen.add(alias)
        scope += [(alias, c.name, c.type) for c in t.columns]
        types = [s[2] for s in scope]
        if node is None:
            node = Scan(t.name)
            continue
        cond = TRUE
        if on is not None:
            cond = scalar(on, scope)
            truth(cond, types)
        node = Join(kind, node, Scan(t.name), cond)
    types = [s[2] for s in scope]
    if q["where"] is not None:
        w = scalar(q["where"], scope)
        truth(w, types)
        node = Filter(w, node)
    # the select list
    exprs, names = [], []
    for it in q["items"]:
        if it[0] == "star":
            if it[1] is not None and it[1] not in seen:
                raise Refused("unknown table", it[1])
            for i, (al, name, _) in enumerate(scope):
                if it[1] in (None, al):
                    exprs.append(Col(i))
                    names.append((name, False))
        else:
            exprs.append(scalar(it[1], scope, True))
            names.append((it[2], True) if it[2] else (it[1][2] if it[1][0] == "col" else None, False))
    orders = []
    for a, desc in q["order"]:
        named = [i for i, (n, explicit) in enumerate(names) if explicit and a[0] == "col" and a[1] is None and a[2] == n]
        if planted.ACTIVE == "order by prefers the column" and a[0] == "col" and any(a[2] == s[1] for s in scope):
            named = []
        if len(named) > 1:
            raise Refused("ordering", f"the alias {a[2]} names two output columns")
        e = exprs[named[0]] if named else scalar(a, scope, True)
        if not _reads(e):
            raise Refused("ordering", "a constant ORDER BY term")
        orders.append((e, desc))
    grouped = bool(q["group"]) or any(has_agg(e) for e in exprs) or any(has_agg(e) for e, _ in orders)
    if grouped:
        keys = [scalar(g, scope) for g in q["group"]]
        for k in keys:
            etype(k, types)
            if not _reads(k):
                raise Refused("ordering", "a constant GROUP BY term")
        for e in exprs + [o for o, _ in orders]:
            for a in _aggs(e):
                if a.arg is not None and has_agg(a.arg):
                    raise Refused("aggregate", "an aggregate inside an aggregate")
                if a.arg is not None and etype(a.arg, types) == "text" and a.fn == "sum":
                    raise Refused("text as a number", "SUM of a text")
        aggs = []
        exprs = [over_groups(e, keys, aggs) for e in exprs]
        orders = [(over_groups(e, keys, aggs), d) for e, d in orders]
        node = Aggregate(tuple(keys), tuple(aggs), node)
        types = [etype(k, types) for k in keys] + \
                [("int" if a.arg is None else etype(a.arg, types)) if a.fn in ("min", "max") else "int" for a in aggs]
        if any(not _reads(e) for e, _ in orders):
            raise Refused("ordering", "a constant ORDER BY term")
    for e in exprs + [o for o, _ in orders]:
        etype(e, types)
    identity = exprs == [Col(i) for i in range(len(types))]
    if q["distinct"]:
        if not identity:
            node = Project(tuple(exprs), node)
        node = Distinct(node)
        if orders:
            if any(e not in exprs for e, _ in orders):
                raise Refused("ordering", "with DISTINCT, an ORDER BY term that is no output expression")
            node = Sort(tuple((Col(exprs.index(e)), d) for e, d in orders), node)
    else:
        if orders:
            node = Sort(tuple(orders), node)
        if not identity:
            node = Project(tuple(exprs), node)
    if q["limit"] is not None:
        node = Limit(q["limit"], node)
    return node, [n for n, _ in names]


def _reads(e):
    """Does the value depend on the rows at all?"""
    return has_agg(e) or bool(used(e))


def _aggs(e):
    if isinstance(e, Agg):
        return [e]
    return [a for p in parts(e) for a in _aggs(p)]

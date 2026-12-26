"""MySQL (and MariaDB) functions, SQLite queries and PL/pgSQL. tree-sitter's SQL does not read them, so the words are read here.

  MySQL    create function f(a int, b int) returns int deterministic return a div b;        or with begin ... end
  PL/pgSQL create function f(a int, b int) returns int language plpgsql as $$ declare ... begin ... end; $$;
  SQLite   has no functions in SQL: a query with named parameters, `-- name: f` above `select :a / :b;`

What is not known is Refused. `find` gives the functions of a file, `header` holds a rattle line against one, `body` reads it.
"""
import re

from .syntax import Refused
from .words import Words

TOKEN = re.compile(r"""(?P<space>\s+)|(?P<comment>--(?=\s|$)[^\n]*|\#[^\n]*|/\*.*?\*/)|(?P<text>'(?:[^'\\]|\\.|'')*'|"(?:[^"\\]|\\.|"")*")|(?P<quoted>`[^`]*`)
    |(?P<param>[:@$][A-Za-z_]\w*)|(?P<word>[A-Za-z_]\w*)|(?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|0[xX][0-9a-fA-F]+)|(?P<op><=>|<<|>>|<=|>=|<>|!=|==|&&|\|\||:=|\$\$|//|.)""", re.S | re.X)
# PostgreSQL: `#` is an operator, `--` needs no space after it, a backslash in a text is a backslash, and a body may stand in $tag$
TOKEN_PG = re.compile(r"""(?P<space>\s+)|(?P<comment>--[^\n]*|/\*.*?\*/)|(?P<text>'(?:[^']|'')*'|"(?:[^"]|"")*")|(?P<dollar>\$(?:[A-Za-z_]\w*)?\$)|(?P<param>\$\d+)
    |(?P<word>[A-Za-z_]\w*)|(?P<number>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|(?P<op><<|>>|<=|>=|<>|!=|::|:=|\.\.|\|\||.)""", re.S | re.X)
PG_WIDTH = {"int": 32, "integer": 32, "int4": 32, "bigint": 64, "int8": 64}
WIDTH = {"tinyint": 8, "smallint": 16, "mediumint": 24, "int": 32, "integer": 32, "bigint": 64}
RESERVED = "and or not case when then else end if is between like in from where select null true false div mod".split()


class Tok:
    """A word, or the words from one to another, as the node that a message points at."""
    children, parent, is_named, has_error, is_missing = (), None, True, False, False

    def child_by_field_name(self, name):
        return None

    def __init__(self, kind, text, start, end, at, to, type_="words"):
        self.kind, self.text, self.start_byte, self.end_byte, self.start_point, self.end_point, self.type = kind, text, start, end, at, to, type_


def words(data, comments=False, dialect=None):
    s = data.decode("utf-8", "replace")
    out, line, col, byte = [], 0, 0, 0
    for m in (TOKEN_PG if dialect == "plpgsql" else TOKEN).finditer(s):
        t, raw = m[0], m[0].encode("utf-8", "replace")
        at = line, col
        if "\n" in t:
            line, col = line + t.count("\n"), len(t.rsplit("\n", 1)[1].encode("utf-8", "replace"))
        else:
            col += len(raw)
        if m.lastgroup != "space" and (comments or m.lastgroup != "comment"):
            out.append(Tok(m.lastgroup, raw, byte, byte + len(raw), at, (line, col), "comment" if m.lastgroup == "comment" else "words"))
        byte += len(raw)
    return out


def text(t):
    return t.text.decode("utf-8", "replace")


def low(t):
    return text(t).strip("`").lower()


def span(a, b, type_="words"):
    return Tok("span", a.text if a is b else a.text + b" ... " + b.text, a.start_byte, b.end_byte, a.start_point, b.end_point, type_)


class Unit:
    """One function or named query: what header and body need."""

    def __init__(self, name, node, line):
        self.name, self.node, self.line = name, node, line
        self.params, self.result, self.code, self.why = [], None, [], None


def closing(w, i):
    """The index of the `)` that closes the `(` at i."""
    depth = 0
    for j in range(i, len(w)):
        depth += {"(": 1, ")": -1}.get(text(w[j]), 0)
        if not depth:
            return j
    return len(w) - 1


def mysql_units(data):
    w = words(data)
    t = [low(x) if x.kind in ("word", "quoted", "op") else "" for x in w]
    out, i = [], 0
    while i < len(w):
        if t[i] != "create":
            i += 1
            continue
        j = i + 1
        while j < len(w) and t[j] not in ("function", "procedure", "table", "view", "trigger", ";", "create"):
            j += 1
        if j >= len(w) or t[j] != "function":
            i = j
            continue
        k = j + 1
        if t[k:k + 3] == ["if", "not", "exists"]:
            k += 3
        while k + 2 < len(w) and t[k + 1] == ".":
            k += 2
        if k + 1 >= len(w):
            break
        u = Unit(low(w[k]), None, w[i].start_point[0] + 1)
        a = k + 1
        b = closing(w, a) if t[a] == "(" else a
        part, depth = [], 0
        for x in w[a + 1:b]:
            depth += {"(": 1, ")": -1}.get(text(x), 0)
            if text(x) == "," and not depth:
                u.params.append(part)
                part = []
            else:
                part.append(x)
        u.params += [part] if part else []
        r = b + 1
        c = r
        while c < len(w) and t[c] not in ("return", "begin", "create"):
            c += 1
        u.result = w[r + 1:c]
        if c >= len(w) or t[c] == "create":
            u.why, end = "no RETURN and no BEGIN is found", c - 1
        elif t[c] == "return":
            end = c
            while end < len(w) - 1 and t[end] not in (";", "$$", "//"):
                end += 1
            u.code = w[c:end if t[end] in (";", "$$", "//") else end + 1]
        else:                                                  # begin ... end: every begin, case, `if ... then` and `while ... do` has its end
            depth, end = 0, c
            while end < len(w):
                x = t[end]
                opens = x in ("begin", "case", "while", "loop", "repeat") or x == "if" and t[end + 1:end + 2] != ["("]
                if x == "end":
                    depth -= 1
                    if t[end + 1:end + 2] and t[end + 1] in ("if", "while", "case", "loop", "repeat"):
                        end += 1
                    if not depth:
                        break
                elif opens:
                    depth += 1
                end += 1
            end = min(end, len(w) - 1)
            u.code = w[c:end + 1]
        u.node = span(w[i], w[end], "create_function")
        out.append(u)
        i = end + 1
    return out


def plpgsql_units(data):
    """Functions of a file with PL/pgSQL in it. Those in SQL itself are read if they are one `return`."""
    w = words(data, dialect="plpgsql")
    t = [low(x) if x.kind in ("word", "op", "dollar") else "" for x in w]
    out, i = [], 0
    while i < len(w):
        j = i + 1 + 2 * (t[i + 1:i + 3] == ["or", "replace"])
        if t[i] != "create" or t[j:j + 1] != ["function"]:
            i += 1
            continue
        k = j + 1
        while k + 2 < len(w) and t[k + 1] == ".":
            k += 2
        if k + 1 >= len(w) or t[k + 1] != "(":
            i = j
            continue
        u = Unit(low(w[k]), None, w[i].start_point[0] + 1)
        b = closing(w, k + 1)
        part, depth = [], 0
        for x in w[k + 2:b]:
            depth += {"(": 1, ")": -1}.get(text(x), 0)
            if text(x) == "," and not depth:
                u.params.append(part)
                part = []
            else:
                part.append(x)
        u.params += [part] if part else []
        # up to the `;` that ends it: one inside the dollars does not
        end, tag, opened = b, None, None
        while end < len(w) and (t[end] != ";" or tag):
            if w[end].kind == "dollar" and tag in (None, text(w[end])):
                opened = (opened or end)
                tag = None if tag else text(w[end])
                closed = end
            end += 1
        end = min(end, len(w) - 1)
        outside = t[b + 1:opened] + t[closed + 1:end] if opened else t[b + 1:end]
        language = next((outside[q + 1] for q in range(len(outside) - 1) if outside[q] == "language"), "")
        returns = b + 1 if t[b + 1:b + 2] == ["returns"] else None
        if returns is None or t[returns + 2:returns + 3] not in (["as"], ["language"], ["immutable"], ["stable"], ["volatile"], ["strict"], ["return"], ["parallel"], ["called"], ["cost"], ["security"], ["leakproof"], ["returns"]):
            u.why = "its result is not one plain type"
        else:
            u.result = w[returns + 1:returns + 2]
        if language == "plpgsql" and opened and tag is None:
            u.code = w[opened + 1:closed]
        elif language == "sql" and not opened and "return" in outside:
            u.code = w[t.index("return", b):end + 1]
        else:
            u.why = f"a body in {language or 'an unknown language'} that is no PL/pgSQL in $$ and no `return`"
        if any(x.name == u.name for x in out):
            u.why = f"{u.name} is there twice, with other parameters or as a new version"
        u.node = span(w[i], w[end], "create_function")
        out.append(u)
        i = end + 1
    return out


def sqlite_units(data):
    lines = data.decode("utf-8", "replace").split("\n")
    named = {n: m[1].lower() for n, l in enumerate(lines) if (m := re.match(r"\s*--\s*name\s*:\s*([A-Za-z_]\w*)", l))}
    w, out, i = words(data), [], 0
    for n, name in sorted(named.items()):
        while i < len(w) and w[i].start_point[0] <= n:
            i += 1
        if i >= len(w):
            break
        j = i
        while j < len(w) - 1 and text(w[j]) != ";":
            j += 1
        u = Unit(name, span(w[i], w[j], "query"), w[i].start_point[0] + 1)
        u.code = w[i:j if text(w[j]) == ";" else j + 1]
        u.params = sorted({text(x)[1:] for x in u.code if x.kind == "param"})
        out.append(u)
    return out


def root(data, dialect=None):
    """The words and comments of a file as the leaves of a tree: what a merge compares, and where the rattle lines are found."""
    out = Tok("root", b"", 0, len(data), (0, 0), (data.count(b"\n"), 0), "program")
    out.children = words(data, True, dialect)
    return out


def find(dialect, data):
    return {"mysql": mysql_units, "plpgsql": plpgsql_units}.get(dialect, sqlite_units)(data)


def width(dialect, ws, n):
    ts = [low(x) for x in ws if x.kind == "word"]
    if "unsigned" in ts:
        raise Refused(n, "UNSIGNED is not read")
    known = PG_WIDTH if dialect == "plpgsql" else WIDTH
    if not ts or ts[0] not in known or dialect == "plpgsql" and len(ws) != 1:
        raise Refused(n, f"the type {' '.join(map(text, ws)) or '?'} is no whole number that is known here")
    return "int", known[ts[0]], True


def yes_or_no(ws):
    return len(ws) == 1 and low(ws[0]) in ("boolean", "bool")


def header(dialect, f, sig, whole):
    """The rattle line against the parameters; the widths of MySQL's declarations become the widths of the line."""
    u, names = f.unit, [q for q, _ in sig.params]
    if u.why:
        raise Refused(u.node, u.why)
    sig.params = [(q.lower(), t) for q, t in sig.params]
    sig.sizes = {}
    names = [q.lower() for q in names]
    if dialect == "sqlite":
        missing = sorted({p.lower() for p in u.params} - set(names))
        if missing:
            raise Refused(u.node, f"the query takes :{missing[0]}, which its line does not name")
        if any(t[0] not in ("int", "must", "bool") for _, t in sig.params) or not whole(sig.result) and sig.result != ("bool",):
            raise Refused(u.node, "a query takes and gives whole numbers")
        return
    if len(u.params) != len(names):
        raise Refused(u.node, f"its line has {len(names)} parameters and the function has {len(u.params)}")
    for (q, t), ws in zip(list(sig.params), u.params):
        if ws and low(ws[0]) in ("in",) and len(ws) > 2:
            ws = ws[1:]
        if not ws or low(ws[0]) != q:
            raise Refused(u.node, f"the parameter {low(ws[0]) if ws else '?'} is called {q} in its line")
        if whole(t):
            sig.native(q, width(dialect, ws[1:], u.node))
        elif dialect == "plpgsql" and not (t == ("bool",) and yes_or_no(ws[1:])):
            raise Refused(u.node, f"the parameter {q}: whole numbers and booleans are read here, and its line has to say the same as the function")
    if dialect == "plpgsql" and sig.result == ("bool",) and yes_or_no(u.result):
        return
    if whole(sig.result):
        w = width(dialect, u.result[:1] + [x for x in u.result if low(x) == "unsigned"], u.node)
        sig.result = ("must", *sig.result[1:3], *w[1:]) if sig.result[0] == "must" else w
    else:
        raise Refused(u.node, "a function here gives a whole number" + (" or a boolean" if dialect == "plpgsql" else ""))


class Sql(Words):
    comparisons = {"=": "==", "==": "==", "<>": "!=", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}
    minus = 1

    def __init__(self, dialect, tokens, whole):
        super().__init__(tokens, whole)
        self.dialect = dialect

    def peek(self, k=0):
        i = self.i + k
        if i >= len(self.w):
            return ""
        return "" if self.w[i].kind == "text" else low(self.w[i]) if self.w[i].kind != "param" else ":"

    def is_or(self):
        return self.take("or") or self.dialect == "mysql" and self.take("||")

    def is_and(self):
        return self.take("and") or self.dialect == "mysql" and self.take("&&")

    def compares(self):
        op = self.comparisons.get(self.peek())
        self.i += bool(op)
        return op

    def product(self):
        start, e = self.i, self.one()
        while self.peek() in ("*", "/", "%") or self.dialect == "mysql" and self.peek() in ("div", "mod"):
            op = low(self.next())
            if op == "/" and self.dialect == "mysql":
                raise Refused(self.w[self.i - 1], "`/` gives a rounded decimal in MySQL: write DIV")
            r = self.one()
            if op in ("div", "mod") or op == "%":
                e = "call", "div" if op == "div" else "mod", (e, r), self.span(start)
            elif op == "/":                                    # PostgreSQL does the same
                e = "call", "div", (e, r), self.span(start)      # of two whole numbers, SQLite cuts towards 0
            else:
                e = "bin", op, e, r, self.span(start)
        return e

    def arguments(self):
        out = []
        self.need("(")
        while not self.take(")"):
            out.append(self.either())
            if not self.take(","):
                self.need(")")
                break
        return out

    def case(self, start):
        subject = None if self.peek() == "when" else self.either()
        arms = []
        while self.take("when"):
            c = self.either()
            if subject is not None:
                c = "bin", "==", subject, c, c[-1]
            self.need("then")
            arms.append((c, self.either()))
        e = self.either() if self.take("else") else ("none", self.span(start))
        self.need("end")
        for c, v in reversed(arms):
            e = "if", c, v, e, self.span(start)
        return e

    def one(self):
        start, n = self.i, self.here()
        t = self.peek()
        if self.i >= len(self.w):
            raise Refused(self.whole, "something is missing at the end")
        if self.w[self.i].kind == "number":
            self.next()
            s = text(n)
            if not re.fullmatch(r"\d+", s):
                raise Refused(n, f"the number {s[:30]}: only whole numbers are read")
            return "int", int(s), n
        if self.w[self.i].kind == "param":
            self.next()
            if self.dialect != "sqlite":
                raise Refused(n, f"{text(n)}: a variable of the session is not read")
            return "var", low(n)[1:], n
        if t in ("-", "+"):
            self.next()
            e = self.one()
            return self.negative(e, start) if t == "-" else e
        if t == "!" and self.dialect == "mysql":
            self.next()
            return "un", "!", self.one(), self.span(start)
        if self.take("("):
            e = self.either()
            self.need(")")
            return e
        if t in ("true", "false"):
            self.next()
            return "bool", t == "true", n
        if t == "null":
            self.next()
            return "none", n
        if self.take("case"):
            return self.case(start)
        if self.w[self.i].kind not in ("word", "quoted") or t in RESERVED and not (t in ("if", "mod") and self.peek(1) == "("):
            raise Refused(n, f"`{text(n)[:30]}` is not read in an expression")
        self.next()
        if self.peek() != "(":
            if self.dialect == "sqlite":
                raise Refused(n, f"{text(n)}: a column of a table: only parameters such as :{low(n)} are read")
            return "var", low(n), n
        args = self.arguments()
        at = self.span(start)
        if t in ("if", "iif") and len(args) == 3 and (t == "if") == (self.dialect == "mysql"):
            return "if", args[0], args[1], args[2], at
        names = {"least": "min", "greatest": "max"} if self.dialect in ("mysql", "plpgsql") else {"min": "min", "max": "max"}
        if t in names and len(args) >= 2:
            e = args[0]
            for x in args[1:]:
                e = "call", names[t], (e, x), at
            return e
        if t == "abs" and len(args) == 1:
            return "call", "abs", tuple(args), at
        if t == "mod" and len(args) == 2 and self.dialect in ("mysql", "plpgsql"):
            return "call", "mod", tuple(args), at
        if self.dialect == "sqlite" or t in ("min", "max", "floor", "truncate", "round", "coalesce", "ifnull"):
            raise Refused(n, f"{t}() is not read")
        return "call", t, tuple(args), at

    # ---- statements of a PL/pgSQL function
    def program(self):
        """declare ... begin ... end: (the statements, {variable: its type})."""
        out, kinds = [], {}
        if self.take("declare"):
            while self.peek() != "begin":
                start, x = self.i, self.next()
                if x.kind != "word" or low(x) in kinds:
                    raise Refused(x, f"`{text(x)[:30]}` is not read as a declaration")
                self.take("constant")
                ty = [self.next()]
                kinds[low(x)] = ("bool",) if yes_or_no(ty) else width(self.dialect, ty, x)
                if self.take("not"):
                    self.need("null")
                if self.take(":=") or self.take("=") or self.take("default"):
                    e = self.either()
                    out.append(("set", ("var", low(x), x), e, None, self.span(start)))
                self.need(";")                                 # without a value it is NULL: reading it then is found as a name that is not set
        self.need("begin")
        out += self.several("end")
        self.need("end")
        self.take(";")
        if self.i < len(self.w):
            raise Refused(self.here(), f"`{text(self.here())[:30]}` is not understood here")
        return out, kinds

    def several(self, *ends):
        out = []
        while self.i < len(self.w) and self.peek() not in ends:
            out += self.pg()
        return out

    def pg(self):
        start, n = self.i, self.here()
        at = lambda: self.span(start)
        if self.take("return"):
            e = self.either()
            self.need(";")
            return [("return", e, at())]
        if self.take("null"):
            self.need(";")
            return []
        if self.take("raise", "exception"):
            while self.peek() != ";":
                self.next()
            self.need(";")
            return [("stop", at())]
        if self.take("if"):
            arms = []
            while True:
                c = self.either()
                self.need("then")
                arms.append((c, self.several("elsif", "elseif", "else", "end")))
                if not (self.take("elsif") or self.take("elseif")):
                    break
            other = self.several("end") if self.take("else") else []
            self.need("end", "if", ";")
            for c, then in reversed(arms):
                other = [("if", c, then, other, at())]
            return other
        if self.take("while"):
            c = self.either()
            return [("while", c, self.turns(), [], at())]
        if self.take("for"):
            x = self.next()
            self.need("in")
            if x.kind != "word" or self.peek() == "reverse":
                raise Refused(x, "a loop that runs backwards")
            a = self.either()
            self.need("..")
            b = self.either()
            return [("range", low(x), a, b, True, self.turns(), at())]
        for w, s in (("exit", "break"), ("continue", "continue")):
            if self.take(w):
                c = self.either() if self.take("when") else None
                self.need(";")
                return [("if", c, [(s, at())], [], at())] if c else [(s, at())]
        x = self.next()
        if x.kind != "word" or not (self.take(":=") or self.take("=")):
            raise Refused(n, f"`{text(n)[:30]}` is not read as a statement")
        e = self.either()
        self.need(";")
        return [("set", ("var", low(x), x), e, None, at())]

    def turns(self):
        self.need("loop")
        inside = self.several("end")
        self.need("end", "loop", ";")
        return inside

    # ---- statements of a MySQL function
    def until(self, *ends):
        out = []
        while self.i < len(self.w) and self.peek() not in ends:
            out += self.statement()
        return out

    def statement(self):
        start, n = self.i, self.here()
        if self.take("return"):
            e = self.either()
            self.take(";")
            return [("return", e, self.span(start))]
        if self.take("begin"):
            inside = self.until("end")
            self.need("end")
            self.take(";")
            return inside
        if self.take("declare"):
            names = [self.next()]
            while self.take(","):
                names.append(self.next())
            kind = width(self.dialect, [self.next()], n)
            if self.peek() == "unsigned":
                raise Refused(n, "UNSIGNED is not read")
            if not self.take("default"):
                self.need(";")
                return []                                      # it is NULL until it is set: reading it then is found as a name that is not set
            e = self.either()
            self.need(";")
            return [("set", ("var", low(x), x), e, kind, self.span(start)) for x in names]
        if self.take("set"):
            x = self.next()
            if not self.take("="):
                self.need(":=")
            e = self.either()
            self.need(";")
            return [("set", ("var", low(x), x), e, None, self.span(start))]
        if self.take("if"):
            arms = []
            while True:
                c = self.either()
                self.need("then")
                arms.append((c, self.until("elseif", "else", "end")))
                if not self.take("elseif"):
                    break
            other = self.until("end") if self.take("else") else []
            self.need("end", "if")
            self.take(";")
            for c, then in reversed(arms):
                other = [("if", c, then, other, self.span(start))]
            return other
        if self.take("while"):
            c = self.either()
            self.need("do")
            inside = self.until("end")
            self.need("end", "while")
            self.take(";")
            return [("while", c, inside, [], self.span(start))]
        raise Refused(n, f"`{text(n)[:30]}` is not read as a statement")


def declared(dialect, f):
    """{variable: width} of the DECLAREs: what is put there has to fit."""
    out, w = {}, f.unit.code
    for i, x in enumerate(w):
        if low(x) == "declare":
            names, j = [], i + 1
            while j < len(w):
                names.append(low(w[j]))
                j += 1
                if j >= len(w) or text(w[j]) != ",":
                    break
                j += 1
            if j < len(w) and low(w[j]) in WIDTH:
                out |= dict.fromkeys(names, ("int", WIDTH[low(w[j])], True))
    return out


def body(dialect, f):
    u = f.unit
    r = Sql(dialect, u.code, u.node)
    if dialect == "sqlite":
        start = r.i
        r.need("select")
        e = r.either()
        if r.take("as"):
            r.next()
        if r.i < len(r.w):
            raise Refused(r.here(), f"`{text(r.here())[:30]}`: a query that only computes from its parameters is read")
        return [("return", e, r.span(start))]
    kinds = declared(dialect, f) if dialect == "mysql" else {}
    if dialect == "plpgsql" and low(u.code[0]) != "return":
        out, kinds = r.program()
        given = dict(f.sig.params)
        if again := next((x for x in kinds if x in given), None):
            raise Refused(u.node, f"{again} is a parameter and a variable")
        if again := next((s for s in every(out) if s[0] == "range" and (s[1] in kinds or s[1] in given)), None):
            raise Refused(again[-1], f"{again[1]} is a variable already, and the loop makes another one of that name")
    else:
        out = r.statement()
    if r.i < len(r.w) and text(r.here()) != ";":
        raise Refused(r.here(), f"`{text(r.here())[:30]}` is not understood here")

    def typed(stmts):
        for s in stmts:
            if s[0] == "set" and s[1][1] in dict(f.sig.params):
                s = (*s[:3], next((("int", t[-2], t[-1]) for q, t in f.sig.params if q == s[1][1] and len(t) > 2), None), s[4])
            elif s[0] == "set":
                if s[1][1] not in kinds:
                    raise Refused(s[-1], f"{s[1][1]} has no DECLARE")
                kind, yes = kinds[s[1][1]], truth(s[2])
                if dialect == "plpgsql" and yes is not None and yes != (kind == ("bool",)):
                    raise Refused(s[-1], f"{s[1][1]} is declared as another type than it gets")
                s = (*s[:3], None if kind == ("bool",) else kind, s[4])
            elif s[0] == "if":
                s = (s[0], s[1], list(typed(s[2])), list(typed(s[3])), s[4])
            elif s[0] == "while":
                s = (s[0], s[1], list(typed(s[2])), s[3], s[4])
            elif s[0] == "range":
                s = (*s[:5], list(typed(s[5])), s[6])
            yield s
    return list(typed(out))


def every(body):
    for s in body:
        yield s
        for part in s[1:-1]:
            if isinstance(part, list):
                yield from every(part)


def truth(e):
    """Is the value true or false (True), a number (False), or is that not seen here (None)?"""
    return True if e[0] in ("and", "or", "bool") or e[0] == "un" and e[1] == "!" or e[0] == "bin" and e[1] in ("==", "!=", "<", "<=", ">", ">=") \
        else truth(e[2]) if e[0] == "if" else None if e[0] in ("var", "call", "none") else False


def calls(data, dialect=None):
    """(name, line, column) of everything that is written `name(`: for the calls from code that has no rattle line."""
    w = words(data, dialect=dialect)
    return [(low(a), a.start_point[0] + 1, a.start_point[1], a.start_byte) for a, b in zip(w, w[1:]) if a.kind in ("word", "quoted") and text(b) == "("]


def dialect(data):
    """Which SQL a file is, by what it says."""
    s = data.decode("utf-8", "replace")
    if m := re.search(r"(?im)^\s*(?:--|#)\s*rattle\s*:\s*dialect\s+(mysql|mariadb|sqlite|postgresql|postgres)\s*$", s):
        return {"mysql": "mysql", "mariadb": "mysql", "sqlite": "sqlite"}.get(m[1].lower()) or ("plpgsql" if re.search(r"(?i)\blanguage\s+plpgsql\b", s) else "sql")
    bare = re.sub(r"--[^\n]*|\#[^\n]*|/\*.*?\*/|'(?:[^']|'')*'", " ", s, flags=re.S).lower()
    if re.search(r"\blanguage\s+plpgsql\b", bare):
        return "plpgsql"
    if re.search(r"\blanguage\s+(sql|plpgsql)\b|\$\w*\$\s*(declare|begin)\b", bare):
        return "sql"
    if re.search(r"\bcreate\s+(?:or\s+replace\s+)?(?:definer\s*=\s*\S+\s+)?function\b", bare):
        return "mysql" if re.search(r"\b(deterministic|reads\s+sql\s+data|contains\s+sql|no\s+sql|sql\s+security)\b|(?m:^\s*delimiter\b)|\bdiv\b|\bend\s+if\b", bare) else "sql"
    return "sqlite" if re.search(r"(?m)^\s*--\s*name\s*:", s) else "sql"

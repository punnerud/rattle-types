"""The canonical printer, shared by both directions, and the inverse.

`Layout` turns (core, style) into tokens. Each token has a key, its text and the default gap before it.
forward compares these tokens with the source's, and keeps only the gaps that are not the default.
inverse joins them again with the residual's gaps. So there is one description of Python's syntax here,
not a parser and a printer that could disagree.
"""
import re
from . import core as C
from .check import Sigs, typeof
from .core import NoFit

BIN = {  # core op: (spelling, precedence)
    "bitor": ("|", 5), "bitxor": ("^", 6), "bitand": ("&", 7), "shl": ("<<", 8), "ashr": (">>", 8),
    "add": ("+", 9), "concat": ("+", 9), "sub": ("-", 9), "mul": ("*", 10), "repeat": ("*", 10),
    "floordiv": ("//", 10), "floormod": ("%", 10), "pow": ("**", 12)}
CMP = {"eq": "==", "ne": "!=", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
PRIM = {"len": "len", "truth": "bool", "int_of_bool": "int", "bytes_of_list": "bytes",
        "list_of_bytes": "list", "min": "min", "max": "max", "abs": "abs"}
COND, OR, AND, NOT, COMPARE, UNARY, ATOM = 0, 1, 2, 3, 4, 11, 13


# ---- spelling of literals: a style says HOW a number is written, never WHICH
def natural(n, base):
    return {10: str, 16: lambda v: f"{v:x}", 8: lambda v: f"{v:o}", 2: lambda v: f"{v:b}"}[base](n)


def number_text(n, st):
    """|n| in the style {x: prefix, w: width, u: underscores, c: uppercase}."""
    if not st:
        return str(abs(n))
    prefix = st.get("x", "")
    digits = natural(abs(n), {"": 10, "x": 16, "o": 8, "b": 2}[prefix[-1:].lower()]).rjust(st.get("w", 0), "0")
    caps, under = st.get("c", ()), st.get("u", ())
    out = []
    for i, d in enumerate(reversed(digits)):     # i counts from the right
        if i and (i % under == 0 if isinstance(under, int) else i in under):
            out.append("_")
        out.append(d.upper() if caps is True or i in caps else d)
    if not isinstance(under, int) and len(digits) in under:
        out.append("_")
    return prefix + "".join(reversed(out))


def number_style(text):
    prefix = text[:2] if text[:2].lower() in ("0x", "0o", "0b") else ""
    body, under, digits = text[len(prefix):], [], ""
    for ch in reversed(body):
        if ch == "_":
            under.append(len(digits))
        else:
            digits = ch + digits
    st = {"x": prefix} if prefix else {}
    n = int(text, 0)
    if len(digits) > len(natural(n, {"": 10, "x": 16, "o": 8, "b": 2}[prefix[-1:].lower()])):
        st["w"] = len(digits)
    caps = [i for i, d in enumerate(reversed(digits)) if d.isupper()]
    if caps:
        st["c"] = True if not any(d.islower() for d in digits) else caps
    if under:
        g = under[0]
        st["u"] = g if under == [k for k in range(g, len(digits), g)] else under
    return st


NAMED = {7: "\\a", 8: "\\b", 9: "\\t", 10: "\\n", 11: "\\v", 12: "\\f", 13: "\\r", 92: "\\\\"}
USUAL = (9, 10, 13, 92)


def byte_text(v, form, quote):
    if form == "r":                                   # an escaped quote that needs no escape
        return "\\" + chr(v)
    if form in ("x", "X"):
        return "\\x" + (f"{v:02X}" if form == "X" else f"{v:02x}")
    if form == "o":
        return f"\\{v:o}"
    if form == "O":
        return f"\\{v:03o}"
    if form == "n":
        return NAMED[v]
    if v in USUAL:
        return NAMED[v]
    if chr(v) == quote:
        return "\\" + quote
    return chr(v) if 32 <= v < 127 else f"\\x{v:02x}"


def bytes_text(b, st):
    q, forms = st.get("q", '"'), st.get("e", {})
    if any(int(i) >= len(b) for i in forms):
        raise NoFit("the residual has an escape form for a byte that the edited literal lacks")
    return "b" + q + "".join(byte_text(v, forms.get(str(i)), q) for i, v in enumerate(b)) + q


def bytes_style(text, value):
    """None if this spelling is outside what a style can say (raw, triple-quoted, b prefix in capitals)."""
    if not re.match(r"""b(?:"(?!"")|'(?!''))|b(?:""|'')$""", text):
        return None
    q, i, forms = text[1], 2, {}
    for k, v in enumerate(value):
        for form in (None, "x", "X", "O", "o", "n", "r"):
            if form == "n" and v not in NAMED or form == "r" and chr(v) not in "'\"":
                continue
            t = byte_text(v, form, q)
            if text.startswith(t, i) and (form != "o" or text[i + len(t)] not in "01234567"):
                break
        else:
            return None
        if form:
            forms[str(k)] = form
        i += len(t)
    st = ({} if q == '"' else {"q": q}) | ({"e": forms} if forms else {})
    return st if bytes_text(value, st) == text else None


class Layout:
    """tokens: a list of (key, text, default gap). need: path -> parentheses that precedence requires."""

    def __init__(self, module, res):
        self.style, self.tokens, self.need, self.gap = res.get("style", {}), [], {}, ""
        self.used, self.unit, self.nl = set(), res.get("unit", "    "), res.get("nl", "\n")
        self.sigs = Sigs([(f.name, [t for _, t in f.params], f.ret) for f in module.funcs])
        doc = self.st("").get("doc")
        if doc:
            self.tok("", "doc", doc)
        for i, f in enumerate(module.funcs):
            self.gap = self.nl * 3 if self.tokens else ""
            self.func(f, str(i))
        self.gap = self.nl
        self.tok("", "end", "")

    def st(self, path):
        self.used.add(path)
        return self.style.get(path, {})

    def tok(self, path, label, text, after=""):
        self.tokens.append((f"{path}:{label}", text, self.gap))
        self.gap = after

    # ---- statements
    def func(self, f, p):
        st, self.env = self.st(p), dict(f.params)     # env: the types, for annotated assignments
        self.tok(p, "def", "def", " ")
        self.tok(p, "name", f.name)
        self.tok(p, "(", "(")
        for k, (name, ty) in enumerate(f.params):
            self.tok(p, f"p{k}", name)
            self.tok(p, f"p{k}:", ":", " ")
            self.type(ty, p, f"p{k}t")
            if k + 1 < len(f.params) or "tc" in st:
                self.tok(p, f"p{k},", ",", " " if k + 1 < len(f.params) else "")
        self.tok(p, ")", ")", " ")
        self.tok(p, "->", "->", " ")
        self.type(f.ret, p, "ret")
        self.block(f.body, p, "", 1, st.get("doc"))

    def type(self, ty, p, label):
        """list[int] is four tokens."""
        for k, part in enumerate(re.findall(r"\w+|[\[\]]", ty)):
            self.tok(p, f"{label}{k}", part)

    def block(self, stmts, p, label, depth, doc=None):
        self.gap = ""
        self.tok(p, f":{label}", ":")
        line = self.nl + self.unit * depth
        if doc:
            self.gap = line
            self.tok(p, "doc", doc)
        for i, s in enumerate(stmts):
            self.gap = line
            self.stmt(s, f"{p}.{label}.{i}" if label else f"{p}.{i}", depth)

    def stmt(self, s, p, depth):
        st = self.st(p)
        line = self.nl + self.unit * depth
        match s:
            case C.Assign(name, e):
                if name not in self.env:
                    self.env[name] = typeof(e, self.env, self.sigs, p + ".v")
                self.tok(p, "name", name, " ")
                if "aug" in st:
                    if not (isinstance(e, C.Bin) and e.l == C.Var(name) and e.op in BIN):
                        raise NoFit(f"{p}: written as an augmented assignment, but the core is no longer one")
                    self.tok(p, "=", BIN[e.op][0] + "=", " ")
                    return self.expr(e.r, p + ".v.r", 0)
                if "ann" in st:
                    self.gap = ""
                    self.tok(p, ":", ":", " ")
                    self.type(self.env[name], p, "t")
                    self.gap = " "
                self.tok(p, "=", "=", " ")
                self.expr(e, p + ".v", 0)
            case C.SetIndex(name, i, e):
                self.tok(p, "name", name)
                self.tok(p, "[", "[")
                self.expr(i, p + ".i", 0)
                self.tok(p, "]", "]", " ")
                if "aug" in st:
                    if not (isinstance(e, C.Bin) and e.l == C.Index(C.Var(name), i) and e.op in BIN):
                        raise NoFit(f"{p}: written as an augmented assignment, but the core is no longer one")
                    self.tok(p, "=", BIN[e.op][0] + "=", " ")
                    return self.expr(e.r, p + ".v.r", 0)
                self.tok(p, "=", "=", " ")
                self.expr(e, p + ".v", 0)
            case C.Append(name, e):
                self.tok(p, "name", name)
                self.tok(p, ".", ".")
                self.tok(p, "append", "append")
                self.args((e,), p, p, st, ["v"])
            case C.If(c, then, orelse):
                self.tok(p, "if", "elif" if "elif" in st else "if", " ")
                self.cond(c, p + ".c", 0)
                self.block(then, p, "t", depth + 1)
                if orelse:
                    first = self.style.get(p + ".f.0", {})
                    if "elif" in first:
                        if len(orelse) != 1 or not isinstance(orelse[0], C.If):
                            raise NoFit(f"{p}: written as elif, but the else part is no longer a single if")
                        self.gap = line
                        self.stmt(orelse[0], p + ".f.0", depth)
                    else:
                        self.gap = line
                        self.tok(p, "else", "else")
                        self.block(orelse, p, "f", depth + 1)
            case C.While(c, body):
                self.tok(p, "while", "while", " ")
                self.cond(c, p + ".c", 0)
                self.block(body, p, "b", depth + 1)
            case C.ForRange(var, a, b, step, body):
                self.head(var, p, "int")
                self.tok(p, "range", "range")
                n = st.get("rng", 1 if (a, step) == (C.Int(0), C.Int(1)) else 2 if step == C.Int(1) else 3)
                if n < 3 and step != C.Int(1) or n < 2 and a != C.Int(0):
                    raise NoFit(f"{p}: range is written with {n} arguments, which cannot say this")
                names = {1: ["x1"], 2: ["x0", "x1"], 3: ["x0", "x1", "x2"]}[n]
                self.args([{"x0": a, "x1": b, "x2": step}[k] for k in names], p, p, st, names)
                self.block(body, p, "b", depth + 1)
            case C.ForEach(var, seq, body):
                self.head(var, p, C.elem(typeof(seq, self.env, self.sigs, p + ".s")))
                self.expr(seq, p + ".s", 0)
                self.block(body, p, "b", depth + 1)
            case C.Return(e):
                self.tok(p, "return", "return", " ")
                self.expr(e, p + ".v", 0)
            case C.Raise(kind):
                self.tok(p, "raise", "raise", " ")
                self.tok(p, "kind", kind)
                if "msg" in st:
                    self.tok(p, "(", "(")
                    for t in st["msg"]:
                        self.tok(p, "msg", t)
                    self.tok(p, ")", ")")
            case C.Break() | C.Continue() | C.Pass():
                w = type(s).__name__.lower()
                self.tok(p, w, w)
            case _:
                raise NoFit(f"{p}: cannot print {s!r}"[:200])

    def head(self, var, p, ty):
        self.env.setdefault(var, ty)
        self.tok(p, "for", "for", " ")
        self.tok(p, "var", var, " ")
        self.tok(p, "in", "in", " ")

    # ---- expressions
    def cond(self, e, p, floor):
        """A place where Python itself takes the truth value, so that bool(..) is written only if the source
        did (style w), or if the argument is a bool already and forward would see no truth test."""
        if isinstance(e, C.Prim) and e.op == "truth" and len(e.args) == 1 and "w" not in self.st(p) \
                and typeof(e.args[0], self.env, self.sigs, p) != "bool":
            self.expr(e.args[0], p + ".0", floor)
        else:
            self.expr(e, p, floor)

    def prec(self, e):
        match e:
            case C.Cond():
                return COND
            case C.BoolOp(op, _):
                return OR if op == "or_value" else AND
            case C.Not():
                return NOT
            case C.Cmp():
                return COMPARE
            case C.Bin(op, _, _):
                if op not in BIN:
                    raise NoFit(f"the core operation {op} has no Python spelling")
                return BIN[op][1]
            case C.Neg() | C.Inv():
                return UNARY
            case C.Int(n) if n < 0:
                return UNARY
        return ATOM

    def expr(self, e, p, floor):
        st, pr = self.st(p), self.prec(e)
        need = self.need[p] = int(pr < floor)
        n = max(need, st.get("p", 0))       # p: the pairs in the source, if more than needed
        for k in range(n):
            self.tok(p, f"({k}", "(")
        self.inner(e, p, pr, st)
        self.gap = "" if n else self.gap
        for k in range(n):
            self.tok(p, f"){k}", ")")

    def inner(self, e, p, pr, st):
        match e:
            case C.Int(n):
                if n < 0:
                    self.tok(p, "-", "-")
                self.tok(p, "n", number_text(n, st.get("n", {})))
            case C.Bool(b):
                self.tok(p, "n", str(b))
            case C.Bytes(b):
                self.tok(p, "n", bytes_text(b, st.get("b", {})))
            case C.Var(name):
                self.tok(p, "n", name)
            case C.ListLit(_, items):
                self.tok(p, "[", "[")
                self.commas(items, p, p, st, range(len(items)))
                self.tok(p, "]", "]")
            case C.Neg(x):
                self.tok(p, "-", "-")
                # -(5) is Neg(Int(5)) and -5 is Int(-5), so a positive literal needs its parentheses here
                self.expr(x, p + ".e", ATOM + 1 if isinstance(x, C.Int) and x.n > 0 else UNARY)
            case C.Inv(x):
                self.tok(p, "~", "~")
                self.expr(x, p + ".e", UNARY)
            case C.Not(x):
                self.tok(p, "not", "not", " ")
                self.cond(x, p + ".e", NOT)
            case C.Bin(op, l, r):
                self.expr(l, p + ".l", ATOM if op == "pow" else pr)
                self.gap = " "
                self.tok(p, "op", BIN[op][0], " ")
                self.expr(r, p + ".r", UNARY if op == "pow" else pr + 1)
            case C.Cmp(first, ops, rest):
                self.expr(first, p + ".0", COMPARE + 1)
                for k, (op, x) in enumerate(zip(ops, rest), 1):
                    self.gap = " "
                    self.tok(p, f"op{k}", CMP[op], " ")
                    self.expr(x, f"{p}.{k}", COMPARE + 1)
            case C.BoolOp(op, items):
                for k, x in enumerate(items):
                    if k:
                        self.gap = " "
                        self.tok(p, f"op{k}", "or" if op == "or_value" else "and", " ")
                    self.expr(x, f"{p}.{k}", pr + 1)
            case C.Cond(c, a, b):
                self.expr(a, p + ".a", OR)
                self.gap = " "
                self.tok(p, "if", "if", " ")
                self.cond(c, p + ".c", OR)
                self.gap = " "
                self.tok(p, "else", "else", " ")
                self.expr(b, p + ".b", COND)
            case C.Index(s, i):
                self.expr(s, p + ".s", ATOM)
                self.tok(p, "[", "[")
                self.expr(i, p + ".i", 0)
                self.tok(p, "]", "]")
            case C.Slice(s, lo, hi):
                self.expr(s, p + ".s", ATOM)
                self.tok(p, "[", "[")
                if lo is not None:
                    self.expr(lo, p + ".lo", 0)
                self.tok(p, ":", ":")
                if hi is not None:
                    self.expr(hi, p + ".hi", 0)
                self.tok(p, "]", "]")
            case C.Prim(op, args):
                self.tok(p, "fn", PRIM[op])
                self.args(args, p, p, st, range(len(args)))
            case C.Call(fn, args):
                self.tok(p, "fn", fn)
                self.args(args, p, p, st, range(len(args)))
            case _:
                raise NoFit(f"{p}: cannot print {e!r}"[:200])

    def args(self, xs, p, base, st, names):
        self.gap = ""
        self.tok(p, "(", "(")
        self.commas(xs, p, base, st, names)
        self.tok(p, ")", ")")

    def commas(self, xs, p, base, st, names):
        for k, (x, name) in enumerate(zip(xs, names)):
            self.expr(x, f"{base}.{name}", 0)
            last = k + 1 == len(xs)
            if not last or "tc" in st:
                self.tok(p, f",{k}", ",", "" if last else " ")


def inverse(module, res):
    """inverse : (core, residual) -> Python source. Raises NoFit where the residual names a place that the
    core does not have, so that no comment is dropped in silence. `front.putback` also checks the laws."""
    lay = Layout(module, res)
    gaps = dict(res.get("gaps", {}))
    out = "".join(gaps.pop(key, default) + text for key, text, default in lay.tokens)
    lost = sorted(gaps) + sorted(set(lay.style) - lay.used)
    if lost:
        raise NoFit(f"the residual describes places that the edited core lacks: {', '.join(lost[:5])}")
    return out

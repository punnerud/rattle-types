"""Kotlin (the PSI tree of jvm/KtDump.java, kotlin-compiler 2.5.0) to the checking tree (shared/tree.py). Every
function gets a tree; nothing is rejected. What this module cannot express becomes Unknown with the reason.

Types come from declarations only (parameters, locals with a written type, or the type of their initializer when
that is a literal or an operator on known types). Nothing is resolved, so a call of a function has no known type.

Kotlin's own rules (javaport/rules.py): Int and Long wrap; `/` truncates and `%` is rem (truncmod); floorDiv and mod
round down; shl, shr, ushr mask the count; an index counts from the start; Char is no number; only `T?` may be null,
so a parameter of a non-null type gets its kind, and one of a nullable type gets none.
`?.` is a choice on null, `?:` evaluates its left side once, `!!` throws NullPointerException on null.
"""
import dataclasses

from shared import tree as T
from .proposed import Wrap, number_sites
from .planted import ACTIVE

BITS = {"Byte": 8, "Short": 16, "Char": 16, "Int": 32, "Long": 64}
SIGNED = {"Byte": True, "Short": True, "Char": False, "Int": True, "Long": True}
NUMBERS = {"Byte", "Short", "Int", "Long"}
FLOATS = {"Double", "Float"}
ARRAYS = {"IntArray": "Int", "LongArray": "Long", "ShortArray": "Short", "ByteArray": "Byte", "CharArray": "Char",
          "BooleanArray": "Boolean"}
LISTS = {"Array", "List", "MutableList", "ArrayList"}
ARITH = {"PLUS": "add", "MINUS": "sub", "MUL": "mul", "DIV": "truncdiv", "PERC": "truncmod"}
INFIX = {"and": "bitand", "or": "bitor", "xor": "bitxor", "shl": "shl", "shr": "ashr", "ushr": "lshr"}
COMPARE = {"LT": "lt", "GT": "gt", "LTEQ": "le", "GTEQ": "ge", "EQEQ": "eq", "EXCLEQ": "ne", "EQEQEQ": "same",
           "EXCLEQEQEQ": "notsame"}
COMPOUND = {"PLUSEQ": "PLUS", "MINUSEQ": "MINUS", "MULTEQ": "MUL", "DIVEQ": "DIV", "PERCEQ": "PERC"}
WRAPS = {"add", "sub", "mul", "truncdiv", "floordiv", "shl", "lshr"}
CONSTANTS = {("Int", "MAX_VALUE"): (2**31 - 1, "Int"), ("Int", "MIN_VALUE"): (-2**31, "Int"),
             ("Long", "MAX_VALUE"): (2**63 - 1, "Long"), ("Long", "MIN_VALUE"): (-2**63, "Long"),
             ("Short", "MAX_VALUE"): (2**15 - 1, "Short"), ("Short", "MIN_VALUE"): (-2**15, "Short"),
             ("Byte", "MAX_VALUE"): (127, "Byte"), ("Byte", "MIN_VALUE"): (-128, "Byte"),
             ("Int", "SIZE_BITS"): (32, "Int"), ("Long", "SIZE_BITS"): (64, "Int")}
LOOPS = ("FOR", "WHILE", "DO_WHILE")


def kids(n):
    """The composite children and the leaves that are not punctuation."""
    return n.get("c", [])


def comps(n):
    return [c for c in kids(n) if "c" in c]


def first(n, t):
    return next((c for c in kids(n) if c["t"] == t), None)


def leaf(n):
    return n.get("x") if n is not None else None


def text(n):
    if "x" in n:
        return n["x"]
    return " ".join(text(c) for c in kids(n))


def type_of(ref):
    """A TYPE_REFERENCE as text: Int, Int?, IntArray, List, String?; None if not a plain type."""
    if ref is None:
        return None
    n = ref
    if n["t"] == "TYPE_REFERENCE":
        inner = [c for c in comps(n) if c["t"] in ("USER_TYPE", "NULLABLE_TYPE", "FUNCTION_TYPE")]
        if not inner:
            return None
        n = inner[0]
    nullable = False
    while n["t"] == "NULLABLE_TYPE":
        nullable = True
        inner = [c for c in comps(n) if c["t"] in ("USER_TYPE", "NULLABLE_TYPE")]
        if not inner:
            return None
        n = inner[0]
    if n["t"] != "USER_TYPE":
        return None
    ref = first(n, "REFERENCE_EXPRESSION")
    name = leaf(first(ref, "IDENTIFIER")) if ref else None
    if name is None:
        return None
    return name + ("?" if nullable else "")


def base(t):
    return t[:-1] if t and t.endswith("?") else t


def kind_of(t):
    """The shared kind of a declared Kotlin type; none for a nullable one, which may hold null."""
    if t is None or (t.endswith("?") and "nullable as non-null" not in ACTIVE):
        return None
    t = base(t)
    if t in NUMBERS or t == "Char":
        return "int"
    if t == "Boolean":
        return "bool"
    if t in FLOATS:
        return "float"
    if t in ARRAYS or t in LISTS:
        return "list"
    if t == "String":
        return "text"
    return None


def promote(a, b):
    a, b = base(a), base(b)
    if a in FLOATS or b in FLOATS:
        return "Double" if a in FLOATS | NUMBERS and b in FLOATS | NUMBERS else None
    if a in NUMBERS and b in NUMBERS:
        return "Long" if "Long" in (a, b) else "Int"
    return None


def element(t):
    t = base(t)
    return ARRAYS.get(t)


def int_literal(s):
    """(value, type) of a Kotlin integer literal, or None for an unsigned one."""
    s = s.replace("_", "")
    long = s[-1:] in ("L", "l")
    if long:
        s = s[:-1]
    if s[-1:] in ("u", "U"):
        return None
    if s[:2].lower() == "0x":
        v = int(s[2:], 16)
    elif s[:2].lower() == "0b":
        v = int(s[2:], 2)
    else:
        v = int(s)
    return v, "Long" if long or v >= 2**31 else "Int"


ESC = {"t": 9, "b": 8, "n": 10, "r": 13, "'": 39, '"': 34, "\\": 92, "$": 36}


def char_literal(s):
    body = s[1:-1]
    if body.startswith("\\u"):
        return int(body[2:6], 16)
    if body.startswith("\\"):
        return ESC.get(body[1:2])
    if len(body.encode("utf-16-le", "surrogatepass")) != 2:
        return None
    return ord(body)


def mark(n, at):
    """Give a tree node its place in the source, unless it has one already."""
    if isinstance(n, T.Loose) and tuple(n.at) == (0, 0):
        n.at = at


def settle(x, at):
    """A node that the lowering made on the way has no place of its own: it gets that of the node around it."""
    if isinstance(x, tuple):
        for y in x:
            settle(y, at)
    elif isinstance(x, T.Loose):
        mark(x, at)
        for f in dataclasses.fields(x):
            if f.name != "at":
                settle(getattr(x, f.name), tuple(x.at)[:2])


class Lowering:
    def __init__(self, props=None, owner=""):
        self.props = props or {}                 # name -> (type, constant value or None) of the class or file
        self.owner = owner
        self.temps = 0
        self.report = []

    def at(self, n):
        return tuple(n["@"][:2]) if "@" in n else (0, 0)

    def unknown(self, reads, why, shown="a value"):
        self.report.append(("unknown", why))
        return T.Unknown(tuple(reads), why, shown)

    def wrap(self, t, e):
        t = base(t)
        return Wrap(BITS[t], SIGNED[t], e) if t in BITS and "unbounded" not in ACTIVE else e

    def temp(self, t=None):
        self.temps += 1
        n = f"$t{self.temps}"
        self.env[n] = t
        return n

    # ---- a function
    def function(self, fn, name):
        self.env = {}
        self.report = []
        params = []
        recv = None
        seen_name = False
        for c in kids(fn):
            if c["t"] == "IDENTIFIER":
                seen_name = True
            if c["t"] == "TYPE_REFERENCE" and not seen_name:
                recv = type_of(c)
        if recv is not None:
            self.env["this"] = recv
            params.append(("this", kind_of(recv), "plain"))
        plist = first(fn, "VALUE_PARAMETER_LIST")
        for p in comps(plist) if plist else []:
            if p["t"] != "VALUE_PARAMETER":
                continue
            pname = leaf(first(p, "IDENTIFIER"))
            t = type_of(first(p, "TYPE_REFERENCE"))
            mods = first(p, "MODIFIER_LIST")
            if mods and "vararg" in text(mods):
                t, how = None, "plain"
            self.env[pname] = t
            params.append((pname, kind_of(t), "plain"))
        constants = {n: (kind_of(t), v) for n, (t, v) in self.props.items() if v is not None and kind_of(t) in ("int", "bool")}
        body = first(fn, "BLOCK")
        if body is not None:
            code = self.block(body)
        else:
            eq = [i for i, c in enumerate(kids(fn)) if c["t"] == "EQ"]
            code = ()
            if eq and eq[-1] + 1 < len(kids(fn)):
                code = (T.Return(self.ex(kids(fn)[eq[-1] + 1])[0]),)
        settle(code, self.at(fn))
        return T.Function(name, tuple(params), code, False, frozenset(), constants, at=tuple(fn.get("@", (0, 0))))

    def block(self, b):
        out = []
        for s in comps(b):
            out += self.stmt(s)
        return tuple(out)

    def body(self, n):
        """THEN, ELSE or BODY: a block or one statement."""
        if n is None:
            return ()
        inner = comps(n)
        if not inner:
            return ()
        x = inner[0]
        return self.block(x) if x["t"] == "BLOCK" else tuple(self.stmt(x))

    # ---- what a statement may do
    def stores(self, x, out=None):
        out = set() if out is None else out
        if isinstance(x, dict):
            t = x["t"]
            if t == "PROPERTY":
                i = first(x, "IDENTIFIER")
                if i:
                    out.add(leaf(i))
            if t == "BINARY_EXPRESSION":
                op = self.opname(x)
                if op in ("EQ", *COMPOUND):
                    target = comps(x)[0]
                    if target["t"] == "REFERENCE_EXPRESSION":
                        out.add(leaf(first(target, "IDENTIFIER")))
            if t in ("PREFIX_EXPRESSION", "POSTFIX_EXPRESSION"):
                op = self.opname(x)
                target = [c for c in comps(x) if c["t"] != "OPERATION_REFERENCE"]
                if op in ("PLUSPLUS", "MINUSMINUS") and target and target[0]["t"] == "REFERENCE_EXPRESSION":
                    out.add(leaf(first(target[0], "IDENTIFIER")))
            if t in ("CLASS", "OBJECT_DECLARATION", "LAMBDA_EXPRESSION", "FUNCTION"):
                return out
            for c in kids(x):
                self.stores(c, out)
        return out

    def exits(self, x, loop=False, out=None):
        out = set() if out is None else out
        t = x["t"]
        if t in ("RETURN", "THROW"):
            if not first(x, "LABEL_QUALIFIER"):
                out.add("return")
        elif t in ("BREAK", "CONTINUE"):
            if first(x, "LABEL_QUALIFIER") or not loop:
                out.add(t.lower())
        elif t in ("CLASS", "OBJECT_DECLARATION", "LAMBDA_EXPRESSION", "FUNCTION"):
            return out
        for c in comps(x):
            self.exits(c, loop or t in LOOPS, out)
        return out

    def unknown_stmt(self, x, why, reads=()):
        self.report.append(("unknown", why))
        stores = tuple(sorted(n for n in self.stores(x) if n))
        for n in stores:
            self.env.setdefault(n, None)
        u = T.UnknownStmt(tuple(reads), stores, why)
        ways = self.exits(x)
        if not ways:
            return [u]
        arms = [((), None, (u,))]
        for w in sorted(ways):
            end = {"return": T.Return(T.Unknown((), why)), "break": T.Break(), "continue": T.Continue()}[w]
            arms.append(((), None, (T.UnknownStmt((), stores, why), end)))
        return [T.Cases(T.Const(None), tuple(arms))]

    def opname(self, x):
        ref = first(x, "OPERATION_REFERENCE")
        if ref is None:
            return None
        k = kids(ref)
        if not k:
            return None
        return k[0]["x"] if k[0]["t"] == "IDENTIFIER" else k[0]["t"]

    # ---- statements
    def stmt(self, s):
        out = self.stmt_(s)
        for x in out:
            mark(x, self.at(s))
        return out

    def stmt_(self, s):
        t = s["t"]
        if t == "PROPERTY":
            return self.prop(s)
        if t == "BINARY_EXPRESSION" and self.opname(s) in ("EQ", *COMPOUND):
            return self.assign(s)
        if t in ("PREFIX_EXPRESSION", "POSTFIX_EXPRESSION") and self.opname(s) in ("PLUSPLUS", "MINUSMINUS"):
            return self.incdec(s)
        if t == "BINARY_EXPRESSION" and self.opname(s) == "ELVIS" and self.jump(comps(s)[-1]):
            pre, _, _ = self.elvis_jump(s)
            return pre
        if t == "IF":
            c = first(s, "CONDITION")
            return [T.If(self.test(comps(c)[0]), self.body(first(s, "THEN")), self.body(first(s, "ELSE")))]
        if t == "WHEN":
            return self.when(s)
        if t == "WHILE":
            c = first(s, "CONDITION")
            return [T.While(self.test(comps(c)[0]), self.body(first(s, "BODY")), ())]
        if t == "DO_WHILE":
            f = self.temp("Boolean")
            c = first(s, "CONDITION")
            check = T.If(T.Name(f, "local"), (T.Assign((T.Name(f, "local"),), T.Const(False)),),
                         (T.If(self.test(comps(c)[0]), (), (T.Break(),)),))
            return [T.Assign((T.Name(f, "local"),), T.Const(True)), T.While(T.Const(True), (check, *self.body(first(s, "BODY"))), ())]
        if t == "FOR":
            return self.for_(s)
        if t == "RETURN":
            if first(s, "LABEL_QUALIFIER"):
                return self.unknown_stmt(s, "return with a label")
            e = [c for c in comps(s) if c["t"] != "LABEL_QUALIFIER"]
            return [T.Return(self.ex(e[0])[0] if e else T.Const(None))]
        if t in ("BREAK", "CONTINUE"):
            if first(s, "LABEL_QUALIFIER"):
                return self.unknown_stmt(s, f"{t.lower()} with a label")
            return [T.Break() if t == "BREAK" else T.Continue()]
        if t == "THROW":
            return [T.Raise(tuple(self.ex(c)[0] for c in comps(s)))]
        if t == "TRY":
            return self.try_(s)
        if t == "BLOCK":
            return list(self.block(s))
        if t in ("CLASS", "OBJECT_DECLARATION", "FUNCTION", "TYPEALIAS"):
            return self.unknown_stmt(s, f"local {t.lower()}")
        if t == "LABELED_EXPRESSION":
            return self.unknown_stmt(s, "labeled loop")
        if t == "DESTRUCTURING_DECLARATION":
            return self.unknown_stmt(s, "destructuring declaration")
        return [T.Do(self.ex(s)[0])]

    def jump(self, n):
        return n["t"] in ("RETURN", "THROW", "BREAK", "CONTINUE")

    def elvis_jump(self, s):
        """`x ?: return y` and its kin: the left side once, and the jump when it is null."""
        left, right = comps(s)[0], comps(s)[-1]
        e, t = self.ex(left)
        n = self.temp(base(t))
        pre = [T.Assign((T.Name(n, "local"),), e),
               T.If(T.Cmp(T.Name(n, "local"), ("same",), (T.Const(None),)), tuple(self.stmt(right)), ())]
        return pre, T.Name(n, "local"), base(t)

    def prop(self, s):
        name = leaf(first(s, "IDENTIFIER"))
        declared = type_of(first(s, "TYPE_REFERENCE"))
        if first(s, "PROPERTY_DELEGATE"):
            self.env[name] = declared
            return self.unknown_stmt(s, "delegated local (by)")
        eq = [i for i, c in enumerate(kids(s)) if c["t"] == "EQ"]
        if not eq:
            self.env[name] = declared
            return []
        init = kids(s)[eq[0] + 1]
        if init["t"] == "BINARY_EXPRESSION" and self.opname(init) == "ELVIS" and self.jump(comps(init)[-1]):
            pre, e, t = self.elvis_jump(init)
        else:
            pre = []
            e, t = self.ex(init)
        self.env[name] = declared or t
        return [*pre, T.Assign((T.Name(name, "local"),), e)]

    def target(self, x, pre):
        t = x["t"]
        if t == "REFERENCE_EXPRESSION":
            n = leaf(first(x, "IDENTIFIER"))
            if n in self.env:
                return T.Name(n, "local"), self.env[n]
            return T.Name(n, "global"), self.props.get(n, (None, None))[0]
        if t == "ARRAY_ACCESS_EXPRESSION":
            arr = comps(x)[0]
            idx = comps(first(x, "INDICES"))
            if len(idx) != 1:
                return None
            parts = []
            for p in (arr, idx[0]):
                e, et = self.ex(p)
                if p["t"] not in ("REFERENCE_EXPRESSION", "INTEGER_CONSTANT") and "value first" not in ACTIVE:
                    n = self.temp(et)
                    pre.append(T.Assign((T.Name(n, "local"),), e))
                    e = T.Name(n, "local")
                parts.append((e, et))
            (a, at), (i, _) = parts
            return T.Item(a, i), element(at)
        if t == "DOT_QUALIFIED_EXPRESSION":
            r, sel = comps(x)[0], comps(x)[-1]
            if sel["t"] == "REFERENCE_EXPRESSION":
                if r["t"] == "THIS_EXPRESSION":
                    n = leaf(first(sel, "IDENTIFIER"))
                    return T.Name(n, "global"), self.props.get(n, (None, None))[0]
                return T.Attr(self.ex(r)[0], leaf(first(sel, "IDENTIFIER"))), None
        if t == "PARENTHESIZED":
            return self.target(comps(x)[0], pre)
        return None

    def assign(self, s):
        pre = []
        left, right = comps(s)[0], comps(s)[-1]
        op = self.opname(s)
        got = self.target(left, pre)
        if got is None:
            return [T.Do(self.unknown([self.ex(right)[0]], "store into an expression that is not a local, property or array item"))]
        t, tt = got
        e, et = self.ex(right)
        if op == "EQ":
            return [*pre, T.Assign((t,), e)]
        value, vt = self.binary(COMPOUND[op], t, tt, e, et)
        if base(tt) in BITS:
            value = self.wrap(tt, value) if not isinstance(value, Wrap) else value
        return [*pre, T.Assign((t,), value)]

    def incdec(self, s):
        pre = []
        target = [c for c in comps(s) if c["t"] != "OPERATION_REFERENCE"][0]
        got = self.target(target, pre)
        if got is None or base(got[1]) not in BITS:
            return [T.Do(self.unknown([], "++ or -- on something that is not a local integer, property or array item"))]
        t, tt = got
        op = "add" if self.opname(s) == "PLUSPLUS" else "sub"
        return [*pre, T.Assign((t,), self.wrap(tt, T.Op(op, t, T.Const(1))))]

    def when(self, s):
        """when without fall-through: a chain of if. A subject is evaluated once."""
        subject = None
        entries = [c for c in comps(s) if c["t"] == "WHEN_ENTRY"]
        pre = []
        subj_nodes = [c for c in comps(s) if c["t"] not in ("WHEN_ENTRY",)]
        if subj_nodes:
            x = subj_nodes[0]
            if x["t"] == "PROPERTY":
                return self.unknown_stmt(s, "when with a val subject")
            e, st = self.ex(x)
            n = self.temp(st)
            pre.append(T.Assign((T.Name(n, "local"),), e))
            subject = (T.Name(n, "local"), st)
        chain = ()
        for entry in reversed(entries):
            conds = [c for c in comps(entry) if c["t"].startswith("WHEN_CONDITION")]
            body_nodes = [c for c in comps(entry) if not c["t"].startswith("WHEN_CONDITION")]
            body = ()
            if body_nodes:
                b = body_nodes[-1]
                body = self.block(b) if b["t"] == "BLOCK" else tuple(self.stmt(b))
            if not conds:                      # else
                chain = body
                continue
            tests = []
            for c in conds:
                got = self.when_cond(c, subject)
                if got is None:
                    return self.unknown_stmt(s, "when with an is, in or other condition")
                tests.append(got)
            test = tests[0] if len(tests) == 1 else T.Logic("or_value", tuple(tests))
            chain = (T.If(test, body, chain),)
        return pre + list(chain)

    def when_cond(self, c, subject):
        if c["t"] != "WHEN_CONDITION_WITH_EXPRESSION":
            return None
        e, t = self.ex(comps(c)[0])
        if subject is None:
            return e if isinstance(e, (T.Cmp, T.Logic, T.Un, T.IsKind)) else T.Prim("truth", (e,))
        s, st = subject
        if promote(st, t) in NUMBERS or base(st) == base(t) == "Char":
            return T.Cmp(s, ("eq",), (e,))
        if isinstance(e, T.Const) and e.v is None:
            return T.Cmp(s, ("same",), (e,))
        return None

    def for_(self, s):
        p = first(s, "VALUE_PARAMETER")
        rng = first(s, "LOOP_RANGE")
        body = first(s, "BODY")
        if p is None or first(p, "IDENTIFIER") is None:
            return self.unknown_stmt(s, "for with a destructuring variable")
        name = leaf(first(p, "IDENTIFIER"))
        seq, et = self.range(comps(rng)[0])
        self.env[name] = et
        return [T.For(T.Name(name, "local"), seq, self.body(body), ())]

    def range(self, x):
        """The sequence of a for loop: (node, type of its items)."""
        if x["t"] == "PARENTHESIZED":
            return self.range(comps(x)[0])
        op = self.opname(x) if x["t"] == "BINARY_EXPRESSION" else None
        if op == "step":
            inner, k = comps(x)[0], comps(x)[-1]
            seq, et = self.range(inner)
            kv, _ = self.ex(k)
            if not (isinstance(seq, T.Prim) and seq.op == "range"):
                return self.unknown([seq, kv], "step on a progression that is not a range of this module"), et
            if not (isinstance(kv, T.Const) and type(kv.v) is int and kv.v > 0):
                return self.unknown([*seq.args, kv], "step k with k not a positive literal: Kotlin throws IllegalArgumentException if k <= 0"), et
            lo, hi = seq.args[:2] if len(seq.args) > 1 else (T.Const(0), seq.args[0])
            st = seq.args[2].v if len(seq.args) == 3 else 1
            return T.Prim("range", (lo, hi, T.Const(st * kv.v))), et
        if op in ("until", "RANGE_UNTIL", "RANGE", "downTo"):
            a, ta = self.ex(comps(x)[0])
            b, tb = self.ex(comps(x)[-1])
            # until, downTo and .. that a for loop can iterate exist only for integers and Char, with both sides of one
            # family; so one side of known integral type is enough (Char is its code here)
            t = promote(ta, tb) or next((base(x) for x in (ta, tb) if base(x) in NUMBERS | {"Char"}), None)
            if t not in NUMBERS | {"Char"}:
                return self.unknown([a, b], "range whose ends are both of unknown type"), t
            if op == "RANGE" and "closed as until" not in ACTIVE:
                return T.Prim("range", (a, T.Op("add", b, T.Const(1)))), t
            if op == "downTo":
                end = T.Op("sub", b, T.Const(1)) if "downTo off by one" not in ACTIVE else b
                return T.Prim("range", (a, end, T.Const(-1))), t
            if isinstance(a, T.Const) and a.v == 0:
                return T.Prim("range", (b,)), t      # range(n), as Python and the Java lowering spell it
            return T.Prim("range", (a, b)), t
        if x["t"] == "DOT_QUALIFIED_EXPRESSION" and text(comps(x)[-1]) == "indices":
            o, ot = self.ex(comps(x)[0])
            return T.Prim("range", (T.Prim("len", (o,)),)), "Int"
        e, t = self.ex(x)
        return e, element(t)

    def try_(self, s):
        body = self.block(first(s, "BLOCK"))
        handlers = []
        for c in comps(s):
            if c["t"] == "CATCH":
                plist = first(c, "VALUE_PARAMETER_LIST")
                p = comps(plist)[0] if plist and comps(plist) else None
                pname = leaf(first(p, "IDENTIFIER")) if p else None
                self.env[pname] = None
                handlers.append(((T.Name(type_of(first(p, "TYPE_REFERENCE")) or "?", "global"),), pname, self.block(first(c, "BLOCK"))))
        fin = first(s, "FINALLY")
        final = self.block(first(fin, "BLOCK")) if fin else ()
        return [T.Try(body, tuple(handlers), (), final)]

    # ---- expressions: (node, type)
    def test(self, x):
        e, t = self.ex(x)
        if isinstance(e, (T.Cmp, T.IsKind, T.Logic)) or isinstance(e, T.Un) and e.op == "not" or \
                isinstance(e, T.Const) and isinstance(e.v, bool):
            return e
        return T.Prim("truth", (e,))

    def ex(self, x):
        e, t = self.ex_(x)
        mark(e, self.at(x))
        return e, t

    def ex_(self, x):
        t = x["t"]
        if t == "PARENTHESIZED":
            return self.ex(comps(x)[0])
        if t == "INTEGER_CONSTANT":
            got = int_literal(leaf(kids(x)[0]))
            if got is None:
                return self.unknown([], "unsigned literal"), None
            return T.Const(got[0]), got[1]
        if t == "CHARACTER_CONSTANT":
            v = char_literal(leaf(kids(x)[0]))
            return (T.Const(v), "Char") if v is not None else (self.unknown([], "char literal"), "Char")
        if t == "BOOLEAN_CONSTANT":
            return T.Const(leaf(kids(x)[0]) == "true"), "Boolean"
        if t == "NULL":
            return T.Const(None), "Nothing?"
        if t == "FLOAT_CONSTANT":
            return self.unknown([], "a floating-point literal: IEEE 754 is not modelled"), "Double"
        if t == "STRING_TEMPLATE":
            return self.string(x)
        if t == "REFERENCE_EXPRESSION":
            n = leaf(first(x, "IDENTIFIER")) or text(x)
            if n in self.env:
                return T.Name(n, "local"), self.env[n]
            if n in self.props:
                return T.Name(n, "global"), self.props[n][0]
            return T.Name(n, "global"), None
        if t == "THIS_EXPRESSION":
            return T.Name("this", "local"), self.env.get("this")
        if t == "BINARY_EXPRESSION":
            return self.binary_expr(x)
        if t == "PREFIX_EXPRESSION":
            op = self.opname(x)
            e, et = self.ex([c for c in comps(x) if c["t"] != "OPERATION_REFERENCE"][0])
            if op == "EXCL":
                return T.Un("not", e if isinstance(e, (T.Cmp, T.Logic, T.Un, T.IsKind)) else T.Prim("truth", (e,))), "Boolean"
            if op == "MINUS" and isinstance(e, T.Const) and type(e.v) is int and et in NUMBERS:
                return T.Const(-e.v), et              # -1 is a literal, as in Java (no width is lost: -2147483648 is fine)
            if op == "MINUS" and promote(et, et) in NUMBERS:
                return self.wrap(promote(et, et), T.Un("neg", e)), promote(et, et)
            if op == "PLUS" and promote(et, et) in NUMBERS:
                return e, promote(et, et)
            if op in ("PLUSPLUS", "MINUSMINUS"):
                return self.unknown([e], "++ or -- inside an expression"), et
            return self.unknown([e], f"prefix {op} on a {et or 'value of unknown type'}"), None
        if t == "POSTFIX_EXPRESSION":
            op = self.opname(x)
            inner = [c for c in comps(x) if c["t"] != "OPERATION_REFERENCE"][0]
            e, et = self.ex(inner)
            if op == "EXCLEXCL":
                n = self.temp(base(et))
                w = T.Walrus(n, e)
                return T.Choose(T.Cmp(w, ("same",), (T.Const(None),)),
                                self.unknown([], "!! on null throws NullPointerException"), T.Name(n, "local")), base(et)
            return self.unknown([e], "++ or -- inside an expression"), et
        if t == "SAFE_ACCESS_EXPRESSION":
            r, sel = comps(x)[0], comps(x)[-1]
            o, ot = self.ex(r)
            n = self.temp(base(ot))
            w = T.Walrus(n, o)
            got, gt = self.select(T.Name(n, "local"), base(ot), sel)
            return T.Choose(T.Cmp(w, ("same",), (T.Const(None),)), T.Const(None), got), (base(gt) + "?" if gt else None)
        if t == "DOT_QUALIFIED_EXPRESSION":
            r, sel = comps(x)[0], comps(x)[-1]
            if r["t"] == "REFERENCE_EXPRESSION" and sel["t"] == "REFERENCE_EXPRESSION":
                key = (text(r), text(sel))
                if key in CONSTANTS and key[0] not in self.env:
                    v, ct = CONSTANTS[key]
                    return T.Const(v), ct
                if key[0] == "kotlin" or key[0][:1].isupper() and key[0] not in self.env and key[0] not in self.props:
                    return T.Name(f"{key[0]}.{key[1]}", "global"), None
            if r["t"] == "REFERENCE_EXPRESSION" and text(r) == "kotlin" or text(r) == "kotlin . math" or text(r) == "Math":
                if sel["t"] == "CALL_EXPRESSION":
                    return self.call(sel, qualified=text(r))
            o, ot = self.ex(r)
            return self.select(o, ot, sel)
        if t == "CALL_EXPRESSION":
            return self.call(x)
        if t == "ARRAY_ACCESS_EXPRESSION":
            a, at = self.ex(comps(x)[0])
            idx = comps(first(x, "INDICES"))
            if len(idx) != 1:
                return self.unknown([a] + [self.ex(i)[0] for i in idx], "get with several indices"), None
            i, it = self.ex(idx[0])
            return T.Item(a, i), element(at)
        if t == "IF":
            c = first(x, "CONDITION")
            then, other = first(x, "THEN"), first(x, "ELSE")
            if then is None or other is None:
                return self.unknown([], "if without else as a value"), None
            a, ta = self.value_of(then)
            b, tb = self.value_of(other)
            if a is None or b is None:
                for n in self.stores(x):
                    self.env.setdefault(n, None)
                return self.unknown([self.test(comps(c)[0])], "if with blocks as a value"), None
            rt = ta if base(ta) == base(tb) else promote(ta, tb)
            return T.Choose(self.test(comps(c)[0]), a, b), rt
        if t == "BINARY_WITH_TYPE":
            e, et = self.ex(comps(x)[0])
            tt = type_of(comps(x)[-1])
            return e, tt                         # a cast: the same value, or ClassCastException
        if t == "IS_EXPRESSION":
            e, _ = self.ex(comps(x)[0])
            return T.IsKind(e, ()), "Boolean"
        if t in ("LAMBDA_EXPRESSION", "CALLABLE_REFERENCE", "OBJECT_LITERAL", "ANONYMOUS_INITIALIZER"):
            names = tuple(sorted(self.idents(x) & set(self.env)))
            self.report.append(("later", "lambda, reference or object: checked on its own"))
            return T.Later((), (), (), names), None
        if t == "WHEN":
            for n in self.stores(x):
                self.env.setdefault(n, None)
            return self.unknown([], "when as a value"), None
        if t in ("RETURN", "THROW", "BREAK", "CONTINUE"):
            return self.unknown([], f"{t.lower()} inside an expression"), "Nothing"
        if t == "TRY":
            for n in self.stores(x):
                self.env.setdefault(n, None)
            return self.unknown([], "try as a value"), None
        return self.unknown([], f"expression {t}"), None

    def value_of(self, n):
        inner = comps(n)
        if len(inner) == 1 and inner[0]["t"] != "BLOCK":
            return self.ex(inner[0])
        if len(inner) == 1 and inner[0]["t"] == "BLOCK" and len(comps(inner[0])) == 1 and comps(inner[0])[0]["t"] not in (
                "PROPERTY", "RETURN", "THROW", "BREAK", "CONTINUE", "IF", "WHEN", "FOR", "WHILE", "DO_WHILE"):
            return self.ex(comps(inner[0])[0])
        return None, None

    def idents(self, x, out=None):
        out = set() if out is None else out
        if x.get("t") == "IDENTIFIER":
            out.add(x.get("x"))
        for c in kids(x):
            self.idents(c, out)
        return out

    def string(self, x):
        parts, reads = [], []
        for c in comps(x):
            if c["t"] == "LITERAL_STRING_TEMPLATE_ENTRY":
                parts.append(text(c))
            elif c["t"] == "ESCAPE_STRING_TEMPLATE_ENTRY":
                s = text(c)
                parts.append(chr(int(s[2:6], 16)) if s.startswith("\\u") else chr(ESC.get(s[1:2], 63)))
            elif c["t"] in ("SHORT_STRING_TEMPLATE_ENTRY", "LONG_STRING_TEMPLATE_ENTRY"):
                inner = comps(c)
                reads += [self.ex(i)[0] for i in inner]
        if reads:
            return T.Make("text", tuple(reads)), "String"
        s = "".join(parts)
        if any(ord(ch) > 0xFFFF for ch in s):
            return self.unknown([], "a string literal outside the BMP: its length counts UTF-16 units"), "String"
        return T.Const(s), "String"

    def binary_expr(self, x):
        op = self.opname(x)
        left, right = comps(x)[0], comps(x)[-1]
        if op in ("EQ", *COMPOUND):
            for n in self.stores(x):
                self.env.setdefault(n, None)
            return self.unknown([], "assignment inside an expression"), None
        if op == "ELVIS":
            a, ta = self.ex(left)
            n = self.temp(base(ta))
            b, tb = self.ex(right)
            got = T.Choose(T.Cmp(T.Walrus(n, a), ("notsame",), (T.Const(None),)), T.Name(n, "local"), b)
            return got, base(ta) if base(ta) == base(tb) or tb == "Nothing" else None
        if op in ("ANDAND", "OROR"):
            return T.Logic("and_value" if op == "ANDAND" else "or_value", (self.test(left), self.test(right))), "Boolean"
        if op in ("in", "NOT_IN", "!in"):
            e, _ = self.ex(left)
            r, _ = self.ex(right)
            return self.unknown([e, r], "in: a call of contains"), "Boolean"
        if op in ("RANGE", "RANGE_UNTIL", "until", "downTo", "step"):
            got, _ = self.range(x)
            return got, None
        a, ta = self.ex(left)
        b, tb = self.ex(right)
        if op in COMPARE:
            c = COMPARE[op]
            if c in ("same", "notsame"):
                return T.Cmp(a, (c,), (b,)), "Boolean"
            if isinstance(b, T.Const) and b.v is None or isinstance(a, T.Const) and a.v is None:
                return T.Cmp(a, ("same" if c == "eq" else "notsame",), (b,)), "Boolean"
            known = promote(ta, tb) in NUMBERS or base(ta) == base(tb) in ("Char", "Boolean")
            if not known:
                return self.unknown([a, b], "comparison of values of unknown type: compareTo or equals may run any code"), "Boolean"
            return T.Cmp(a, (c,), (b,)), "Boolean"
        if op in ARITH or op in INFIX:
            return self.binary(op, a, ta, b, tb)
        return self.unknown([a, b], f"infix call {op}"), None

    def binary(self, op, a, ta, b, tb):
        """Operator op (a PSI token or an infix name) on lowered operands: (node, type)."""
        A, B = base(ta), base(tb)
        if op == "PLUS" and A == "String":
            return T.Make("text", (a, b)), "String"
        if A == "Char" or B == "Char":                    # Char - Char is Int; Char + Int and Char - Int are Char
            if op == "MINUS" and A == B == "Char":
                return T.Op("sub", a, b), "Int"
            if op in ("PLUS", "MINUS") and A == "Char" and B in NUMBERS:
                return Wrap(16, False, T.Op("add" if op == "PLUS" else "sub", a, b)), "Char"
            return self.unknown([a, b], f"{op} on a Char"), None
        if op in INFIX:
            name = INFIX[op]
            if A not in NUMBERS or (name in ("shl", "ashr", "lshr") and B not in NUMBERS):
                return self.unknown([a, b], f"{op} on a {ta or 'value of unknown type'}"), None
            if name in ("bitand", "bitor", "bitxor"):
                return T.Op(name, a, b), A if A == B else None
            t = "Long" if A == "Long" else "Int"
            w = BITS[t]
            count = T.Op("bitand", b, T.Const(w - 1)) if "unmasked shift" not in ACTIVE else b
            if name == "lshr" and "ushr as shr" in ACTIVE:
                name = "ashr"
            if name == "lshr":
                return self.wrap(t, T.Op("ashr", T.Op("bitand", a, T.Const(2**w - 1)), count)), t
            if name == "ashr":
                return T.Op("ashr", a, count), t
            return self.wrap(t, T.Op("shl", a, count)), t
        t = promote(ta, tb)
        if t is None:
            return self.unknown([a, b], f"{ARITH.get(op, op)} with an operand of unknown type"), None
        if t in FLOATS:
            return self.unknown([a, b], "floating-point arithmetic: IEEE 754 is not modelled"), t
        name = ARITH[op]
        if "floor for trunc" in ACTIVE and name in ("truncdiv", "truncmod"):
            name = name.replace("trunc", "floor")
        e = T.Op(name, a, b)
        if name in ("truncdiv", "truncmod"):
            self.report.append(("shared", name))
        return (self.wrap(t, e) if name in WRAPS else e), t

    def args(self, call):
        al = first(call, "VALUE_ARGUMENT_LIST")
        out = []
        for v in comps(al) if al else []:
            if v["t"] == "VALUE_ARGUMENT":
                inner = [c for c in comps(v) if c["t"] != "VALUE_ARGUMENT_NAME"]
                if first(v, "VALUE_ARGUMENT_NAME") or any(c.get("t") == "MUL" for c in kids(v)):
                    out.append((None, None))
                    continue
                out.append(self.ex(inner[0]) if inner else (None, None))
        if first(call, "LAMBDA_ARGUMENT"):
            out.append((T.Later((), (), (), ()), None))
        return out

    def call(self, x, qualified=None):
        ref = first(x, "REFERENCE_EXPRESSION")
        name = text(ref) if ref else None
        got = self.args(x)
        nodes = tuple(a for a, _ in got if a is not None)
        types = [t for _, t in got]
        if any(a is None for a, _ in got):
            return self.unknown(nodes, "call with named or spread arguments"), None
        if name in ("minOf", "maxOf") and len(nodes) == 2 and all(base(t) in NUMBERS for t in types):
            return T.Prim("min" if name == "minOf" else "max", nodes), promote(*types)
        if name == "abs" and len(nodes) == 1 and base(types[0]) in NUMBERS:
            t = promote(types[0], types[0])
            return self.wrap(t, T.Prim("abs", nodes)), t
        if qualified == "Math" and name in ("floorDiv", "floorMod") and len(nodes) == 2 and all(base(t) in NUMBERS for t in types):
            t = promote(*types)
            e = T.Op("floordiv" if name == "floorDiv" else "floormod", *nodes)
            return (self.wrap(t, e) if name == "floorDiv" else e), t
        if name in ARRAYS and len(nodes) == 1 and base(types[0]) in NUMBERS:
            n = nodes[0]
            fill = T.Const(False if name == "BooleanArray" else 0)
            made = T.Op("mul", T.Make("list", (fill,)), n)
            if isinstance(n, (T.Name, T.Const)):
                return T.Choose(T.Cmp(n, ("lt",), (T.Const(0),)),
                                self.unknown([], "new array of negative size throws NegativeArraySizeException"), made), name
        if name in ("intArrayOf", "longArrayOf", "listOf", "mutableListOf", "arrayOf"):
            et = {"intArrayOf": "IntArray", "longArrayOf": "LongArray"}.get(name, "List")
            return T.Make("list", nodes), et
        return self.unknown(nodes, "call of a function (no project resolution yet)", f"the result of {name}()"), None

    def select(self, o, ot, sel):
        """o.sel, where o is lowered and sel is a REFERENCE_EXPRESSION or CALL_EXPRESSION."""
        B = base(ot)
        if sel["t"] == "REFERENCE_EXPRESSION":
            n = text(sel)
            if n == "size" and (B in ARRAYS or B in LISTS):
                return T.Prim("len", (o,)), "Int"
            if n == "length" and B == "String":
                return T.Prim("len", (o,)), "Int"
            if n == "lastIndex" and (B in ARRAYS or B in LISTS or B == "String"):
                return T.Op("sub", T.Prim("len", (o,)), T.Const(1)), "Int"
            if n == "code" and B == "Char":
                return o, "Int"
            if n == "indices" and (B in ARRAYS or B in LISTS or B == "String"):
                return T.Prim("range", (T.Prim("len", (o,)),)), None
            return T.Attr(o, n), None
        if sel["t"] != "CALL_EXPRESSION":
            return self.unknown([o], f"selector {sel['t']}"), None
        ref = first(sel, "REFERENCE_EXPRESSION")
        name = text(ref) if ref else None
        got = self.args(sel)
        if any(a is None for a, _ in got):
            return self.unknown([o], "call with named or spread arguments"), None
        nodes = tuple(a for a, _ in got)
        types = [t for _, t in got]
        conv = {"toInt": "Int", "toLong": "Long", "toShort": "Short", "toByte": "Byte", "toChar": "Char"}
        if name in conv and not nodes:
            if B in NUMBERS or B == "Char":
                to = conv[name]
                if BITS[to] >= BITS[B] and (to != "Char" and B != "Char" or to == B):
                    return o, to
                return self.wrap(to, o), to
            return self.unknown([o], f"{name} of a {ot or 'value of unknown type'}"), conv[name]
        if name == "inv" and not nodes and B in NUMBERS:
            return T.Un("inv", o), B
        if B in NUMBERS and len(nodes) == 1 and base(types[0]) in NUMBERS:
            t = promote(ot, types[0])
            if name == "floorDiv":
                return self.wrap(t, T.Op("floordiv", o, nodes[0])), t
            if name == "mod":
                return T.Op("floormod", o, nodes[0]), base(types[0]) if t == "Long" and base(types[0]) == "Int" else t
            if name == "rem":
                self.report.append(("shared", "truncmod"))
                return T.Op("truncmod", o, nodes[0]), t
            if name == "div":
                self.report.append(("shared", "truncdiv"))
                return self.wrap(t, T.Op("truncdiv", o, nodes[0])), t
            if name in ("coerceAtLeast", "coerceAtMost"):
                return T.Prim("max" if name == "coerceAtLeast" else "min", (o, nodes[0])), t
        if name == "get" and len(nodes) == 1 and (B in ARRAYS or B in LISTS):
            return T.Item(o, nodes[0]), element(ot)
        return T.Method(o, name, nodes), None


def props_of(container):
    """name -> (type, constant or None) of the properties in a class body or file: a `const val` set to a literal."""
    out = {}
    for p in comps(container):
        if p["t"] != "PROPERTY":
            continue
        name = leaf(first(p, "IDENTIFIER"))
        t = type_of(first(p, "TYPE_REFERENCE"))
        mods = first(p, "MODIFIER_LIST")
        const = mods is not None and "const" in text(mods).split()
        v = None
        eq = [i for i, c in enumerate(kids(p)) if c["t"] == "EQ"]
        if eq:
            init = kids(p)[eq[0] + 1]
            if init["t"] == "INTEGER_CONSTANT":
                got = int_literal(leaf(kids(init)[0]))
                if got:
                    t = t or got[1]
                    v = got[0] if const else None
            elif init["t"] == "BOOLEAN_CONSTANT":
                t = t or "Boolean"
                v = (leaf(kids(init)[0]) == "true") if const else None
        out[name] = (t, v)
    return out


def kotlin_functions(tree):
    """(qualified name, checking tree, report) of every function with a body, in classes and objects too."""
    out = []

    def walk(container, path, props):
        for c in comps(container):
            t = c["t"]
            if t == "FUNCTION" and (first(c, "BLOCK") or first(c, "EQ")):
                name = leaf(first(c, "IDENTIFIER")) or "<anon>"
                low = Lowering(props, ".".join(path))
                f = number_sites(low.function(c, ".".join(path + (name,))))
                out.append((f.name, f, low.report))
            elif t in ("CLASS", "OBJECT_DECLARATION"):
                body = first(c, "CLASS_BODY")
                name = leaf(first(c, "IDENTIFIER")) or "<companion>"
                if body:
                    walk(body, path + (name,), {**props, **props_of(body)})
    walk(tree, (), props_of(tree))
    return out

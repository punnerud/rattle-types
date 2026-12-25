"""Java (the javac tree of jvm/TreeDump.java) to the checking tree (shared/tree.py). Every method gets a tree;
nothing is rejected. What this module cannot express becomes `Unknown(reads, why)` or `UnknownStmt`, with the reason.

There are two lowerings. `Lowering` reads javac's parse tree alone (jvm/TreeDump.java): types come from the
declarations in the method and its class only (parameters, locals, `var` from the initializer, fields, literals and the
operators), so a method call or a field of another class has no known type, and an operator on it is Unknown.
`Attributed` reads the tree after javac's own attribution (jvm/AttrDump.java, javaport/resolve.py): every expression
has javac's static type, every name and call javac's symbol. It is used whenever the tree has them; see its docstring
for what it lowers and what it refuses by name.

The rules are those of javaport/rules.py. Width: a result that can leave its width is wrapped in `Wrap`; division is
`truncdiv` / `truncmod`; shift counts are masked; an index counts from the start (the Language says so); a reference
may be null, so no parameter of a reference type gets a declared kind.
"""
from shared import tree as T
from shared.types import Ty
from .proposed import Wrap, number_sites
from .planted import ACTIVE
from .rules import INT_BITS, SIGNED
from . import resolve as R

INTEGRAL = set(INT_BITS)
NUMERIC = INTEGRAL | {"float", "double"}
ARITH = {"PLUS": "add", "MINUS": "sub", "MULTIPLY": "mul", "DIVIDE": "truncdiv", "REMAINDER": "truncmod",
         "AND": "bitand", "OR": "bitor", "XOR": "bitxor", "LEFT_SHIFT": "shl", "RIGHT_SHIFT": "ashr",
         "UNSIGNED_RIGHT_SHIFT": "lshr"}
COMPARE = {"LESS_THAN": "lt", "GREATER_THAN": "gt", "LESS_THAN_EQUAL": "le", "GREATER_THAN_EQUAL": "ge",
           "EQUAL_TO": "eq", "NOT_EQUAL_TO": "ne"}
COMPOUND = {k + "_ASSIGNMENT": k for k in ARITH}
WRAPS = {"add", "sub", "mul", "truncdiv", "floordiv", "shl", "lshr", "neg", "abs"}     # may leave the width
CONSTANTS = {("Integer", "MAX_VALUE"): (2**31 - 1, "int"), ("Integer", "MIN_VALUE"): (-2**31, "int"),
             ("Long", "MAX_VALUE"): (2**63 - 1, "long"), ("Long", "MIN_VALUE"): (-2**63, "long"),
             ("Short", "MAX_VALUE"): (2**15 - 1, "short"), ("Short", "MIN_VALUE"): (-2**15, "short"),
             ("Byte", "MAX_VALUE"): (127, "byte"), ("Byte", "MIN_VALUE"): (-128, "byte"),
             ("Character", "MAX_VALUE"): (0xFFFF, "char"), ("Character", "MIN_VALUE"): (0, "char"),
             ("Integer", "SIZE"): (32, "int"), ("Long", "SIZE"): (64, "int")}
LOOPS = ("FOR_LOOP", "ENHANCED_FOR_LOOP", "WHILE_LOOP", "DO_WHILE_LOOP")


def tname(t):
    """A type node as text: int, long[], String, List; None if not a plain type."""
    if t is None:
        return None
    k = t["k"]
    if k == "PRIMITIVE_TYPE":
        return t["primitiveTypeKind"].lower()
    if k == "ARRAY_TYPE":
        inner = tname(t["type"])
        return inner + "[]" if inner else None
    if k == "IDENTIFIER":
        return t["name"]
    if k == "MEMBER_SELECT":
        inner = tname(t["expression"])
        return f"{inner}.{t['identifier']}" if inner else None
    if k == "PARAMETERIZED_TYPE":
        return tname(t["type"])
    if k == "ANNOTATED_TYPE":
        return tname(t["underlyingType"])
    return None


def kind_of(t, nullable=True):
    """The shared kind of a declared type, or None. A reference may be null in Java, so it gets none."""
    if t in INTEGRAL:
        return "int"
    if t == "boolean":
        return "bool"
    if t in ("float", "double"):
        return "float"
    return None


def promote(a, b):
    """Binary numeric promotion, or None if either type is not known to be numeric."""
    if a not in NUMERIC or b not in NUMERIC:
        return None
    for t in ("double", "float", "long"):
        if t in (a, b):
            return t
    return "int"


def unary(a):
    return None if a not in NUMERIC else a if a in ("double", "float", "long") else "int"


def span(t):
    b = INT_BITS[t]
    return (-(1 << (b - 1)), (1 << (b - 1)) - 1) if SIGNED[t] else (0, (1 << b) - 1)


def fits(a, b):
    """Does every value of integral type a fit in type b?"""
    (lo, hi), (lo2, hi2) = span(a), span(b)
    return lo2 <= lo and hi <= hi2


def is_const_int(x):
    return isinstance(x, T.Const) and type(x.v) is int


class Lowering:
    def __init__(self, cls_fields=None, cls_name=""):
        self.fields = cls_fields or {}           # name -> (type, static final constant or None)
        self.cls = cls_name
        self.temps = 0
        self.report = []                         # (kind, reason): Unknown and needs-shared sites

    # ---- helpers
    def at(self, x):
        p = x.get("@") if isinstance(x, dict) else None
        return (p[0], p[1]) if p else (0, 0)

    def unknown(self, reads, why, x, shown="a value"):
        self.report.append(("unknown", why))
        return T.Unknown(tuple(reads), why, shown, at=self.at(x))

    def wrap(self, t, e, x):
        if t not in INT_BITS or "unbounded" in ACTIVE:
            return e
        return Wrap(INT_BITS[t], SIGNED[t] or ("char signed" in ACTIVE and t == "char"), e, at=self.at(x))

    def temp(self):
        self.temps += 1
        return f"$t{self.temps}"

    def vtype(self, v):
        """The declared type of a VARIABLE node, or None (`var`)."""
        return tname(v["type"]) if "var" not in v.get("javac", []) else None

    def odd(self, what, ta, tb):
        """The reason why an operator cannot be lowered on operands of these types."""
        return f"{what} with an operand of unknown type"

    def concat(self, a, ta, b, tb, x):
        """String + anything."""
        return T.Make("text", (a, b), at=self.at(x))

    # ---- a method
    def method(self, m):
        self.env = {}
        self.temps = 0
        self.report = []
        params = []
        for p in m["parameters"]:
            t = tname(p["type"])
            if "VARARGS" in p.get("javac", []) and t:
                pass                                  # the type is the array already
            self.env[p["name"]] = t
            params.append((p["name"], kind_of(t), "plain"))
        name = self.cls + "." + (m["name"] if m["name"] != "<init>" else "<init>")
        constants = {n: (kind_of(t), v) for n, (t, v) in self.fields.items() if v is not None and kind_of(t) in ("int", "bool")}
        body = self.block(m["body"]["statements"]) if m.get("body") else ()
        return T.Function(name, tuple(params), body, False, frozenset(), constants, at=self.at(m))

    def block(self, stmts):
        out = []
        for s in stmts:
            out += self.stmt(s)
        return tuple(out)

    def sub(self, s):
        """A statement as a block of its own."""
        return self.block(s["statements"]) if s["k"] == "BLOCK" else tuple(self.stmt(s))

    # ---- what a statement may do, read from the syntax
    def stores(self, x, out=None):
        """Local names that x may assign."""
        out = set() if out is None else out
        if isinstance(x, dict):
            k = x.get("k")
            if k == "VARIABLE":
                out.add(x["name"])
            if k in ("ASSIGNMENT", *COMPOUND) and x["variable"]["k"] == "IDENTIFIER":
                out.add(x["variable"]["name"])
            if k in ("PREFIX_INCREMENT", "PREFIX_DECREMENT", "POSTFIX_INCREMENT", "POSTFIX_DECREMENT") \
                    and x["expression"]["k"] == "IDENTIFIER":
                out.add(x["expression"]["name"])
            if k in ("CLASS", "LAMBDA_EXPRESSION"):    # they cannot assign the method's locals
                return out
            for v in x.values():
                self.stores(v, out)
        elif isinstance(x, list):
            for v in x:
                self.stores(v, out)
        return {n for n in out if n in self.env or True}

    def exits(self, x, loop=False, switch=False, out=None):
        """How x may leave the enclosing code: return, break, continue (to a loop outside x)."""
        out = set() if out is None else out
        if isinstance(x, dict):
            k = x.get("k")
            if k == "RETURN" or k == "THROW":
                out.add("return")
            elif k == "BREAK":
                if x["label"] or not (loop or switch):
                    out.add("break")
            elif k == "CONTINUE":
                if x["label"] or not loop:
                    out.add("continue")
            elif k in ("CLASS", "LAMBDA_EXPRESSION"):
                return out
            inner_loop = loop or k in LOOPS
            inner_switch = switch or k in ("SWITCH", "SWITCH_EXPRESSION")
            for key, v in x.items():
                if key != "@":
                    self.exits(v, inner_loop, inner_switch, out)
        elif isinstance(x, list):
            for v in x:
                self.exits(v, loop, switch, out)
        return out

    def unknown_stmt(self, x, why, reads=()):
        """A statement that is not lowered: anything may happen, it may assign the names that it stores to, and it
        may leave by each exit that its syntax has."""
        self.report.append(("unknown", why))
        at = self.at(x)
        stores = tuple(sorted(self.stores(x)))
        for n in stores:
            self.env.setdefault(n, None)
        u = T.UnknownStmt(tuple(reads), stores, why, at=at)
        ways = self.exits(x)
        if not ways:
            return [u]
        arms = [((), None, (u,))]
        for w in sorted(ways):
            end = {"return": T.Return(T.Unknown((), why, at=at), at=at), "break": T.Break(at=at), "continue": T.Continue(at=at)}[w]
            arms.append(((), None, (T.UnknownStmt((), stores, why, at=at), end)))
        return [T.Cases(T.Const(None, at=at), tuple(arms), at=at)]

    # ---- statements
    def stmt(self, s):
        k = s["k"]
        at = self.at(s)
        if k == "BLOCK":
            return list(self.block(s["statements"]))
        if k == "EMPTY_STATEMENT":
            return []
        if k == "VARIABLE":
            t = self.vtype(s)
            init = s.get("initializer")
            if init is None:
                self.env[s["name"]] = t
                return []
            e, et = self.ex(init)
            if t is None:
                t = et
            self.env[s["name"]] = t
            return [T.Assign((T.Name(s["name"], "local", at=at),), self.convert(e, et, t, init), at=at)]
        if k == "EXPRESSION_STATEMENT":
            return self.effect(s["expression"])
        if k == "IF":
            return [T.If(self.test(s["condition"]), self.sub(s["thenStatement"]),
                         self.sub(s["elseStatement"]) if s["elseStatement"] else (), at=at)]
        if k == "WHILE_LOOP":
            return [T.While(self.test(s["condition"]), self.sub(s["statement"]), (), at=at)]
        if k == "DO_WHILE_LOOP":
            first = self.temp()
            body = self.sub(s["statement"])
            check = T.If(T.Name(first, "local", at=at), (T.Assign((T.Name(first, "local", at=at),), T.Const(False, at=at), at=at),),
                         (T.If(self.test(s["condition"]), (), (T.Break(at=at),), at=at),), at=at)
            return [T.Assign((T.Name(first, "local", at=at),), T.Const(True, at=at), at=at),
                    T.While(T.Const(True, at=at), (check, *body), (), at=at)]
        if k == "FOR_LOOP":
            return self.for_loop(s)
        if k == "ENHANCED_FOR_LOOP":
            v = s["variable"]
            seq, st = self.ex(s["expression"])
            t = self.vtype(v) or (st[:-2] if st and st.endswith("[]") else None)
            self.env[v["name"]] = t
            return [T.For(T.Name(v["name"], "local", at=at), seq, self.sub(s["statement"]), (), at=at)]
        if k == "RETURN":
            e = s["expression"]
            return [T.Return(self.ex(e)[0] if e is not None else T.Const(None, at=at), at=at)]
        if k == "BREAK" and not s["label"]:
            return [T.Break(at=at)]
        if k == "CONTINUE" and not s["label"]:
            return [T.Continue(at=at)]
        if k == "THROW":
            return [T.Raise((self.ex(s["expression"])[0],), at=at)]
        if k == "TRY":
            return self.try_(s)
        if k == "SWITCH":
            return self.switch(s)
        if k == "SYNCHRONIZED":
            lock = self.ex(s["expression"])[0]
            return [T.Do(self.unknown((lock,), "synchronized: other threads may run here", s), at=at),
                    *self.block(s["block"]["statements"])]
        if k == "ASSERT":           # off unless the JVM runs with -ea, so nothing follows from it
            say = (T.Raise((), at=at),)
            return [T.Cases(T.Const(None, at=at), (((), None, ()), ((), None, (T.If(self.test(s["condition"]), (), say, at=at),))), at=at)]
        if k == "LABELED_STATEMENT":
            return self.unknown_stmt(s, "labeled statement")
        if k in ("CLASS", "INTERFACE", "ENUM", "RECORD"):
            return self.unknown_stmt(s, "local class")
        if k in ("BREAK", "CONTINUE"):
            return self.unknown_stmt(s, f"{k.lower()} with a label")
        return self.unknown_stmt(s, f"statement {k}")

    def try_(self, s):
        at = self.at(s)
        body = self.block(s["block"]["statements"])
        handlers = []
        for c in s["catches"]:
            p = c["parameter"]
            t = p["type"]
            types = t["typeAlternatives"] if t and t["k"] == "UNION_TYPE" else [t]
            self.env[p["name"]] = None
            handlers.append((tuple(T.Name(tname(x) or "?", "global", at=at) for x in types), p["name"],
                             self.block(c["block"]["statements"])))
        final = self.block(s["finallyBlock"]["statements"]) if s["finallyBlock"] else ()
        out = T.Try(body, tuple(handlers), (), final, at=at)
        if s["resources"]:
            reads, targets = [], []
            for r in s["resources"]:
                if r["k"] == "VARIABLE":
                    reads.append(self.ex(r["initializer"])[0])
                    targets.append(T.Name(r["name"], "local", at=at))
                    self.env[r["name"]] = tname(r["type"])
                else:
                    reads.append(self.ex(r)[0])
            self.report.append(("unknown", "try with resources: close() is unknown code"))
            return [T.With(tuple(reads), tuple(targets), (out,), at=at)]
        return [out]

    def switch(self, s):
        """A switch without fall-through, whose cases are constants or default, is a choice between its arms."""
        at = self.at(s)
        cases = s["cases"]
        sel, _ = self.ex(s["expression"])
        arms, default = [], False
        for i, c in enumerate(cases):
            if any(l["k"] == "DEFAULT_CASE_LABEL" for l in c["labels"]):
                default = True
            if any(l["k"] == "PATTERN_CASE_LABEL" for l in c["labels"]) or c.get("guard"):
                return self.unknown_stmt(s, "switch with patterns")
            if c["caseKind"] == "RULE":
                b = c["body"]
                if b["k"] == "BLOCK":
                    stmts = b["statements"]
                elif b["k"] in ("THROW", "EXPRESSION_STATEMENT"):
                    stmts = [b]
                else:
                    stmts = [{"k": "EXPRESSION_STATEMENT", "@": b.get("@"), "expression": b}]
                if self.exits({"k": "BLOCK", "statements": stmts}, loop=True) & {"break"} or self.breaks(stmts):
                    return self.unknown_stmt(s, "break inside a switch arm")
                arms.append(((), None, self.block(stmts)))
                continue
            stmts = list(c["statements"])
            if not stmts and i + 1 < len(cases):
                return self.unknown_stmt(s, "switch with fall-through")
            if stmts and stmts[-1]["k"] == "BREAK" and not stmts[-1]["label"]:
                stmts = stmts[:-1]
            elif i + 1 < len(cases) and not (stmts and stmts[-1]["k"] in ("RETURN", "THROW", "CONTINUE")):
                return self.unknown_stmt(s, "switch with fall-through")
            if self.breaks(stmts):
                return self.unknown_stmt(s, "break inside a switch arm")
            arms.append(((), None, self.block(stmts)))
        if not default:
            arms.append(((), None, ()))
        return [T.Cases(sel, tuple(arms), at=at)]

    def breaks(self, stmts):
        """Is there a break in these statements that would leave the switch (not one of an inner loop)?"""
        def go(x, inner):
            if isinstance(x, dict):
                k = x.get("k")
                if k == "BREAK" and not x["label"] and not inner:
                    return True
                if k in ("CLASS", "LAMBDA_EXPRESSION"):
                    return False
                deeper = inner or k in LOOPS or k in ("SWITCH", "SWITCH_EXPRESSION")
                return any(go(v, deeper) for key, v in x.items() if key != "@")
            if isinstance(x, list):
                return any(go(v, inner) for v in x)
            return False
        return go(stmts, False)

    def for_loop(self, s):
        at = self.at(s)
        init, cond, update, body = s["initializer"], s["condition"], s["update"], s["statement"]
        got = self.counting(init, cond, update, body)
        if got:
            name, lo, hi, step = got
            out = []
            lo_e = self.ex(lo)[0]
            self.env[name] = self.vtype(init[0])
            hi_e = self.ex(hi)[0]
            if step == -1 and cond["k"] == "GREATER_THAN_EQUAL":
                hi_e = T.Op("sub", hi_e, T.Const(1, at=at), at=at)
            elif step == 1 and cond["k"] == "LESS_THAN_EQUAL":
                hi_e = T.Op("add", hi_e, T.Const(1, at=at), at=at)
            args = (lo_e, hi_e) if step == 1 else (lo_e, hi_e, T.Const(-1, at=at))
            if step == 1 and isinstance(lo_e, T.Const) and lo_e.v == 0:
                args = (hi_e,)                       # range(n), as Python spells it: the same tree for the same loop
            out.append(T.For(T.Name(name, "local", at=at), T.Prim("range", args, at=at), self.sub(body), (), at=at))
            return out
        out = []
        for x in init:
            out += self.stmt(x)
        c = self.test(cond) if cond is not None else T.Const(True, at=at)
        steps = []
        for u in update:
            steps += self.stmt(u)
        inner = self.sub(body)
        if "continue" not in self.exits(body, loop=False) or not steps:
            return out + [T.While(c, (*inner, *steps), (), at=at)]
        # a continue goes to the update: run it at the top of every turn but the first
        first = self.temp()
        head = T.If(T.Name(first, "local", at=at), (T.Assign((T.Name(first, "local", at=at),), T.Const(False, at=at), at=at),),
                    tuple(steps), at=at)
        check = T.If(c, (), (T.Break(at=at),), at=at)
        return out + [T.Assign((T.Name(first, "local", at=at),), T.Const(True, at=at), at=at),
                      T.While(T.Const(True, at=at), (head, check, *inner), (), at=at)]

    def counting(self, init, cond, update, body):
        """for (int i = a; i < b; i++) with b fixed and i not assigned in the body: a range. Returns
        (name, a, b, step) or None. <= and >= only with a constant bound away from the end of the width, since
        i <= Integer.MAX_VALUE never ends in Java."""
        if len(init) != 1 or init[0]["k"] != "VARIABLE" or len(update) != 1 or cond is None:
            return None
        v = init[0]
        t = self.vtype(v)
        if t not in ("int", "long", "short", "byte") or v.get("initializer") is None:
            return None
        i = v["name"]
        if cond["k"] not in ("LESS_THAN", "LESS_THAN_EQUAL", "GREATER_THAN", "GREATER_THAN_EQUAL"):
            return None
        l, r = cond["leftOperand"], cond["rightOperand"]
        if l["k"] != "IDENTIFIER" or l["name"] != i:
            return None
        u = update[0]["expression"]
        step = None
        if u["k"] in ("POSTFIX_INCREMENT", "PREFIX_INCREMENT") and u["expression"]["k"] == "IDENTIFIER" and u["expression"]["name"] == i:
            step = 1
        if u["k"] in ("POSTFIX_DECREMENT", "PREFIX_DECREMENT") and u["expression"]["k"] == "IDENTIFIER" and u["expression"]["name"] == i:
            step = -1
        if u["k"] in ("PLUS_ASSIGNMENT", "MINUS_ASSIGNMENT") and u["variable"]["k"] == "IDENTIFIER" and u["variable"]["name"] == i \
                and u["expression"]["k"] == "INT_LITERAL" and u["expression"]["value"]["v"] == "1":
            step = 1 if u["k"] == "PLUS_ASSIGNMENT" else -1
        if step is None or (step == 1) != (cond["k"] in ("LESS_THAN", "LESS_THAN_EQUAL")):
            return None
        if self.stores(body) & {i}:
            return None
        if cond["k"] in ("LESS_THAN_EQUAL", "GREATER_THAN_EQUAL"):
            if r["k"] != "INT_LITERAL" or abs(int(r["value"]["v"])) >= 2**31 - 1:
                return None
        elif not self.fixed(r, body):
            return None
        return i, v["initializer"], r, step

    def fixed(self, r, body):
        """Does r have the same value at every test of the loop? A literal, a constant, a local that the body does
        not assign, or the length of an array held by such a local."""
        k = r["k"]
        changed = self.stores(body)
        if k == "INT_LITERAL":
            return True
        if k == "IDENTIFIER":
            if r["name"] in self.env:
                return r["name"] not in changed
            f = self.fields.get(r["name"])
            return f is not None and f[1] is not None
        if k == "MEMBER_SELECT" and r["identifier"] == "length" and r["expression"]["k"] == "IDENTIFIER":
            n = r["expression"]["name"]
            t = self.env.get(n)
            return n in self.env and t is not None and t.endswith("[]") and n not in changed
        if k == "PARENTHESIZED":
            return self.fixed(r["expression"], body)
        return False

    # ---- expressions for their effect
    def effect(self, x):
        k = x["k"]
        at = self.at(x)
        self.pre = []                  # stores into temporaries that a target needs first (see target)
        if k == "ASSIGNMENT":
            target = self.target(x["variable"], hoist=True)
            if target is None:
                return [T.Do(self.unknown([self.ex(x["expression"])[0]], "store into an expression that is not a local, field or array item", x), at=at)]
            t, tt = target
            e, et = self.ex(x["expression"])
            return [*self.pre, T.Assign((t,), self.convert(e, et, tt, x["expression"]), at=at)]
        if k in COMPOUND or k in ("PREFIX_INCREMENT", "PREFIX_DECREMENT", "POSTFIX_INCREMENT", "POSTFIX_DECREMENT"):
            got = self.update(x, hoist=True)
            if isinstance(got, T.Unknown):
                return [*self.pre, T.Do(got, at=at)]
            t, v = got
            return [*self.pre, T.Assign((t,), v, at=at)]
        return [T.Do(self.ex(x)[0], at=at)]

    def target(self, v, hoist=False):
        """A place to store: (node, its type), or None. hoist: an array or index with an effect is evaluated into a
        temporary first (in self.pre), which keeps Java's order: array, index, then the value, then the bounds check."""
        k = v["k"]
        at = self.at(v)
        if k == "IDENTIFIER":
            if v["name"] in self.env:
                return T.Name(v["name"], "local", at=at), self.env[v["name"]]
            return T.Name(v["name"], "global", at=at), self.fields.get(v["name"], (None, None))[0]
        if k == "ARRAY_ACCESS":
            # Java evaluates the array and the index before the value; a simple index is the same either way
            parts = []
            for key in ("expression", "index"):
                e, et = self.ex(v[key])
                if not self.simple(v[key]) and "value first" not in ACTIVE:
                    if not hoist:
                        return None
                    n = self.temp()
                    self.env[n] = et
                    self.pre.append(T.Assign((T.Name(n, "local", at=at),), e, at=at))
                    e = T.Name(n, "local", at=at)
                parts.append((e, et))
            (a, at_), (i, _) = parts
            return T.Item(a, i, at=at), (at_[:-2] if at_ and at_.endswith("[]") else None)
        if k == "MEMBER_SELECT" and v["expression"]["k"] == "IDENTIFIER" and v["expression"]["name"] == "this":
            return T.Name(v["identifier"], "global", at=at), self.fields.get(v["identifier"], (None, None))[0]
        if k == "PARENTHESIZED":
            return self.target(v["expression"])
        return None

    def simple(self, x):
        """An expression with no effect and no error: a name, a literal, or + - * of them."""
        k = x["k"]
        if k in ("IDENTIFIER", "INT_LITERAL", "LONG_LITERAL", "CHAR_LITERAL"):
            return True
        if k == "PARENTHESIZED":
            return self.simple(x["expression"])
        if k in ("PLUS", "MINUS", "MULTIPLY"):
            return self.simple(x["leftOperand"]) and self.simple(x["rightOperand"])
        return False

    def update(self, x, hoist=False):
        """x op= e, ++x, x++ and the like: (target, new value), or an Unknown. The new value has the cast to the
        target's own type that Java puts there."""
        k = x["k"]
        v = x["variable"] if k in COMPOUND else x["expression"]
        target = self.target(v, hoist)
        if target is None:
            reads = [self.ex(x["expression"])[0]] if k in COMPOUND else []
            return self.unknown(reads, "compound assignment to an expression that is not a local, field or array item", x)
        t, tt = target
        old = t
        if k in COMPOUND:
            op = COMPOUND[k]
            e, et = self.ex(x["expression"])
        else:
            op = "PLUS" if "INCREMENT" in k else "MINUS"
            e, et = T.Const(1, at=self.at(x)), "int"
        if tt == "String" and op == "PLUS":
            return t, self.concat(old, tt, e, et, x)
        if tt not in INTEGRAL:
            return self.unknown([old, e], f"compound assignment on a {tt or 'value of unknown type'}", x)
        value, vt = self.binary(op, old, tt, e, et, x)
        if vt is None:
            return self.unknown([old, e], self.odd("compound assignment", tt, et), x)
        if "no narrowing" in ACTIVE:
            return t, value
        return t, self.convert(value, vt, tt, x, cast=True)

    # ---- conversions
    def convert(self, e, et, t, x, cast=False):
        """The value e of type et, stored in a place of type t: widening keeps it; narrowing (a cast, or a compound
        assignment) wraps it; a conversion to or from floating point is not modelled."""
        if t is None or et is None or t == et:
            return e
        if t in INTEGRAL and et in INTEGRAL:
            if not fits(et, t):                      # narrowing: int to byte, long to int, int to char, char to short
                if is_const_int(e) and not cast:     # a constant that fits, as in `byte b = 10`
                    return e
                return self.wrap(t, e, x)
            return e                                 # widening keeps the value, cast or not
        if t in ("float", "double") or et in ("float", "double"):
            if t in NUMERIC and et in NUMERIC:
                return self.unknown([e], f"conversion from {et} to {t}", x)
        return e

    # ---- expressions: (node, type)
    def test(self, x):
        e, t = self.ex(x)
        if isinstance(e, (T.Cmp, T.IsKind, T.Logic)) or isinstance(e, T.Un) and e.op == "not" or \
                isinstance(e, T.Const) and isinstance(e.v, bool):
            return e
        return T.Prim("truth", (e,), at=e.at)

    def ex(self, x):
        k = x["k"]
        at = self.at(x)
        if k == "PARENTHESIZED":
            return self.ex(x["expression"])
        if k in ("INT_LITERAL", "LONG_LITERAL"):
            return T.Const(int(x["value"]["v"]), at=at), "int" if k == "INT_LITERAL" else "long"
        if k == "CHAR_LITERAL":
            return T.Const(int(x["value"]["v"]), at=at), "char"
        if k == "BOOLEAN_LITERAL":
            v = x["value"]
            return T.Const(v if isinstance(v, bool) else v["v"] == "true", at=at), "boolean"
        if k == "NULL_LITERAL":
            return T.Const(None, at=at), "null"
        if k == "STRING_LITERAL":
            s = x["value"]["v"]
            if any(ord(c) > 0xFFFF or 0xD800 <= ord(c) <= 0xDFFF for c in s):
                return self.unknown([], "a string literal with surrogates: Java counts UTF-16 units", x), "String"
            return T.Const(s, at=at), "String"
        if k in ("FLOAT_LITERAL", "DOUBLE_LITERAL"):
            return self.unknown([], "a floating-point literal: IEEE 754 is not modelled", x), k.split("_")[0].lower()
        if k == "IDENTIFIER":
            n = x["name"]
            if n in self.env:
                return T.Name(n, "local", at=at), self.env[n]
            if n in self.fields:
                return T.Name(n, "global", at=at), self.fields[n][0]
            return T.Name(n, "global", at=at), None
        if k in ARITH:
            a, ta = self.ex(x["leftOperand"])
            b, tb = self.ex(x["rightOperand"])
            got, t = self.binary(k, a, ta, b, tb, x)
            return got, t
        if k in COMPARE:
            return self.compare(x)
        if k in ("CONDITIONAL_AND", "CONDITIONAL_OR"):
            a, b = self.test(x["leftOperand"]), self.test(x["rightOperand"])
            return T.Logic("and_value" if k == "CONDITIONAL_AND" else "or_value", (a, b), at=at), "boolean"
        if k == "LOGICAL_COMPLEMENT":
            return T.Un("not", self.test(x["expression"]), at=at), "boolean"
        if k in ("UNARY_MINUS", "UNARY_PLUS", "BITWISE_COMPLEMENT"):
            e, t = self.ex(x["expression"])
            u = unary(t)
            if u not in INTEGRAL:
                return self.unknown([e], f"unary operator on a {t or 'value of unknown type'}", x), u
            if k == "UNARY_PLUS":
                return e, u
            if k == "BITWISE_COMPLEMENT":
                return T.Un("inv", e, at=at), u
            return self.wrap(u, T.Un("neg", e, at=at), x), u
        if k in ("PREFIX_INCREMENT", "PREFIX_DECREMENT", "POSTFIX_INCREMENT", "POSTFIX_DECREMENT"):
            return self.step_value(x)
        if k == "ASSIGNMENT" or k in COMPOUND:
            v = x["variable"]
            if v["k"] == "IDENTIFIER" and v["name"] in self.env:
                if k == "ASSIGNMENT":
                    e, et = self.ex(x["expression"])
                    return T.Walrus(v["name"], self.convert(e, et, self.env[v["name"]], x), at=at), self.env[v["name"]]
                got = self.update(x)
                if isinstance(got, T.Unknown):
                    return got, None
                return T.Walrus(v["name"], got[1], at=at), self.env[v["name"]]
            reads = [self.ex(x["expression"])[0]]
            return self.unknown(reads, "assignment inside an expression", x), None
        if k == "CONDITIONAL_EXPRESSION":
            c = self.test(x["condition"])
            a, ta = self.ex(x["trueExpression"])
            b, tb = self.ex(x["falseExpression"])
            t = ta if ta == tb else promote(ta, tb) if promote(ta, tb) in INTEGRAL else None
            return T.Choose(c, a, b, at=at), t
        if k == "TYPE_CAST":
            t = tname(x["type"])
            e, et = self.ex(x["expression"])
            if t in NUMERIC:
                if et not in NUMERIC:
                    return self.unknown([e], f"cast to {t} of a value of unknown type (unboxing)", x), t
                if t in ("float", "double") or et in ("float", "double"):
                    return self.unknown([e], f"conversion from {et} to {t}", x), t
                return self.convert(e, et, t, x, cast=True), t
            return e, t                          # a reference cast: the same object, or ClassCastException
        if k == "ARRAY_ACCESS":
            a, ta = self.ex(x["expression"])
            i, ti = self.ex(x["index"])
            return T.Item(a, i, at=at), (ta[:-2] if ta and ta.endswith("[]") else None)
        if k == "MEMBER_SELECT":
            return self.member(x)
        if k == "METHOD_INVOCATION":
            return self.call(x)
        if k == "NEW_ARRAY":
            return self.new_array(x)
        if k == "NEW_CLASS":
            reads = [self.ex(a)[0] for a in x["arguments"]]
            return self.unknown(reads, "new object (constructor call)", x, "a new object"), tname(x["identifier"])
        if k in ("LAMBDA_EXPRESSION", "MEMBER_REFERENCE"):
            names = tuple(sorted(self.names(x) & set(self.env)))
            self.report.append(("later", "lambda or method reference: its body is checked on its own"))
            return T.Later((), (), (), names, at=at), None
        if k == "INSTANCE_OF":
            e, _ = self.ex(x["expression"])
            if x.get("pattern") is not None:
                for n in self.stores(x["pattern"]):
                    self.env[n] = None
                return self.unknown([e], "instanceof with a pattern", x), "boolean"
            return T.IsKind(e, (), at=at), "boolean"
        if k == "SWITCH_EXPRESSION":
            sel, _ = self.ex(x["expression"])
            for n in self.stores(x):
                self.env.setdefault(n, None)
            return self.unknown([sel], "switch expression", x), None
        reads = []
        return self.unknown(reads, f"expression {k}", x), None

    def compare(self, x):
        k, at = x["k"], self.at(x)
        a, ta = self.ex(x["leftOperand"])
        b, tb = self.ex(x["rightOperand"])
        op = COMPARE[k]
        if k in ("EQUAL_TO", "NOT_EQUAL_TO"):
            if "null" in (ta, tb) or (ta not in NUMERIC | {"boolean"} and tb not in NUMERIC | {"boolean"} and ta and tb):
                op = "same" if k == "EQUAL_TO" else "notsame"
            elif not (ta in NUMERIC | {"boolean"} and tb in NUMERIC | {"boolean"}):
                return self.unknown([a, b], "== with an operand of unknown type: identity or value", x), "boolean"
        elif promote(ta, tb) is None:
            return self.unknown([a, b], self.odd("comparison", ta, tb), x), "boolean"
        return T.Cmp(a, (op,), (b,), at=at), "boolean"

    def names(self, x, out=None):
        out = set() if out is None else out
        if isinstance(x, dict):
            if x.get("k") == "IDENTIFIER":
                out.add(x["name"])
            for v in x.values():
                self.names(v, out)
        elif isinstance(x, list):
            for v in x:
                self.names(v, out)
        return out

    def binary(self, k, a, ta, b, tb, x):
        """An arithmetic operator on lowered operands: (node, type)."""
        at = self.at(x)
        if k == "PLUS" and "String" in (ta, tb):
            return self.concat(a, ta, b, tb, x), "String"
        if k in ("AND", "OR", "XOR") and ta == "boolean" and tb == "boolean":
            if k == "XOR":
                return T.Cmp(a, ("ne",), (b,), at=at), "boolean"
            return self.unknown([a, b], "boolean & or | (both operands run)", x), "boolean"
        op = ARITH[k]
        if op in ("shl", "ashr", "lshr"):
            t = unary(ta)
            if t not in INTEGRAL or unary(tb) not in INTEGRAL:
                return self.unknown([a, b], f"shift of a {ta or 'value of unknown type'}", x), t
            w = INT_BITS[t]
            count = T.Op("bitand", b, T.Const(w - 1, at=at), at=at) if "unmasked shift" not in ACTIVE else b
            if op == "lshr" and "ushr as shr" in ACTIVE:
                op = "ashr"
            if op == "lshr":
                return self.wrap(t, T.Op("ashr", T.Op("bitand", a, T.Const(2**w - 1, at=at), at=at), count, at=at), x), t
            if op == "ashr":
                return T.Op("ashr", a, count, at=at), t
            return self.wrap(t, T.Op("shl", a, count, at=at), x), t
        t = promote(ta, tb)
        if t is None:
            return self.unknown([a, b], self.odd(op, ta, tb), x), None
        if t in ("float", "double"):
            return self.unknown([a, b], "floating-point arithmetic: IEEE 754 is not modelled", x), t
        if "floor for trunc" in ACTIVE and op in ("truncdiv", "truncmod"):
            op = op.replace("trunc", "floor")
        e = T.Op(op, a, b, at=at)
        if op == "truncdiv":
            self.report.append(("shared", "truncdiv"))
        if op == "truncmod":
            self.report.append(("shared", "truncmod"))
        return (self.wrap(t, e, x) if op in WRAPS else e), t

    def step_value(self, x):
        """++i, i++ in an expression: the new value, or the old one, of a local."""
        k = x["k"]
        v = x["expression"]
        if v["k"] != "IDENTIFIER" or v["name"] not in self.env or self.env[v["name"]] not in INTEGRAL:
            return self.unknown([], "++ or -- inside an expression, on something that is not a local integer", x), None
        t = self.env[v["name"]]
        at = self.at(x)
        new = self.update(x)[1]
        w = T.Walrus(v["name"], new, at=at)
        if k.startswith("PREFIX"):
            return w, t
        back = T.Op("sub" if "INCREMENT" in k else "add", w, T.Const(1, at=at), at=at)
        return self.wrap(t if t != "char" else "char", back, x), t

    def member(self, x):
        at = self.at(x)
        e, n = x["expression"], x["identifier"]
        if e["k"] == "IDENTIFIER" and (e["name"], n) in CONSTANTS and e["name"] not in self.env:
            v, t = CONSTANTS[e["name"], n]
            return T.Const(v, at=at), t
        if e["k"] == "IDENTIFIER" and e["name"] == "this":
            return T.Name(n, "global", at=at), self.fields.get(n, (None, None))[0]
        if n == "length":
            o, t = self.ex(e)
            if t and t.endswith("[]"):
                return T.Prim("len", (o,), at=at), "int"
            return T.Attr(o, n, at=at), None
        if e["k"] == "IDENTIFIER" and e["name"] not in self.env and e["name"] not in self.fields and e["name"][:1].isupper():
            return T.Name(f"{e['name']}.{n}", "global", at=at), None      # a static field of another class
        o, _ = self.ex(e)
        return T.Attr(o, n, at=at), None

    def call(self, x):
        at = self.at(x)
        sel = x["methodSelect"]
        args = [self.ex(a) for a in x["arguments"]]
        nodes = tuple(a for a, _ in args)
        types = [t for _, t in args]
        if sel["k"] == "MEMBER_SELECT":
            q, name = sel["expression"], sel["identifier"]
            if q["k"] == "IDENTIFIER" and q["name"] == "Math" and "Math" not in self.env:
                got = self.math(name, nodes, types, x)
                if got:
                    return got
            o, ot = self.ex(q)
            if ot == "String" and name == "length" and not nodes:
                return T.Prim("len", (o,), at=at), "int"
            if ot == "String" and name == "charAt" and len(nodes) == 1:
                return T.Item(o, nodes[0], at=at), "char"
            if q["k"] == "IDENTIFIER" and q["name"] not in self.env and q["name"] not in self.fields and q["name"][:1].isupper():
                return self.unknown(nodes, "call of a static method of another class", x, f"the result of {q['name']}.{name}()"), None
            return T.Method(o, name, nodes, at=at), None
        if sel["k"] == "IDENTIFIER":
            return self.unknown(nodes, "call of a method of this class (no project resolution yet)", x, f"the result of {sel['name']}()"), None
        return self.unknown(nodes, "call of a computed method", x), None

    def math(self, name, nodes, types, x):
        at = self.at(x)
        if not all(t in ("int", "long", "short", "byte", "char") for t in types):
            return None
        t = "long" if "long" in types else "int"
        if name in ("floorDiv", "floorMod") and len(nodes) == 2:
            op = "floordiv" if name == "floorDiv" else "floormod"
            e = T.Op(op, *nodes, at=at)
            return (self.wrap(t, e, x) if op == "floordiv" else e), ("int" if name == "floorMod" and types[1] == "int" else t)
        if name == "abs" and len(nodes) == 1:
            return self.wrap(t, T.Prim("abs", nodes, at=at), x), t
        if name in ("min", "max") and len(nodes) == 2:
            return T.Prim(name, nodes, at=at), t
        if name in ("addExact", "subtractExact", "multiplyExact", "negateExact", "toIntExact", "incrementExact",
                    "decrementExact", "absExact"):
            return self.unknown(list(nodes), f"Math.{name} traps on overflow (ArithmeticException): ints that trap are not in shared", x), t
        return None

    def new_array(self, x):
        at = self.at(x)
        if x.get("initializers") is not None and (x.get("type") is None or True) and not x.get("dimensions"):
            items = tuple(self.ex(i)[0] for i in x["initializers"])
            t = tname(x["type"])
            return T.Make("list", items, at=at), (t + "[]" if t else None)
        dims = x.get("dimensions") or []
        t = tname(x["type"])
        if len(dims) == 1 and t in NUMERIC | {"boolean"}:
            n, nt = self.ex(dims[0])
            fill = T.Const(False if t == "boolean" else 0, at=at)
            made = T.Op("mul", T.Make("list", (fill,), at=at), n, at=at)
            if is_const_int(n) and n.v >= 0:
                return made, t + "[]"
            if isinstance(n, T.Name):
                neg = T.Cmp(n, ("lt",), (T.Const(0, at=at),), at=at)
                return T.Choose(neg, self.unknown([], "new array of negative size throws NegativeArraySizeException", x), made, at=at), t + "[]"
        reads = [self.ex(d)[0] for d in dims]
        return self.unknown(reads, "new array of objects, or of several dimensions, or of a computed size", x, "a new array"), (t + "[]" * max(1, len(dims)) if t else None)


def class_fields(cls):
    """name -> (type, constant value or None) of a class's fields; a constant is a static final field set to a literal."""
    out = {}
    for m in cls.get("members", []):
        if m["k"] != "VARIABLE" or "ENUM" in m.get("javac", []):
            continue
        t = tname(m["type"])
        flags = m["modifiers"]["flags"]
        v = None
        init = m.get("initializer")
        if "static" in flags and "final" in flags and init is not None:
            if init["k"] in ("INT_LITERAL", "LONG_LITERAL"):
                v = int(init["value"]["v"])
            elif init["k"] == "BOOLEAN_LITERAL":
                v = init["value"] if isinstance(init["value"], bool) else init["value"]["v"] == "true"
            elif init["k"] == "UNARY_MINUS" and init["expression"]["k"] in ("INT_LITERAL", "LONG_LITERAL"):
                v = -int(init["expression"]["value"]["v"])
        out[m["name"]] = (t, v)
    return out


MATH = ("floorDiv", "floorMod", "abs", "min", "max", "addExact", "subtractExact", "multiplyExact", "negateExact",
        "toIntExact", "incrementExact", "decrementExact", "absExact")
BOXING = "boxing: a primitive value becomes an object (a new one, or one from the box cache)"
UNBOXING = "unboxing: the value of a box, which may be null"


class Attributed(Lowering):
    """The lowering of a tree that javac attributed (jvm/AttrDump.java). Types and targets are javac's, never guessed.

    widths        every operand's type is the node's "ty", so promotion, Wrap and narrowing follow javac's types
    constants     a name that javac holds as a compile-time constant (Integer.MAX_VALUE, a static final int of any
                  class) is that constant, as javac itself inlines it
    ==, !=        two primitives: eq / ne on the values. Two references, or a reference and null: `same` / `notsame`,
                  the tree's identity test. Refused by name: a primitive against a box (unboxing), and any == with a
                  String or a boxed operand other than against null (its answer depends on interning and on the box
                  cache, which no value of the tree carries)
    boxing        refused by name wherever javac would box or unbox: assignment, argument, return, cast, ?:, array
                  initializer, condition, index, for-each, operators
    String        length() and charAt(i) of java.lang.String (a final class) are `len` and `Item`; + is the text made of
                  its operands, refused when one is a char or boolean (Java's text of it is not the number's); all other
                  String methods are ordinary calls
    results       the result of a call whose static type is an integer type or boolean carries that as its claim
                  (`claim`, with no assumption): it holds for whatever method runs, resolved or not
    calls         resolve.target decides: a call with one target is a `tree.Call` of that unit, its reads the receiver
                  (if any) and then the arguments, each converted to its parameter's type; a variable-arity call packs
                  its last arguments into a list, as javac does. Everything else is Unknown with resolve's reason
    this          an instance method or constructor has `this` as its first parameter
    fields        an instance field is `Attr(object, "Class.name")`, named by the class that declares it (Java fields
                  are hidden, never overridden); a read or store runs no code. A static field of the method's own
                  class, or of a superclass of it (initialized before any code of the subclass runs), is the global
                  name `Class.name`; of any other class it is refused by name, since the first read may run that
                  class's static initializer. A store into a static field of another class is refused
    new C(..)     a Call of the unit C:<new>(..) (see resolve.py), unless C is anonymous, local or inner
    constructor   its body as javac completes it: the super(..) call (a Call on `this`; nothing for java.lang.Object),
                  then the instance field initializers and initializer blocks in source order, then the body
    """

    def __init__(self, cls, path="", project=None):
        super().__init__({}, path)
        self.c, self.here, self.project = cls, cls["sym"]["name"], project
        self.ret, self.static = None, True

    # ---- hooks of the base class
    def vtype(self, v):
        return R.norm(v.get("ty"))

    def odd(self, what, ta, tb):
        if ta in R.BOXED or tb in R.BOXED:
            return f"{what} on a boxed value ({UNBOXING})"
        if ta is None or tb is None:
            return f"{what} with an operand that javac gave no type"
        return f"{what} on operands that are no numbers"

    def concat(self, a, ta, b, tb, x):
        if {"char", "boolean"} & {ta, tb}:
            return self.unknown([a, b], "string concatenation with a char or boolean: its text is not the number's", x)
        return T.Make("text", (a, b), at=self.at(x))

    def this(self, x):
        return T.Name("this", "local", at=self.at(x))

    def simple(self, x):
        if x["k"] == "IDENTIFIER":
            sym = x.get("sym") or {}
            return x["name"] == "this" or "cv" in x or sym.get("k") in R.LOCALS or \
                (sym.get("k") == "field" and sym.get("via") != "outer" and (not sym["static"] or sym["owner"] == self.here))
        return super().simple(x)

    def fixed(self, r, body):
        """As in the base class, but by javac's symbols: only a constant, or a local of this method that the body does
        not assign, or the length of an array held by such a local. A field may change in any call."""
        k = r["k"]
        if r.get("cv") is not None or k == "INT_LITERAL":
            return True
        if k == "PARENTHESIZED":
            return self.fixed(r["expression"], body)
        local = lambda v: v["k"] == "IDENTIFIER" and (v.get("sym") or {}).get("k") in R.LOCALS and v["name"] in self.env \
            and v["name"] not in self.stores(body)
        if k == "IDENTIFIER":
            return local(r)
        if k == "MEMBER_SELECT" and r["identifier"] == "length":
            return local(r["expression"]) and (r["expression"].get("ty") or "").endswith("[]")
        return False

    def is_local(self, v):
        return v["k"] == "IDENTIFIER" and (v.get("sym") or {}).get("k") in R.LOCALS and v["name"] in self.env

    def step_value(self, x):
        if not self.is_local(x["expression"]):       # a field of the same name as an earlier local is no local
            return self.unknown([], "++ or -- inside an expression, on something that is not a local integer", x), None
        return super().step_value(x)

    # ---- a method
    def method(self, m):
        sym = m["sym"]
        self.env, self.temps, self.report, self.pre = {}, 0, [], []
        self.static = "static" in sym["mods"]
        self.ret = R.norm(sym.get("ret"))
        params = []
        if not self.static:
            self.env["this"] = R.norm(self.here)
            params.append(("this", None, "plain"))
        for p in m["parameters"]:
            t = self.vtype(p)
            self.env[p["name"]] = t
            params.append((p["name"], kind_of(t), "plain"))
        stmts = m["body"]["statements"]
        body = self.constructor(m, stmts) if sym["k"] == "ctor" else self.block(stmts)
        return T.Function(self.cls + "." + m["name"], tuple(params), tuple(body), False, frozenset(), {}, at=self.at(m))

    def constructor(self, m, stmts):
        first, which = (stmts[0] if stmts else None), None
        if first and first["k"] == "EXPRESSION_STATEMENT" and first["expression"]["k"] == "METHOD_INVOCATION":
            sel = first["expression"]["methodSelect"]
            if sel["k"] == "IDENTIFIER" and sel["name"] in ("this", "super"):
                which = sel["name"]
            elif sel["k"] == "MEMBER_SELECT" and sel["identifier"] == "super":
                which = "super"
        out = []
        if which:
            out += self.stmt(first)
            stmts = stmts[1:]
        if which != "this":
            out += self.initializers()
        out += self.block(stmts)
        if self.c["k"] == "RECORD" and (m.get("gen") or "COMPACT_RECORD_CONSTRUCTOR" in m.get("javac", [])):
            out += self.unknown_stmt({"k": "EMPTY_STATEMENT", "@": m.get("@")},
                                     "the field stores that javac adds to a record's implicit or compact constructor")
        return out

    def initializers(self):
        """The instance field initializers and initializer blocks of the class, which javac puts into every
        constructor that does not start with this(..)."""
        out = []
        if "no field initializers" in ACTIVE:
            return out
        for d in self.c.get("members", []):
            if d["k"] == "VARIABLE" and d.get("initializer") is not None and (d.get("sym") or {}).get("static") is False:
                init = d["initializer"]
                if self.stores(init):
                    out += self.unknown_stmt(d, "a field initializer that binds a name (it runs inside every constructor)")
                    continue
                e, et = self.ex(init)
                target = T.Attr(self.this(d), f"{self.here}.{d['name']}", at=self.at(d))
                out.append(T.Assign((target,), self.convert(e, et, self.vtype(d), init), at=self.at(d)))
            elif d["k"] == "BLOCK" and not d.get("isStatic"):
                if self.stores(d):
                    out += self.unknown_stmt(d, "an instance initializer block that declares locals (it runs inside every constructor)")
                else:
                    out += self.block(d["statements"])
        return out

    # ---- statements
    def stmt(self, s):
        k = s["k"]
        if k == "RETURN" and s["expression"] is not None:
            e, et = self.ex(s["expression"])
            return [T.Return(self.convert(e, et, self.ret, s["expression"]), at=self.at(s))]
        if k == "ENHANCED_FOR_LOOP":
            st = R.norm(s["expression"].get("ty"))
            item = st[:-2] if st and st.endswith("[]") else None
            if (self.vtype(s["variable"]) in R.PRIMITIVE) != (item in R.PRIMITIVE):
                return self.unknown_stmt(s, "a for-each loop that boxes or unboxes its items")
        return super().stmt(s)

    def effect(self, x):
        if x["k"] == "METHOD_INVOCATION":
            sym = x["methodSelect"].get("sym") or {}
            if sym.get("k") == "ctor" and sym["owner"] == "java.lang.Object":
                self.pre = []
                return []                            # super() of java.lang.Object: its constructor is empty
        return super().effect(x)

    def test(self, x):
        if R.norm(x.get("ty")) in R.BOXED:
            return self.unknown([self.ex(x)[0]], f"a condition that is a box ({UNBOXING})", x)
        return super().test(x)

    # ---- conversions
    def convert(self, e, et, t, x, cast=False):
        if et in R.PRIMITIVE and t is not None and t not in R.PRIMITIVE and t not in ("null", "void"):
            return self.unknown([e], BOXING, x)
        if t in R.PRIMITIVE and et is not None and et not in R.PRIMITIVE:
            return self.unknown([e], UNBOXING, x)
        return super().convert(e, et, t, x, cast)

    # ---- names and fields
    def ident(self, x):
        n, at, t = x["name"], self.at(x), R.norm(x.get("ty"))
        if n in ("this", "super"):
            return T.Name("this", "local", at=at), t
        if "cv" in x:
            return T.Const(x["cv"] if isinstance(x["cv"], bool) else int(x["cv"]), at=at), t
        sym = x.get("sym")
        if sym is None:
            return self.unknown([], "a name that javac did not resolve", x), t
        if sym["k"] in R.LOCALS:                     # one of another method (captured by a local class) is no local here
            return T.Name(n, "local" if n in self.env else "global", at=at), t
        if sym["k"] in ("field", "enum_constant"):
            if not sym["static"] and sym.get("via") == "outer":
                return self.unknown([], "a field of an enclosing instance (Outer.this)", x), t
            return self.field(self.this(x), sym, n, x), t
        return T.Name(n, "global", at=at), None      # a class or package: only ever a qualifier

    def field(self, o, sym, n, x):
        """A read of a field: of the object o, or a static one."""
        at = self.at(x)
        if not sym["static"]:
            return T.Attr(o, f"{sym['owner']}.{n}", at=at)
        if sym["owner"] == self.here or sym.get("up"):
            return T.Name(f"{sym['owner']}.{n}", "global", at=at)
        return self.unknown([], "a static field of another class: the read may run that class's static initializer", x)

    def member(self, x):
        at, e, n, t = self.at(x), x["expression"], x["identifier"], R.norm(x.get("ty"))
        named = (e.get("sym") or {}).get("k") == "class" or (e["k"] == "IDENTIFIER" and e["name"] in ("this", "super"))
        if "cv" in x and named:                      # through any other expression, that expression still runs
            return T.Const(x["cv"] if isinstance(x["cv"], bool) else int(x["cv"]), at=at), t
        if n == "length" and (e.get("ty") or "").endswith("[]"):
            return T.Prim("len", (self.ex(e)[0],), at=at), "int"
        if n in ("this", "super"):
            return self.unknown([], "an enclosing instance (Outer.this)", x), t
        if n == "class":
            return T.Name(f"{R.norm(e.get('ty')) or tname(e)}.class", "global", at=at), t
        sym = x.get("sym")
        if sym is None or sym["k"] not in ("field", "enum_constant"):
            return self.unknown([], "a member that javac did not resolve to a field", x), t
        if sym["static"]:
            if (e.get("sym") or {}).get("k") != "class":
                return self.unknown([self.ex(e)[0]], "a static field read through an expression", x), t
            return self.field(None, sym, n, x), t
        return self.field(self.ex(e)[0], sym, n, x), t

    def target(self, v, hoist=False):
        k, at, t = v["k"], self.at(v), R.norm(v.get("ty"))
        sym = v.get("sym") or {}
        if k == "IDENTIFIER":
            n = v["name"]
            if sym.get("k") in R.LOCALS:
                self.env.setdefault(n, t)
                return T.Name(n, "local", at=at), t
            if sym.get("k") == "field":
                if not sym["static"]:
                    return None if sym.get("via") == "outer" else (T.Attr(self.this(v), f"{sym['owner']}.{n}", at=at), t)
                return (T.Name(f"{sym['owner']}.{n}", "global", at=at), t) if sym["owner"] == self.here else None
            return None
        if k == "MEMBER_SELECT":
            q, n = v["expression"], v["identifier"]
            if sym.get("k") != "field":
                return None
            if sym["static"]:
                ok = (q.get("sym") or {}).get("k") == "class" and sym["owner"] == self.here
                return (T.Name(f"{sym['owner']}.{n}", "global", at=at), t) if ok else None
            if q["k"] == "MEMBER_SELECT" and q["identifier"] in ("this", "super"):
                return None
            o, ot = self.ex(q)
            if not self.simple(q):                   # Java evaluates the object before the value
                if not hoist:
                    return None
                name = self.temp()
                self.env[name] = ot
                self.pre.append(T.Assign((T.Name(name, "local", at=at),), o, at=at))
                o = T.Name(name, "local", at=at)
            return T.Attr(o, f"{sym['owner']}.{n}", at=at), t
        if k == "PARENTHESIZED":
            return self.target(v["expression"])
        return super().target(v, hoist)

    # ---- expressions
    def ex(self, x):
        k = x["k"]
        if k == "PARENTHESIZED":
            return self.ex(x["expression"])
        if k == "IDENTIFIER":
            return self.ident(x)
        if k == "NEW_CLASS":
            return self.new_object(x)
        t = R.norm(x.get("ty"))
        if k == "TYPE_CAST":
            e, et = self.ex(x["expression"])
            if t in R.PRIMITIVE:
                if et not in R.PRIMITIVE:
                    return self.unknown([e], UNBOXING, x), t
                if t == "boolean":
                    return e, t
                if t == et:
                    return e, t
                if t in ("float", "double") or et in ("float", "double"):
                    return self.unknown([e], f"conversion from {et} to {t}", x), t
                return Lowering.convert(self, e, et, t, x, cast=True), t
            if et in R.PRIMITIVE:
                return self.unknown([e], BOXING, x), t
            return e, t                              # a reference cast: the same object, or ClassCastException
        if k == "CONDITIONAL_EXPRESSION":
            c = self.test(x["condition"])
            a, ta = self.ex(x["trueExpression"])
            b, tb = self.ex(x["falseExpression"])
            return T.Choose(c, self.convert(a, ta, t, x["trueExpression"]), self.convert(b, tb, t, x["falseExpression"]),
                            at=self.at(x)), t
        if (k == "ASSIGNMENT" or k in COMPOUND) and x["variable"]["k"] == "IDENTIFIER" and not self.is_local(x["variable"]):
            return self.unknown([self.ex(x["expression"])[0]], "assignment inside an expression", x), t
        if k == "ARRAY_ACCESS" and R.norm(x["index"].get("ty")) in R.BOXED:
            return self.unknown([self.ex(x["expression"])[0], self.ex(x["index"])[0]], f"an index that is a box ({UNBOXING})", x), t
        e, own = super().ex(x)
        if "int result as long" in ACTIVE and k == "METHOD_INVOCATION" and t == "int" and isinstance(e, T.Call):
            return e, "long"                         # the planted fault: the result's width not taken from javac
        return e, (t if "ty" in x else own)

    def compare(self, x):
        k = x["k"]
        if k not in ("EQUAL_TO", "NOT_EQUAL_TO"):
            return super().compare(x)
        a, ta = self.ex(x["leftOperand"])
        b, tb = self.ex(x["rightOperand"])
        op = COMPARE[k]
        if ta in R.PRIMITIVE and tb in R.PRIMITIVE:
            pass
        elif ta in R.PRIMITIVE or tb in R.PRIMITIVE:
            return self.unknown([a, b], f"== between a primitive and a box ({UNBOXING})", x), "boolean"
        elif ta is None or tb is None:
            return self.unknown([a, b], "== with an operand that javac gave no type", x), "boolean"
        elif "reference == as value" in ACTIVE:
            pass                                     # the planted fault: value equality for references
        elif "null" in (ta, tb):
            op = "same" if k == "EQUAL_TO" else "notsame"
        elif {ta, tb} & ({"String"} | set(R.BOXED)):
            return self.unknown([a, b], "== on a String or a boxed value: identity, which depends on interning and the box cache", x), "boolean"
        else:
            op = "same" if k == "EQUAL_TO" else "notsame"
        return T.Cmp(a, (op,), (b,), at=self.at(x)), "boolean"

    def arguments(self, x, sym, varargs):
        """The arguments of a call as the callee receives them: each converted to its parameter's type, the last
        ones of a variable-arity call packed into a list."""
        params, args = R.params_of(sym), x["arguments"]
        fixed = len(params) - 1 if varargs else len(params)
        if len(args) < fixed or (not varargs and len(args) != fixed):
            return None                              # hidden arguments: an enum's or an inner class's constructor
        out = []
        for a, p in zip(args[:fixed], params):
            e, et = self.ex(a)
            out.append(self.convert(e, et, p, a))
        if varargs:
            item = params[-1][:-2]
            rest = []
            for a in args[fixed:]:
                e, et = self.ex(a)
                rest.append(self.convert(e, et, item, a))
            out.append(T.Make("list", tuple(rest), at=self.at(x)))
        return out

    def call(self, x):
        at, sel, t = self.at(x), x["methodSelect"], R.norm(x.get("ty"))
        sym = sel.get("sym") or {}
        plain = lambda: [self.ex(a)[0] for a in x["arguments"]]
        if sym.get("k") not in ("method", "ctor"):
            return self.unknown(plain(), "a call that javac did not resolve", x), t
        owner, name = sym["owner"], sym["name"]
        q = sel["expression"] if sel["k"] == "MEMBER_SELECT" else None
        varargs = (x.get("call") or {}).get("varargs", False)
        params = R.params_of(sym)
        if owner == "java.lang.Math" and name in MATH and params and all(p in ("int", "long") for p in params):
            got = self.math(name, tuple(self.arguments(x, sym, False)), params, x)
            if got:
                return got[0], t
        if owner == "java.lang.String" and q is not None and (name, sym["sig"]) in (("length", "()"), ("charAt", "(int)")):
            o = self.ex(q)[0]
            if name == "length":
                return T.Prim("len", (o,), at=at), "int"
            return T.Item(o, self.arguments(x, sym, False)[0], at=at), "char"
        got = R.target(x)
        shown = f"the result of {name}()"
        receiver = q is not None and (q.get("sym") or {}).get("k") not in ("class", "package") and \
            not (q["k"] == "IDENTIFIER" and q["name"] == "super")
        if got[0] == "refuse":
            reads = ([self.ex(q)[0]] if receiver else []) + plain()
            u = self.unknown(reads, got[1], x, shown)
            u.claim = self.claim(t)
            return u, t
        _, fn, how = got
        reads = [self.this(x)] if how == "this" else [self.ex(q)[0]] if how == "expr" else []
        args = self.arguments(x, sym, varargs)
        if args is None:
            return self.unknown(reads + plain(), "a constructor call with hidden arguments (an enum's or an inner class's)", x), t
        if "wrong overload" in ACTIVE and self.project is not None and self.project.overloads(fn):
            fn = self.project.overloads(fn)[0]       # the planted fault: another method of the same name and arity
        return T.Call(fn, tuple(reads + args), f"call of {fn}", shown, claim=self.claim(t), at=at), t

    def claim(self, t):
        """What javac's static type says of a call's result, whatever method runs: a number or a boolean. It rests on
        no assumption of its own (the JVM's verifier holds every method to its descriptor)."""
        kind = kind_of(t)
        return (Ty(kind), ()) if kind in ("int", "bool") else None

    def new_object(self, x):
        at, t = self.at(x), R.norm(x.get("ty"))
        got = R.new_target(x)
        plain = lambda: [self.ex(a)[0] for a in x["arguments"]]
        if got[0] == "refuse":
            return self.unknown(plain(), got[1], x, "a new object"), t
        args = self.arguments(x, x["sym"], x.get("varargs", False))
        if args is None:
            return self.unknown(plain(), "a constructor call with hidden arguments (an enum's or an inner class's)", x, "a new object"), t
        return T.Call(got[1], tuple(args), f"call of {got[1]}", f"a new {x['cls']['name'].rpartition('.')[2]}", at=at), t

    def new_array(self, x):
        t = R.norm(x.get("ty"))
        if x.get("initializers") is not None and not x.get("dimensions") and t and t.endswith("[]"):
            items = []
            for i in x["initializers"]:
                e, et = self.ex(i)
                items.append(self.convert(e, et, t[:-2], i))
            return T.Make("list", tuple(items), at=self.at(x)), t
        return super().new_array(x)


def class_fields(cls):
    """name -> (type, constant value or None) of a class's fields; a constant is a static final field set to a literal."""
    out = {}
    for m in cls.get("members", []):
        if m["k"] != "VARIABLE" or "ENUM" in m.get("javac", []):
            continue
        t = tname(m["type"])
        flags = m["modifiers"]["flags"]
        v = None
        init = m.get("initializer")
        if "static" in flags and "final" in flags and init is not None:
            if init["k"] in ("INT_LITERAL", "LONG_LITERAL"):
                v = int(init["value"]["v"])
            elif init["k"] == "BOOLEAN_LITERAL":
                v = init["value"] if isinstance(init["value"], bool) else init["value"]["v"] == "true"
            elif init["k"] == "UNARY_MINUS" and init["expression"]["k"] in ("INT_LITERAL", "LONG_LITERAL"):
                v = -int(init["expression"]["value"]["v"])
        out[m["name"]] = (t, v)
    return out


def classes_of(unit):
    """(class node, path of simple names) of every class in a compilation unit, nested and anonymous ones too."""
    out = []

    def find(x, path):
        if isinstance(x, dict):
            if x.get("k") in ("CLASS", "INTERFACE", "ENUM", "RECORD"):
                here = path + (x.get("simpleName") or "<anon>",)
                out.append((x, here))
                find(x.get("members", []), here)
                return
            if x.get("k") == "NEW_CLASS" and x.get("classBody"):
                find(x["classBody"], path)
                for key, v in x.items():
                    if key != "classBody":
                        find(v, path)
                return
            for v in x.values():
                find(v, path)
        elif isinstance(x, list):
            for v in x:
                find(v, path)
    find(unit.get("typeDecls", []), ())
    return out


def functions(unit, project=None, syntax=False):
    """(qualified name, javac METHOD node, checking tree, report) of every method with a body in a compilation unit,
    nested and anonymous classes too, in source order. A class that javac attributed (jvm/AttrDump.java) is lowered by
    `Attributed`, any other, or every one if `syntax`, by `Lowering`. Members that javac added (a default constructor,
    a record's) are not listed: they are units of resolve.Project only."""
    out = []
    for c, here in classes_of(unit):
        attributed = "sym" in c and not syntax
        fields = None if attributed else class_fields(c)
        for m in c.get("members", []):
            if m["k"] != "METHOD" or m.get("body") is None or m.get("gen"):
                continue
            low = Attributed(c, ".".join(here), project) if attributed and "sym" in m else Lowering(fields or class_fields(c), ".".join(here))
            f = number_sites(low.method(m))
            out.append((f.name, m, f, low.report))
    return out

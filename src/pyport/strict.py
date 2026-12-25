"""Python to the checking tree for a function that is COVERED (shared/cover.py): the type of every expression is known from
annotations, and everything that this reader does not know to be safe is refused with its line.

loose.py is the opposite: it takes any function and turns what it does not know into `Unknown`. That is right for finding
proofs in ordinary code. It is wrong for a promise that nothing in a function raises, because Python can raise at almost any
expression: a wrong type, a missing attribute, a name that is not set yet. So here a construct is allowed only if it is on the
list, with operands of the types on the list, and then it either cannot raise or has an obligation in the tree.

What the annotations say is an assumption (`declared`): that callers pass the plain types is mypy's or Pyright's work. That a
CONDITION holds is this tool's.

Not covered, whatever is accepted here: memory, the depth of recursion, a loop without end, and numbers so large that Python
refuses them (int to float above 1e308, a shift by more than sys.maxsize, a number of more than 4300 digits as text).
"""
import ast

from shared import refine
from shared import tree as T
from shared.types import Ty

from .lang import FUNCTIONS, METHODS
from .loose import CMPS, OPS

INT, BOOL, STR, BYTES, FLOAT, NONE, RANGE = ("int",), ("bool",), ("str",), ("bytes",), ("float",), ("none",), ("range",)
PLAIN = {"int": INT, "bool": BOOL, "str": STR, "bytes": BYTES, "float": FLOAT, "None": NONE}
SCALAR = (INT, BOOL, STR, BYTES, FLOAT, NONE)
KINDS = {"int": "int", "must": "int", "bool": "bool", "str": "text", "bytes": "bytes", "float": "float", "none": "none", "list": "list", "set": "set",
         "dict": "map", "tuple": "tuple", "seq": "tuple", "range": "range"}
EMPTY = ("nothing",)             # the item type of [] and {}: it fits every item type
# A value of a type that this reader does not know (a class, a library's type, Any). It may be kept, given on and compared with
# `is`, which run no code. Everything else may run some and raise: an attribute, a call, ==, a hash, a test of its truth, a text of it.
ANY = ("any",)
TESTED = {"int": INT, "bool": BOOL, "str": STR, "bytes": BYTES, "float": FLOAT}      # what isinstance(x, ...) can make known: nothing that can change


class Refused(Exception):
    def __init__(self, n, why):
        self.at, self.why = (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)), why
        super().__init__(why)


def base(t):
    """The type without its condition."""
    return INT if t[0] == "must" else t


def say(t):
    k = t[0]
    return {"any": lambda: "a value of a type that is not known here", "must": lambda: t[1], "none": lambda: "None", "opt": lambda: f"{say(t[1])} | None", "tuple": lambda: f"tuple[{', '.join(map(say, t[1]))}]",
            "seq": lambda: f"tuple[{say(t[1])}, ...]", "dict": lambda: f"dict[{say(t[1])}, {say(t[2])}]", "list": lambda: f"list[{say(t[1])}]",
            "set": lambda: f"set[{say(t[1])}]"}.get(k, lambda: k)()


def fits(have, want):
    """Is every value of `have` one of `want`? Conditions are left out: a value that must meet one gets an obligation."""
    if have == want or have == EMPTY or want == ANY or base(have) == base(want):
        return True
    if want[0] == "opt":
        return have == NONE or fits(have[1] if have[0] == "opt" else have, want[1])
    if have == BOOL and base(want) == INT or base(have) in (INT, BOOL) and want == FLOAT:
        return True
    if have[0] != want[0]:
        return have[0] == "tuple" and want[0] == "seq" and all(fits(x, want[1]) for x in have[1])
    if have[0] == "tuple":
        return len(have[1]) == len(want[1]) and all(map(fits, have[1], want[1]))
    if have[0] == "seq":
        return fits(have[1], want[1])
    return have[0] in ("list", "set", "dict") and all(x == EMPTY or x == y for x, y in zip(have[1:], want[1:]))     # these can be changed: no wider item type


def join(a, b):
    """One type that both fit, or None."""
    if a == b:
        return a
    if NONE in (a, b) or "opt" in (a[0], b[0]):
        x, y = (NONE if t == NONE else t[1] if t[0] == "opt" else t for t in (a, b))
        inner = y if x == NONE else x if y == NONE else join(x, y)
        return ("opt", inner) if inner else None
    if ANY in (a, b):
        return ANY
    a, b = base(a), base(b)
    if a == b:
        return a
    if {a, b} == {INT, BOOL}:
        return INT
    return b if a[0] == b[0] != "tuple" and fits(a, b) else a if a[0] == b[0] != "tuple" and fits(b, a) else None


def ty(t):
    """The checker's word for a type."""
    if t[0] == "opt":
        x = ty(t[1])
        return Ty(x.kind, True, x.items, x.item) if x.known() else x
    k = KINDS.get(t[0])
    if k is None:
        return Ty()
    if t[0] == "tuple":
        return Ty(k, items=tuple(map(ty, t[1])))
    if t[0] in ("list", "set", "seq") and t[1] != EMPTY:
        return Ty(k, item=ty(t[1]))
    return Ty(k, item=ty(t[2])) if t[0] == "dict" and t[2] != EMPTY else Ty(k)


def hashable(t):
    return base(t) in (INT, BOOL, STR, BYTES, FLOAT, NONE) or t[0] == "tuple" and all(map(hashable, t[1])) or t[0] in ("seq", "opt") and hashable(t[1])


def number(t):
    return base(t) in (INT, BOOL, FLOAT)


def whole(t):
    return base(t) in (INT, BOOL)


def opaque(t):
    """Is a value of an unknown type in it, at any depth? Then == and `in` may run its code."""
    return t == ANY or any(opaque(x) for x in t[1:] if isinstance(x, tuple) and x and isinstance(x[0], str)) or t[0] == "tuple" and any(map(opaque, t[1]))


def fresh(n, have, want):
    """Is n a new list, map or set whose items fit those of `want`? Nobody else has it, so its item type may be the wider one."""
    if want[0] == "opt":
        want = want[1]
    return isinstance(n, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)) and have[0] == want[0] in ("list", "dict", "set") and all(map(fits, have[1:], want[1:]))


def changing(t):
    """Does a value of this type hold a map or a set, which must not change while a loop runs over it?"""
    return t[0] in ("dict", "set", "any") or any(changing(x) for x in t[1:] if isinstance(x, tuple) and x and isinstance(x[0], str)) or t[0] == "tuple" and any(map(changing, t[1]))


TEXT = {"strip": 1, "lstrip": 1, "rstrip": 1, "removeprefix": 1, "removesuffix": 1, "lower": 0, "upper": 0, "title": 0, "swapcase": 0, "capitalize": 0, "casefold": 0}
ASKED = {"startswith": 1, "endswith": 1, **dict.fromkeys(("isdigit", "isalpha", "isalnum", "isspace", "islower", "isupper", "isascii", "istitle", "isidentifier", "isdecimal",
                                                          "isnumeric", "isprintable"), 0)}


class Signature:
    """What a function's annotations say. params: [(name, type, has a default, how: pos | any | key)]."""

    def __init__(self, n, annotation, weak=False):
        """weak: what has no annotation is of an unknown type, and no reason to refuse the function."""
        self.node, self.params, a = n, [], n.args
        if a.vararg or a.kwarg:
            raise Refused(a.vararg or a.kwarg, "*args and **kwargs")
        plain = a.posonlyargs + a.args
        with_default = {x.arg: d for x, d in zip(plain[len(plain) - len(a.defaults):], a.defaults)} | {x.arg: d for x, d in zip(a.kwonlyargs, a.kw_defaults) if d}
        for x in plain + a.kwonlyargs:
            if x.annotation is None and not weak:
                raise Refused(x, f"the parameter {x.arg} has no annotation")
            how = "pos" if x in a.posonlyargs else "key" if x in a.kwonlyargs else "any"
            self.params.append((x.arg, annotation(x.annotation) if x.annotation else ANY, with_default.get(x.arg), how))
        gives = any(isinstance(x, ast.Return) and x.value is not None for x in ast.walk(n))
        if n.returns is None and gives and not weak:
            raise Refused(n, "the result has no annotation")
        self.result = annotation(n.returns) if n.returns is not None else ANY if gives else NONE

    def match(self, call):
        """[(parameter's name, its type, the argument's expression)] of a call, in the order in which the arguments are evaluated."""
        if any(isinstance(x, ast.Starred) for x in call.args) or any(k.arg is None for k in call.keywords):
            raise Refused(call, "a call with * or **")
        free = [p for p in self.params if p[3] != "key"]
        if len(call.args) > len(free):
            raise Refused(call, "a call with too many arguments")
        out = [(p[0], p[1], x) for p, x in zip(free, call.args)]
        for k in call.keywords:
            p = next((p for p in self.params if p[0] == k.arg and p[3] != "pos"), None)
            if p is None or k.arg in [x[0] for x in out]:
                raise Refused(call, f"a call with a wrong argument {k.arg}")
            out.append((p[0], p[1], k.value))
        missing = [p[0] for p in self.params if p[0] not in [x[0] for x in out] and p[2] is None]
        if missing:
            raise Refused(call, f"a call without the argument {missing[0]}")
        return out


class Reader:
    """One covered function. names(id) says what a name that is not the function's own means:
    ("function", unit, Signature) | ("constant", value) | ("builtin", name) | None."""

    def __init__(self, n, sig, names, annotation, dotted):
        self.n, self.sig, self.names, self.annotation, self.dotted = n, sig, names, annotation, dotted
        self.refused, self.over, self.loops = [], 0, []

    # ---- the function
    def read(self, name):
        """(T.Function or None, [(place, what is not read)])"""
        n = self.n
        if isinstance(n, ast.AsyncFunctionDef):
            return None, [((n.lineno, 0), "async")]
        if n.decorator_list:
            return None, [((n.lineno, 0), f"the decorator @{ast.unparse(n.decorator_list[0])[:40]}")]
        self.declared = {p: t for p, t, _, _ in self.sig.params}
        params, given = [], []
        for p, t, _, _ in self.sig.params:
            params.append((p, KINDS.get(t[0]), "plain"))
            if t[0] == "must":
                given += [(op, T.Name(p, "local", at=self.at(n)), T.Const(c, at=self.at(n)), refine.claim(t[1], t[2], p)) for op, c in t[2]]
        body, env = self.block(n.body, dict(self.declared))
        if env is not None and not fits(NONE, self.sig.result):
            self.refuse(n, f"it may end without a result, and it says that it gives {say(self.sig.result)}")
        if self.refused:
            return None, self.refused
        return T.Function(name, tuple(params), body, False, frozenset(), {}, at=self.at(n), claims=Claims(self.sig), given=tuple(given)), []

    def at(self, n):
        return n.lineno, n.col_offset, n.end_lineno, n.end_col_offset

    def refuse(self, n, why):
        self.refused.append(((getattr(n, "lineno", 0), getattr(n, "col_offset", 0)), why))

    # ---- statements: (the tree, the types afterwards; None: it does not go on after it)
    def block(self, body, env):
        out = []
        for i, s in enumerate(body):
            if env is None:
                break                                          # never reached, so nothing of it can happen
            try:
                new, env = self.stmt(s, env)
                out += new
            except Refused as e:
                self.refused.append((e.at, e.why))
                if isinstance(s, (ast.Return, ast.Raise)):
                    env = None
                    break
                for x in ast.walk(s):                          # go on, so that a person sees all of it at once
                    if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                        env = {**env, x.id: env.get(x.id, ("unread",))}
        return tuple(out), env

    def meet(self, *envs):
        envs = [e for e in envs if e is not None]
        if not envs:
            return None
        out = envs[0]
        for e in envs[1:]:
            out = {k: j for k in out if k in e and (j := join(out[k], e[k]) if ("unread",) not in (out[k], e[k]) else ("unread",))}
        return out

    def put(self, t, e, have, env, at):
        """Assign e, of type `have`, to a target: (the tree's target, the value, the types afterwards)."""
        if isinstance(t, ast.Name):
            want = self.declared.get(t.id)
            if want is None:
                return T.Name(t.id, "local", at=self.at(t)), e, {**env, t.id: have}
            e = self.to(e, have, want, t, t.id)
            return T.Name(t.id, "local", at=self.at(t)), e, {**env, t.id: want}
        if isinstance(t, ast.Subscript) and not isinstance(t.slice, ast.Slice):
            (o, ot), (i, it) = self.ex(t.value, env), self.ex(t.slice, env)
            if ot[0] == "dict":
                self.no_change(t)
                if not fits(it, ot[1]) or not hashable(it):
                    raise Refused(t, f"a key {say(it)} in {say(ot)}")
                want = ot[2]
            elif ot[0] == "list" and whole(it):
                want = ot[1]
            else:
                raise Refused(t, f"a store into {say(ot)}")
            return T.Item(o, i, at=self.at(t)), self.to(e, have, want, t, "an item"), env
        if isinstance(t, (ast.Tuple, ast.List)) and have[0] == "tuple" and len(have[1]) == len(t.elts) and all(isinstance(x, ast.Name) for x in t.elts):
            for x, part in zip(t.elts, have[1]):
                if x.id in self.declared and not (part == self.declared[x.id] or self.declared[x.id][0] != "must" and fits(part, self.declared[x.id])):
                    raise Refused(t, f"unpacking into {x.id}: {say(self.declared[x.id])}")
                env = {**env, x.id: self.declared.get(x.id, part)}
            return T.Make("tuple", tuple(T.Name(x.id, "local", at=self.at(x)) for x in t.elts), at=self.at(t)), e, env
        raise Refused(t, f"an assignment of {say(have)} to {ast.unparse(t)[:40]}")

    def stmt(self, n, env):
        at = self.at(n)
        match n:
            case ast.Expr(value=ast.Constant()) | ast.Pass():
                return [], env
            case ast.Expr(value=v):
                return [T.Do(self.ex(v, env, whole=True)[0], at=at)], env
            case ast.Assign(targets=[ast.Name(id=x) as t], value=v) if x in self.declared:
                return [T.Assign((T.Name(x, "local", at=self.at(t)),), self.give(v, env, self.declared[x], x), at=at)], {**env, x: self.declared[x]}
            case ast.Assign(targets=[t], value=v):
                e, have = self.ex(v, env)
                t, e, env = self.put(t, e, have, env, at)
                return [T.Assign((t,), e, at=at)], env
            case ast.AnnAssign(target=ast.Name(id=x) as t, annotation=a, value=v, simple=1):
                want = self.annotation(a)
                if self.declared.get(x, want) != want or x in env and x not in self.declared:
                    raise Refused(n, f"{x} has two types")
                self.declared[x] = want
                if v is None:
                    return [], env
                return [T.Assign((T.Name(x, "local", at=self.at(t)),), self.give(v, env, want, x), at=at)], {**env, x: want}
            case ast.AugAssign(target=ast.Name() as t, op=op, value=v):
                read = ast.copy_location(ast.Name(t.id, ast.Load()), t)
                e, have = self.ex(ast.copy_location(ast.BinOp(read, op, v), n), env)
                t, e, env = self.put(t, e, have, env, at)
                return [T.Assign((t,), e, at=at)], env
            case ast.AugAssign(target=ast.Subscript(value=o, slice=i) as t, op=op, value=v) if not isinstance(i, ast.Slice):
                (oe, ot), (ie, it), (ve, vt) = self.ex(o, env), self.ex(i, env), self.ex(v, env)
                if ot[0] != "list" or not whole(it) or not number(ot[1]) or not fits(self.binary(n, op, ot[1], vt, v), ot[1]):
                    raise Refused(n, f"{ast.unparse(n)[:50]} on {say(ot)}")
                return [T.Aug(T.Item(oe, ie, at=self.at(t)), OPS[type(op)], ve, at=at)], env
            case ast.If(test=c, body=a, orelse=b):
                ce, yes, no = self.cond(c, env)
                a, after = self.block(a, yes)
                b, other = self.block(b, no)
                return [T.If(ce, a, b, at=at)], self.meet(after, other)
            case ast.While(test=c, body=body, orelse=[]):
                return self.loop(env, lambda env: self.while_(n, c, body, env))
            case ast.For(target=t, iter=i, body=body, orelse=[]):
                return self.loop(env, lambda env: self.for_(n, t, i, body, env))
            case ast.Return(value=v):
                want = self.sig.result
                e = self.give(v, env, want, "the result") if v is not None else self.to(T.Const(None, at=at), NONE, want, n, "the result")
                return [T.Return(e, at=at)], None
            case ast.Raise():
                return [T.Raise((), at=at)], None
            case ast.Assert(test=c):
                ce, yes, _ = self.cond(c, env)
                return [T.If(ce, (), (T.Raise((), at=at),), at=at)], yes
            case ast.Break() | ast.Continue():
                self.loops[-1][isinstance(n, ast.Break)].append(env)
                return [(T.Break if isinstance(n, ast.Break) else T.Continue)(at=at)], None
        raise Refused(n, {"Try": "try", "With": "with", "Match": "match", "FunctionDef": "a function inside a function", "ClassDef": "a class", "Delete": "del",
                          "Import": "an import", "ImportFrom": "an import", "Global": "global", "Nonlocal": "nonlocal", "Assign": "an assignment to several targets",
                          "For": "for .. else", "While": "while .. else"}.get(type(n).__name__, f"{ast.unparse(n)[:40]}"))

    def loop(self, env, turn):
        """The types at the top of a turn are those before the loop joined with those after a turn: tried until they stay."""
        keep, start = list(self.refused), env
        for _ in range(6):
            self.refused, self.loops = list(keep), [*self.loops, ([], [])]
            out, back, done = turn(start)
            goes_on, breaks = self.loops.pop()
            new = self.meet(env, back, *goes_on)
            if new == start:
                return out, self.meet(done, *breaks)
            start = new
        raise Refused(out[0], "a loop in which the types of variables do not settle")

    def while_(self, n, c, body, env):
        ce, yes, no = self.cond(c, env)
        body, back = self.block(body, yes)
        if isinstance(c, ast.Constant) and c.value is True:
            no = None
        return [T.While(ce, body, (), at=self.at(n))], back, no

    def for_(self, n, t, i, body, env):
        seq, item, fragile = self.over_(i, env)
        if isinstance(t, ast.Name) and t.id in self.declared:
            raise Refused(t, f"the loop changes {t.id}, which has an annotation")
        target, _, inner = self.put(t, None, item, env, None)
        self.over += fragile
        body, back = self.block(body, inner)
        self.over -= fragile
        return [T.For(target, seq, body, (), at=self.at(n))], back, env

    def over_(self, n, env):
        """What a loop runs over: (the tree, the type of an item, whether it must not change meanwhile)."""
        at = self.at(n)
        if isinstance(n, ast.Call) and not n.keywords:
            fn = n.func.id if isinstance(n.func, ast.Name) and n.func.id not in env and (self.names(n.func.id) or ("",))[0] == "builtin" else None
            if fn == "enumerate" and len(n.args) == 1:
                e, t, f = self.over_(n.args[0], env)
                return T.Prim("enumerate", (e,), at=at), ("tuple", (INT, t)), f
            if fn == "zip" and 2 <= len(n.args) <= 4:
                got = [self.over_(x, env) for x in n.args]
                return T.Prim("zip", tuple(g[0] for g in got), at=at), ("tuple", tuple(g[1] for g in got)), any(g[2] for g in got)
            if fn == "reversed" and len(n.args) == 1:
                e, t = self.ex(n.args[0], env)
                if t[0] in ("list", "seq", "range") or t in (STR, BYTES):
                    return T.Prim("reversed", (e,), at=at), self.item(t, n), False
            if isinstance(n.func, ast.Attribute) and n.func.attr in ("keys", "values", "items") and not n.args:
                e, t = self.ex(n.func.value, env)
                if t[0] == "dict" and EMPTY not in t:
                    return T.Method(e, n.func.attr, (), at=at), {"keys": t[1], "values": t[2], "items": ("tuple", t[1:])}[n.func.attr], True
        e, t = self.ex(n, env)
        return e, self.item(t, n), t[0] in ("dict", "set")

    def item(self, t, n):
        if t[0] in ("list", "set", "seq", "dict") and t[1] != EMPTY:
            return t[1]
        if t in (STR, BYTES, RANGE):
            return STR if t == STR else INT
        if t[0] == "tuple" and t[1]:
            got = t[1][0]
            for x in t[1][1:]:
                got = got and join(got, x)
            if got:
                return got
        raise Refused(n, f"a loop over {say(t)}")

    def no_change(self, n):
        if self.over:
            raise Refused(n, "a map or set may change while a loop runs over one")

    # ---- values
    def to(self, e, have, want, n, what):
        """e as a value of the type `want`: with the obligation, if that has a condition."""
        inner = want[1] if want[0] == "opt" else want
        if inner[0] == "must" and have != NONE and have != want and have != inner:
            if have[0] == "must" and set(inner[2]) <= set(have[2]) or not whole(have):
                if not whole(have):
                    raise Refused(n, f"{what} is {say(have)} where {say(want)} is asked for")
            return refine.Meets(e, inner[1], inner[2], at=self.at(n))
        if not fits(have, want) and not fresh(n, have, want):
            raise Refused(n, f"{what} is {say(have)} where {say(want)} is asked for")
        return e

    def give(self, n, env, want, what):
        """The expression n as a value of the type `want`. Each branch of `a if c else b` has to be one by itself."""
        if isinstance(n, ast.IfExp):
            c, yes, no = self.cond(n.test, env)
            return T.Choose(c, self.give(n.body, yes, want, what), self.give(n.orelse, no, want, what), at=self.at(n))
        return self.to(*self.ex(n, env), want, n, what)

    def typed(self, e, t):
        """e, of which the reader knows the type better than the checker does."""
        if isinstance(e, T.Const) or t == NONE:
            return e
        c = ty(t)
        e = T.Typed(e, (c, (("declared", "the annotations are true"),)), at=e.at) if c.known() else e
        return refine.Known(e, t[1], t[2], at=e.at) if t[0] == "must" else e

    def cond(self, n, env):
        """(the tree's condition, the types if it holds, the types if it does not)"""
        at = self.at(n)
        match n:
            case ast.UnaryOp(op=ast.Not(), operand=x):
                e, yes, no = self.cond(x, env)
                return T.Un("not", e, at=at), no, yes
            case ast.BoolOp(op=op, values=vs):
                both, out, left = isinstance(op, ast.And), [], []
                for x in vs:
                    e, yes, no = self.cond(x, env)
                    out.append(e)
                    env = yes if both else no
                    left.append(no if both else yes)
                e = T.Logic("and_value" if both else "or_value", tuple(out), at=at)
                return (e, env, self.meet(*left)) if both else (e, self.meet(*left), env)
            case ast.Compare(left=x, ops=[ast.Is() | ast.IsNot() as op], comparators=[ast.Constant(value=None)]):
                e, t = self.ex(x, env)
                yes = no = env
                if isinstance(x, ast.Name):
                    e = T.Name(x.id, "local", at=self.at(x))          # by its name: the checker then narrows it as well
                    if t[0] == "opt":
                        yes, no = {**env, x.id: NONE}, {**env, x.id: t[1]}
                e = T.Cmp(e, (CMPS[type(op)],), (T.Const(None, at=at),), at=at)
                return (e, yes, no) if isinstance(op, ast.Is) else (e, no, yes)
            case ast.Constant(value=bool()):
                return T.Const(n.value, at=at), env, env
            case ast.Call(func=ast.Name(id="isinstance"), args=[ast.Name(id=x) as v, k], keywords=[]) if x in env and ANY in (env[x], env[x][1:] and env[x][1]):
                ks = k.elts if isinstance(k, ast.Tuple) else [k]
                if "isinstance" in env or self.names("isinstance") != ("builtin", "isinstance") or not all(
                        isinstance(y, ast.Name) and y.id in TESTED and y.id not in env and self.names(y.id) == ("builtin", y.id) for y in ks):
                    raise Refused(n, f"{ast.unparse(n)[:50]}: only a test for int, float, str, bytes or bool is read")
                got = None
                for y in ks:
                    got = TESTED[y.id] if got is None else join(got, TESTED[y.id]) or ANY
                e = T.Unknown((self.ex(v, env)[0],), "isinstance", f"the result of {ast.unparse(n)[:60]}", claim=(Ty("bool"), (("declared", "the annotations are true"),)), at=at)
                return e, {**env, x: got}, env
        e, t = self.ex(n, env)
        if t == ANY:
            raise Refused(n, f"whether {ast.unparse(n)[:40]} is true: its type is not known, so that may run any code")
        if t[0] == "opt":
            raise Refused(n, f"{ast.unparse(n)[:40]} may be None or false: test it with `is None`")
        if isinstance(e, (T.Cmp, T.Logic)) or isinstance(e, T.Un) and e.op == "not":
            return e, env, env
        return T.Prim("truth", (e,), at=at), env, env

    def ex(self, n, env, whole=False):
        """(the tree, the type) of an expression. whole: a statement of its own, so its value is not used."""
        e, t = self.ex_(n, env, whole)
        return e, t

    def ex_(self, n, env, alone):
        at = self.at(n)
        match n:
            case ast.Constant(value=v) if v is None or type(v) in (int, bool, str, bytes, float):
                return T.Const(v, at=at), NONE if v is None else PLAIN[type(v).__name__]
            case ast.Name(id=x):
                if x in env:
                    if env[x] == ("unread",):
                        raise Refused(n, f"{x}, whose type is not known")
                    e = T.Name(x, "local", at=at)
                    return e if env[x][0] == "opt" else self.typed(e, env[x]), env[x]
                if any(isinstance(y, ast.Name) and y.id == x and isinstance(y.ctx, ast.Store) for y in ast.walk(self.n)):
                    raise Refused(n, f"{x} may not be set here")
                return self.outside(n, self.names(x), at)
            case ast.Attribute() if (got := self.dotted(n, env)):
                return self.outside(n, got, at)
            case ast.BinOp(left=l, op=op, right=r):
                (a, lt), (b, rt) = self.ex(l, env), self.ex(r, env)
                t = self.binary(n, op, lt, rt, r)
                return self.typed(T.Op(OPS[type(op)], a, b, at=at), t), t
            case ast.UnaryOp(op=ast.Not()) | ast.Compare(ops=[ast.Is() | ast.IsNot()], comparators=[ast.Constant(value=None)]):
                return self.cond(n, env)[0], BOOL
            case ast.UnaryOp(op=op, operand=x):
                e, t = self.ex(x, env)
                if isinstance(op, ast.Invert) and base(t) != INT or not number(t):
                    raise Refused(n, f"{ast.unparse(n)[:40]} on {say(t)}")
                if isinstance(e, T.Const) and isinstance(op, ast.USub):
                    return T.Const(-e.v, at=at), FLOAT if t == FLOAT else INT
                return self.typed(T.Un({ast.USub: "neg", ast.UAdd: "pos", ast.Invert: "inv"}[type(op)], e, at=at), t := FLOAT if t == FLOAT else INT), t
            case ast.Compare(left=l, ops=ops, comparators=rs):
                got = [self.ex(x, env) for x in (l, *rs)]
                for op, (_, a), (_, b) in zip(ops, got, got[1:]):
                    ok = (True if isinstance(op, (ast.Is, ast.IsNot)) else False if opaque(a) or opaque(b) else True if isinstance(op, (ast.Eq, ast.NotEq))
                          else number(a) and number(b) or a == b and a in (STR, BYTES) if isinstance(op, (ast.Lt, ast.LtE, ast.Gt, ast.GtE))
                          else b[0] in ("list", "seq", "tuple", "range") or b[0] in ("dict", "set") and hashable(a) or a == b == STR if isinstance(op, (ast.In, ast.NotIn))
                          else False)
                    if not ok:
                        raise Refused(n, f"{ast.unparse(n)[:50]} between {say(a)} and {say(b)}")
                return T.Cmp(got[0][0], tuple(CMPS[type(o)] for o in ops), tuple(g[0] for g in got[1:]), at=at), BOOL
            case ast.BoolOp(values=vs):
                e, *_ = self.cond(n, env)
                seen, types = env, []
                for x in vs:                                    # `and` and `or` give an operand: only of truth values is that simple
                    types.append(self.ex(x, seen)[1])
                    _, yes, no = self.cond(x, seen)
                    seen = yes if isinstance(n.op, ast.And) else no
                if any(t != BOOL for t in types):
                    raise Refused(n, "`and` or `or` between values that are not true or false")
                return e, BOOL
            case ast.IfExp(test=c, body=a, orelse=b):
                ce, yes, no = self.cond(c, env)
                (ae, at_), (be, bt) = self.ex(a, yes), self.ex(b, no)
                t = join(at_, bt)
                if t is None:
                    raise Refused(n, f"a choice between {say(at_)} and {say(bt)}")
                return self.typed(T.Choose(ce, ae, be, at=at), t) if t[0] != "opt" else T.Choose(ce, ae, be, at=at), t
            case ast.Subscript(value=s, slice=ast.Slice(lower=a, upper=b, step=c)):
                e, t = self.ex(s, env)
                parts = [self.ex(x, env) if x else None for x in (a, b, c)]
                if t[0] not in ("list", "seq") and t not in (STR, BYTES) or any(p and not whole_(p[1]) for p in parts) or c is not None and not (
                        isinstance(parts[2][0], T.Const) and parts[2][0].v != 0):
                    raise Refused(n, f"the slice {ast.unparse(n)[:40]} of {say(t)}")
                return self.typed(T.Cut(e, tuple(p and p[0] for p in parts), at=at), t), t
            case ast.Subscript(value=s, slice=i):
                (e, t), (ie, it) = self.ex(s, env), self.ex(i, env)
                if t[0] == "dict" and EMPTY not in t and hashable(it) and fits(it, t[1]):
                    got = t[2]
                elif t[0] == "tuple" and isinstance(ie, T.Const) and type(ie.v) is int and -len(t[1]) <= ie.v < len(t[1]):
                    got = t[1][ie.v]
                elif t[0] in ("list", "seq", "range") and t[1:] != (EMPTY,) or t in (STR, BYTES):
                    if not whole_(it):
                        raise Refused(n, f"an index {say(it)}")
                    got = self.item(t, n)
                else:
                    raise Refused(n, f"{ast.unparse(n)[:40]} of {say(t)}")
                e = T.Item(e, ie, at=at)
                return e if got[0] == "opt" else self.typed(e, got), got
            case ast.List(elts=xs) | ast.Set(elts=xs) if not any(isinstance(x, ast.Starred) for x in xs):
                got = [self.ex(x, env) for x in xs]
                kind = type(n).__name__.lower()
                t = (kind, self.one(n, [g[1] for g in got]))
                if kind == "set" and not hashable(t[1]):
                    raise Refused(n, f"a set of {say(t[1])}")
                return self.typed(T.Make(kind, tuple(g[0] for g in got), at=at), t), t
            case ast.Tuple(elts=xs) if not any(isinstance(x, ast.Starred) for x in xs):
                got = [self.ex(x, env) for x in xs]
                return T.Make("tuple", tuple(g[0] for g in got), at=at), ("tuple", tuple(g[1] for g in got))
            case ast.Dict(keys=ks, values=vs) if None not in ks:
                k, v = [self.ex(x, env) for x in ks], [self.ex(x, env) for x in vs]
                t = ("dict", self.one(n, [g[1] for g in k]), self.one(n, [g[1] for g in v]))
                if t[1] != EMPTY and not hashable(t[1]):
                    raise Refused(n, f"a key {say(t[1])}")
                return self.typed(T.Make("map", tuple(y[0] for kv in zip(k, v) for y in kv), at=at), t), t
            case ast.ListComp(elt=x) | ast.SetComp(elt=x):
                kind = "list" if isinstance(n, ast.ListComp) else "set"
                e, ts = self.comp(n, kind, [x], env)
                if kind == "set" and not hashable(ts[0]):
                    raise Refused(n, f"a set of {say(ts[0])}")
                return self.typed(e, (kind, base(ts[0]))), (kind, base(ts[0]))
            case ast.DictComp(key=k, value=v):
                e, ts = self.comp(n, "map", [k, v], env)
                if not hashable(ts[0]):
                    raise Refused(n, f"a key {say(ts[0])}")
                t = ("dict", base(ts[0]), base(ts[1]))
                return self.typed(e, t), t
            case ast.JoinedStr(values=vs):
                parts = [v for v in vs if isinstance(v, ast.FormattedValue)]
                got = [self.ex(v.value, env) for v in parts]
                if any(v.format_spec for v in parts) or any(base(t) not in SCALAR for _, t in got):
                    raise Refused(n, "an f-string with a format or with a value that is no number or text")
                return T.Make("text", tuple(g[0] for g in got), at=at), STR
            case ast.Call():
                return self.call(n, env, alone)
        raise Refused(n, {"Lambda": "a lambda", "NamedExpr": ":=", "Await": "await", "Yield": "yield", "YieldFrom": "yield", "GeneratorExp": "a generator",
                          "Attribute": f"the attribute {ast.unparse(n)[:40]}"}.get(type(n).__name__, ast.unparse(n)[:40]))

    def one(self, n, types):
        out = EMPTY
        for t in types:
            out = base(t) if out == EMPTY else join(out, t) or ANY
            if out[0] == "opt" and base(out[1]) != out[1]:
                raise Refused(n, "items of different types")
        return out

    def outside(self, n, got, at):
        if got and got[0] == "constant":
            return T.Const(got[1], at=at), PLAIN[type(got[1]).__name__] if got[1] is not None else NONE
        raise Refused(n, f"the name {ast.unparse(n)[:40]}: {'a function used as a value' if got and got[0] in ('function', 'builtin') else 'no constant number or text that is set once'}")

    def binary(self, n, op, a, b, r):
        """The type of a op b, if that is on the list."""
        k = type(op)
        if number(a) and number(b):
            if FLOAT in (a, b):
                if k in (ast.Add, ast.Sub, ast.Mult, ast.Div):
                    return FLOAT
            elif k in (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod, ast.LShift, ast.RShift):
                return INT
            elif k in (ast.BitAnd, ast.BitOr, ast.BitXor):
                return BOOL if a == b == BOOL else INT
            elif k is ast.Div:
                return FLOAT
            elif k is ast.Pow and isinstance(r, ast.Constant) and type(r.value) is int and r.value >= 0:
                return INT
        if k is ast.Add and (a == b and a in (STR, BYTES) or a[0] == b[0] == "list" and join(a, b)):
            return a if a in (STR, BYTES) else join(a, b)
        if k is ast.Mult and (a in (STR, BYTES) or a[0] == "list") and whole_(b):
            return a
        raise Refused(n, f"{ast.unparse(n)[:50]} with {say(a)} and {say(b)}")

    def comp(self, n, kind, items, env):
        gens, over = [], self.over
        for g in n.generators:
            if g.is_async:
                raise Refused(n, "async")
            seq, t, fragile = self.over_(g.iter, env)
            names = [x.id for x in ast.walk(g.target) if isinstance(x, ast.Name)]
            if any(x in env or x in self.declared for x in names):
                raise Refused(g.target, f"a comprehension that uses the name {names[0]} again")
            target, _, env = self.put(g.target, None, t, env, None)
            self.over += fragile
            conds = []
            for c in g.ifs:
                e, env, _ = self.cond(c, env)
                conds.append(e)
            gens.append((target, seq, tuple(conds)))
        got = [self.ex(x, env) for x in items]
        self.over = over
        return T.Comp(kind, tuple(gens), tuple(g[0] for g in got), at=self.at(n)), [g[1] for g in got]

    # ---- calls
    def call(self, n, env, alone):
        at, f = self.at(n), n.func
        got = self.names(f.id) if isinstance(f, ast.Name) and f.id not in env else self.dotted(f, env) if isinstance(f, ast.Attribute) else None
        if got and got[0] == "function":
            _, unit, sig, why = got
            if sig is None:
                raise Refused(n, f"a call of {ast.unparse(f)}(), which has {why}")
            args = []
            for name, want, x in sig.match(n):
                if self.over and changing(self.ex(x, env)[1]):
                    self.no_change(n)
                args.append(self.give(x, env, want, f"the argument {name}"))
            e = T.Call(unit, tuple(args), "call of a function of the project", f"the result of {ast.unparse(f)[:60]}()", at=at)
            return e if sig.result[0] == "opt" else self.typed(e, sig.result) if sig.result != NONE else e, sig.result
        if got and got[0] == "builtin" and isinstance(f, ast.Name):
            return self.builtin(n, f.id, env, at)
        if isinstance(f, ast.Attribute) and not got:
            e, t = self.ex(f.value, env)
            return self.method(n, f.attr, e, t, env, at, alone)
        raise Refused(n, f"a call of {ast.unparse(f)[:40]}(), which is not in the files that are checked: put it in a function of its own with `# rattle:trust REASON`")

    def builtin(self, n, fn, env, at):
        xs = n.args
        bad = Refused(n, f"{ast.unparse(n)[:50]}: this call may raise, or nobody has looked")
        if any(isinstance(x, ast.Starred) for x in xs):
            raise bad
        if n.keywords and not (fn == "sorted" and len(n.keywords) == 1 and n.keywords[0].arg == "reverse" and isinstance(n.keywords[0].value, ast.Constant)):
            raise bad
        if fn in ("sum", "any", "all") and len(xs) == 1 and isinstance(xs[0], ast.GeneratorExp):
            e, (t,) = self.comp(xs[0], "now", [xs[0].elt], env)
            if fn == "sum" and not number(t) or fn != "sum" and base(t) not in SCALAR:
                raise bad
            t = BOOL if fn != "sum" else FLOAT if t == FLOAT else INT
            return self.typed(T.Apply(FUNCTIONS[fn], (e,), f"the result of {fn}()", at=at), t), t
        if fn in ("set", "dict", "list", "tuple", "str") and not xs:
            return {"set": T.Apply(FUNCTIONS["set"], (), "set()", at=at), "dict": T.Make("map", (), at=at), "str": T.Const("", at=at)}.get(fn, T.Make(fn, (), at=at)), \
                {"set": ("set", EMPTY), "dict": ("dict", EMPTY, EMPTY), "list": ("list", EMPTY), "tuple": ("tuple", ()), "str": STR}[fn]
        got = [self.ex(x, env) for x in xs]
        es, ts = tuple(g[0] for g in got), [g[1] for g in got]
        one = ts[0] if len(ts) == 1 else None
        if fn == "len" and one and (one[0] in ("list", "set", "dict", "tuple", "seq", "range") or one in (STR, BYTES)):
            return self.typed(T.Prim("len", es, at=at), INT), INT
        if fn == "range" and 1 <= len(ts) <= 3 and all(map(whole_, ts)) and (len(ts) < 3 or isinstance(es[2], T.Const) and es[2].v != 0):
            return T.Prim("range", es, at=at), RANGE
        if fn in ("min", "max") and len(ts) >= 2 and all(map(number, ts)) and len({base(t) == FLOAT for t in ts}) == 1:
            t, e = FLOAT if ts[0] == FLOAT else INT, es[0]
            for x in es[1:]:
                e = T.Prim(fn, (e, x), at=at)
            return self.typed(e, t), t
        if fn == "abs" and one and number(one):
            t = FLOAT if one == FLOAT else INT
            return self.typed(T.Prim("abs", es, at=at), t), t
        if fn == "int" and one and whole_(one):
            return T.Prim("int", es, at=at), INT
        if fn == "bool" and one and base(one) in SCALAR or fn == "bool" and one and one[0] in ("list", "dict", "set", "tuple", "seq"):
            return T.Prim("truth", es, at=at), BOOL
        if fn in ("str", "repr") and one and base(one) in SCALAR:
            return T.Apply(FUNCTIONS["str"], es, f"the result of {fn}()", at=at), STR
        if fn == "sum" and one and one[0] in ("list", "seq", "set", "range") and number(self.item(one, n)):
            t = FLOAT if self.item(one, n) == FLOAT else INT
            return self.typed(T.Apply(FUNCTIONS["sum"], es, "the result of sum()", at=at), t), t
        if fn in ("any", "all") and one and one[0] in ("list", "seq", "set") and base(self.item(one, n)) in SCALAR:
            return T.Apply(FUNCTIONS[fn], es, f"the result of {fn}()", at=at), BOOL
        if fn in ("list", "tuple", "sorted", "set") and one and (one[0] in ("list", "seq", "set", "range", "dict") or one in (STR, BYTES)):
            x = base(self.item(one, n))
            if fn == "sorted" and not (number(x) or x in (STR, BYTES)) or fn == "set" and not hashable(x):
                raise bad
            t = ({"list": "list", "sorted": "list", "tuple": "seq", "set": "set"}[fn], x)
            e = T.Apply(FUNCTIONS["set"], es, "the result of set()", at=at) if fn == "set" else T.Prim("copy", es, "tuple" if fn == "tuple" else "list", at=at)
            return self.typed(e, t), t
        raise bad

    def method(self, n, name, e, t, env, at, alone):
        bad = Refused(n, f"{ast.unparse(n)[:50]}: this method of {say(t)} may raise, or nobody has looked")
        if n.keywords or any(isinstance(x, ast.Starred) for x in n.args):
            raise bad
        if t == STR and name == "join" and len(n.args) == 1 and isinstance(n.args[0], ast.GeneratorExp):
            x, (it,) = self.comp(n.args[0], "now", [n.args[0].elt], env)
            if it != STR:
                raise bad
            return T.Method(e, "join", (x,), at=at), STR
        got = [self.ex(x, env) for x in n.args]
        es, ts, k = tuple(g[0] for g in got), [g[1] for g in got], len(got)
        done = lambda result, es=es, name=name: (T.Method(e, name, es, at=at) if result[0] == "opt" or result == NONE else self.typed(T.Method(e, name, es, at=at), result), result)
        if t in (STR, BYTES) and all(x == t for x in ts):
            if k <= TEXT.get(name, -1) and not (name.startswith("remove") and k != 1) and not (name == "casefold" and t == BYTES) or name == "replace" and k == 2:
                return done(t)
            if k == ASKED.get(name, -1) and ("text" if t == STR else "bytes", name) in METHODS:
                return done(BOOL)
            if name in ("find", "rfind", "count") and k == 1:
                return done(INT)
            if name in ("split", "rsplit") and (k == 0 or k == 1 and isinstance(es[0], T.Const) and es[0].v):
                return done(("list", t), name=name + " by a literal" * k)
            if name == "splitlines" and k == 0:
                return done(("list", t))
            if name in ("partition", "rpartition") and k == 1 and isinstance(es[0], T.Const) and es[0].v:
                return done(("tuple", (t, t, t)))
        if t == STR and name == "join" and k == 1 and ts[0][0] in ("list", "seq", "set") and ts[0][1] in (STR, EMPTY):
            return done(STR)
        if t[0] == "list":
            if name in ("append", "insert") and alone and k == 1 + (name == "insert") and (k == 1 or whole_(ts[0])):
                if t[1] == EMPTY:
                    raise Refused(n, f"{ast.unparse(n.func.value)[:30]} has no item type: write `{ast.unparse(n.func.value)[:30]}: list[...] = []`")
                return done(NONE, (*es[:-1], self.to(es[-1], ts[-1], t[1], n, "the item")))
            if name == "extend" and alone and k == 1 and ts[0][0] in ("list", "seq") and EMPTY != t[1] and fits(ts[0][1], t[1]):
                return done(NONE)
            if name in ("clear", "reverse") and alone and k == 0 or name == "sort" and alone and k == 0 and (number(t[1]) or t[1] in (STR, BYTES)):
                return done(NONE)
            if name == "copy" and k == 0:
                return done(t)
        if t[0] == "dict" and EMPTY not in t:
            if name == "get" and k in (1, 2) and hashable(ts[0]) and fits(ts[0], t[1]):
                r = join(t[2], ts[1] if k == 2 else NONE)
                if r:
                    return done(r)
            if name == "copy" and k == 0:
                return done(t)
        if t[0] == "set" and t[1] != EMPTY and name in ("add", "discard") and alone and k == 1 and fits(ts[0], t[1]):
            self.no_change(n)
            return done(NONE)
        raise bad


whole_ = whole                   # `whole` is also the name of a parameter above


class Claims:
    """What the checker asks of annotations (declared.Unit), from a Signature."""
    plain = True                 # every value in the function is of a type of the language itself: no operator runs other code

    def __init__(self, sig):
        self.params = {p: (ty(t), (("declared", f"{p}: {say(t)}, as declared"),)) for p, t, _, _ in sig.params if ty(t).known()}

    def member(self, cls, name):
        return None

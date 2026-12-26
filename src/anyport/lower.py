"""The small tree of syntax.py and the `rattle:` line of a function -> a checking tree (shared/tree.py), for every language.

    rattle: (total: int, seats: Seats, xs: [int; n], off: Percent?) -> int

The line is the type. `int` is as wide as the language's own declaration says, or as its ordinary integer; `[T]` a list; `[T; n]` one
with at least n items (n a number or another parameter); `T?` may be missing. Everything else is a type of `rattle.types`.

Every operation gets the obligation that it has in the language (profiles.py): a divisor that is not 0, an index that exists, a result that
the language's numbers can hold, a value that meets the condition of its type. What is not known is refused with its place.
"""
import re

from shared import refine
from shared import tree as T
from shared.types import Ty

from . import maps
from .syntax import FITS_IN, Refused, place, short, text

BOOL, TEXT, FLOAT, NONE, LIT = ("bool",), ("text",), ("float",), ("none",), ("lit",)
JOINS = ("javascript", "typescript", "java", "csharp", "kotlin", "scala")      # "a" + 1 is a text there
KINDS = {"int": "int", "must": "int", "lit": "int", "bool": "bool", "text": "text", "float": "float", "none": "none", "list": "list", "map": "map"}
WIDTHS = {f"{c}{b}": ("int", b, c == "i") for c in "iu" for b in (8, 16, 32, 64)}
LONGEST = 2 ** 31 - 1              # taken for granted, and written down in languages/README.md: no list has more items
BACK = {"==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}


class BadLine(Exception):
    """A `rattle:` line that is not understood. An error for the person who wrote it, never skipped."""


def limits(t):
    bits, signed = t[-2:]
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)


def whole(t):
    return t[0] in ("int", "must", "lit")


def base(t):
    return ("int", *t[3:]) if t[0] == "must" else t


def ty(t):
    if t[0] == "opt":
        x = ty(t[1])
        return Ty(x.kind, True, x.items, x.item)
    if t[0] == "map":
        return Ty("map", item=ty(t[2]))
    return Ty("list", item=ty(t[1])) if t[0] == "list" else Ty(KINDS[t[0]])


def say(t):
    return {"int": lambda: "int", "lit": lambda: "int", "must": lambda: t[1], "list": lambda: f"[{say(t[1])}]", "opt": lambda: f"{say(t[1])}?",
            "map": lambda: f"[{t[1]}: {say(t[2])}]"}.get(t[0], lambda: t[0])()


def parts(s):
    """Split at the commas that stand outside [ ] and { }."""
    out, depth, last = [], 0, 0
    for i, c in enumerate(s):
        depth += c in "[{(" and 1 or c in "]})" and -1 or 0
        if c == "," and depth == 0:
            out.append(s[last:i])
            last = i + 1
    return [*out, s[last:]]


class Signature:
    """One `rattle:` line. params: [(name, type)]; sizes: {list parameter: the number or parameter that it has at least as many items as}."""

    def __init__(self, line, types, default):
        self.line, self.sizes, self.trusted = line, {}, False
        m = re.fullmatch(r"\((.*)\)\s*(?:->\s*(.+?))?", line.strip())
        if not m:
            raise BadLine(f"`rattle: {line}` is not understood: rattle: (name: type, ...) -> type")
        self.params = []
        given = re.sub(r"^\s*(self|this)\s*(,|$)", "", m[1])     # the object itself needs no type and gets none
        self.records, self.shape_of = {}, ()                  # {parameter: its fields}, and the parameters as the function takes them
        for part in parts(given) if given.strip() else []:
            p = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*:\s*(.+?)\s*", part)
            if not p or p[1] in dict(self.params):
                raise BadLine(f"`{part.strip()}` is not understood: name: type")
            self.params.append((p[1], self.type(p[2], types, default, p[1])))
        self.result = self.type(m[2], types, default) if m[2] else NONE
        for x, n in self.sizes.items():
            if type(n) is str and not whole(dict(self.params).get(n, NONE)):
                raise BadLine(f"[...; {n}]: {n} is no whole number among the parameters")

    def type(self, s, types, default, who=None):
        s = s.strip()
        if s.startswith("{") and s.endswith("}"):
            if who is None:
                raise BadLine(f"`{s}`: a record is only for a parameter")
            fields = []
            for part in parts(s[1:-1]):
                m = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*:\s*(.+?)\s*", part)
                if not m or "__" in m[1] or m[1] in dict(fields):
                    raise BadLine(f"`{part.strip()}` is not understood: field: type")
                t = self.type(m[2], types, default)
                if t[0] not in ("int", "must", "bool", "text"):
                    raise BadLine(f"`{part.strip()}`: a field is a whole number, a bool or a text")
                fields.append((m[1], t))
            return "record", tuple(fields)
        if m := re.fullmatch(r"\[\s*(text|int)\s*:\s*(.+?)\s*\]", s):
            if who is None:
                raise BadLine(f"`{s}`: a map is only for a parameter")
            t = self.type(m[2], types, default)
            if t[0] not in ("int", "must", "bool", "text"):
                raise BadLine(f"`{s}`: a map of {say(t)} is not read")
            return "map", m[1], t
        if s.endswith("?"):
            return "opt", self.type(s[:-1], types, default)
        if m := re.fullmatch(r"\[\s*(.+?)\s*(?:;\s*(\w+)\s*)?\]", s):
            if m[2]:
                if who is None:
                    raise BadLine(f"`{s}`: a number of items is only for a parameter")
                self.sizes[who] = int(m[2]) if m[2].isdigit() else m[2]
            t = self.type(m[1], types, default)
            if t[0] in ("opt", "none", "list"):
                raise BadLine(f"`{s}`: a list of {say(t)} is not read")
            return "list", t
        if s in ("bool", "text", "none"):
            return s,
        if s == "int":
            return default
        if s in WIDTHS:
            return WIDTHS[s]
        if s in types:
            if isinstance(types[s], str):
                raise BadLine(types[s])
            return "must", s, types[s], *default[1:]
        if re.search(r"\bself\b", s):                        # the condition written where the type goes
            try:
                conds = refine.parse(s, lambda n: types.get(n) if type(types.get(n)) is int else None)
            except refine.NotUnderstood as e:
                raise BadLine(f"the condition `{s}` is not understood: {e}") from None
            return "must", s, conds, *default[1:]
        raise BadLine(f"the type `{s}` is not known: int, bool, text, [T], T?, a condition on self, or a type of rattle:type or rattle.types")

    receiver = None                                            # the name of the object, if the line describes its fields

    def flatten(self, fold):
        """A record parameter becomes one parameter for each field, once the function's own header has been compared with the line."""
        self.shape_of = tuple(self.params)
        out = []
        for p, t in self.params:
            if t[0] != "record":
                out.append((p, t))
                continue
            self.records[p] = tuple((fold(f), x) for f, x in t[1])
            out += [(f"{p}__{f}", x) for f, x in self.records[p]]
        if len(dict(out)) != len(out):
            raise BadLine("two parameters of one name, when the records are written out field by field")
        self.params = out

    def native(self, name, t):
        """The width that the language's own declaration gives a parameter."""
        def put(x):
            return ("must", *x[1:3], *t[1:]) if x[0] == "must" else t if x[0] == "int" else (x[0], put(x[1])) if x[0] in ("list", "opt") else (*x[:2], put(x[2])) if x[0] == "map" else x
        self.params = [(p, put(x) if p == name else x) for p, x in self.params]

    def face(self):
        """What a caller depends on."""
        return repr((self.params, self.result, sorted(self.sizes.items()), getattr(self, "shape", None), *([sorted(self.records.items())] if self.records else [])))


class Claims:
    plain = True                                               # every value is of a type that is known here

    def __init__(self, sig):
        self.params = {p: (ty(t), (("declared", f"{p}: {say(t)}"),)) for p, t in sig.params}

    def member(self, *_):
        return None


def bound(body, name):
    """Is this name taken by a loop?"""
    return any(s[0] in ("range", "each") and s[1] == name or any(bound(x, name) for x in s[1:-1] if isinstance(x, list)) for s in body)


def assigned(body, only=None):
    """The names that these statements set."""
    out = set()
    for s in body:
        k = s[0]
        if k in ("set", "aug") and s[1][0] == "var":
            out.add(s[1][1])
        for x in s[1:-1]:
            if isinstance(x, list):
                out |= assigned(x)
        if k in ("range", "each"):
            out.add(s[1])
    return out


def pushed(body):
    """The names of the lists that grow in these statements."""
    out = set()
    for s in body:
        if s[0] == "push" and s[1][0] == "var":
            out.add(s[1][1])
        for x in s[1:-1]:
            if isinstance(x, list):
                out |= pushed(x)
    return out


class Lower:
    def __init__(self, profile, sig, name, node, resolve, result=None):
        """resolve(name, node) -> (unit, Signature) of a function that has a `rattle:` line, or raises Refused."""
        self.p, self.sig, self.fn, self.node, self.resolve, self.out = profile, sig, name, node, resolve, result
        self.declared, self.steps, self.calls, self.refused = dict(sig.params), [], {}, []

    def has_call(self, e):
        """Is a function of the project called in it? What the tables know changes nothing and may be asked twice."""
        if not isinstance(e, tuple):
            return False
        if e[:1] == ("method",) and e[1][0] == "var" and e[1][1] in self.sig.records and not e[3]:
            return False                                       # a field of a record is read
        if e[:1] == ("call",) and e[1] not in self.p.known or e[:1] == ("method",) and e[2] not in self.p.methods:
            return True
        return any(self.has_call(x) for x in e)

    def at(self, n):
        l, c = place(n)
        return l, c + 1, n.end_point[0] + 1, n.end_point[1] + 1

    def function(self, body):
        """T.Function, or None with the reasons in self.refused."""
        given = []
        here = self.at(self.node)
        for p, t in self.sig.params:
            inner = t[1] if t[0] == "opt" else t
            if inner[0] == "must" and t[0] != "opt":
                given += [(op, T.Name(p, "local", at=here), T.Const(c, at=here), refine.claim(inner[1], inner[2], p)) for op, c in inner[2]]
        for p, n in self.sig.sizes.items():
            size = T.Const(n, at=here) if type(n) is int else T.Name(n, "local", at=here)
            given.append(("ge", T.Prim("len", (T.Name(p, "local", at=here),), at=here), size, ("declared", f"{p} has at least {n} items")))
        env = dict(self.sig.params)
        for r in sorted(self.sig.records):
            if r in assigned(body) or any(x.startswith(f"{r}__") for x in assigned(body)) or bound(body, r):
                self.refused.append(((here[0], 0), f"the record {r} is set anew: its fields are what the line says only as long as it is not"))
            if r == self.sig.receiver and (hit := assigned(body) & {f for f, _ in self.sig.records[r]}):      # `seats = 0` is `this.seats = 0`
                self.refused.append(((here[0], 0), f"{min(hit)} is set, and it is a field of {r} in the line"))
        if self.p.last_value and self.sig.result != NONE and self.out is None:
            body = self.last(body)
        try:
            tree, env = self.block(body, env)
        except RecursionError:
            tree, env = (), None
            self.refused.append(((here[0], 0), "it is nested too deeply"))
        if env is not None and self.sig.result != NONE:
            if self.out is not None:
                try:
                    tree = (*tree, T.Return(self.result(env, self.node), at=here))
                except Refused as e:
                    self.refused.append((e.at, e.why))
            elif self.sig.result[0] != "opt":
                self.refused.append(((here[0], 0), f"it may end without a result, and its line says {say(self.sig.result)}"))
        if self.refused:
            return None
        params = tuple((p, None if t[0] == "opt" else KINDS[t[0]], "plain") for p, t in self.sig.params)
        return T.Function(self.fn, params, tree, False, frozenset(), {}, at=here, claims=Claims(self.sig), given=tuple(given))

    def last(self, body):
        """Where the last expression is the result: that expression as a `return`."""
        if not body:
            return body
        *front, s = body
        if s[0] == "do":
            return [*front, ("return", s[1], s[-1])]
        if s[0] == "if" and s[3]:
            return [*front, ("if", s[1], self.last(s[2]), self.last(s[3]), s[-1])]
        if s[0] == "try":
            return [*front, ("try", *(self.last(x) for x in s[1:-1]), s[-1])]
        return body

    # ---- statements
    def block(self, body, env):
        out = []
        for s in body:
            if env is None:                                    # nothing runs here
                break
            try:
                tree, env = getattr(self, "s_" + s[0])(s, dict(env))
                out += tree
            except Refused as e:
                self.refused.append((e.at, e.why))
                if s[0] in ("return", "stop", "break", "continue"):
                    env = None
        return tuple(out), env

    def s_set(self, s, env):
        _, target, e, kind, n = s
        if s[1][0] not in ("var", "index"):
            raise Refused(s[-1], f"a store into {short(s[-1])}")
        if target[0] == "index":
            seq, i, elem = self.place_of(target, env)
            return [T.Assign((T.Item(seq, i, at=self.at(target[-1])),), self.give(e, env, elem, "the item"), at=self.at(n))], env
        x = target[1]
        if x in self.declared:
            t = self.declared[x]
            if t[0] in ("list", "map"):
                raise Refused(n, f"{x} is a {t[0]} parameter and gets another {t[0]}")
            tree = self.give(e, env, t, x)
        elif x == self.out:
            t = self.sig.result
            tree = self.give(e, env, t, "the result")
        else:
            tree, t = self.ex(e, env)
            if t == FLOAT or t == NONE:
                raise Refused(n, f"{x} is {say(t)}: only whole numbers, bools, texts and lists are read")
            if t[0] == "map":
                raise Refused(n, f"{x} would be another name for the same map")
            if t[0] == "list" and e[0] in ("var", "if"):
                raise Refused(n, f"{x} would be another name for the same list")
            if kind and t[0] in ("lit", "int", "must"):
                if t[0] == "lit" and not limits(kind)[0] <= self.constant(e, limits(kind)[0]) <= limits(kind)[1] or t[0] != "lit" and not self.wide(t, kind):
                    raise Refused(n, f"{x} is narrower than what it gets")
                t = kind if t[0] != "must" else (*t[:3], *kind[1:])
            elif t == LIT:
                t = self.p.int if not self.p.infers else ("int", None, True)
            old = env.get(x)
            if old and whole(old) and whole(t) and old[-2] is not None and not kind:
                if t[-2] is not None and not self.wide(t, old):
                    raise Refused(n, f"{x} is narrower than what it gets")
                t = (*t[:-2], *old[-2:])
        env[x] = t if x not in self.declared else self.narrow(t, e, env)
        return [T.Assign((T.Name(x, "local", at=self.at(target[-1])),), tree, at=self.at(n))], env

    def constant(self, e, other):
        return e[1] if e[0] == "int" else other

    def narrow(self, t, e, env):
        """A parameter that may be missing and gets a value is not missing afterwards."""
        return t[1] if t[0] == "opt" and e[0] not in ("none", "var", "if", "call") else t

    def s_aug(self, s, env):
        _, target, op, e, n = s
        return self.s_set(("set", target, ("bin", op, target, e, n), None, n), env)

    def s_push(self, s, env):
        _, xs, item, n = s
        seq, t = self.ex(xs, env)
        if xs[0] != "var" or t[0] != "list":
            raise Refused(n, short(n))
        if self.sig.sizes.get(xs[1]):
            raise Refused(n, f"{xs[1]} has a fixed place")
        return [T.Do(T.Method(seq, "append", (self.give(item, env, t[1], "the item"),), at=self.at(n)), at=self.at(n))], env

    def s_if(self, s, env):
        _, c, then, other, n = s
        tree, yes, no = self.cond(c, env)
        a, ea = self.block(then, yes)
        b, eb = self.block(other, no)
        return [T.If(tree, a, b, at=self.at(n))], self.join(ea, eb)

    lost = frozenset()

    def s_try(self, s, env):
        """Nobody knows how far the body came when it is caught, so a handler knows nothing of what the body sets."""
        _, body, *handlers, n = s
        inner, after = self.block(body, env)
        known = {x: t for x, t in env.items() if x not in assigned(body) and x not in pushed(body)}
        out = []
        self.lost, before = self.lost | (env.keys() - known.keys()), self.lost
        for h in handlers:
            tree, e = self.block(h, known)
            out.append(((), None, tree))
            after = self.join(after, e)
        self.lost = before
        return [T.Try(inner, tuple(out), (), (), at=self.at(n))], after

    def s_caught(self, s, env):
        _, names, n = s
        for x in names:
            if x in env or x in self.declared or x in self.sig.records:
                raise Refused(n, f"{x} is a name of this function already")
        return [], env

    def join(self, a, b):
        if a is None or b is None:
            return b if a is None else a
        out = {}
        for x in a.keys() & b.keys():
            s, t = a[x], b[x]
            if s == t:
                out[x] = s
            elif whole(s) and whole(t):
                w = s if t[-2] is None else t
                out[x] = ("int", *w[-2:])
            elif "opt" in (s[0], t[0]):
                out[x] = s if s[0] == "opt" else t
        return out

    def around(self, body, env):
        """The types that hold at the head of a loop, however often it has run."""
        for x in assigned(body) & env.keys():
            env[x] = self.declared.get(x, self.sig.result if x == self.out else ("int", *env[x][-2:]) if env[x][0] == "must" else env[x])
        return env

    def s_while(self, s, env):
        _, c, body, step, n = s
        env = self.around([*body, *step], env)
        tree, yes, no = self.cond(c, env)
        self.steps.append(step)
        inner, after = self.block(body, yes)
        self.steps.pop()
        if step and after is not None:
            more, after = self.block(step, after)
            inner += more
        self.same(env, after, n)
        out = no
        if c[:2] == ("bool", True):
            out = env if any(x[0] == "break" for x in flat(body)) else None
        elif any(x[0] == "break" for x in flat(body)):
            out = env
        return [T.While(tree, inner, (), at=self.at(n))], out

    def same(self, env, after, n):
        for x in env if after is not None else ():
            if x not in after or whole(env[x]) and env[x][0] == "must" and after[x] != env[x] and x not in self.declared:
                raise Refused(n, f"{x} changes its type in the loop")

    def s_range(self, s, env):
        _, x, low, high, inside, body, n = s
        if x in assigned(body):
            raise Refused(n, f"{x} is changed inside its own loop")
        a, ta = self.ex(low, env)
        b, tb = self.ex(high, env)
        if not whole(ta) or not whole(tb):
            raise Refused(n, "a loop over something else than whole numbers")
        if inside:
            b = T.Op("add", b, T.Const(1, at=self.at(n)), at=self.at(n))
        t = self.widen(ta, tb, n)
        env = self.around(body, env)
        self.steps.append([])
        inner, after = self.block(body, {**env, x: self.p.int if t == LIT else base(t)})
        self.steps.pop()
        self.same(env, after, n)
        env.pop(x, None)
        return [T.For(T.Name(x, "local", at=self.at(n)), T.Prim("range", (a, b), at=self.at(n)), inner, (), at=self.at(n))], env

    def s_each(self, s, env):
        _, x, e, body, n = s
        seq, t = self.ex(e, env)
        if t[0] != "list" or x in assigned(body):
            raise Refused(n, f"the loop {short(n)}")
        if e[0] == "var" and any(y[0] in ("push", "do") or y[0] == "set" and self.has_call(y[2]) for y in flat(body)):
            raise Refused(n, "the list may change while the loop runs over it")
        env = self.around(body, env)
        self.steps.append([])
        inner, after = self.block(body, {**env, x: t[1]})
        self.steps.pop()
        self.same(env, after, n)
        env.pop(x, None)
        at = self.at(n)
        if e[0] == "var" and isinstance(seq, T.Name):          # by its places: a counter in the loop is held against the length
            i = T.Name(f"{x} at", "local", at=at)
            size = refine.Known(T.Prim("len", (seq,), at=at), "a length", (("ge", 0), ("le", LONGEST)), at=at)
            first = T.Assign((T.Name(x, "local", at=at),), T.Item(seq, i, at=at), at=at)
            return [T.For(i, T.Prim("range", (T.Const(0, at=at), size), at=at), type(inner)([first, *inner]), (), at=at)], env
        return [T.For(T.Name(x, "local", at=at), seq, inner, (), at=at)], env

    def result(self, env, n):
        if self.out is None:
            raise Refused(n, "it returns without a value")
        if self.out not in env:
            raise Refused(n, "the result may not be set here")
        return self.read(self.out, env[self.out], n)

    def s_return(self, s, env):
        _, e, n = s
        want = self.sig.result
        if want == NONE:
            if e is not None and e[0] != "none":
                raise Refused(n, "it gives a value, and its line has no `->`")
            return [T.Return(T.Const(None, at=self.at(n)), at=self.at(n))], None
        if e is None:
            return [T.Return(T.Const(None, at=self.at(n)) if want[0] == "opt" else self.result(env, n), at=self.at(n))], None
        return [T.Return(self.give(e, env, want, "the result"), at=self.at(n))], None

    def s_break(self, s, env):
        return [T.Break(at=self.at(s[-1]))], None

    def s_continue(self, s, env):
        step = self.steps[-1] if self.steps else []
        more, _ = self.block(step, env)
        return [*more, T.Continue(at=self.at(s[-1]))], None

    def s_stop(self, s, env):
        return [T.Raise((), at=self.at(s[-1]))], None

    def s_do(self, s, env):
        _, e, n = s
        if e[0] != "call":
            raise Refused(n, short(n))
        return [T.Do(self.ex(e, env)[0], at=self.at(n))], env

    # ---- conditions: (tree, the types if it holds, the types if not)
    def cond(self, e, env):
        n, at = e[-1], self.at(e[-1])
        if e[0] in ("and", "or"):
            a, y1, n1 = self.cond(e[1], env)
            b, y2, n2 = self.cond(e[2], y1 if e[0] == "and" else n1)
            tree = T.Logic("and_value" if e[0] == "and" else "or_value", (a, b), at=at)
            return (tree, y2, self.join(n1, n2)) if e[0] == "and" else (tree, self.join(y1, y2), n2)
        if e[0] == "un" and e[1] == "!":
            a, yes, no = self.cond(e[2], env)
            return T.Un("not", a, at=at), no, yes
        if e[0] == "bin" and e[1] in ("==", "!=") and ("none" in (e[2][0], e[3][0])):
            x = e[3] if e[2][0] == "none" else e[2]
            t = env.get(x[1]) if x[0] == "var" else None
            if t is None and (tree := maps.against_nothing(self, e, env)) is not None:
                return tree, dict(env), dict(env)
            if t is None or t[0] != "opt":
                raise Refused(n, f"{short(n)}: it is never missing")
            tree = T.Cmp(T.Name(x[1], "local", at=at), ("same" if e[1] == "==" else "notsame",), (T.Const(None, at=at),), at=at)
            there, gone = {**env, x[1]: t[1]}, dict(env)
            return (tree, gone, there) if e[1] == "==" else (tree, there, gone)
        tree, t = self.ex(e, env)
        if t != BOOL:
            raise Refused(n, f"{short(n)} is used as a condition and is {say(t)}: write the comparison")
        if not isinstance(tree, (T.Cmp, T.Logic, T.Un)):
            tree = T.Prim("truth", (tree,), at=at)
        return tree, dict(env), dict(env)

    # ---- expressions: (tree, type)
    def read(self, x, t, n):
        return self.known(T.Name(x, "local", at=self.at(n)), t, n)

    def known(self, e, t, n):
        if t[0] == "must":
            return refine.Known(e, t[1], t[2], at=self.at(n))
        if t[0] == "int" and t[1] is not None:
            lo, hi = limits(t)
            return refine.Known(e, f"a {t[1]}-bit number", (("ge", lo), ("le", hi)), at=self.at(n))
        return e

    def ex(self, e, env):
        return getattr(self, "e_" + e[0])(e, env)

    def e_int(self, e, env):
        return T.Const(e[1], at=self.at(e[-1])), self.literal(e)

    def literal(self, e):
        """The type of a number that is written out: LIT where it takes the one that it is put in."""
        if self.p.name in FITS_IN or self.p.int[1] != 32:
            return LIT
        said = re.fullmatch(r"-?\s*(0[xX][0-9a-fA-F_']+|[0-9_']+)([uUlL]*)", text(e[-1]).strip()) if hasattr(e[-1], "start_byte") else None
        ends = said[2].lower() if said and self.p.name != "r" else ""              # R's 5L is its usual whole number
        low, high = limits(self.p.int)
        if ends:
            t = ("int", 64 if "l" in ends or abs(e[1]) >> 32 else 32, "u" not in ends)
        elif low <= e[1] <= high:
            return LIT
        elif said and said[1][:2] in ("0x", "0X") and self.p.name not in ("kotlin", "powershell"):
            raise Refused(e[-1], f"the number {said[0]}: in {self.p.title} it does not fit an int, and may be negative or unsigned. Write it with a suffix, or in decimal")
        else:
            t = ("int", 64, True)
        if not limits(t)[0] <= e[1] <= limits(t)[1]:
            raise Refused(e[-1], f"the number {e[1]} does not fit")
        return t

    def e_bool(self, e, env):
        return T.Const(e[1], at=self.at(e[-1])), BOOL

    def e_text(self, e, env):
        return T.Const(e[1], at=self.at(e[-1])), TEXT

    def e_format(self, e, env):
        parts = []
        for x in e[1]:
            v, t = self.ex(x, env)
            if not (whole(t) or t in (BOOL, TEXT)):            # an object's own way of being written may fail
                raise Refused(e[-1], f"{short(e[-1])}: {say(t)} put into a text")
            parts.append(v)
        return T.Make("text", tuple(parts), at=self.at(e[-1])), TEXT

    def e_none(self, e, env):
        return T.Const(None, at=self.at(e[-1])), NONE

    def e_var(self, e, env):
        if e[1] not in env:
            if e[1] in self.p.known:
                return self.e_call(("call", e[1], (), e[-1]), env)
            if e[1] in self.lost:
                raise Refused(e[-1], f"{e[1]} is set in the try, and nobody knows how far that came")
            raise Refused(e[-1], f"{e[1]} is not set here on every path, or it is no name of this function")
        return self.read(e[1], env[e[1]], e[-1]), env[e[1]]

    def e_list(self, e, env):
        n, got = e[-1], [self.ex(x, env) for x in e[1]]
        ts = {base(t) for _, t in got}
        t = next(iter(ts - {LIT}), self.p.int)
        if ts - {LIT, t} or t[0] in ("list", "none", "float", "opt", "map"):
            raise Refused(n, f"the list {short(n)}")
        return T.Make("list", tuple(x for x, _ in got), at=self.at(n)), ("list", t)

    def e_if(self, e, env):
        c, yes, no = self.cond(e[1], env)
        (a, s), (b, t) = self.ex(e[2], yes), self.ex(e[3], no)
        if whole(s) and whole(t):
            r = self.widen(s, t, e[-1])
        elif s == t and s[0] not in ("list", "map"):
            r = s
        else:
            raise Refused(e[-1], f"{short(e[-1])} is of two types")
        return T.Choose(c, a, b, at=self.at(e[-1])), r

    def e_maybe(self, e, env):
        return maps.maybe(self, e, env)

    def e_sure(self, e, env):
        return maps.sure(self, e, env)

    def e_inside(self, e, env):
        return maps.inside(self, e, env)

    def e_and(self, e, env):
        return self.cond(e, env)[0], BOOL

    e_or = e_and

    def e_store(self, e, env):
        """COBOL: a number on its way into a PICTURE. Decimals are cut off, and nothing else may be lost."""
        _, shown, low, high, bits, x, n = e
        tree, t = self.ex(x, env)
        if t == FLOAT and tree[0] == "quotient":
            tree, t = self.divide("trunc", *tree[1:])
        if not whole(t):
            raise Refused(n, f"{short(n)} is {say(t)}, and a whole number is needed")
        lo, hi = between(tree)
        if None not in (lo, hi) and low <= lo and hi <= high:
            return tree, ("int", bits, True)
        return refine.Meets(tree, shown, (("ge", low), ("le", high)), at=self.at(n)), ("int", bits, True)

    def e_un(self, e, env):
        if e[1] == "!":
            return self.cond(e, env)[0], BOOL
        a, t = self.number(e[2], env)
        if e[1] == "-":
            return self.fit(T.Un("neg", a, at=self.at(e[-1])), self.promote(t), e[-1])
        raise Refused(e[-1], short(e[-1]))

    def number(self, e, env):
        a, t = self.ex(e, env)
        if not whole(t):
            if t[0] == "opt":
                raise Refused(e[-1], f"{short(e[-1])} may be missing: test it first")
            raise Refused(e[-1], f"{short(e[-1])} is {say(t)}, and a whole number is needed")
        return a, t

    def promote(self, t):
        t = base(t)
        return ("int", self.p.promote, True) if t != LIT and t[1] is not None and self.p.promote > t[1] else t

    def wide(self, a, b):
        """Does every number of type a fit in b?"""
        if a[-2] is None or b[-2] is None:
            return True
        (l1, h1), (l2, h2) = limits(a), limits(b)
        return l2 <= l1 and h1 <= h2

    def widen(self, a, b, n):
        a, b = self.promote(a), self.promote(b)
        if a == LIT or b == LIT:
            return b if a == LIT else a
        if a[1] is None or b[1] is None:
            return a if b[1] is None else b
        if a[2] != b[2]:
            raise Refused(n, f"{short(n)}: a signed and an unsigned number: convert one")
        return a if a[1] >= b[1] else b

    def fit(self, tree, t, n):
        """(the result of an operation in the language's own numbers, its type)."""
        if t == LIT:
            t = self.p.int
        if t[1] is None:
            t = ("int", self.p.int[1], True)
            wide = ("int", None, True)
        else:
            wide = t
        if self.p.int[1] is None:
            return tree, wide
        how = self.p.over if t[2] else self.p.over_unsigned
        lo, hi = between(tree)
        if how == "wrap" and None not in (lo, hi) and limits(t)[0] <= lo and hi <= limits(t)[1]:
            return tree, wide                                  # its types say that it fits
        if self.p.least is not None:                           # R: the lowest pattern of bits means NA, no number
            tree = refine.Meets(tree, "number of the language", (("ge", self.p.least),), at=self.at(n))
        return (T.Wrap if how == "wrap" else T.Fits)(t[1], t[2], tree, at=self.at(n)), wide

    def e_bin(self, e, env):
        _, op, l, r, n = e
        at = self.at(n)
        if op in ("==", "!=") and l[0] == "call" and self.p.known.get(l[1]) == "compare3" and len(l[2]) == 2 and r[0] == "int" and r[1] == 0:
            return self.e_bin(("bin", "same" if op == "==" else "differs", *l[2], n), env)          # strcmp(a, b) == 0
        if op in ("same", "differs", "join") or op == "*" and self.p.name == "julia":
            (a, s), (b, t) = self.ex(l, env), self.ex(r, env)
            if op in ("same", "differs"):
                if not s == t == TEXT:
                    raise Refused(n, f"{short(n)}: {say(s)} and {say(t)}")
                return T.Cmp(a, ("eq" if op == "same" else "ne",), (b,), at=at), BOOL
            if op == "join" or TEXT in (s, t):
                # PHP, Lua and Perl write a whole number out by themselves; Julia's * takes two texts only
                if not all(x == TEXT or op == "join" and whole(x) for x in (s, t)):
                    raise Refused(n, f"{short(n)}: {say(s)} and {say(t)}")
                return T.Make("text", (a, b), at=at), TEXT
        if op in BACK:
            if self.p.name == "java" and op in ("==", "!=") and maps.boxed(self, l, env) and maps.boxed(self, r, env):
                raise Refused(n, f"{short(n)}: this asks whether two objects are the same one, not whether their values are equal. Put one of them in an int first")
            (a, s), (b, t) = self.ex(l, env), self.ex(r, env)
            if whole(s) and whole(t):
                if s != LIT and t != LIT:
                    self.widen(s, t, n)
                elif (x := s if t == LIT else t) != LIT and x[-2] is not None and not x[-1] and self.constant(r if t == LIT else l, 0) < 0:
                    raise Refused(n, f"{short(n)}: a negative number and an unsigned one")
            elif not (s == t == BOOL or s == t == TEXT and self.p.text_equal) or op not in ("==", "!="):
                raise Refused(n, f"{short(n)}: {say(s)} and {say(t)}" + (" may be missing: test it first" if "opt" in (s[0], t[0]) else ""))
            return T.Cmp(a, (BACK[op],), (b,), at=at), BOOL
        if op == "+":
            (a, s), (b, t) = self.ex(l, env), self.ex(r, env)
            if TEXT in (s, t):                                 # joined; with a number too, where the language writes it out by itself
                other = t if s == TEXT else s
                if other != TEXT and not (self.p.name in JOINS and (whole(other) or other == BOOL)):
                    raise Refused(n, f"{short(n)}: {say(s)} and {say(t)}")
                return T.Make("text", (a, b), at=at), TEXT
        (a, s), (b, t) = self.number(l, env), self.number(r, env)
        if op in ("+", "-", "*"):
            if s == t == LIT and isinstance(a, T.Const) and isinstance(b, T.Const):
                v = {"+": a.v + b.v, "-": a.v - b.v, "*": a.v * b.v}[op]
                if self.p.name in FITS_IN or self.p.int[1] is None or limits(self.p.int)[0] <= v <= limits(self.p.int)[1]:
                    return T.Const(v, at=at), LIT                      # else it is counted in the language's int, and does not fit there
            return self.fit(T.Op({"+": "add", "-": "sub", "*": "mul"}[op], a, b, at=at), self.widen(s, t, n), n)
        if op in ("/", "%", "//"):
            return self.divide(self.p.division.get(op), a, b, self.widen(s, t, n), n, self.has_call(l) or self.has_call(r))
        if op in ("<<", ">>") and self.p.shift != "refuse":
            w = self.promote(s) if s != LIT else self.p.int
            bits = w[1] or self.p.int[1]
            b = T.Op("bitand", b, T.Const(bits - 1, at=at), at=at) if self.p.shift == "mask" else T.Fits(bits.bit_length() - 1, False, b, "shift", at=at) if self.p.shift == "within" else b
            if op == ">>":
                return T.Op("ashr", a, b, at=at), w
            if self.p.over == "wrap":
                return self.fit(T.Op("shl", a, b, at=at), w, n)
            return T.Fits(bits - 1, False, T.Op("shl", a, b, at=at), at=at), w
        raise Refused(n, f"{short(n)}: the operator {op}")

    def divide(self, how, a, b, t, n, twice=False):
        """how: trunc, floor or float for a quotient; truncmod or floormod for a rest."""
        at = self.at(n)
        if how == "float":
            return ("quotient", a, b, t, n, twice), FLOAT
        if how is None:
            raise Refused(n, f"{short(n)}: this division")
        zero = lambda op, x, c: T.Cmp(x, (op,), (T.Const(c, at=at),), at=at)
        if how == "euclid":                                    # never negative: the rest of a division by |b|
            if twice:
                raise Refused(n, f"{short(n)}: a call inside a division: give its result a name first")
            tree = T.Choose(zero("lt", b, 0), T.Op("floormod", a, T.Un("neg", b, at=at), at=at), T.Op("floormod", a, b, at=at), at=at)
            return (tree if not isinstance(b, T.Const) else T.Op("floormod", a, T.Const(abs(b.v), at=at), at=at)), t if t != LIT else self.p.int
        if how in ("floor", "floormod"):
            tree = signs(T.Op("floordiv" if how == "floor" else "floormod", a, b, at=at), at)
        else:
            tree = T.Op("truncdiv" if how == "trunc" else "truncmod", a, b, at=at)
            if (between(a)[0] or -1) >= 0 and (between(b)[0] or 0) > 0 or between(a)[0] == 0 and (between(b)[0] or 0) > 0:
                tree = signs(T.Op("floordiv" if how == "trunc" else "floormod", a, b, at=at), at)
            elif not twice:                                    # the two ways of rounding agree here, and more is known of the first
                tree = T.Choose(T.Logic("and_value", (zero("ge", a, 0), zero("gt", b, 0)), at=at), within(T.Op("floordiv" if how == "trunc" else "floormod", a, b, at=at), at), tree, at=at)
        w = t if t != LIT and t[1] is not None else self.p.int
        rest = how in ("floormod", "truncmod")
        if ("%" if rest else "/") in self.p.edge and w[1] is not None and w[2] and not (isinstance(b, T.Const) and b.v != -1) \
                and not (between(b)[0] or -1) >= 0 and between(b)[0] != 0 and not (between(a)[0] is not None and between(a)[0] > limits(w)[0]):
            if twice:
                raise Refused(n, f"{short(n)}: a call inside a division: give its result a name first")
            minus = T.Fits(w[1], w[2], T.Un("neg", a, at=at), at=at)      # the least number by -1 stops the program, also for the rest
            return T.Choose(zero("eq", b, -1), T.Op("floormod", minus, T.Const(1, at=at), at=at) if rest else minus, tree, at=at), t if t != LIT else self.p.int
        if rest or self.p.int[1] is None or isinstance(b, T.Const) and b.v != -1 or (between(b)[0] or -1) >= 0 or between(b)[0] == 0:
            return tree, t if t != LIT else self.p.int
        if (self.p.over if t[-1] or t == LIT else "wrap") == "wrap":
            return self.fit(tree, t, n)
        if twice:
            raise Refused(n, f"{short(n)}: a call inside a division: give its result a name first")
        w = t if t != LIT and t[1] is not None else self.p.int  # the least number divided by -1 does not fit
        return T.Choose(zero("eq", b, -1), T.Fits(w[1], w[2], T.Un("neg", a, at=at), at=at), tree, at=at), t if t != LIT else self.p.int

    def place_of(self, e, env):
        seq, t = self.ex(e[1], env)
        if t[0] == "map":
            raise Refused(e[-1], f"{short(e[-1])}: a map is only read, not changed")
        i, ti = self.number(e[2], env)
        if t[0] != "list":
            raise Refused(e[-1], f"{short(e[-1])}: an item of {say(t)}")
        if self.p.base:
            i = T.Op("sub", i, T.Const(self.p.base, at=self.at(e[-1])), at=self.at(e[-1]))
        return seq, i, t[1]

    def e_index(self, e, env):
        if (got := maps.read(self, e, env)) is not None:
            return got
        seq, i, t = self.place_of(e, env)
        item = T.Typed(T.Item(seq, i, at=self.at(e[-1])), (ty(t), (("declared", f"the items of the list are {say(t)}"),)), at=self.at(e[-1]))
        return self.known(item, t, e[-1]), t

    def e_method(self, e, env):
        _, x, name, args, n = e
        if x[0] == "var" and x[1] in self.sig.records and not args:       # a field that the line declares, read
            if name not in dict(self.sig.records[x[1]]):
                raise Refused(n, f"{x[1]} has no field {name} in its line")
            return self.e_var(("var", f"{x[1]}__{name}", n), env)
        if (got := maps.read(self, e, env)) is not None:
            return got
        how = self.p.methods.get(name)
        if how is None and x[0] == "var" and x[1] in env:
            raise Refused(n, f"{short(n)}: the checker does not know .{name}")
        if how is None:                                        # a module or a class before a function's name
            def path(y):                                        # which module or class: the resolver sees that the function lies there
                if y[0] == "var":
                    return y[1]
                if y[0] == "method" and not y[3]:
                    return f"{path(y[1])}.{y[2]}"
                raise Refused(n, f"{short(n)}: a call on a value, and the checker does not know .{name} of it")
            return self.e_call(("call", f"{path(x)}.{name}", args, n), env)
        return self.built(how, (x, *args), n, env)

    def e_call(self, e, env):
        _, name, args, n = e
        if (got := maps.read(self, e, env)) is not None:
            return got
        if self.p.known.get(name) == "sametext" and len(args) >= 2:          # strcmp of MATLAB; std.mem.eql of Zig, after the type
            return self.e_bin(("bin", "same", *args[-2:], n), env)
        if self.p.known.get(name) == "jointext" and len(args) == 2:
            return self.e_bin(("bin", "join", *args, n), env)
        if name in self.p.known:
            return self.built(self.p.known[name], args, n, env)
        if self.p.calls_index and name in env and len(args) == 1:
            return self.e_index(("index", ("var", name, n), args[0], n), env)
        unit, sig = self.resolve(name, n)
        if sig.receiver:
            raise Refused(n, f"{name}() reads fields of its object, and a call to such a method is not read yet")
        if self.sig.receiver and self.p.name in ("java", "csharp", "cpp", "kotlin", "swift"):
            raise Refused(n, f"{name}() could set a field without saying whose it is, and this method reads fields of its object")
        if self.sig.receiver and sig.trusted:
            raise Refused(n, f"{name}() is not checked and could change the object whose fields are read here")
        if sig.records:                                        # a record is handed on field by field, and each is shown to fit
            if len(args) != len(sig.shape_of):
                raise Refused(n, f"{name} takes {len(sig.shape_of)} arguments, and gets {len(args)}")
            if sig.trusted:
                raise Refused(n, f"{name}() is not checked and takes a record, whose fields it could change")
            spread = []
            for (p, t), a in zip(sig.shape_of, args):
                if t[0] != "record":
                    spread.append(a)
                    continue
                have = dict(self.sig.records.get(a[1], ())) if a[0] == "var" else {}
                if not all(f in have for f, _ in sig.records[p]):
                    raise Refused(n, f"{name}() takes a record as {p}: hand it a record parameter that has its fields")
                spread += [("var", f"{a[1]}__{f}", a[-1]) for f, _ in sig.records[p]]
            args = spread
        if len(args) != len(sig.params):
            raise Refused(n, f"{name} takes {len(sig.params)} arguments, and gets {len(args)}")
        reads, at = [], self.at(n)
        for (p, t), a in zip(sig.params, args):
            x = self.give(a, env, t, p)
            if p in sig.sizes:
                size = sig.sizes[p]
                many = T.Const(size, at=at) if type(size) is int else self.ex(args[[q for q, _ in sig.params].index(size)], env)[0]
                x = T.Reslice(x, T.Const(0, at=at), many, None, at=self.at(a[-1]))
            reads.append(x)
        self.calls[unit] = None
        r = sig.result
        claim = (ty(r), (("declared", f"{name} gives {say(r)}"),))
        return self.known(T.Call(unit, tuple(reads), "a function with a rattle line", f"the result of {name}", claim=claim, at=at), r, n), r

    def built(self, how, args, n, env):
        """What the language's own functions do, by the table."""
        at = self.at(n)
        one = lambda: self.number(args[0], env)
        if how in ("len", "last") and len(args) == 1:
            seq, t = self.ex(args[0], env)
            if t[0] != "list" and not (t[0] == "map" and how == "len"):
                raise Refused(n, f"{short(n)}: the length of {say(t)}")
            size = refine.Known(T.Prim("len", (seq,), at=at), "a length", (("ge", 0), ("le", LONGEST)), at=at)
            return (size if how == "len" else T.Op("sub", size, T.Const(1, at=at), at=at)), self.p.len
        if how in ("trunc", "floor", "ceil") and len(args) == 1:
            q, t = self.ex(args[0], env)
            if t == FLOAT and q[0] == "quotient" and how == "ceil":
                _, a, b, t, m, twice = q                       # a / b rounded up is (a + b - 1) / b rounded down, for a b that is a number
                if not isinstance(b, T.Const) or b.v < 1:
                    raise Refused(n, f"{short(n)}: rounding up is read for a division by a positive number that stands there")
                return self.divide("floor", T.Op("add", a, T.Const(b.v - 1, at=at), at=at), b, t, m, twice)
            if t == FLOAT and q[0] == "quotient":
                return self.divide(how, *q[1:])
            if whole(t):
                return q, t
        if how in ("divtrunc", "divfloor", "truncmod", "floormod") and len(args) == 2:
            (a, s), (b, t) = self.number(args[0], env), self.number(args[1], env)
            return self.divide(how.removeprefix("div"), a, b, self.widen(s, t, n), n, self.has_call(args))
        if how in ("min", "max") and len(args) == 2:
            (a, s), (b, t) = self.number(args[0], env), self.number(args[1], env)
            return T.Prim(how, (a, b), at=at), self.widen(s, t, n)
        if how == "abs or stop" and len(args) == 1:            # it goes round nowhere, also where the language's own - does
            a, t = one()
            w = self.promote(t) if t != LIT else self.p.int
            return T.Fits(w[1], w[2], T.Prim("abs", (a,), at=at), at=at), w
        if how == "abs" and len(args) == 1:
            a, t = one()
            return self.fit(T.Prim("abs", (a,), at=at), self.promote(t), n)
        if how == "same" and len(args) == 1:                   # a conversion that must not change the number
            a, t = one()
            return a, t
        if how in WIDTHS and len(args) == 1:
            a, t = one()
            w = WIDTHS[how]
            return (a if t != LIT and t[-2] is not None and self.wide(t, w) else T.Fits(w[1], w[2], a, at=at)), w
        raise Refused(n, short(n))

    def give(self, e, env, want, what):
        """The tree of e where a value of type `want` is needed: with the obligation that it is one."""
        n = e[-1]
        if want[0] == "opt":
            if e[0] == "none":
                return T.Const(None, at=self.at(n))
            if e[0] == "if":
                c, yes, no = self.cond(e[1], env)
                return T.Choose(c, self.give(e[2], yes, want, what), self.give(e[3], no, want, what), at=self.at(n))
            if e[0] in ("var", "call"):
                tree, t = self.ex(e, env)
                if t == want:
                    return tree
            return self.give(e, env, want[1], what)
        if want[0] == "must" and e[0] == "if":
            c, yes, no = self.cond(e[1], env)
            return T.Choose(c, self.give(e[2], yes, want, what), self.give(e[3], no, want, what), at=self.at(n))
        tree, t = self.ex(e, env)
        if t[0] == "opt":
            raise Refused(n, f"{short(n)} may be missing, and {what} is {say(want)}: test it first")
        if whole(want) and whole(t):
            if t != LIT and e[0] == "int" and want[-2] is not None and limits(want)[0] <= e[1] <= limits(want)[1]:
                t = LIT                                                # a number that is written out, and fits
            if t != LIT and not self.wide(t, want):
                if self.p.name != "mysql":
                    raise Refused(n, f"{short(n)} is wider than {what}: convert it")
                tree = T.Fits(want[-2], want[-1], tree, "overflow", at=self.at(n))      # MySQL converts by itself, and fails if it does not fit
                t = (*t[:-2], *want[-2:])
            if t == LIT and want[-2] is not None and isinstance(tree, T.Const) and not limits(want)[0] <= tree.v <= limits(want)[1]:
                raise Refused(n, f"{tree.v} does not fit in {what}")
            if want[0] == "must" and t[:3] != want[:3]:
                return refine.Meets(tree, want[1], want[2], at=self.at(n))
            return tree
        if t == want or want[0] == t[0] == "list" and e[0] == "list" and all(whole(x) for x in (t[1], want[1])) and want[1][0] != "must":
            return tree
        raise Refused(n, f"{short(n)} is {say(t)}, and {what} is {say(want)}")


def between(e):
    """(least, greatest) value of a tree as its types and constants say, None where they say nothing."""
    none = None, None
    if isinstance(e, T.Const):
        return (e.v, e.v) if type(e.v) is int else none
    if isinstance(e, refine.Known):
        lo, hi = between(e.e)
        for op, c in e.conds:
            low, high = {"ge": (c, None), "gt": (c + 1, None), "le": (None, c), "lt": (None, c - 1), "eq": (c, c), "ne": none}[op]
            lo, hi = low if lo is None or low is not None and low > lo else lo, high if hi is None or high is not None and high < hi else hi
        return lo, hi
    if isinstance(e, T.Typed):
        return between(e.e)
    if isinstance(e, T.Fits):
        return between(e.e)
    if isinstance(e, T.Wrap):
        lo, hi = between(e.e)
        a, b = limits((e.bits, e.signed))
        return (lo, hi) if None not in (lo, hi) and a <= lo and hi <= b else (a, b)
    if isinstance(e, T.Choose):
        (a, b), (c, d) = between(e.a), between(e.b)
        return None if None in (a, c) else min(a, c), None if None in (b, d) else max(b, d)
    if isinstance(e, T.Op):
        (a, b), (c, d) = between(e.l), between(e.r)
        if e.op == "add":
            return None if None in (a, c) else a + c, None if None in (b, d) else b + d
        if e.op == "sub":
            return None if None in (a, d) else a - d, None if None in (b, c) else b - c
        if e.op == "mul":
            if None not in (a, b, c, d):
                ends = [x * y for x in (a, b) for y in (c, d)]
                return min(ends), max(ends)
            return (a * c, None) if None not in (a, c) and a >= 0 and c >= 0 else none
        if e.op == "floormod" and c is not None and c > 0:
            return 0, None if d is None else d - 1
        if e.op == "floordiv" and None not in (a, c) and a >= 0 and c > 0:
            return 0, None if b is None else b // c
    return none


def within(e, at):
    """a / b for a >= 0 and b > 0, written as the same number between 0 and a: so the prover sees both ends, and nothing is taken on trust."""
    if e.op != "floordiv" or isinstance(e.r, T.Const):
        return e
    return T.Prim("max", (T.Const(0, at=at), T.Prim("min", (e, e.l), at=at)), at=at)


def signs(e, at):
    """A quotient by something that is no constant, with what the ends of both sides say of it: the prover does not multiply unknowns."""
    lo, hi = between(e)
    if e.op != "floordiv" or isinstance(e.r, T.Const) or lo is None:
        return e
    return refine.Known(e, "a quotient", (("ge", lo), *([("le", hi)] if hi is not None else [])), at=at)


def flat(body):
    """The statements of a body that a break or continue in it could mean: not those of an inner loop, but its other ones."""
    for s in body:
        yield s
        if s[0] == "if":
            yield from flat(s[2])
            yield from flat(s[3])
        elif s[0] == "try":
            for x in s[1:-1]:
                yield from flat(x)
        elif s[0] in ("while", "range", "each"):
            for x in flat(s[2] if s[0] == "while" else s[-2]):
                if x[0] not in ("break", "continue"):
                    yield x

"""A reference evaluator for the checking tree under the JVM rules (javaport/rules.py): what the lowered tree means
for Java and Kotlin. It is compared with the JVM itself (javaport/harness.py) and with CPython on the cross-check
samples. It is not the shared checker: that reads the same tree on unknown values and finds obligations.

Every obligation is watched while it runs: each division, index and shift records whether its condition held.
A run ends with ("ok", value), ("err", kind) with kind one of divisor, index, null, size, step, or ("stuck", why) where
the tree has an Unknown or a node this evaluator does not run.

Calls and objects (javaport/resolve.py). A `Call` runs the tree of the unit that it names, given by `units` (a function
from a unit's name to its tree, such as resolve.Project.tree): the reads are evaluated from left to right and bound to
the callee's parameters; if the first parameter is `this` and its value is null, the call throws
NullPointerException, after the arguments were evaluated, as on the JVM. An object is an `Obj`: its class and its
fields by their qualified names; two objects are the same only if they are one object (`same`), and equal by value
(`eq`, which the lowering never writes for references) if their classes and fields are. The Unknown named
"allocation: .." is run as a new object without fields; the unit that holds it stores every field's default next.
A read or store of a field of null throws NullPointerException. Obligations met inside a callee are recorded in
`inner`, not in `watch`, which keeps the sites of the function that was asked for.
"""
from shared import tree as T
from .proposed import Wrap
from .planted import ACTIVE
from .rules import Raised, floordiv, floormod, truncdiv, truncmod, wrap


class Stuck(Exception):
    pass


class Done(Exception):
    def __init__(self, value):
        self.value = value


class Brk(Exception):
    pass


class Cont(Exception):
    pass


class Thrown(Exception):
    pass


class Obj:
    """An object of a class: identity is the Python object's, the fields are by qualified name."""

    def __init__(self, cls):
        self.cls, self.fields = cls, {}

    def __eq__(self, other):         # value equality: what `==` would mean if it were no identity test
        return isinstance(other, Obj) and self.cls == other.cls and self.fields == other.fields

    __hash__ = object.__hash__


class Run:
    def __init__(self, f, fuel=200_000, units=None):
        self.f = f
        self.fuel = fuel
        self.units = units
        self.depth = 0
        self.unit = None             # the unit that is running, below the function itself
        self.watch = []              # (kind, at, held) of the function itself
        self.inner = []              # (unit, kind, at, held) of what it calls

    def call(self, args):
        env = {p[0]: a for p, a in zip(self.f.params, args)}
        try:
            self.block(self.f.body, env)
        except Done as d:
            return ("ok", d.value)
        except Raised as r:
            return ("err", r.kind)
        except Stuck as s:
            return ("stuck", str(s))
        except Thrown:
            return ("err", "throw")
        except RecursionError:
            return ("stuck", "too deep")
        return ("ok", None)

    def tick(self):
        self.fuel -= 1
        if self.fuel < 0:
            raise Stuck("no fuel")

    def note(self, kind, at, held):
        if self.depth == 0:
            self.watch.append((kind, at, held))
        else:
            self.inner.append((self.unit, kind, at, held))

    def obligation(self, kind, at, held):
        self.note(kind, at, held)
        if not held:
            raise Raised(kind)

    def invoke(self, fn, args):
        """Run the unit fn on these arguments: its value, or None if it returns none."""
        f = self.units(fn) if self.units is not None else None
        if f is None:
            raise Stuck(f"no tree for the unit {fn}")
        if len(args) != len(f.params):
            raise Stuck(f"{fn} takes {len(f.params)} values, the call gives {len(args)}")
        if f.params and f.params[0][0] == "this" and args[0] is None:
            raise Raised("null")
        if self.depth > 150:
            raise Stuck("too deep")
        caller, self.f = (self.f, self.unit), f
        self.unit = fn
        self.depth += 1
        try:
            self.block(f.body, {p[0]: a for p, a in zip(f.params, args)})
        except Done as d:
            return d.value
        finally:
            self.f, self.unit = caller
            self.depth -= 1
        return None

    # ---- statements
    def block(self, body, env):
        for s in body:
            self.stmt(s, env)

    def stmt(self, s, env):
        self.tick()
        match s:
            case T.Assign(targets=ts, e=e):
                if len(ts) == 1 and isinstance(ts[0], T.Item) and "value first" not in ACTIVE:
                    seq = self.ex(ts[0].seq, env)        # Java order: array and index before the value
                    i = self.ex(ts[0].i, env)
                    v = self.ex(e, env)
                    self.index(seq, i, ts[0].at)
                    seq[i] = v
                    return
                if len(ts) == 1 and isinstance(ts[0], T.Attr):
                    o = self.ex(ts[0].e, env)            # Java order: the object, the value, then the null check
                    v = self.ex(e, env)
                    if o is None:
                        raise Raised("null")
                    if not isinstance(o, Obj):
                        raise Stuck("a field store into something that is no object")
                    o.fields[ts[0].name] = v
                    return
                v = self.ex(e, env)
                for t in ts:
                    if isinstance(t, T.Name):
                        env[t.id] = v
                    elif isinstance(t, T.Item):          # Python's order, only under the planted fault
                        seq, i = self.ex(t.seq, env), self.ex(t.i, env)
                        self.index(seq, i, t.at)
                        seq[i] = v
                    else:
                        raise Stuck(f"store into {type(t).__name__}")
            case T.Do(e=e):
                self.ex(e, env)
            case T.If(c=c, then=a, orelse=b):
                self.block(a if self.truth(self.ex(c, env)) else b, env)
            case T.While(c=c, body=b):
                while self.truth(self.ex(c, env)):
                    self.tick()
                    try:
                        self.block(b, env)
                    except Brk:
                        break
                    except Cont:
                        continue
            case T.For(target=t, seq=e, body=b):
                seq = self.ex(e, env)
                if seq is None:
                    raise Raised("null")
                items = seq if isinstance(seq, range) else None
                i = 0
                while True:
                    self.tick()
                    if items is not None:
                        if i >= len(items):
                            break
                        v = items[i]
                    else:
                        if i >= len(seq):               # an array's items are read as the loop goes
                            break
                        v = seq[i] if not isinstance(seq, str) else ord(seq[i])
                    i += 1
                    env[t.id] = v
                    try:
                        self.block(b, env)
                    except Brk:
                        break
                    except Cont:
                        continue
            case T.Return(e=e):
                raise Done(self.ex(e, env))
            case T.Break():
                raise Brk()
            case T.Continue():
                raise Cont()
            case T.Raise():
                raise Thrown()
            case T.Cases(e=T.Const(v=None), arms=arms) if len(arms) == 2 and arms[0][2] == ():
                pass                                    # an assert: off, as the JVM runs by default
            case _:
                raise Stuck(f"statement {type(s).__name__}: {getattr(s, 'why', '')}")

    def truth(self, v):
        if not isinstance(v, bool):
            raise Stuck("a condition that is no boolean")
        return v

    def index(self, seq, i, at):
        if seq is None:
            raise Raised("null")
        n = len(seq)
        held = 0 <= i < n if "negative index" not in ACTIVE else -n <= i < n
        self.obligation("index", at, held)

    # ---- expressions
    def ex(self, e, env):
        self.tick()
        match e:
            case T.Const(v=v):
                return v
            case T.Name(id=n, where=w):
                if w == "local":
                    if n not in env:
                        raise Stuck(f"{n} unassigned")
                    return env[n]
                c = self.f.constants.get(n)
                if c is not None:
                    return c[1]
                raise Stuck(f"global {n}")
            case Wrap(bits=b, signed=s, e=x):
                v = self.ex(x, env)
                return wrap(v, b, s)
            case T.Op(op=op, l=l, r=r):
                a = self.ex(l, env)
                b = self.ex(r, env)
                return self.op(op, a, b, e.at)
            case T.Un(op=op, e=x):
                v = self.ex(x, env)
                if op == "not":
                    return not self.truth(v)
                if op == "neg":
                    return -v
                if op == "inv":
                    return ~v
                if op == "pos":
                    return v
            case T.Cmp(first=a, ops=ops, rest=rest):
                x = self.ex(a, env)
                for op, r in zip(ops, rest):
                    y = self.ex(r, env)
                    ok = {"eq": lambda: x == y, "ne": lambda: x != y, "lt": lambda: x < y, "le": lambda: x <= y,
                          "gt": lambda: x > y, "ge": lambda: x >= y, "same": lambda: x is y or x is None and y is None,
                          "notsame": lambda: not (x is y or x is None and y is None)}[op]()
                    if not ok:
                        return False
                    x = y
                return True
            case T.Logic(op=op, items=items):
                v = None
                for x in items:
                    v = self.truth(self.ex(x, env))
                    if (op == "and_value") != v:
                        return v
                return v
            case T.Choose(c=c, a=a, b=b):
                return self.ex(a if self.truth(self.ex(c, env)) else b, env)
            case T.Item(seq=s, i=i):
                seq = self.ex(s, env)
                j = self.ex(i, env)
                self.index(seq, j, e.at)
                v = seq[j]
                return ord(v) if isinstance(v, str) else v
            case T.Prim(op=op, args=args):
                vs = [self.ex(x, env) for x in args]
                if op == "len":
                    if vs[0] is None:
                        raise Raised("null")
                    return len(vs[0])
                if op == "range":
                    return range(*vs)
                if op == "min":
                    return min(vs)
                if op == "max":
                    return max(vs)
                if op == "abs":
                    return abs(vs[0])
                if op == "truth":
                    return self.truth(vs[0])
            case T.Make(kind="list", items=items):
                return [self.ex(x, env) for x in items]
            case T.Walrus(name=n, e=x):
                env[n] = self.ex(x, env)
                return env[n]
            case T.Attr(e=x, name=n):
                o = self.ex(x, env)
                if o is None:
                    raise Raised("null")
                if not isinstance(o, Obj) or n not in o.fields:
                    raise Stuck(f"no field {n}")
                return o.fields[n]
            case T.Call(fn=fn, reads=rs):
                return self.invoke(fn, [self.ex(r, env) for r in rs])
            case T.Unknown(why=why):
                if why.startswith("allocation: a new object of "):
                    return Obj(why[len("allocation: a new object of "):])
                if why.startswith("new array of negative size"):
                    raise Raised("size")
                if why.startswith("step "):
                    raise Raised("step")
                if why.startswith("!! on null"):
                    raise Raised("null")
                raise Stuck(why)
        raise Stuck(f"expression {type(e).__name__} {getattr(e, 'op', '')}")

    def op(self, op, a, b, at):
        if op == "mul" and isinstance(a, list):
            if b < 0:
                return []
            return a * b
        if a is None or b is None:
            raise Raised("null")
        if op in ("truncdiv", "truncmod", "floordiv", "floormod"):
            self.note("divisor", at, b != 0)
            return {"truncdiv": truncdiv, "truncmod": truncmod, "floordiv": floordiv, "floormod": floormod}[op](a, b)
        if op in ("shl", "ashr"):
            self.note("shift", at, b >= 0)
            if b < 0:
                raise Stuck("a negative shift count: the lowering should have masked it")
            return a << b if op == "shl" else a >> b
        return {"add": lambda: a + b, "sub": lambda: a - b, "mul": lambda: a * b, "bitand": lambda: a & b,
                "bitor": lambda: a | b, "bitxor": lambda: a ^ b}[op]()

"""A reference evaluator for the checking tree under the C rules (cport/rules.py): what a lowered tree means. It is
compared with compiled C (cport/harness.py): with a build under the sanitizers, where each undefined behaviour is a
trap, and with a plain -O2 build. It is not the shared checker: that reads the same tree on unknown values.

Every obligation is watched while it runs: each divisor, index, shift bound and width (Fits) records whether it held.
A run ends with ("ok", value), ("err", kind) with kind one of divisor, index, shift, overflow, nil, or ("stuck", why)
where the tree has a node that this evaluator does not run. After an "err" nothing more is said: the C program has
undefined behaviour from there.

Records (structs): a `Rec` is an object with identity, NULL is None, a reference is the Rec itself. `NonNil` is the
obligation of kind nil. A `Field` that reaches NULL with no NonNil around it ends the run as a failed nil obligation
too, recorded at the Field node: no checker site is there, so a lowering that forgets the obligation shows as "a
failed obligation without a site" (patchtest). `alias` counts, per run, a field that is read through another reference
than the one it was last written through (cport/harness.py reports how many runs had one).

`claims` lists the entry facts (Function.given) that did NOT hold for the arguments: the harness knows the true length
of each array, so a claim that is false there is a fault of the lowering.
"""
from shared import tree as T
from .planted import ACTIVE
from .proposed import Fits, Wrap
from .rules import Raised, limits, truncdiv, truncmod, wrap


class Stuck(Exception):
    pass


class Rec:
    """A struct: its fields by name ("S.f"). `wrote`: field -> (call, reference) of its last store."""
    __slots__ = ("type", "f", "wrote")

    def __init__(self, type, f):
        self.type, self.f, self.wrote = type, f, {}

    def __repr__(self):
        return f"<{self.type} {' '.join(str(v) if not isinstance(v, Rec) else '<' + v.type + '>' for v in self.f.values())}>"


class Done(Exception):
    def __init__(self, value):
        self.value = value


class Brk(Exception):
    pass


class Cont(Exception):
    pass


class Run:
    def __init__(self, f, table=None, fuel=400_000, watch=None, depth=0, alias=None):
        self.f, self.table, self.fuel, self.depth = f, table or {}, fuel, depth
        self.watch = [] if watch is None else watch        # (kind, at, held, function name)
        self.claims = []
        self.last = None                                    # the value that failed the last obligation
        self.alias = {"calls": 0, "same call": 0, "across calls": 0} if alias is None else alias
        self.alias["calls"] += 1
        self.me, self.origin = self.alias["calls"], {}      # this call's number; temporary -> the reference it holds

    def call(self, args):
        if getattr(self.f, "mode", "") == "flat":           # a struct parameter is one parameter per field there
            args = [x for a in args for x in (a.f.values() if isinstance(a, Rec) else [a])]
        if len(args) != len(self.f.params):
            return ("stuck", f"{len(args)} arguments for {len(self.f.params)} parameters")
        env = {p[0]: a for p, a in zip(self.f.params, args)}
        try:
            for op, l, r, why in getattr(self.f, "given", ()):
                a, b = self.ex(l, env), self.ex(r, env)
                if not {"le": a <= b, "lt": a < b, "ge": a >= b, "gt": a > b, "eq": a == b}[op]:
                    self.claims.append(why[1])
            self.block(self.f.body, env)
        except Done as d:
            return ("ok", d.value)
        except Raised as r:
            return ("err", r.kind)
        except Stuck as s:
            return ("stuck", str(s))
        except RecursionError:
            return ("stuck", "too deep")
        return ("ok", None)

    def tick(self):
        self.fuel -= 1
        if self.fuel < 0:
            raise Stuck("no fuel")

    def obligation(self, kind, at, held, value=None):
        self.watch.append((kind, at, held, self.f.name))
        if not held:
            self.last = value
            raise Raised(kind)

    # ---- records
    def reference(self, x):
        """The reference through which a field is reached, as a text: the variable, or the path of fields from it."""
        if isinstance(x, T.Name):
            return self.origin.get(x.id, x.id)
        if isinstance(x, (T.NonNil, T.Ref, T.Walrus)):
            return self.reference(x.e)
        if isinstance(x, T.Field):
            return f"{self.reference(x.e)}.{x.name}"
        return "?"

    def record(self, node, env):
        """The record of a Field node. NULL here is a dereference that no NonNil guards."""
        r = self.ex(node.e, env)
        if r is None:
            self.obligation("nil", node.at, False)
        if not isinstance(r, Rec) or node.name not in r.f:
            raise Stuck(f"a field {node.name} of something that has none")
        return r

    def touch(self, r, node, store):
        who = (self.me, self.reference(node.e))
        if store:
            r.wrote[node.name] = who
        elif node.name in r.wrote and r.wrote[node.name] != who:
            self.alias["same call" if r.wrote[node.name][0] == self.me else "across calls"] += 1

    # ---- statements
    def block(self, body, env):
        for s in body:
            self.stmt(s, env)

    def stmt(self, s, env):
        self.tick()
        match s:
            case T.Assign(targets=(t,), e=e):
                if isinstance(t, T.Item) and "index before value" in ACTIVE:
                    seq, i = self.ex(t.seq, env), self.ex(t.i, env)
                    self.index(seq, i, t.at)
                    seq[i] = self.ex(e, env)
                    return
                v = self.ex(e, env)                       # the value first, then the array and the index: clang's order
                if isinstance(t, T.Name):
                    if t.id.startswith("$"):
                        self.origin[t.id] = self.reference(e)
                    env[t.id] = v
                elif isinstance(t, T.Field):
                    r = self.record(t, env)               # p->f = e: e first, then p
                    self.touch(r, t, True)
                    r.f[t.name] = v
                elif isinstance(t, T.Item):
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
                if not isinstance(seq, range):
                    raise Stuck("a loop over something that is no range")
                for v in seq:
                    self.tick()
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
            case _:
                raise Stuck(f"statement {type(s).__name__}")

    def truth(self, v):
        if not isinstance(v, bool):
            raise Stuck("a condition that is no bool")
        return v

    def index(self, seq, i, at):
        if not isinstance(seq, list) or isinstance(i, bool) or not isinstance(i, int):
            raise Stuck("an index of something that is no array, or by no integer")
        self.obligation("index", at, 0 <= i < len(seq), i)

    def number(self, v):
        if isinstance(v, bool) or not isinstance(v, int):
            raise Stuck("arithmetic on something that is no integer")
        return v

    # ---- expressions
    def ex(self, e, env):
        self.tick()
        match e:
            case T.Const(v=v):
                return v
            case T.Name(id=n):
                if n not in env:
                    raise Stuck(f"{n} is read before it is assigned")
                return env[n]
            case Wrap(bits=b, signed=s, e=x):
                return wrap(self.number(self.ex(x, env)), b, s)
            case Fits(bits=b, signed=s, e=x, kind=kind):
                v = self.number(self.ex(x, env))
                lo, hi = limits(("int", b, s))
                self.obligation(kind, e.at, lo <= v <= hi, v)
                return v
            case T.Op(op=op, l=l, r=r):
                a = self.number(self.ex(l, env))
                b = self.number(self.ex(r, env))
                return self.op(op, a, b, e.at)
            case T.Un(op=op, e=x):
                v = self.ex(x, env)
                if op == "not":
                    return not self.truth(v)
                v = self.number(v)
                return -v if op == "neg" else ~v if op == "inv" else v
            case T.Cmp(first=a, ops=ops, rest=rest):
                x = self.ex(a, env)
                for op, r in zip(ops, rest):
                    y = self.ex(r, env)
                    if op in ("same", "notsame"):
                        if not all(v is None or isinstance(v, Rec) for v in (x, y)):
                            raise Stuck("an identity comparison of something that is no reference")
                        if (x is y) != (op == "same"):
                            return False
                        x = y
                        continue
                    if not all(isinstance(v, int) for v in (x, y)):
                        raise Stuck("a comparison of something that is no number")
                    if isinstance(x, bool) != isinstance(y, bool):
                        raise Stuck("a comparison of a bool and a number")
                    if not {"eq": x == y, "ne": x != y, "lt": x < y, "le": x <= y, "gt": x > y, "ge": x >= y}[op]:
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
                return seq[j]
            case T.Prim(op="len", args=(x,)):
                return len(self.ex(x, env))
            case T.Prim(op="range", args=args):
                return range(*(self.number(self.ex(x, env)) for x in args))
            case T.Prim(op="int", args=(x,)):
                return int(self.truth(self.ex(x, env)))
            case T.Make(kind="list", items=items):
                return [self.ex(x, env) for x in items]
            case T.Typed(e=x):
                return self.ex(x, env)
            case T.Walrus(name=n, e=x):
                env[n] = self.ex(x, env)
                self.origin[n] = self.reference(x)
                return env[n]
            case T.Record(type=name, fields=fs, items=items):
                return Rec(name, {f: self.ex(x, env) for (f, _), x in zip(fs, items, strict=True)})
            case T.Field():
                r = self.record(e, env)
                self.touch(r, e, False)
                return r.f[e.name]
            case T.Ref(e=x):
                r = self.ex(x, env)
                if not isinstance(r, Rec):
                    raise Stuck("the address of something that is no record")
                return r
            case T.NonNil(e=x):
                r = self.ex(x, env)
                if r is not None and not isinstance(r, Rec):
                    raise Stuck("a dereference of something that is no reference")
                self.obligation("nil", e.at, r is not None)
                return r
            case T.Call(fn=fn, reads=args):
                g = self.table.get(fn)
                if g is None:
                    raise Stuck(f"a call of {fn}, which is not lowered here")
                if self.depth > 40:
                    raise Stuck("too deep")
                vs = [self.ex(x, env) for x in args]
                sub = Run(g, self.table, self.fuel, self.watch, self.depth + 1, self.alias)
                got = sub.call(vs)
                self.fuel, self.last = sub.fuel, sub.last
                self.claims += sub.claims
                if got[0] == "err":
                    raise Raised(got[1])
                if got[0] == "stuck":
                    raise Stuck(got[1])
                return got[1]
        raise Stuck(f"expression {type(e).__name__} {getattr(e, 'op', '')}")

    def op(self, op, a, b, at):
        if op in ("truncdiv", "truncmod", "floormod"):
            self.obligation("divisor", at, b != 0, b)
            return truncdiv(a, b) if op == "truncdiv" else truncmod(a, b) if op == "truncmod" else a % b
        if op in ("shl", "ashr"):
            if b < 0:
                raise Stuck("a negative shift count reached the operator: the lowering should have bounded it")
            return a << b if op == "shl" else a >> b
        if op not in ("add", "sub", "mul", "bitand", "bitor", "bitxor"):
            raise Stuck(f"operator {op}")
        return {"add": lambda: a + b, "sub": lambda: a - b, "mul": lambda: a * b, "bitand": lambda: a & b,
                "bitor": lambda: a | b, "bitxor": lambda: a ^ b}[op]()

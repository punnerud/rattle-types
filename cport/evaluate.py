"""A reference evaluator for the checking tree under the C rules (cport/rules.py): what a lowered tree means. It is
compared with compiled C (cport/harness.py): with a build under the sanitizers, where each undefined behaviour is a
trap, and with a plain -O2 build. It is not the shared checker: that reads the same tree on unknown values.

Every obligation is watched while it runs: each divisor, index, shift bound and width (Fits) records whether it held.
A run ends with ("ok", value), ("err", kind) with kind one of divisor, index, shift, overflow, or ("stuck", why) where
the tree has a node that this evaluator does not run. After an "err" nothing more is said: the C program has
undefined behaviour from there.

`claims` lists the entry facts (Function.given) that did NOT hold for the arguments: the harness knows the true length
of each array, so a claim that is false there is a fault of the lowering.
"""
from shared import tree as T
from .planted import ACTIVE
from .proposed import Fits, Wrap
from .rules import Raised, limits, truncdiv, truncmod, wrap


class Stuck(Exception):
    pass


class Done(Exception):
    def __init__(self, value):
        self.value = value


class Brk(Exception):
    pass


class Cont(Exception):
    pass


class Run:
    def __init__(self, f, table=None, fuel=400_000, watch=None, depth=0):
        self.f, self.table, self.fuel, self.depth = f, table or {}, fuel, depth
        self.watch = [] if watch is None else watch        # (kind, at, held, function name)
        self.claims = []
        self.last = None                                    # the value that failed the last obligation

    def call(self, args):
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
                    env[t.id] = v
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
                return env[n]
            case T.Call(fn=fn, reads=args):
                g = self.table.get(fn)
                if g is None:
                    raise Stuck(f"a call of {fn}, which is not lowered here")
                if self.depth > 40:
                    raise Stuck("too deep")
                vs = [self.ex(x, env) for x in args]
                sub = Run(g, self.table, self.fuel, self.watch, self.depth + 1)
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

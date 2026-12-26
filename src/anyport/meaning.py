"""What a lowered function does, as a program that runs. Only the tests use it: they run the same function with the language's own
compiler, and the two must give the same answer. So a table in profiles.py that is wrong about its language is seen."""
from shared import refine
from shared import tree as T


class Fault(Exception):
    """An obligation of the tree does not hold on this input. The language may do anything here, so nothing is compared."""


class Thrown(Fault):
    """An error that the function throws itself. All other faults are what must not happen, caught or not."""


class Leave(Exception):
    def __init__(self, how, value=None):
        self.how, self.value = how, value


def trunc(a, b):
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


OPS = {"add": lambda a, b: a + b, "sub": lambda a, b: a - b, "mul": lambda a, b: a * b, "floordiv": lambda a, b: a // b, "floormod": lambda a, b: a % b,
       "truncdiv": trunc, "truncmod": lambda a, b: a - b * trunc(a, b), "bitand": lambda a, b: a & b, "bitor": lambda a, b: a | b,
       "bitxor": lambda a, b: a ^ b, "shl": lambda a, b: a << b, "ashr": lambda a, b: a >> b}
CMP = {"eq": lambda a, b: a == b, "ne": lambda a, b: a != b, "lt": lambda a, b: a < b, "le": lambda a, b: a <= b, "gt": lambda a, b: a > b,
       "ge": lambda a, b: a >= b, "in": lambda a, b: a in b, "is": lambda a, b: a is b, "is_not": lambda a, b: a is not b}


class Run:
    def __init__(self, units, steps=200_000):
        self.units, self.steps = units, steps

    def call(self, unit, args):
        f = self.units[unit]
        try:
            self.block(f.body, env := dict(zip([p[0] for p in f.params], args)))
        except Leave as x:
            return x.value
        return None

    def block(self, body, env):
        for s in body:
            self.steps -= 1
            if self.steps < 0:
                raise Fault("it runs too long")
            self.stmt(s, env)

    def stmt(self, s, env):
        match s:
            case T.Assign(targets=ts, e=e):
                v = self.ex(e, env)
                for t in ts:
                    self.store(t, v, env)
            case T.Aug(target=t, op=op, e=e):
                self.store(t, OPS[op](self.ex(t, env), self.ex(e, env)), env)
            case T.Do(e=e):
                self.ex(e, env)
            case T.If(c=c, then=a, orelse=b):
                self.block(a if self.ex(c, env) else b, env)
            case T.While(c=c, body=b):
                while self.ex(c, env):
                    if self.turn(b, env):
                        break
            case T.For(target=t, seq=q, body=b):
                for v in list(self.ex(q, env)):
                    self.store(t, v, env)
                    if self.turn(b, env):
                        break
            case T.Return(e=e):
                raise Leave("return", None if e is None else self.ex(e, env))
            case T.Break() | T.Continue():
                raise Leave(type(s).__name__)
            case T.Raise():
                raise Thrown("panic")
            case T.Try(body=b, handlers=((_, _, h), *_)):      # the first handler takes it: any may, for all that is known here
                try:
                    self.block(b, env)
                except Thrown:
                    self.block(h, env)
            case _:
                raise NotImplementedError(type(s).__name__)

    def turn(self, body, env):
        self.steps -= 1
        if self.steps < 0:
            raise Fault("it runs too long")
        try:
            self.block(body, env)
        except Leave as x:
            if x.how == "return":
                raise
            return x.how == "Break"

    def store(self, t, v, env):
        if isinstance(t, T.Name):
            env[t.id] = v
        else:
            seq, i = self.ex(t.seq, env), self.ex(t.i, env)
            self.inside(seq, i)
            seq[i] = v

    def inside(self, seq, i):
        if not 0 <= i < len(seq):
            raise Fault("index")

    def ex(self, e, env):
        go = lambda x: self.ex(x, env)
        match e:
            case T.Const(v=v):                                 # a text stands with its quotes in the tree
                return v[1:-1] if isinstance(v, str) and len(v) > 1 and v[0] == v[-1] and v[0] in "\"'" else v
            case T.Name(id=n):
                return env[n]
            case T.Typed(e=x) | refine.Known(e=x):
                return go(x)
            case refine.Meets(e=x, conds=c):
                v = go(x)
                if not refine.holds(c, v):
                    raise Fault("type")
                return v
            case refine.Never():
                raise Fault("panic")
            case T.Op(op=op, l=a, r=b):
                x, y = go(a), go(b)
                if op in T.DIVISIONS and y == 0:
                    raise Fault("divisor")
                if op in T.SHIFTS and not 0 <= y <= 4096:
                    raise Fault("shift")
                return OPS[op](x, y)
            case T.Un(op=op, e=x):
                v = go(x)
                return {"neg": lambda: -v, "pos": lambda: v, "inv": lambda: ~v, "not": lambda: not v}[op]()
            case T.Cmp(first=a, ops=ops, rest=rest):
                x = go(a)
                for op, b in zip(ops, rest):
                    y = go(b)
                    if not CMP[op](x, y):
                        return False
                    x = y
                return True
            case T.Logic(op=op, items=xs):
                for x in xs:
                    v = go(x)
                    if bool(v) == (op == "or_value"):
                        return v
                return v
            case T.Choose(c=c, a=a, b=b):
                return go(a) if go(c) else go(b)
            case T.Item(seq=q, i=i):
                seq, j = go(q), go(i)
                if isinstance(seq, dict):
                    if j not in seq:
                        raise Fault("key")
                    return seq[j]
                self.inside(seq, j)
                return seq[j]
            case T.Reslice(seq=q, lo=lo, hi=hi):
                seq, a, b = go(q), go(lo), go(hi)
                if not 0 <= a <= b <= len(seq):
                    raise Fault("index")
                return seq[a:b]
            case T.Make(items=xs):
                return [go(x) for x in xs]
            case T.Wrap(bits=n, signed=s, e=x):
                v = go(x) & (1 << n) - 1
                return v - (1 << n) if s and v >> n - 1 else v
            case T.Fits(bits=n, signed=s, e=x):
                v = go(x)
                if not (-(1 << n - 1) <= v < 1 << n - 1 if s else 0 <= v < 1 << n):
                    raise Fault("overflow")
                return v
            case T.Prim(op=op, args=xs):
                v = [go(x) for x in xs]
                return {"len": lambda: len(v[0]), "abs": lambda: abs(v[0]), "truth": lambda: bool(v[0]), "min": lambda: min(v), "max": lambda: max(v),
                        "range": lambda: range(*v), "not": lambda: not v[0]}[op]()
            case T.Method(e=x, name="append", args=(a,)):
                go(x).append(go(a))
                return None
            case T.Call(fn=f, reads=xs):
                return self.call(f, [go(x) for x in xs])
        raise NotImplementedError(f"{type(e).__name__} {getattr(e, 'op', '')}")

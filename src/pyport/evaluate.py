"""The reference evaluator: the meaning of the core AST.

It is written so that it can be copied into AnTT. Values are immutable (lists are tuples), an error is a
value that ends the function, loops and calls use fuel, and every operation whose meaning differs between
languages is spelled out here by what is the same everywhere: +, -, *, comparison, and / % & | ^ << >>
on NATURAL numbers. Python's own // % >> & on negative numbers are never used.
"""
from . import core as C

ZDE, IDX, VAL = C.ERRORS


class Error(Exception):
    """An outcome, not a bug: `err kind` in the AnTT model."""


class OutOfFuel(Exception):
    """Neither a value nor an error: the program may not end."""


# ---- division. Python rounds down, Rattle and C towards zero, AnTT's integers are Euclid's.
def truncdiv(a, b):
    if b == 0:
        raise Error(ZDE)
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def truncmod(a, b):
    return a - truncdiv(a, b) * b


def floordiv(a, b):
    q = truncdiv(a, b)
    return q - 1 if q * b != a and (a < 0) != (b < 0) else q


def floormod(a, b):
    return a - floordiv(a, b) * b


# ---- shifts and bits of a negative number, as of an endless two's complement
def shl(a, n):
    if n < 0:
        raise Error(VAL)
    return a * 2 ** n


def ashr(a, n):
    if n < 0:
        raise Error(VAL)
    return floordiv(a, 1 << n)


def lshr64(a, n):
    if n < 0:
        raise Error(VAL)
    return floormod(a, 2 ** 64) >> n


def flip(a):
    return -a - 1


def bitand(a, b):                                          # flip swaps every bit, and a < 0 iff flip(a) >= 0
    if a >= 0 and b >= 0:
        return a & b
    if a >= 0:
        return a - (a & flip(b))                           # a and not (flip b)
    if b >= 0:
        return b - (b & flip(a))
    return flip(flip(a) | flip(b))


def bitor(a, b):
    return flip(bitand(flip(a), flip(b)))


def bitxor(a, b):
    x = (a if a >= 0 else flip(a)) ^ (b if b >= 0 else flip(b))
    return x if (a < 0) == (b < 0) else flip(x)


INT = {"add": lambda a, b: a + b, "sub": lambda a, b: a - b, "mul": lambda a, b: a * b,
       "floordiv": floordiv, "floormod": floormod, "truncdiv": truncdiv, "truncmod": truncmod,
       "pow": lambda a, n: a ** n, "shl": shl, "ashr": ashr, "lshr64": lshr64,
       "bitand": bitand, "bitor": bitor, "bitxor": bitxor}
CMP = {"eq": lambda a, b: a == b, "ne": lambda a, b: a != b, "lt": lambda a, b: a < b,
       "le": lambda a, b: a <= b, "gt": lambda a, b: a > b, "ge": lambda a, b: a >= b}


def wrap(i, n):
    """Where index i of a sequence of length n points."""
    j = i + n if i < 0 else i
    if j < 0 or j >= n:
        raise Error(IDX)
    return j


def clamp(i, n, absent):
    if i is None:
        return absent
    j = i + n if i < 0 else i
    return 0 if j < 0 else n if j > n else j


def truth(v):
    return v if isinstance(v, bool) else v != 0 if isinstance(v, int) else len(v) != 0


def prim(op, args):
    v = args[0]
    match op:
        case "len":
            return len(v)
        case "truth":
            return truth(v)
        case "int_of_bool":
            return 1 if v else 0
        case "bytes_of_list":
            if not all(0 <= x < 256 for x in v):
                raise Error(VAL)
            return bytes(v)
        case "list_of_bytes":
            return tuple(v)
        case "min":
            return args[1] if args[1] < v else v
        case "max":
            return args[1] if args[1] > v else v
        case "abs":
            return -v if v < 0 else v


class Machine:
    def __init__(self, module, fuel):
        self.funcs, self.fuel = {f.name: f for f in module.funcs}, fuel

    def burn(self):
        if self.fuel == 0:
            raise OutOfFuel
        self.fuel -= 1

    def call(self, fn, args):
        self.burn()
        f = self.funcs[fn]
        out = self.block(f.body, {name: v for (name, _), v in zip(f.params, args)})
        return out[1]

    # ---- a statement changes env, and gives None (go on), "break", "continue" or ("return", value)
    def block(self, stmts, env):
        for s in stmts:
            out = self.stmt(s, env)
            if out is not None:
                return out

    def stmt(self, s, env):
        ev = lambda e: self.expr(e, env)
        match s:
            case C.Assign(name, e):
                env[name] = ev(e)
            case C.SetIndex(name, i, e):
                v = ev(e)                                  # the value first, then the index, as Python does
                j = wrap(ev(i), len(env[name]))
                env[name] = env[name][:j] + (v,) + env[name][j + 1:]
            case C.Append(name, e):
                env[name] = env[name] + (ev(e),)
            case C.If(c, then, orelse):
                return self.block(then if ev(c) else orelse, env)
            case C.While(c, body):
                while ev(c):
                    self.burn()
                    out = self.block(body, env)
                    if out == "break":
                        break
                    if out is not None and out != "continue":
                        return out
            case C.ForRange(var, a, b, step, body):
                i, stop, st = ev(a), ev(b), ev(step)
                if st == 0:
                    raise Error(VAL)
                while i < stop if st > 0 else i > stop:
                    self.burn()
                    env[var] = i
                    out = self.block(body, env)
                    if out == "break":
                        break
                    if out is not None and out != "continue":
                        return out
                    i = i + st                             # not from env: the body may assign var
            case C.ForEach(var, seq, body):
                for v in ev(seq):
                    self.burn()
                    env[var] = v
                    out = self.block(body, env)
                    if out == "break":
                        break
                    if out is not None and out != "continue":
                        return out
            case C.Return(e):
                return ("return", ev(e))
            case C.Raise(kind):
                raise Error(kind)
            case C.Break():
                return "break"
            case C.Continue():
                return "continue"

    def expr(self, e, env):
        ev = lambda x: self.expr(x, env)
        match e:
            case C.Int(v) | C.Bool(v) | C.Bytes(v):
                return v
            case C.ListLit(_, items):
                return tuple([ev(x) for x in items])
            case C.Var(name):
                return env[name]
            case C.Neg(x):
                return -ev(x)
            case C.Inv(x):
                return flip(ev(x))
            case C.Not(x):
                return not ev(x)
            case C.Bin(op, l, r):
                a, b = ev(l), ev(r)
                return a + b if op == "concat" else a * max(b, 0) if op == "repeat" else INT[op](a, b)
            case C.Cmp(first, ops, rest):
                return self.chain(ev(first), ops, rest, env)
            case C.BoolOp(op, items):
                return self.boolop(op, items, env)
            case C.Cond(c, a, b):
                return ev(a) if ev(c) else ev(b)
            case C.Index(s, i):
                v, j = ev(s), ev(i)
                return v[wrap(j, len(v))]
            case C.Slice(s, lo, hi):
                v = ev(s)
                a = clamp(lo and ev(lo), len(v), 0)
                b = clamp(hi and ev(hi), len(v), len(v))
                return v[a:b] if a < b else v[:0]
            case C.Prim(op, args):
                return prim(op, [ev(x) for x in args])
            case C.Call(fn, args):
                return self.call(fn, [ev(x) for x in args])

    def chain(self, a, ops, rest, env):
        for op, x in zip(ops, rest):
            b = self.expr(x, env)
            if not CMP[op](a, b):
                return False
            a = b
        return True

    def boolop(self, op, items, env):
        for x in items:
            v = self.expr(x, env)
            if truth(v) == (op == "or_value"):
                return v                                   # an operand, not a bool
        return v


def run(module, fn, args, fuel=1_000_000):
    """("ok", value), ("err", kind) or ("fuel", None)."""
    try:
        return ("ok", Machine(module, fuel).call(fn, [tuple(a) if isinstance(a, list) else a for a in args]))
    except Error as x:
        return ("err", x.args[0])
    except OutOfFuel:
        return ("fuel", None)

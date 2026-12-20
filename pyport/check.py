"""Well-formedness of a core AST: types, definite assignment, no fall-through, names, arity.

It works on the core alone, so it checks an edited core as well as a translated one. After it, the only
errors that the evaluator can meet are the three in core.ERRORS (and running out of fuel).
"""
import keyword
from . import core as C
from .core import Reject


class Sigs:
    """What a function body may call: name -> (parameter types, return type)."""

    def __init__(self, funcs):
        self.by = {}
        for i, (name, params, ret) in enumerate(funcs):
            check_name(name, f"{i}", ())
            if name in self.by:
                raise Reject(f"function {name!r} is defined twice", f"{i}")
            self.by[name] = (tuple(params), ret)


def check_name(name, path, funcs):
    if not (isinstance(name, str) and name.isidentifier() and name.isascii()) or keyword.iskeyword(name):
        raise Reject(f"{name!r} is not a plain ASCII identifier", path)
    if name in C.RESERVED:
        raise Reject(f"{name!r} is a builtin of the subset and cannot be rebound", path)
    if name in funcs:
        raise Reject(f"{name!r} is a function of this module and cannot be rebound", path)


def want(got, exp, path, what):
    if got != exp:
        hint = " (write int(b))" if (got, exp) == ("bool", "int") else ""
        raise Reject(f"{what} must be {exp}, but it is {got}{hint}", path)


def typeof(e, env, sigs, path):
    """The type of an expression, or Reject. env maps each variable seen so far to its type."""
    T = lambda x, k: typeof(x, env, sigs, f"{path}.{k}")
    match e:
        case C.Int(n) if type(n) is int:
            return "int"
        case C.Bool(b) if type(b) is bool:
            return "bool"
        case C.Bytes(b) if type(b) is bytes:
            return "bytes"
        case C.ListLit(el, items):
            if el not in C.SCALARS:
                raise Reject(f"a list of {el} is outside the subset (items are int, bool or bytes)", path)
            for k, x in enumerate(items):
                want(T(x, k), el, f"{path}.{k}", "this list item")
            return f"list[{el}]"
        case C.Var(name):
            if name not in env:
                raise Reject(f"variable {name!r} is read before any assignment", path)
            return env[name]
        case C.Neg(x) | C.Inv(x):
            want(T(x, "e"), "int", f"{path}.e", "the operand of unary - or ~")
            return "int"
        case C.Not(x):
            want(T(x, "e"), "bool", f"{path}.e", "the operand of core Not")
            return "bool"
        case C.Bin(op, l, r):
            a, b = T(l, "l"), T(r, "r")
            if op in C.INT_OPS or op in C.FOREIGN_OPS:
                want(a, "int", f"{path}.l", f"the left operand of {op}")
                want(b, "int", f"{path}.r", f"the right operand of {op}")
                if op == "pow" and not (isinstance(r, C.Int) and r.n >= 0):
                    raise Reject("** needs a literal exponent >= 0 (a negative one gives a float)", f"{path}.r")
                return "int"
            if op in C.SEQ_OPS:
                if a != "bytes" and not C.is_list(a):
                    raise Reject(f"{op} needs a sequence on the left, not {a}", f"{path}.l")
                want(b, a if op == "concat" else "int", f"{path}.r", f"the right operand of {op}")
                return a
        case C.Cmp(first, ops, rest) if len(ops) == len(rest) >= 1:
            ts = [T(first, "0")] + [T(x, k + 1) for k, x in enumerate(rest)]
            for k, op in enumerate(ops):
                if op not in C.CMP_OPS:
                    raise Reject(f"unknown comparison {op}", path)
                want(ts[k + 1], ts[k], f"{path}.{k + 1}", "the right side of a comparison")
                if op not in ("eq", "ne"):
                    want(ts[k], "int", f"{path}.{k}", "an operand of an ordering comparison")
            return "bool"
        case C.BoolOp(op, items) if op in ("and_value", "or_value") and len(items) >= 2:
            t = T(items[0], 0)
            for k, x in enumerate(items[1:], 1):
                want(T(x, k), t, f"{path}.{k}", "each operand of and/or (the result is one of them)")
            return t
        case C.Cond(c, a, b):
            want(T(c, "c"), "bool", f"{path}.c", "the condition")
            t = T(a, "a")
            want(T(b, "b"), t, f"{path}.b", "the else value")
            return t
        case C.Index(seq=s) | C.Slice(seq=s):
            t = T(s, "s")
            if t != "bytes" and not C.is_list(t):
                raise Reject(f"a value of type {t} cannot be indexed", path)
            if isinstance(e, C.Index):
                want(T(e.i, "i"), "int", f"{path}.i", "the index")
                return C.elem(t)
            for k, x in (("lo", e.lo), ("hi", e.hi)):
                if x is not None:
                    want(T(x, k), "int", f"{path}.{k}", "the slice bound")
            return t
        case C.Prim(op, args):
            ts = [T(x, k) for k, x in enumerate(args)]
            match op, ts:
                case "len", [t] if t == "bytes" or C.is_list(t):
                    return "int"
                case "truth", [t]:
                    return "bool"
                case "int_of_bool", ["bool"]:
                    return "int"
                case "bytes_of_list", ["list[int]"]:
                    return "bytes"
                case "list_of_bytes", ["bytes"]:
                    return "list[int]"
                case ("min" | "max"), ["int", "int"]:
                    return "int"
                case "abs", ["int"]:
                    return "int"
            raise Reject(f"{op} does not take ({', '.join(ts)}) in the subset", path)
        case C.Call(fn, args):
            if fn not in sigs.by:
                raise Reject(f"call to {fn!r}, which is not a function of this module or the subset", path)
            ps, ret = sigs.by[fn]
            if len(ps) != len(args):
                raise Reject(f"{fn} takes {len(ps)} arguments, but {len(args)} are given", path)
            for k, (x, p) in enumerate(zip(args, ps)):
                want(T(x, k), p, f"{path}.{k}", f"argument {k + 1} of {fn}")
            return ret
    raise Reject(f"malformed core expression {e!r}"[:200], path)


def reads(e):
    """The variables that an expression reads."""
    if isinstance(e, C.Var):
        return {e.name}
    if isinstance(e, tuple):
        return set().union(*map(reads, e))
    if hasattr(e, "__dataclass_fields__"):
        return set().union(*(reads(getattr(e, f)) for f in e.__dataclass_fields__))
    return set()


class FuncCheck:
    def __init__(self, f, path, sigs):
        self.f, self.sigs, self.env = f, sigs, {}
        for k, (name, ty) in enumerate(f.params):
            check_name(name, path, sigs.by)
            if name in self.env:
                raise Reject(f"parameter {name!r} is given twice", path)
            self.type_ok(ty, path)
            self.env[name] = ty
        self.type_ok(f.ret, path)
        if not f.body:
            raise Reject("empty function body", path)
        if self.block(f.body, path, set(self.env), False)[1]:
            raise Reject(f"{f.name} can reach its end without a return; None is outside the subset", path)

    def type_ok(self, ty, path):
        if ty not in C.TYPES:
            raise Reject(f"type {ty} is outside the subset ({', '.join(C.TYPES)})", path)

    def use(self, e, path, sure):
        for v in sorted(reads(e)):
            if v in self.env and v not in sure:
                raise Reject(f"variable {v!r} may be unassigned here", path)
        return typeof(e, self.env, self.sigs, path)

    def bind(self, name, ty, path):
        check_name(name, path, self.sigs.by)
        if self.env.setdefault(name, ty) != ty:
            raise Reject(f"{name!r} is {self.env[name]} elsewhere and {ty} here; a variable has one type", path)

    def block(self, stmts, path, sure, in_loop):
        """(variables surely assigned after, whether the end can be reached)"""
        sure, falls = set(sure), True
        for i, s in enumerate(stmts):
            sure, f = self.stmt(s, f"{path}.{i}", sure, in_loop)
            falls = falls and f
        return sure, falls

    def stmt(self, s, p, sure, in_loop):
        match s:
            case C.Assign(name, e):
                self.bind(name, self.use(e, p + ".v", sure), p)
                return sure | {name}, True
            case C.SetIndex(name=name, e=e) | C.Append(name=name, e=e):
                ty = self.use(C.Var(name), p, sure)
                if not C.is_list(ty):
                    raise Reject(f"{name!r} is {ty}; only a list can be changed in place", p)
                want(self.use(e, p + ".v", sure), C.elem(ty), p + ".v", "the stored item")
                if isinstance(s, C.SetIndex):
                    want(self.use(s.i, p + ".i", sure), "int", p + ".i", "the index")
                return sure, True
            case C.If(c, then, orelse) if then:
                want(self.use(c, p + ".c", sure), "bool", p + ".c", "the condition")
                a, fa = self.block(then, p + ".t", sure, in_loop)
                b, fb = self.block(orelse, p + ".f", sure, in_loop)
                if not fa or not fb:
                    return (b if not fa else a), fa or fb
                return a & b, True
            case C.While(c, body) if body:
                want(self.use(c, p + ".c", sure), "bool", p + ".c", "the condition")
                self.block(body, p + ".b", sure, True)
                return sure, c != C.Bool(True) or has_break(body)
            case C.ForRange(var, a, b, st, body) if body:
                for k, x in (("x0", a), ("x1", b), ("x2", st)):
                    want(self.use(x, f"{p}.{k}", sure), "int", f"{p}.{k}", "an argument of range")
                self.bind(var, "int", p)
                self.block(body, p + ".b", sure | {var}, True)
                return sure, True
            case C.ForEach(var, seq, body) if body:
                ty = self.use(seq, p + ".s", sure)
                if ty != "bytes" and not C.is_list(ty):
                    raise Reject(f"cannot iterate over {ty}", p + ".s")
                self.bind(var, C.elem(ty), p)
                self.block(body, p + ".b", sure | {var}, True)
                return sure, True
            case C.Return(e):
                want(self.use(e, p + ".v", sure), self.f.ret, p + ".v", "the returned value")
                return sure, False
            case C.Raise(kind):
                if kind not in C.ERRORS:
                    raise Reject(f"raise of {kind} is outside the subset ({', '.join(C.ERRORS)})", p)
                return sure, False
            case C.Break() | C.Continue():
                if not in_loop:
                    raise Reject("break or continue outside a loop", p)
                return sure, False
            case C.Pass():
                return sure, True
        raise Reject(f"malformed core statement {s!r}"[:200], p)


def has_break(body):
    return any(isinstance(s, C.Break) or isinstance(s, C.If) and (has_break(s.then) or has_break(s.orelse))
               for s in body)


def check(m):
    sigs = Sigs([(f.name, [t for _, t in f.params], f.ret) for f in m.funcs])
    for i, f in enumerate(m.funcs):
        FuncCheck(f, str(i), sigs)

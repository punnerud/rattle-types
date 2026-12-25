"""core AST -> AnTT text over antt/src/Core.antt. Names become places; the table of names is what is lost."""
from . import core as C

OPS1 = {"len": "len", "truth": "truth", "int_of_bool": "int_of_bool", "bytes_of_list": "bytes_of_list",
        "list_of_bytes": "list_of_bytes", "abs": "abs_of"}
ERR = {"ZeroDivisionError": "zero_division", "IndexError": "index_error", "ValueError": "value_error"}
ITEM = {"int": "int_item", "bool": "bool_item", "bytes": "bytes_item"}


def z(n):
    return f"(pos {n})" if n >= 0 else f"(negsuc {-n - 1})"


def listing(xs):
    return f"[ {', '.join(xs)} ]" if xs else "[]"


def val(v, ty):
    if ty == "int":
        return f"(int {z(v)})"
    if ty == "bool":
        return f"(bool {str(v).lower()})"
    if ty == "bytes":
        return f"(bytes {listing([str(b) for b in v])})"
    el = C.elem(ty)
    item = {"int": lambda x: z(x).strip("()"), "bool": lambda x: str(x).lower(), "bytes": lambda x: listing([str(b) for b in x])}[el]
    return f"({ {'int': 'ints', 'bool': 'bools', 'bytes': 'texts'}[el] } {listing([item(x) for x in v])})"


class Emit:
    def __init__(self, module):
        self.fn = {f.name: i for i, f in enumerate(module.funcs)}

    def func(self, f):
        self.slot = {name: i for i, (name, _) in enumerate(f.params)}
        body = self.block(f.body)
        return f"fun {len(self.slot) - len(f.params)} {body}"

    def at(self, name):
        return self.slot.setdefault(name, len(self.slot))

    def chain(self, xs, cons, nil):
        out = nil
        for x in reversed(xs):
            out = f"({cons} {x} {out})"
        return out

    def block(self, ss):
        return self.chain([self.stmt(s) for s in ss], "then", "stop")

    def exprs(self, es):
        return self.chain([self.expr(e) for e in es], "more", "end")

    def stmt(self, s):
        e, b = self.expr, self.block
        match s:
            case C.Assign(n, x):
                v = e(x)
                return f"(assign {self.at(n)} {v})"
            case C.SetIndex(n, i, x):
                return f"(set_index {self.at(n)} {e(i)} {e(x)})"
            case C.Append(n, x):
                return f"(append {self.at(n)} {e(x)})"
            case C.If(c, t, f):
                return f"(when {e(c)} {b(t)} {b(f)})"
            case C.While(c, t):
                return f"(while {e(c)} {b(t)})"
            case C.ForRange(v, x, y, st, t):
                head = f"{e(x)} {e(y)} {e(st)}"
                return f"(for_range {self.at(v)} {head} {b(t)})"
            case C.ForEach(v, x, t):
                head = e(x)
                return f"(for_each {self.at(v)} {head} {b(t)})"
            case C.Return(x):
                return f"(return {e(x)})"
            case C.Raise(k):
                return f"(raise {ERR[k]})"
        return type(s).__name__.lower()

    def expr(self, x):
        e = self.expr
        match x:
            case C.Int(n):
                return f"(lit {val(n, 'int')})"
            case C.Bool(v):
                return f"(lit {val(v, 'bool')})"
            case C.Bytes(v):
                return f"(lit {val(v, 'bytes')})"
            case C.ListLit(t, xs):
                return f"(list_of {ITEM[t]} {self.exprs(xs)})"
            case C.Var(n):
                return f"(var {self.at(n)})"
            case C.Neg(y):
                return f"(prim negate {e(y)})"
            case C.Inv(y):
                return f"(prim invert {e(y)})"
            case C.Not(y):
                return f"(prim nott {e(y)})"
            case C.Bin(op, l, r):
                if op in C.FOREIGN_OPS:
                    raise ValueError(f"{op} is not in the AnTT model")
                return f"(bin {op} {e(l)} {e(r)})"
            case C.Cmp(a, ops, rest):
                out = "done"
                for op, y in reversed(list(zip(ops, rest))):
                    out = f"(link {op} {e(y)} {out})"
                return f"(cmp {e(a)} {out})"
            case C.BoolOp(op, xs):
                return f"({op} {e(xs[0])} {self.exprs(xs[1:])})"
            case C.Cond(c, a, b):
                return f"(ite {e(c)} {e(a)} {e(b)})"
            case C.Index(s, i):
                return f"(index {e(s)} {e(i)})"
            case C.Slice(s, lo, hi):
                b = lambda y: "absent" if y is None else f"(at {e(y)})"
                return f"(slice {e(s)} {b(lo)} {b(hi)})"
            case C.Prim(("min" | "max") as op, (a, b)):
                return f"({op}_of {e(a)} {e(b)})"
            case C.Prim(op, (a,)):
                return f"(prim {OPS1[op]} {e(a)})"
            case C.Call(fn, xs):
                return f"(call {self.fn[fn]} {self.exprs(xs)})"
        raise ValueError(x)


def module(m, name):
    em = Emit(m)
    parts = [f"abbrev pub {name}-{f.name} : Fun\n{name}-{f.name} = {em.func(f)}\n" for f in m.funcs]
    return "\n".join(parts) + f"\nabbrev pub {name} : List Fun\n{name} = {listing([f'{name}-{f.name}' for f in m.funcs])}\n"

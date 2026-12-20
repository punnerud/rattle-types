"""Random inputs, random core programs and random formatting. Everything is seeded."""
from pyport import core as C

EDGES = [0, 1, -1, 2, -2, 3, 7, -8, 9, 10, 127, 128, 255, 256, -256, 2**31 - 1, -2**31, 2**32, 2**53 + 1,
         2**63 - 1, -2**63, 2**64, -2**64 - 1, 2**200 + 12345, -2**200 - 7, 10**40]


def integer(r):
    k = r.random()
    return r.choice(EDGES) if k < .4 else r.randint(-20, 20) if k < .8 else r.randint(-2**r.randint(1, 300), 2**300)


def value(r, ty):
    if ty == "int":
        return integer(r)
    if ty == "bool":
        return r.random() < .5
    n = r.choice([0, 0, 1, 2, 3, 5, 12])
    if ty == "bytes":
        return bytes(r.choice([0, 1, 10, 65, 92, 127, 128, 255, r.randrange(256)]) for _ in range(n))
    return [value(r, C.elem(ty)) for _ in range(n)]


class Programs:
    """Core modules of two functions, g and f, where f may call g."""

    def __init__(self, r):
        self.r = r

    def module(self):
        r, self.sigs = self.r, {}
        funcs = []
        for name in ("g", "f"):
            ps = tuple((f"p{i}", r.choice(C.TYPES)) for i in range(r.randint(1, 3)))
            ret = r.choice(C.TYPES)
            self.vars, self.changeable, self.n, self.locked = dict(ps), set(), 0, set()
            body = self.block(r.randint(1, 5), 2, False) + (C.Return(self.fresh(ret, 2)),)
            funcs.append(C.Func(name, ps, ret, body))
            self.sigs[name] = (ps, ret)
        return C.Module(tuple(funcs))

    def block(self, n, depth, loop):
        return tuple(self.stmt(depth, loop) for _ in range(n))

    def inner(self, depth, loop, **extra):
        keep, self.vars = self.vars, {**self.vars, **extra}
        out = self.block(self.r.randint(1, 3), depth - 1, loop)
        self.vars = keep
        return out

    def stmt(self, depth, loop):
        r = self.r
        k = r.choice(["assign"] * 5 + ["append", "set", "raise", "jump", "pass"] + ["if", "if", "range", "each", "while"] * (depth > 0))
        lists = [v for v in self.vars if v in self.changeable and v not in self.locked]
        if k in ("append", "set") and lists:
            v = r.choice(lists)
            e = self.cap(C.elem(self.vars[v]), self.expr(C.elem(self.vars[v]), 1))
            return C.Append(v, e) if k == "append" else C.SetIndex(v, self.expr("int", 1), e)
        if k == "raise" and r.random() < .3:
            return C.If(self.expr("bool", 1), (C.Raise(r.choice(C.ERRORS)),), ())
        if k == "jump" and loop:
            return C.If(self.expr("bool", 1), (r.choice([C.Break(), C.Continue()]),), ())
        if k == "pass":
            return C.Pass()
        if k == "if":
            return C.If(self.cond(2), self.inner(depth, loop), self.inner(depth, loop) if r.random() < .5 else ())
        if k in ("range", "each"):
            self.n += 1
            v = f"i{self.n}"
            if k == "range":
                a, b, s = (C.Int(r.randint(-3, 4)), C.Int(r.randint(-3, 4)), C.Int(r.choice([1, 1, 1, 2, -1, -2, 0])))
                if r.random() < .3:
                    b = C.Prim("len", (self.expr(r.choice(["bytes", "list[int]"]), 0),))
                return C.ForRange(v, a, b, s, self.inner(depth, True, **{v: "int"}))
            ty = r.choice(["bytes", "list[int]", "list[bool]", "list[bytes]"])
            seq = C.Slice(self.expr(ty, 1), None, C.Int(4))
            return C.ForEach(v, seq, self.inner(depth, True, **{v: C.elem(ty)}))
        if k == "while":
            self.n += 1
            v = f"w{self.n}"
            keep, self.vars = self.vars, {**self.vars, v: "int"}
            step = C.Assign(v, C.Bin("sub", C.Var(v), C.Int(1)))
            self.locked.add(v)
            body = (step,) + self.inner(depth, True)
            zero = C.Cmp(C.Var(v), ("gt",), (C.Int(0),))
            test = C.BoolOp("and_value", (zero, self.expr("bool", 1))) if r.random() < .5 else zero
            self.vars = keep
            return C.If(C.Bool(True), (C.Assign(v, C.Int(r.randint(0, 4))), C.While(test, body)), ())
        ty = r.choice(C.TYPES)
        old = [v for v, t in self.vars.items() if t == ty and v not in self.locked]
        if old and r.random() < .5:
            v = r.choice(old)
        else:
            self.n += 1
            v = f"v{self.n}"
        e = self.fresh(ty, 2)
        if ty == "int":                     # keep loops from squaring for ever
            e = C.Bin("floormod", e, C.Int(r.choice([2**70, -2**65, 97]))) if loop or r.random() < .2 else e
        elif ty != "bool" and loop:
            e = C.Slice(e, None, C.Int(6))
        if C.is_list(ty) and v not in self.vars:
            self.changeable.add(v)
        self.vars[v] = ty
        return C.Assign(v, e)

    def cap(self, ty, e):
        """A list item of bounded size, or a loop could square or double it at every turn."""
        if isinstance(e, (C.Int, C.Bool, C.Bytes, C.Var)) or ty == "bool":
            return e
        return C.Bin("floormod", e, C.Int(2**70)) if ty == "int" else C.Slice(e, None, C.Int(6))

    def fresh(self, ty, d):
        """An expression that gives a new list, if it gives a list."""
        e = self.expr(ty, d)
        return C.Slice(e, None, None) if C.is_list(ty) and isinstance(e, (C.Var, C.Cond, C.BoolOp)) else e

    def cond(self, d):
        ty = self.r.choice(["bool"] * 3 + ["int", "bytes", "list[int]"])
        e = self.expr(ty, d)
        return e if ty == "bool" else C.Prim("truth", (e,))

    def expr(self, ty, d):
        r = self.r
        mine = [C.Var(v) for v, t in self.vars.items() if t == ty]
        if d <= 0 or r.random() < .2:
            return r.choice(mine) if mine and r.random() < .7 else self.literal(ty)
        E = lambda t, k=d - 1: self.expr(t, k)
        k = r.random()
        if k < .08:
            return C.Cond(self.cond(d - 1), E(ty), E(ty))
        if k < .16:
            return C.BoolOp(r.choice(["and_value", "or_value"]), tuple(E(ty) for _ in range(r.randint(2, 3))))
        if k < .2:
            for fn, (ps, ret) in self.sigs.items():
                if ret == ty:
                    return C.Call(fn, tuple(E(t) for _, t in ps))
        if k < .3 and ty in C.SCALARS:
            seq = r.choice([f"list[{ty}]"] + ["bytes"] * (ty == "int"))
            return C.Index(E(seq), r.choice([C.Int(r.randint(-3, 3)), E("int")]))
        if ty == "int":
            op = r.choice(["add", "sub", "mul", "floordiv", "floormod", "bitand", "bitor", "bitxor", "ashr", "shl",
                           "pow", "neg", "inv", "min", "max", "abs", "len", "iob"])
            if op in ("neg", "inv"):
                return (C.Neg if op == "neg" else C.Inv)(E("int"))
            if op in ("min", "max"):
                return C.Prim(op, (E("int"), E("int")))
            if op == "abs":
                return C.Prim("abs", (E("int"),))
            if op == "len":
                return C.Prim("len", (E(r.choice(["bytes", "list[int]"])),))
            if op == "iob":
                return C.Prim("int_of_bool", (E("bool"),))
            if op in ("shl", "ashr"):
                return C.Bin(op, E("int"), r.choice([C.Int(r.randint(-1, 70)), C.Bin("floormod", E("int"), C.Int(40))]))
            if op == "pow":
                return C.Bin("pow", self.expr("int", 0), C.Int(r.randint(0, 3)))
            return C.Bin(op, E("int"), E("int"))
        if ty == "bool":
            k = r.random()
            if k < .2:
                return C.Not(self.cond(d - 1))
            if k < .3:
                return C.Prim("truth", (E(r.choice(C.TYPES)),))
            if k < .4:
                t = r.choice(C.TYPES)
                return C.Cmp(E(t), (r.choice(["eq", "ne"]),), (E(t),))
            n = r.randint(1, 3)
            return C.Cmp(E("int"), tuple(r.choice(C.CMP_OPS) for _ in range(n)), tuple(E("int") for _ in range(n)))
        k = r.random()
        if k < .3:
            return C.Bin("concat", E(ty), E(ty))
        if k < .45:
            return C.Bin("repeat", E(ty), C.Int(r.randint(-1, 3)))
        if k < .65:
            return C.Slice(E(ty), r.choice([None, E("int")]), r.choice([None, E("int")]))
        if ty == "bytes" and k < .75:
            return C.Prim("bytes_of_list", (E("list[int]"),))
        if ty == "list[int]" and k < .85:
            return C.Prim("list_of_bytes", (E("bytes"),))
        if C.is_list(ty):
            return C.ListLit(C.elem(ty), tuple(self.cap(C.elem(ty), E(C.elem(ty))) for _ in range(r.randint(1, 3))))
        return self.literal(ty)

    def literal(self, ty):
        r = self.r
        if ty == "int":
            return C.Int(integer(r))
        if ty == "bool":
            return C.Bool(r.random() < .5)
        if ty == "bytes":
            return C.Bytes(value(r, "bytes"))
        return C.ListLit(C.elem(ty), tuple(self.literal(C.elem(ty)) for _ in range(r.randint(1, 3))))


def reformat(r, module, res, Layout):
    """The same program, formatted at random: spaces, comments, blank lines, continued lines, parentheses,
    and other spellings of its numbers."""
    import copy
    res = copy.deepcopy(res)
    style, gaps = res.setdefault("style", {}), res.setdefault("gaps", {})
    lay = Layout(module, res)
    for p in lay.need:
        if r.random() < .15:
            st = style.setdefault(p, {})
            st["p"] = max(lay.need[p], st.get("p", 0)) + r.randint(1, 2)
    for k, (key, _, default) in enumerate(Layout(module, res).tokens):
        old = gaps.get(key, default)
        x = r.random()
        if "\n" in old:
            if x < .2:
                gaps[key] = r.choice(["  # a comment; with = signs (", "\n\n", "   ", "\t#é"]) + old
        elif k and x < .1:
            gaps[key] = old + r.choice([" ", "  ", "\t", " \\\n  "])
    return res

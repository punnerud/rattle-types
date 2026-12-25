"""Looks for an input that breaks an obligation, by running the core evaluator and nothing else.

Only a function that the porting front end accepts whole is run: it is pure, its types are declared, and what runs is
our own evaluator on its core tree. No code that was found somewhere is ever imported or executed.
"""
import ast
import random
from . import core as C
from .evaluate import Error, Machine, OutOfFuel
from .front import Translate, forward

TRIES, FUEL = 400, 3000
KIND = {"floordiv": "divisor", "floormod": "divisor", "shl": "shift", "ashr": "shift"}


class Placing(Translate):
    """The front end's translation, which also says where each node of the core tree came from."""

    def __init__(self, text, tree):
        super().__init__(text, tree)
        self.where = {}

    def note(self, got, n):
        self.where[id(got)] = n.lineno, n.col_offset, n.end_lineno, n.end_col_offset
        return got

    def expr1(self, n, p, expect):
        return self.note(super().expr1(n, p, expect), n)

    def aug(self, n, op, old, v, p):
        if isinstance(n.target, ast.Subscript):
            self.note(old, n.target)
        return self.note(super().aug(n, op, old, v, p), n)

    def stmt(self, n, p):
        got = super().stmt(n, p)
        if isinstance(got, C.SetIndex):
            self.note(got, n.targets[0] if isinstance(n, ast.Assign) else n.target)
        return got


class Watching(Machine):
    """The evaluator, which remembers the innermost node that failed."""
    failed = None

    def expr(self, e, env):
        try:
            return super().expr(e, env)
        except Error:
            self.failed = self.failed or e
            raise

    def stmt(self, s, env):
        try:
            return super().stmt(s, env)
        except Error:
            self.failed = self.failed or s
            raise


def value(r, ty, ints):
    if ty == "int":
        return r.choice(ints)
    if ty == "bool":
        return r.random() < .5
    n = r.choice([0, 1, 2, 3])
    return bytes(r.choice([0, 1, 127, 128, 255]) for _ in range(n)) if ty == "bytes" else tuple(value(r, C.elem(ty), ints) for _ in range(n))


def inputs(module, n, lines):
    """{(kind, place): the arguments of a run that failed there}, for a top-level function inside the subset."""
    used = {x.id for x in ast.walk(n) if isinstance(x, ast.Name)} & C.RESERVED
    if n.col_offset or n.decorator_list or not all(module.builtin(x) for x in used) or module.bound.get(n.name) != 1:
        return {}
    text = "\n" * (n.lineno - 1) + "\n".join(lines[n.lineno - 1:n.end_lineno]) + "\n"
    try:
        forward(text)                                       # all its checks, those on shared lists too
        tr = Placing(text, ast.parse(text))
        core = tr.module()
    except C.Reject:
        return {}
    f, out, r = core.funcs[0], {}, random.Random("refute")
    own = {x.value for x in ast.walk(n) if isinstance(x, ast.Constant) and type(x.value) is int and abs(x.value) < 1 << 64}
    ints = [0, 1, -1, 2, 3, -2, 5, 8] + sorted({s * x + d for x in own for s in (1, -1) for d in (-1, 0, 1)})[:40]
    for _ in range(TRIES):
        args = [value(r, t, ints) for _, t in f.params]
        m = Watching(core, FUEL)
        try:
            m.call(f.name, args)
        except (Error, OutOfFuel):
            e = m.failed
            kind = "index" if isinstance(e, (C.Index, C.SetIndex)) else KIND.get(e.op) if isinstance(e, C.Bin) else None
            if kind and id(e) in tr.where:
                out.setdefault((kind, tr.where[id(e)]), ", ".join(f"{name} = {list(a) if isinstance(a, tuple) else a!r}" for (name, _), a in zip(f.params, args)))
    return out

"""Planted faults. Each is put in both directions where it can be, so that the round trip alone cannot see it."""
import ast
import contextlib
from pyport import core as C, check, evaluate as E, front as F, index as X, layout as L


@contextlib.contextmanager
def patched(*changes):
    old = []
    try:
        for where, key, new in changes:
            if isinstance(where, dict):
                old.append((where, key, where.get(key)))
                where[key] = new
            else:
                old.append((where, key, getattr(where, key)))
                setattr(where, key, new)
        yield
    finally:
        for where, key, was in reversed(old):
            if not isinstance(where, dict):
                setattr(where, key, was)
            elif was is None:
                del where[key]
            else:
                where[key] = was


def strict_chain(self, a, ops, rest, env):
    vals = [a] + [self.expr(x, env) for x in rest]
    return all(E.CMP[op](x, y) for op, x, y in zip(ops, vals, vals[1:]))


def bool_result(self, op, items, env):
    return E.truth(real_boolop(self, op, items, env))


def place_first(self, s, env):
    if isinstance(s, C.SetIndex):
        j = E.wrap(self.expr(s.i, env), len(env[s.name]))
        env[s.name] = env[s.name][:j] + (self.expr(s.e, env),) + env[s.name][j + 1:]
        return None
    return real_stmt(self, s, env)


def live_loop_variable(self, s, env):
    if isinstance(s, C.ForRange):
        i, stop, st = (self.expr(x, env) for x in (s.start, s.stop, s.step))
        if st == 0:
            raise E.Error(E.VAL)
        while i < stop if st > 0 else i > stop:
            self.burn()
            env[s.var] = i
            out = self.block(s.body, env)
            if out == "break":
                break
            if out is not None and out != "continue":
                return out
            i = env[s.var] + st
        return None
    return real_stmt(self, s, env)


def no_wrap(i, n):
    if not 0 <= i < n:
        raise E.Error(E.IDX)
    return i


def forget_comments(text, module, tr):
    import re
    res = real_residual(text, module, tr)
    return {**res, "gaps": {k: re.sub(r"#[^\r\n]*", "#", g) for k, g in res.get("gaps", {}).items()}}


real_boolop, real_stmt, real_residual = E.Machine.boolop, E.Machine.stmt, F.residual
real_style, real_text, real_use = L.number_style, L.number_text, check.FuncCheck.use
keep_text = lambda n, st: st["t"] if "t" in st else real_text(n, st)
FAULTS = [
    ("// read as truncating", [(F.INT_BIN, ast.FloorDiv, "truncdiv"), (L.BIN, "truncdiv", ("//", 10))]),
    ("% read as truncating", [(F.INT_BIN, ast.Mod, "truncmod"), (L.BIN, "truncmod", ("%", 10))]),
    (">> read as a logical 64-bit shift", [(F.INT_BIN, ast.RShift, "lshr64"), (L.BIN, "lshr64", (">>", 8))]),
    ("< and <= swapped, both ways", [(F.CMP, ast.Lt, "le"), (F.CMP, ast.LtE, "lt"), (L.CMP, "le", "<"), (L.CMP, "lt", "<=")]),
    ("and/or give a bool, not an operand", [(E.Machine, "boolop", bool_result)]),
    ("a chain evaluates every operand", [(E.Machine, "chain", strict_chain)]),
    ("x[i] = v finds the place before v", [(E.Machine, "stmt", place_first)]),
    ("range continues from the assigned variable", [(E.Machine, "stmt", live_loop_variable)]),
    ("a negative index is an error", [(E, "wrap", no_wrap)]),
    ("slice bounds are not clamped", [(E, "clamp", lambda i, n, absent: absent if i is None else i)]),
    ("- prints as if it bound like *", [(L.BIN, "sub", ("-", 10))]),
    ("/ accepted as //", [(F.INT_BIN, ast.Div, "floordiv")]),
    ("shared lists are not noticed", [(F, "check_aliases", lambda *a: None)]),
    ("unassigned variables are not noticed",
     [(check.FuncCheck, "use", lambda self, e, path, sure: check.typeof(e, self.env, self.sigs, path))]),
    ("comments are lost", [(F, "residual", forget_comments)]),
    ("the residual keeps a literal's text", [(F, "number_style", lambda t: {"t": t}), (F, "number_text", keep_text), (L, "number_text", keep_text)]),
    ("the body hash misses operators", [(X, "canonical", (lambda real: lambda x: b",".join(p for p in real(x).split(b",") if p not in (b'"shl"', b'"ashr"')))(X.canonical))]),
    ("calls are not recorded", [(X, "callees", lambda x: set())]),
]

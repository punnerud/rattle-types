"""Linear facts as text over a function's own names, such as `0 <= i <= len(xs)`: how a loop fact is written down,
suggested from outside, or borrowed from another function. Reading one gives a candidate, never a fact: the checker
states what must be proved of it, and AnTT decides (check.py, `inv_goals`).

    fact   := sum (cmp sum)+             a chain: every link must hold
    cmp    := <= | < | >= | > | == | !=
    sum    := ['-'] term (('+' | '-') term)*
    term   := number | number '*' atom | atom
    atom   := name | len(name) | '(' sum ')'
"""
import re
from .linear import Lin, lin

TOKEN = re.compile(r"\s*(?:(\d+)|([A-Za-z_]\w*)|(<=|>=|==|!=|<|>|[-+*()]))")


class Bad(Exception):
    pass


def parse(text, value):
    """The formulas of a fact, or None if it cannot be read. value(name, is it a length?) gives the term, or None."""
    toks, pos = [], 0
    text = text.strip()
    while pos < len(text):
        m = TOKEN.match(text, pos)
        if not m:
            return None
        toks.append(("n", int(m.group(1))) if m.group(1) else ("w", m.group(2)) if m.group(2) else ("o", m.group(3)))
        pos = m.end()
    i = 0

    def peek():
        return toks[i] if i < len(toks) else ("end", None)

    def take(kind=None, v=None):
        nonlocal i
        t = peek()
        if kind and t[0] != kind or v is not None and t[1] != v:
            raise Bad
        i += 1
        return t[1]

    def atom():
        t = peek()
        if t == ("o", "("):
            take()
            e = total()
            take("o", ")")
            return e
        name = take("w")
        if name == "len" and peek() == ("o", "("):
            take()
            got = value(take("w"), True)
            take("o", ")")
        else:
            got = value(name, False)
        if got is None:
            raise Bad
        return got

    def term():
        if peek()[0] == "n":
            k = take()
            if peek() == ("o", "*"):
                take()
                return atom() * k
            return Lin(k)
        return atom()

    def total():
        sign = -1 if peek() == ("o", "-") and (take() or True) else 1
        e = lin(term()) * sign
        while peek() in (("o", "+"), ("o", "-")):
            sign = 1 if take() == "+" else -1
            e = e + lin(term()) * sign
        return e
    try:
        left, out = total(), []
        while peek()[0] == "o" and peek()[1] in ("<=", "<", ">=", ">", "==", "!="):
            op = take()
            right = total()
            d = left - right
            out.append({"<=": ("le", d), "<": ("le", d + 1), ">=": ("le", -d), ">": ("le", -d + 1), "==": ("eq", d), "!=": ("ne", d)}[op])
            left = right
        return out if out and peek()[0] == "end" else None
    except Bad:
        return None


def show(f, names):
    """The text of a formula over plain unknowns that have a name, or None. `parse` reads it back to the same formula."""
    t = f[1]
    if f[0] not in ("le", "eq", "ne") or any(a not in names for a, _ in t.parts):
        return None

    def side(parts, const):
        out = [names[a] if k == 1 else f"{k} * {names[a]}" for a, k in parts]
        if const or not out:
            out.append(str(const))
        return " + ".join(out)
    left = side([(a, k) for a, k in t.parts if k > 0], max(t.const, 0))
    right = side([(a, -k) for a, k in t.parts if k < 0], max(-t.const, 0))
    return f"{left} {'<=' if f[0] == 'le' else '==' if f[0] == 'eq' else '!='} {right}"

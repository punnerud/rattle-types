"""A value that must meet the condition of its declared type: the node, and nothing else.

A language adapter puts `Meets` where a value of such a type is MADE, and `Known` where one is READ. The checker (check.py) then has to prove the
condition, as an obligation of kind `type`. Unlike a zero divisor, a value that does not meet it stops nothing at run time.
So whatever follows from the condition afterwards carries the assumption `declared` with the type's name.

The node is here and not in tree.py because a tree without it is hashed as before, and so are the rules (index/coretree.py).
"""
import re

from . import tree as T

OPS = {"lt": "<", "le": "<=", "gt": ">", "ge": ">=", "eq": "==", "ne": "!="}


@T.node
class Meets(T.Loose):    # e, an integer that must meet every one of `conds`: (one of OPS, a number)
    e: object
    name: str
    conds: tuple


@T.node
class Known(T.Loose):    # e, read from a place whose type has the condition: it holds because the type says so
    e: object
    name: str
    conds: tuple


@T.node
class Never(T.Loose):    # a place that no run may reach (a panic, in a function that must not end in one): the obligation
    pass                 # `panic` is that the facts on every path to it contradict each other


T.NODES |= {Meets, Known, Never}


def shown(conds, what="self"):
    return " and ".join(f"{what} {OPS[op]} {c}" for op, c in conds)


def claim(name, conds, what):
    """The assumption that something holds because its type says so."""
    return "declared", f"{what}: {name}, so {shown(conds, what)}"


def formula(op, t, c):
    """(kind, linear term) for `t op c`, as the checker states goals and facts."""
    d = t - c
    return {"le": ("le", d), "lt": ("le", d + 1), "ge": ("le", -d), "gt": ("le", -d + 1), "eq": ("eq", d), "ne": ("ne", d)}[op]


class NotUnderstood(Exception):
    """A condition that cannot be read. It is an error for the person who wrote it, and never skipped."""


def parse(text, constant=lambda name: None):
    """The conditions of `0 <= self && self <= 100`, `0 <= self <= 100` or `self >= 0 and self != 5`, as `Meets.conds`.
    constant(name) gives the number that a name stands for, or None. The grammar is the same in every language: comparisons of
    `self` with integer constants, chained or joined by && or `and`."""
    tokens = re.findall(r"\s*(&&|and\b|[A-Za-z_][A-Za-z_0-9.]*|0[xX][0-9a-fA-F_]+|[0-9](?:_?[0-9])*(?![0-9A-Za-z_.])|<=|>=|==|!=|[<>()*+-]|\S)", text)
    back, turned, at, out = {v: k for k, v in OPS.items()}, {"lt": "gt", "le": "ge", "gt": "lt", "ge": "le", "eq": "eq", "ne": "ne"}, 0, []

    def peek():
        return tokens[at] if at < len(tokens) else ""

    def take():
        nonlocal at
        at += 1
        return tokens[at - 1] if at <= len(tokens) else ""

    def atom():
        t = take()
        if t == "-":
            return minus(atom())
        if t == "(":
            v = total()
            if take() != ")":
                raise NotUnderstood("a parenthesis is not closed")
            return v
        if t == "self":
            return "self"
        if re.fullmatch(r"0[xX][0-9a-fA-F_]+|[0-9](?:_?[0-9])*", t):
            return int(t.replace("_", ""), 0 if t[:2].lower() == "0x" else 10)
        v = constant(t) if re.match(r"[A-Za-z_]", t) else None
        if type(v) is not int:
            raise NotUnderstood(f"`{t}` is no integer constant" if t else "it ends too early")
        return v

    def minus(v):
        if v == "self":
            raise NotUnderstood("only self itself can be compared, no calculation with it")
        return -v

    def product():
        v = atom()
        while peek() == "*":
            take()
            v = -minus(v) * -minus(atom())
        return v

    def total():
        v = product()
        while peek() in ("+", "-"):
            sign = 1 if take() == "+" else -1
            v = -minus(v) + sign * -minus(product())
        return v

    while True:
        left = total()
        if peek() not in back:
            raise NotUnderstood(f"a comparison is missing at `{peek() or 'the end'}`")
        while peek() in back:
            op = back[take()]
            right = total()
            if (left == "self") == (right == "self"):
                raise NotUnderstood("each comparison must have self on one side and a constant on the other")
            out.append((op, right) if left == "self" else (turned[op], left))
            left = right
        if not peek():
            return tuple(out)
        if take() not in ("&&", "and"):
            raise NotUnderstood(f"`{tokens[at - 1]}` is not understood: comparisons are joined by && or `and`")


def holds(conds, v):
    """Does the number v meet every one of these conditions?"""
    return all({"lt": v < c, "le": v <= c, "gt": v > c, "ge": v >= c, "eq": v == c, "ne": v != c}[op] for op, c in conds)

"""A value that must meet the condition of its declared type: the node, and nothing else.

A language adapter puts `Meets` where a value of such a type is MADE, and `Known` where one is READ. The checker (check.py) then has to prove the
condition, as an obligation of kind `type`. Unlike a zero divisor, a value that does not meet it stops nothing at run time.
So whatever follows from the condition afterwards carries the assumption `declared` with the type's name.

The node is here and not in tree.py because a tree without it is hashed as before, and so are the rules (index/coretree.py).
"""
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

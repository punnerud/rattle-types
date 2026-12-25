"""The core AST. Every node's meaning is in DESIGN.md section 2 and, executably, in evaluate.py.

Nodes are named by meaning, not by Python spelling: `floordiv` and not `//`, `concat` and not `+`.
`truncdiv`, `truncmod` and `lshr64` have no Python spelling. They are here so that a back end (and a
planted fault) can say them; `layout` refuses to print them.
"""
from dataclasses import dataclass, fields


class Reject(Exception):
    """The source (or an edited core AST) is outside the subset."""

    def __init__(self, msg, path=None, loc=None, file="<source>"):
        self.msg, self.path, self.loc, self.file = msg, path, loc, file
        super().__init__(msg)

    def __str__(self):
        if self.loc:
            return f"{self.file}:{self.loc[0]}:{self.loc[1] + 1}: {self.msg}"
        return f"{self.msg} (at core path {self.path})" if self.path else self.msg


class NoFit(Exception):
    """An edited core AST that this residual cannot carry back to Python."""


def only_core(x):
    """A core tree holds core nodes and plain values, nothing else: no node of the checking path (loose.py) above all."""
    for v in x if isinstance(x, tuple) else [getattr(x, f.name) for f in fields(x)]:
        if isinstance(v, tuple):
            only_core(v)
        elif type(v) is not NODES.get(type(v).__name__) and not (v is None or type(v) in (int, bool, bytes, str)):
            raise TypeError(f"{type(v).__module__}.{type(v).__name__} is no node of the porting core")


def node(cls):
    cls.__post_init__ = only_core
    return dataclass(frozen=True, repr=True)(cls)


# ---- types are strings: int, bool, bytes, list[int], list[bool], list[bytes]
SCALARS = ("int", "bool", "bytes")
TYPES = SCALARS + tuple(f"list[{t}]" for t in SCALARS)


def is_list(t):
    return t.startswith("list[")


def elem(t):
    """The type of one item of a sequence."""
    return "int" if t == "bytes" else t[5:-1]


# ---- expressions
@node
class Int:      # an unbounded integer, negative too
    n: int
@node
class Bool:
    b: bool
@node
class Bytes:
    b: bytes
@node
class ListLit:  # elem is the item type, so that the empty list has one
    elem: str
    items: tuple
@node
class Var:
    name: str
@node
class Neg:
    e: object
@node
class Inv:      # ~e = -e - 1
    e: object
@node
class Not:      # of a bool only
    e: object
@node
class Bin:      # strict, left operand first
    op: str
    l: object
    r: object
@node
class Cmp:      # first ops[0] rest[0] ops[1] rest[1] ..: each operand once, stops at the first false
    first: object
    ops: tuple
    rest: tuple
@node
class BoolOp:   # and_value, or_value: the value is an OPERAND, chosen by truthiness
    op: str
    items: tuple
@node
class Cond:     # a if c else b: c first, then one branch
    c: object
    a: object
    b: object
@node
class Index:    # index_wrap: -len <= i < len, else IndexError
    seq: object
    i: object
@node
class Slice:    # slice_clamp: never an error; None is an absent bound
    seq: object
    lo: object
    hi: object
@node
class Prim:
    op: str
    args: tuple
@node
class Call:     # another function of the module
    fn: str
    args: tuple


# ---- statements
@node
class Assign:
    name: str
    e: object
@node
class SetIndex:  # name[i] = e: e first, then i
    name: str
    i: object
    e: object
@node
class Append:
    name: str
    e: object
@node
class If:
    c: object
    then: tuple
    orelse: tuple
@node
class While:
    c: object
    body: tuple
@node
class ForRange:  # bounds once, in order; step 0 is a ValueError
    var: str
    start: object
    stop: object
    step: object
    body: tuple
@node
class ForEach:   # over the sequence's value at entry
    var: str
    seq: object
    body: tuple
@node
class Return:
    e: object
@node
class Raise:
    kind: str
@node
class Break:
    pass
@node
class Continue:
    pass
@node
class Pass:
    pass


@node
class Func:
    name: str
    params: tuple  # of (name, type)
    ret: str
    body: tuple
@node
class Module:
    funcs: tuple


ERRORS = ("ZeroDivisionError", "IndexError", "ValueError")
INT_OPS = ("add", "sub", "mul", "floordiv", "floormod", "pow", "shl", "ashr", "bitand", "bitor", "bitxor")
FOREIGN_OPS = ("truncdiv", "truncmod", "lshr64")   # no Python spelling
SEQ_OPS = ("concat", "repeat")
CMP_OPS = ("eq", "ne", "lt", "le", "gt", "ge")
PRIMS = ("len", "truth", "int_of_bool", "bytes_of_list", "list_of_bytes", "min", "max", "abs")
RESERVED = {"len", "int", "bool", "bytes", "list", "min", "max", "abs", "range", "append", *ERRORS}

NODES = {c.__name__: c for c in (
    Int, Bool, Bytes, ListLit, Var, Neg, Inv, Not, Bin, Cmp, BoolOp, Cond, Index, Slice, Prim, Call,
    Assign, SetIndex, Append, If, While, ForRange, ForEach, Return, Raise, Break, Continue, Pass,
    Func, Module)}


def to_json(x):
    """A JSON value that from_json reads back to an equal tree."""
    if type(x).__name__ in NODES and not isinstance(x, (bool, int, bytes, str)):
        return [type(x).__name__] + [to_json(getattr(x, f.name)) for f in fields(x)]
    if isinstance(x, tuple):
        return {"t": [to_json(y) for y in x]}
    if isinstance(x, bytes):
        return {"x": x.hex()}
    if isinstance(x, int) and not isinstance(x, bool):
        return {"i": hex(x)} if abs(x) >= 2 ** 53 else x
    return x


def from_json(j):
    if isinstance(j, list):
        return NODES[j[0]](*[from_json(y) for y in j[1:]])
    if isinstance(j, dict):
        (k, v), = j.items()
        return tuple(from_json(y) for y in v) if k == "t" else bytes.fromhex(v) if k == "x" else int(v, 16)
    return j

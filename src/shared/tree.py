"""The checking tree. A language adapter makes one of every function, and what it does not understand is an
`Unknown` in the tree. The shared checker (check.py) gives the tree its meaning.

This is another type than the porting core. No class is shared, and a core node refuses to hold a node of this
module, so a porting path cannot take one: it goes on rejecting what it does not know.

Operands are evaluated from left to right. Operators are named by meaning: `floordiv` rounds down, `truncdiv`
towards zero; a language that has one must not write the other.
"""
from dataclasses import dataclass, field, fields


class Unsupported(Exception):
    """A language asks for a rule that the shared part does not have yet. Never replaced by another rule."""


@dataclass(frozen=True)
class Language:
    """What the tree's meaning leaves to the language. There are no defaults: an adapter decides each one."""
    name: str
    version: str
    ints: str               # unbounded; wrap: the adapter puts a Wrap node where a fixed width loses high bits. trap is refused
    index: str              # from_end: -n <= i < n; from_start: 0 <= i < n
    text_mod: str           # what floormod does with text on its left: format, or error
    bool_is_int: bool
    division: str           # floor: the language's / and % are floordiv and floormod, and truncdiv / truncmod are refused;
                            # trunc: they are truncdiv and truncmod, and floordiv / floormod come from named calls
    errors: dict            # the name of the error that a failed obligation of a kind raises; None: the kind never fails
                            # in this language (a shift whose count the adapter masks)
    methods: dict           # (kind of the receiver, name) -> Sig
    only: dict              # method name -> the kinds that a value of unknown type is then assumed to be of

    def check(self):
        for what, got, known in (("ints", self.ints, {"unbounded", "wrap"}), ("index", self.index, {"from_end", "from_start"}),
                                 ("text_mod", self.text_mod, {"format", "error"}), ("bool_is_int", self.bool_is_int, {True, False}),
                                 ("division", self.division, {"floor", "trunc"})):
            if got not in known:
                raise Unsupported(f"{self.name}: {what} = {got!r} is not implemented, only {', '.join(map(str, sorted(known)))}")
        if not set(OBLIGATIONS) - set(LATER) <= set(self.errors) <= set(OBLIGATIONS):
            raise Unsupported(f"{self.name}: an error for each of {', '.join(k for k in OBLIGATIONS if k not in LATER)} is needed")


OBLIGATIONS = ("divisor", "shift", "index", "overflow", "nil")   # divisor != 0, shift >= 0, index in range; overflow: a Fits
                                                # node, a value that must lie in its width (a language where leaving it is an
                                                # error); nil: a NonNil node, a reference that must point to a record
LATER = ("nil",)                                # kinds that a language need not name: left out of Language.errors, a kind
                                                # never fails there, as with None, and its node is refused
KINDS = ("int", "bool", "float", "none", "text", "bytes", "tuple", "list", "map", "set", "range", "other", "any")
SEQUENCES = ("text", "bytes", "tuple", "list", "range")
FIXED = ("int", "bool", "float", "none", "text", "bytes", "tuple", "range", "other")       # no call changes such a value
PRIMS = ("len", "range", "enumerate", "zip", "reversed", "min", "max", "abs", "truth", "int", "copy", "isnone",
         "cap", "append")   # cap: how far a list may be resliced, never less than its length. append: Go's, a list of the
                            # first argument's items and then the others (a Star spreads one); it may share the first's storage
DIVISIONS = ("floordiv", "floormod", "truediv", "truncdiv", "truncmod")   # trunc*: toward zero; no lemma, so their value is unknown
SHIFTS = ("shl", "ashr")
ARITH = ("add", "sub", "mul", "pow", "bitand", "bitor", "bitxor", "matmul", *DIVISIONS, *SHIFTS)
COMPARE = ("eq", "ne", "lt", "le", "gt", "ge", "same", "notsame", "in", "notin")


@dataclass(frozen=True)
class Sig:
    """What a known function or method does. All of it is trusted, and tested against the real language.
    A bound is a number, "self" (the length of the receiver or first argument) or None (nothing is known)."""
    result: str = "any"
    length: tuple = (0, None)     # of a sequence result
    value: tuple = (None, None)   # of an int result
    change: object = None         # the receiver's length: None, ("by", n), ("more",), ("to", n) or ("any",)
    keeps: bool = False           # an argument may be stored
    key: bool = False             # afterwards the first argument is a key of the receiver


def node(cls):
    return dataclass(eq=False)(cls)


@dataclass(eq=False)
class Loose:
    """The base class. `at` is (line, column, last line, its column) of the source."""
    at: tuple = field(default=(0, 0), kw_only=True)


# ---- expressions
@node
class Const(Loose):
    v: object
@node
class Name(Loose):       # where: local, shared (a nested function rebinds it), global, builtin
    id: str
    where: str
@node
class Op(Loose):         # one of ARITH. An operand of unknown type may give it any meaning
    op: str
    l: object
    r: object
@node
class Un(Loose):         # neg, pos, inv, not
    op: str
    e: object
@node
class Cmp(Loose):        # of COMPARE; a chain stops at the first false link
    first: object
    ops: tuple
    rest: tuple
@node
class Logic(Loose):      # and_value, or_value: the value is an OPERAND, chosen by Prim truth
    op: str
    items: tuple
@node
class Choose(Loose):
    c: object
    a: object
    b: object
@node
class Item(Loose):       # seq[i], whatever seq is
    seq: object
    i: object
@node
class Cut(Loose):        # seq[lo:hi:step]
    seq: object
    parts: tuple
@node
class Make(Loose):       # list, tuple, set, text: the items; map: keys and values in turn. Star marks a spread
    kind: str
    items: tuple
@node
class Star(Loose):
    e: object
@node
class Attr(Loose):
    e: object
    name: str
@node
class Prim(Loose):       # one of PRIMS. truth: is it true, nonzero, nonempty and not none? copy: a new sequence, data = kind
    op: str
    args: tuple
    data: object = None
@node
class IsKind(Loose):     # a test whether e is of one of these kinds; empty: of kinds that the adapter does not know
    e: object
    kinds: tuple
@node
class Apply(Loose):      # a call of a function that the adapter's trusted list describes
    sig: object
    args: tuple
    shown: str
@node
class Method(Loose):     # e.name(args), what it does depends on what e is: Language.methods
    e: object
    name: str
    args: tuple
@node
class Walrus(Loose):
    name: str
    e: object
@node
class Comp(Loose):       # kind: list, set, map, or now (its items are used up at once)
    kind: str
    gens: tuple          # of (target, iterable, conditions)
    items: tuple
@node
class Later(Loose):      # a function, lambda or lazy generator: its body runs at another time, or never
    params: tuple
    body: tuple
    reads: tuple         # defaults and decorators, evaluated now
    names: tuple         # what it captures
@node
class Wrap(Loose):       # e, an unbounded integer, reduced to `bits` bits: two's complement if signed, else unsigned.
    bits: int            # A fixed-width language (Language.ints == "wrap") puts one wherever its arithmetic may lose
    signed: bool         # high bits; Op itself stays unbounded in every language
    e: object
@node
class Reslice(Loose):    # Go's seq[lo:hi:max]: the items lo .. hi-1 of seq, sharing its storage. Never clamped, unlike Cut:
    seq: object          # the index obligation is 0 <= lo <= hi <= max <= cap(seq). A part that is left out is None and
    lo: object           # means 0, len(seq) and cap(seq). A text or bytes has no capacity: its upper bound is its length,
    hi: object           # and max is not written
    max: object
@node
class Fits(Loose):       # e, an unbounded integer that MUST lie in `bits` bits (two's complement if signed, else unsigned):
    bits: int            # an obligation of kind `kind`, and the value is e itself. For a language where leaving a range is
    signed: bool         # an error and not a wrap. kind is one of OBLIGATIONS: overflow (C's signed arithmetic), shift (a
    e: object            # count in [0, width), a shifted value), index (the bound of a declared array). Refused in a
    kind: str = "overflow"   # language whose errors[kind] is None
@node
class Record(Loose):     # a new record (a struct value, or the box of a variable whose address is taken): its fields hold
    type: str            # the items. Nothing else refers to it yet. A record is a value in the language: the adapter
    fields: tuple        # writes every copy as a new Record of the fields read (assignment, argument, result), so two
    items: tuple         # names hold one record only where the language shares it. fields: of (name, alias class)
@node
class Field(Loose):      # the field `name` of the record that e is: e is a record itself, a Ref, or a NonNil reference.
    e: object            # An expression and a target. cls is the alias class of the place: a store through one reference
    name: str            # may change a field of the same class reached through another, and never one of another class
    cls: str             # ("?" is in every class). kind: what the field holds: one of KINDS, or ref (a reference that may
    kind: str            # be nil), or record (a record held by value inside this one, never nil)
@node
class Ref(Loose):        # the reference to the record e (Go &x, C &x): the same record, shared from now on. nil / NULL
    e: object            # is Const(None); references are compared with `same` and `notsame`, by identity
@node
class NonNil(Loose):     # e, a reference that MUST point to a record: an obligation of kind nil (Go: a panic; C: undefined
    e: object            # behaviour), and the value is the record. Refused in a language whose errors have no nil
@node
class Unknown(Loose):    # any value, any effect
    reads: tuple
    why: str
    shown: str = "a value"
    claim: object = None # what a declaration says the value is, effects apart: (types.Ty, ((class, text), ..)), or
                         # ("member", name): what the first read's declared class says its method `name` returns
@node
class Call(Loose):       # a call of a function that the adapter has resolved to one unit of the project, `fn` its
    fn: str              # qualified name. Its effects are unknown, as for Unknown; its result is what that function's
    reads: tuple         # own checked interface says (shared/project.py), or anything if there is none
    why: str
    shown: str = "a value"
    assumes: tuple = ()  # (class, text) of what the resolution rests on, such as "no subclass replaces the method"
    claim: object = None # the declared type of the result, as for Unknown, or None
@node
class Typed(Loose):      # e, which a declaration says is of a type: claim = (types.Ty, ((class, text), ..)). What the
    e: object            # checker knows of the value itself comes first; the claim says the rest, under its assumption
    claim: tuple


# ---- statements. A target is a Name, Item, Cut, Attr, Field, Make (list or tuple) or Star
@node
class Assign(Loose):
    targets: tuple
    e: object
@node
class Aug(Loose):
    target: object
    op: str
    e: object
@node
class Delete(Loose):
    targets: tuple
@node
class Do(Loose):
    e: object
@node
class If(Loose):         # a condition is a Cmp, not, Logic, IsKind or Prim truth
    c: object
    then: tuple
    orelse: tuple
@node
class While(Loose):
    c: object
    body: tuple
    orelse: tuple
@node
class For(Loose):
    target: object
    seq: object
    body: tuple
    orelse: tuple
@node
class Return(Loose):
    e: object
@node
class Raise(Loose):
    reads: tuple
@node
class Break(Loose):
    pass
@node
class Continue(Loose):
    pass
@node
class Try(Loose):
    body: tuple
    handlers: tuple      # of (the types' expressions, name or None, body)
    orelse: tuple
    final: tuple
@node
class With(Loose):       # entering and leaving are unknown, and leaving may swallow an exception
    reads: tuple
    targets: tuple
    body: tuple
@node
class Cases(Loose):      # match: the patterns are unknown, and may bind their names
    e: object
    arms: tuple          # of (names, guard or None, body)
@node
class UnknownStmt(Loose):
    reads: tuple
    stores: tuple
    why: str


@node
class Function(Loose):
    name: str
    params: tuple        # of (name, declared kind or None, how: plain, star, kwstar)
    body: tuple
    generator: bool      # or a coroutine: the body runs after the call
    shared: frozenset    # local names that a nested function rebinds
    constants: dict      # module-level names that the module binds once: name -> (kind, the number or the length)
    me: object = None    # a method's receiver, or None: {"param": its name, "class": the class, "tag": (class, text) of
                         # the assumption that it is one, "attrs": {name: (kind, length, assumptions)} of attributes
                         # whose reads run no code, "data": names whose stores run no code}
    claims: object = None # what declarations say, or None: .params {name: (types.Ty, ((class, text), ..))}, and
                         # .member(class name, attribute) -> (attr | property | method, Ty, ((class, text), ..)) or None
    given: tuple = ()    # facts that hold at entry, each a claim: (le | lt | ge | gt | eq, left, right, (class, text)).
                         # left and right are Const, Name of a parameter, Prim len of one, or add / sub of those. Whatever
                         # follows from one carries its assumption: the width of a parameter, the declared length of an array


NODES = {c for c in list(globals().values()) if isinstance(c, type) and issubclass(c, Loose) and c is not Loose}


def walk(x):
    """All nodes of a tree."""
    if isinstance(x, Loose):
        yield x
        x = [getattr(x, f.name) for f in fields(x) if f.name != "at"]
    if isinstance(x, (tuple, list)):
        for y in x:
            yield from walk(y)

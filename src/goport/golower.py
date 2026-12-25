"""Go (the typed tree of gosrc/dump.go) to the checking tree (shared/tree.py), for a stated subset.

Unlike the Python and JVM adapters, this lowering REFUSES what it cannot say exactly: a function either becomes a tree
with no Unknown in it, or it is refused with every reason found, by name. Nothing is approximated in silence. Types
and constant values come from go/types, so the lowering never guesses a type and never evaluates a constant.

The subset:
  types        int, int8 .. int64, uint, uint8 .. uint64, uintptr (and named types over them), bool, string (as bytes),
               slices and arrays of these and of each other (no array of arrays), maps with an int, bool or string key,
               named struct types, pointers, and `error` as an opaque reference that may be nil
  expressions  constants, locals, + - * / % & | ^ &^ << >>, unary - + ^ !, comparisons, && ||, conversions between the
               integer types and from string to []byte, s[i], s[lo:hi:max], len, cap, append, min, max, m[k],
               composite literals of slices, arrays, maps and structs, x.f, p.f, *p, &x, &T{..}, new, nil
  statements   := = op= ++ --, var, parallel assignment, v, ok := m[k], if, for (all three forms), range over a slice,
               an array or an int, switch on a value or on conditions, break, continue, return (several results, named
               results), make (as a whole right side), delete, panic of a constant string, and a call where no other
               order of evaluation could be seen
  functions    plain functions and methods (the receiver is the first parameter); a call of a function or of a method
               of a concrete type is a Call of the one unit that go/types resolved, in this package or another

Structs and pointers (DESIGN.md 13.1): a struct is a Record, and every copy that Go makes is written out as a new
Record; a pointer is a reference to a record, nil is Const(None), following a pointer is NonNil (the obligation nil);
a variable that is no struct and whose address is taken lives in a box, a record of the one field "*".

Refused by name: goroutines, channels, select, defer, recover, function values and literals, interfaces other than
error and every call of an interface's method, type switches and assertions, generics, floats and complex numbers,
unsafe, package-level variables, labels and goto, fallthrough, range over a string, a map, a channel or a function,
comparisons of a slice or map with nil, string(x), copy, clear, print; pointers to elements and to fields that hold
no struct, pointers to arrays, an array inside a struct that is assigned as a whole, containers of structs, maps of
pointers or errors, embedded fields, == on structs or on two errors, a concrete value stored as an error.

Refused as well, though every part is in the subset: a statement in which the order of evaluation could be seen and
Go does not fix it (rules.py, "order"). That is a call beside anything but constants and scalar locals, and a
statement that can end in two different panics where gc is known not to go left to right.

The rules are those of goport/rules.py: a result that can leave its width is wrapped in `Wrap`; division is `truncdiv`
and `truncmod`; a shift count is not masked; an index counts from the start; a slice expression is `Reslice`.
"""
import collections
import copy

from shared import refine
from shared import tree as T
from shared.types import Ty
from .planted import ACTIVE
from .proposed import Reslice, Wrap, number_sites
from .rules import INT_NAMES, PLATFORM

BAD = ("bad",)
BOOL, STRING = ("bool",), ("string",)
ERROR, NIL = ("error",), ("nil",)           # the type `error`: an opaque reference that may be nil; the literal nil
REFS = ("ptr", "error")
HELD = {"struct": "structs", "ptr": "pointers", "error": "errors"}
CELL = "*"                                  # the one field of the box of a variable whose address is taken
ARITH = {"+": "add", "-": "sub", "*": "mul", "/": "truncdiv", "%": "truncmod", "&": "bitand", "|": "bitor", "^": "bitxor",
         "<<": "shl", ">>": "ashr"}
COMPARE = {"==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt", ">=": "ge"}
WRAPS = {"add", "sub", "mul", "truncdiv", "shl"}          # may leave the width
NIL_SLICE = "nil: a comparison of a slice, map or function with nil"
NIL_VALUE = "nil: as a value that is no pointer, error, slice or map"
PROMOTED = "a field or method of an embedded struct"
INNER = "a pointer to a field or to an element"
ARRAY_FIELD = "an array inside a struct, assigned as a whole (by itself or with the struct)"
ARRAY_LIVE = "an array assigned as a whole while a slice of it may be in use"
WRONG_OWNER = {"T": "V", "V": "T"}          # the planted fault "method of another type" (faults.py)
IFACE = "interface value: a concrete value stored as an error"
CALL_ORDER = "a call inside a larger expression: Go leaves the order of evaluation open"
ORDER = "an assignment whose parts can fail in more than one way: Go leaves the order of evaluation open"
EXPR_ORDER = "a statement whose parts can fail in more than one way, around a part that gc works out early: Go leaves the order of evaluation open"


class Claims:
    """What Go's types say of the parameters, for Function.claims. Go's compiler enforces them, so they carry no
    assumption."""

    def __init__(self, params):
        self.params = params

    def member(self, cls, name):
        return None

    def __repr__(self):                          # by content: hashing.exact prints it, and must not print an address
        return f"Claims({sorted(self.params.items())!r})"


class Must(tuple):
    """A lowered integer type with a condition on its values (`//rattle:type`). It equals the type under it: Go's
    rules are the same. `name` and `conds` say what every value of it must meet."""


def holds(t, v):
    """Does the number v meet the condition of type t?"""
    return all({"lt": v < c, "le": v <= c, "gt": v > c, "ge": v >= c, "eq": v == c, "ne": v != c}[op] for op, c in t.conds)


class Types:
    """The type table of one dumped package, as the lowering's own types:
    ("int", bits, signed), ("bool",), ("string",), ("slice", t), ("array", n, t), ("map", key, t), ("tuple", (t, ..)),
    ("const", what) for an untyped constant, or ("bad", the reason by name)."""

    def __init__(self, table, header):
        self.table, self.done, self.structs = table, {}, {}
        bits = header["int_bits"] if "int is 32 bits" not in ACTIVE else 32
        self.ints = {**INT_NAMES, "int": (bits, True), "uint": (bits, False), "uintptr": (header["uintptr_bits"], False)}
        assert set(PLATFORM) <= set(self.ints)

    def get(self, i):
        if i is None or i < 0:
            return ("bad", "an expression without a type")
        if i not in self.done:
            self.done[i] = ("bad", "a type that contains itself")
            self.done[i] = self.make(self.table[i])
        return self.done[i]

    def make(self, t):
        k = t["k"]
        if k == "basic":
            n = t["n"]
            if n in self.ints:
                return ("int", *self.ints[n])
            if n == "bool":
                return BOOL
            if n == "string":
                return STRING
            if n.startswith("untyped "):
                what = n.removeprefix("untyped ")
                return NIL if what == "nil" else ("bad", "floating point") if what in ("float", "complex") else ("const", what)
            if n.startswith("float"):
                return ("bad", "floating point")
            if n.startswith("complex"):
                return ("bad", "complex number")
            if n == "Pointer":
                return ("bad", "unsafe.Pointer")
            return ("bad", f"type {n}")
        if k in ("named", "alias"):
            if t.get("n") == "error":
                return ERROR
            if t.get("targs"):
                return ("bad", "generics")
            under = self.table[t["u"]] if k == "named" and 0 <= t["u"] < len(self.table) else None
            if under is not None and under["k"] == "struct":     # a named struct: its fields are read when they are used
                self.structs[t["n"]] = under["fields"]
                return ("struct", t["n"])
            got = self.get(t["u"])
            if t.get("mustnot"):
                return ("bad", f"the condition of type {t['n'].rsplit('.', 1)[-1]} is not understood: {t['mustnot']}")
            if t.get("must"):
                if got[0] != "int":
                    return ("bad", f"type {t['n'].rsplit('.', 1)[-1]} has a condition and is no integer type")
                got = Must(got)
                got.name, got.conds = t["n"].rsplit(".", 1)[-1], tuple((op, int(c)) for op, c in t["must"])
            return got
        if k == "ptr":                            # the pointee may be outside the subset: then the pointer is only passed on
            return ("ptr", self.get(t["e"]))
        if k == "struct":
            return ("bad", "an unnamed struct type")
        if k == "slice":
            e = self.get(t["e"])
            if e[0] == "struct":
                return ("bad", f"a slice of {HELD[e[0]]}")
            return e if e[0] == "bad" else ("slice", e)
        if k == "array":
            e = self.get(t["e"])
            if e[0] == "array":
                return ("bad", "array of arrays")
            if e[0] == "struct":
                return ("bad", f"an array of {HELD[e[0]]}")
            return e if e[0] == "bad" else ("array", t["len"], e)
        if k == "map":
            key, e = self.get(t["key"]), self.get(t["e"])
            if key[0] == "bad" or e[0] == "bad":
                return key if key[0] == "bad" else e
            if key[0] not in ("int", "bool", "string"):
                return ("bad", "map with a key that is no int, bool or string")
            if e[0] in ("struct", "ptr", "error"):
                return ("bad", f"a map of {HELD[e[0]]}")
            return ("map", key, e)
        if k == "tuple":
            return ("tuple", tuple(self.get(x) for x in t["items"]))
        return ("bad", {"chan": "channel", "func": "function value",
                        "iface": "interface value", "typeparam": "generics"}.get(k, f"type {t.get('s', k)}"))

    def fields(self, st):
        """[(field name, its type)] of a named struct type, in order. A field of a type outside the subset has a
        ("bad", reason) type: that is a reason only where the field is used, or the struct is copied."""
        return [(f["n"], self.get(f["t"])) for f in self.structs[st[1]]]


def span(t):
    _, bits, signed = t
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)


def fits(a, b):
    """Does every value of integer type a fit in type b?"""
    (lo, hi), (lo2, hi2) = span(a), span(b)
    return lo2 <= lo and hi <= hi2


def kind_of(t):
    """The shared kind of a Go type. A pointer, an error and a struct value are all `ref`: a record, or nil."""
    return {"int": "int", "bool": "bool", "string": "bytes" if "string as text" not in ACTIVE else "text", "slice": "list", "array": "list", "map": "map", "tuple": "tuple",
            "ptr": "ref", "error": "ref", "struct": "ref"}[t[0]]


def cls_of(t):
    """The alias class of a place of this type. Two places can be one only if their types are identical; a pointer
    conversion keeps the underlying type, so the class is by underlying type, and coarser where that costs nothing:
    all pointers are one class, and int is in the class of the fixed-width type of its size."""
    if t[0] == "int":
        return f"{'i' if t[2] else 'u'}{t[1]}"
    return {"ptr": "ptr", "struct": "record"}.get(t[0], t[0])


def field_kind(t):
    """What a field or a box of this type holds, for tree.Field.kind."""
    return "record" if t[0] == "struct" else kind_of(t)


def ty_of(t):
    """The declared type (shared/types.py) that a Go type is."""
    if t[0] in ("ptr", "error", "struct"):
        return Ty("ref")
    if t[0] in ("slice", "array"):
        return Ty("list", item=ty_of(t[-1]))
    if t[0] == "map":
        return Ty("map", item=ty_of(t[2]))
    if t[0] == "tuple":
        return Ty("tuple", items=tuple(ty_of(x) for x in t[1]))
    return Ty(kind_of(t))


def failures(x):
    """The kinds of panic that evaluating these lowered expressions can end in."""
    out = set()
    for n in T.walk(x):
        if isinstance(n, T.Op) and n.op in T.DIVISIONS and not (isinstance(n.r, T.Const) and n.r.v != 0):
            out.add("divisor")
        elif isinstance(n, T.Op) and n.op in T.SHIFTS and not (isinstance(n.r, T.Const) and n.r.v >= 0):
            out.add("shift")
        elif isinstance(n, T.Item):
            out.add("index")
        elif isinstance(n, Reslice):
            out.add("slice")
        elif isinstance(n, T.Call):
            out.add("call")
        elif isinstance(n, T.NonNil):
            out.add("nil")
    return out


def unparen(x):
    while x is not None and x["k"] == "ParenExpr":
        x = x["X"]
    return x


def find(x, test, stop=()):
    """Every node under x (a JSON tree) that the test accepts; nothing below a node of a kind in `stop`."""
    if isinstance(x, dict):
        if test(x):
            yield x
        for key, v in x.items():
            if key not in ("o", "t", "v", "@"):
                for y in (v if isinstance(v, list) else [v]):
                    if not (isinstance(y, dict) and y.get("k") in stop):
                        yield from find(y, test, stop)
    elif isinstance(x, list):
        for y in x:
            if not (isinstance(y, dict) and y.get("k") in stop):
                yield from find(y, test, stop)


def is_call(x):
    """A call of a function or method, or of append, which writes into its first argument's spare room: not a
    conversion, not another builtin."""
    if x.get("k") != "CallExpr":
        return False
    fun = unparen(x["Fun"])
    return fun.get("mode") not in ("type", "builtin") or fun.get("mode") == "builtin" and fun.get("Name") == "append"


IN_PLACE = (T.Const, T.Name, T.Op, T.Un, T.Wrap if hasattr(T, "Wrap") else Wrap, T.Item, T.Cmp, T.Star, T.Field, T.NonNil, T.Ref, T.Typed)


def in_place(n):
    """Is this node evaluated where it stands, left to right? gc does so for arithmetic, indexing, comparisons, len
    and cap. Everything else (a call, && and ||, a slice expression, min, max, a map read, a literal, a copy) it may
    work out before the rest of the statement."""
    return isinstance(n, IN_PLACE) or isinstance(n, T.Prim) and n.op in ("len", "cap", "truth") or is_copy(n)


def is_copy(n):
    """Is this Record the copy of a struct: every field read from one place? gc reads a struct where it stands."""
    return isinstance(n, T.Record) and bool(n.items) and all(isinstance(x, T.Field) or is_copy(x) for x in n.items)


def own_failure(n):
    """The kind of panic that this node itself (not its parts) can end in, or None."""
    if isinstance(n, T.Op) and n.op in T.DIVISIONS:
        return None if isinstance(n.r, T.Const) and n.r.v != 0 else "divisor"
    if isinstance(n, T.Op) and n.op in T.SHIFTS:
        return None if isinstance(n.r, T.Const) and n.r.v >= 0 else "shift"
    if isinstance(n, T.Item):
        return "index"
    if isinstance(n, Reslice):
        return "slice"
    if isinstance(n, T.Call):
        return "call"
    if isinstance(n, T.NonNil):
        return "nil"
    return None


def order_open(roots):
    """Do these expressions, which one statement evaluates, hold a part that gc may work out early and that can fail
    in another way than something beside it? Then which panic comes first is not fixed by Go, and not left to right
    in gc. Parts above it in the tree come after it in any order, so they do not count."""
    spans, fails, stack = [], [], []           # (node, first, last, ancestors) in walk order; (position, kind)

    def go(x, above):
        if isinstance(x, tuple):
            for y in x:
                go(y, above)
            return
        if not isinstance(x, T.Loose):
            return
        k, first = own_failure(x), len(stack)
        stack.append(x)
        if k:
            fails.append((first, k))
        for f in x.__dataclass_fields__:
            if f != "at":
                go(getattr(x, f), above + (first,))
        spans.append((x, first, len(stack), above))
    go(tuple(roots), ())
    # the operands of && and || run one after the other, by Go's own rule: what stands in another operand of a
    # Logic above a node is not beside it
    at = {first: (node, last) for node, first, last, _ in spans}
    operands = {}
    for node, first, last, _ in spans:
        if isinstance(node, T.Logic):
            operands[first], k = [], first + 1
            for _ in node.items:
                operands[first].append((k, at[k][1]))
                k = at[k][1]
    for node, first, last, above in spans:
        if in_place(node):
            continue
        apart = [r for a in above if a in operands and a != first for r in operands[a] if not r[0] <= first < r[1]]
        inside = {k for i, k in fails if first <= i < last}
        beside = {k for i, k in fails if not first <= i < last and i not in above and not any(lo <= i < hi for lo, hi in apart)}
        if inside and beside and len(inside | beside) > 1:
            return True
    return False


def at_store(place):
    """Is this target a field of (or all of) what one local pointer points to, or of a local struct? Then nothing of
    it runs before the store: Go evaluates the right side and the pointer first, and follows the pointer when it
    assigns (the specification's two phases). The tree does the same: the value, then the target."""
    if isinstance(place, T.Field):
        place = place.e
    if isinstance(place, T.NonNil):
        place = place.e
    return isinstance(place, T.Name)


def units(body):
    """The expressions that each statement of a lowered body evaluates, statement by statement."""
    for s in body:
        match s:
            case T.Assign(targets=ts, e=e):
                parts = []
                for t in ts:
                    for x in (t.items if isinstance(t, T.Make) else (t,)):
                        if isinstance(x, T.Item):
                            parts += [x.seq, x.i]
                        elif isinstance(x, T.Field) and not (len(ts) == 1 and x is t and at_store(x)):
                            parts.append(x.e)
                yield (*parts, e)
            case T.Do(e=e) | T.Return(e=e):
                yield (e,)
            case T.If(c=c, then=a, orelse=b):
                yield (c,)
                yield from units(a)
                yield from units(b)
            case T.While(c=c, body=b):
                yield (c,)
                yield from units(b)
            case T.For(seq=e, body=b):
                yield (e,)
                yield from units(b)


LOOPS = ("ForStmt", "RangeStmt")
BREAKABLE = (*LOOPS, "SwitchStmt", "TypeSwitchStmt", "SelectStmt", "FuncLit")


class Whole:
    """A place that holds a struct: a store into it writes each field of the record that is there."""

    def __init__(self, place):
        self.place = place


class Boxed:
    """A new variable whose address is taken: it is declared as a box, a record of one field, that holds the value."""

    def __init__(self, name):
        self.name = name


class Fresh:
    """A new struct variable whose address is taken: it is declared as a record made here, so that a pointer to it
    is known not to be nil, and to be no record that came from elsewhere."""

    def __init__(self, name):
        self.name = name


class Lowering:
    def __init__(self, types, pkg):
        self.types, self.pkg = types, pkg
        self.boxed, self.sliced = set(), set()

    # ---- helpers
    def at(self, x):
        p = x.get("@") if isinstance(x, dict) else None
        return (p[0], p[1]) if p else (0, 0)

    def no(self, why):
        """This function is outside the subset, for this reason. The lowering goes on, to find the other reasons."""
        if "evaluation order ignored" in ACTIVE and why in (ORDER, EXPR_ORDER):
            return T.Const(None), None
        self.why[why] += 1
        return T.Const(None), BAD

    def type(self, x):
        """The type of an expression node. A type outside the subset is a reason to refuse."""
        i = x.get("t")
        if i is None and x.get("o") and "t" in x["o"]:
            i = x["o"]["t"]
        return self.known(self.types.get(i))

    def known(self, t):
        if t[0] == "bad":
            self.why[t[1]] += 1
            return BAD
        return t

    def wrap(self, t, e, x):
        if t[0] != "int" or "unbounded" in ACTIVE:
            return e
        return Wrap(t[1], t[2] or "unsigned as signed" in ACTIVE, e, at=self.at(x))

    def made(self, t, e, x):
        """e, a value of type t that is made here. If the type has a condition, it must be met."""
        if not isinstance(t, Must) or isinstance(e, refine.Meets) or "condition unchecked" in ACTIVE:
            return e
        return refine.Meets(e, t.name, t.conds, at=self.at(x))

    def operand(self, x):
        """A part of a larger operation: only the whole is a value of the type, x + 200 - 150 as x - 150 is."""
        return self.ex(x, part=True)

    def temp(self):
        self.temps += 1
        return f"$t{self.temps}"

    def local(self, ident):
        """The tree's name for a local variable. Go has block scopes: a second variable of a name gets another name."""
        o = ident["o"]
        if o["id"] not in self.names:
            n = ident["Name"]
            self.count[n] += 1
            self.names[o["id"]] = n if self.count[n] == 1 or "shadow merged" in ACTIVE else f"{n}·{self.count[n]}"
        return self.names[o["id"]]

    def zero(self, t, x):
        """The zero value of a type, as a new value. x: the Go node, or a place."""
        at = x if isinstance(x, tuple) else self.at(x)
        if t[0] == "int":
            zero = T.Const(0, at=at)
            return refine.Meets(zero, t.name, t.conds, at=at) if isinstance(t, Must) and not holds(t, 0) else zero
        if t[0] == "bool":
            return T.Const(False, at=at)
        if t[0] == "string":
            return T.Const(b"", at=at)
        if t[0] == "slice":
            return T.Make("list", (), at=at)
        if t[0] == "array":
            return T.Op("mul", T.Make("list", (self.zero(t[2], x),), at=at), T.Const(t[1], at=at), at=at)
        if t[0] == "map":                         # a nil map: empty to every read, and a store into it panics
            return T.Apply(T.Sig("map", length=(0, 0)), (), "nil map", at=at)
        if t[0] == "struct":
            fields = self.leaves(t)
            return T.Record(t[1], tuple((f"{t[1]}.{n}", cls_of(ft)) for n, ft in fields), tuple(self.zero(ft, x) for n, ft in fields), at=at)
        return T.Const(None, at=at)

    def leaves(self, st):
        """The fields of a struct type that is used as a whole (made, copied, stored): each must be in the subset."""
        out = []
        for n, ft in self.types.fields(st):
            if ft[0] == "bad":
                self.why[ft[1]] += 1
            else:
                out.append((n, ft))
        return out

    def field(self, e, st, n, ft, at):
        return T.Field(e, f"{st[1]}.{n}", cls_of(ft), field_kind(ft), at=at)

    def box(self, e, t, at):
        return T.Record("*", ((CELL, cls_of(t)),), (e,), at=at)

    def cell(self, e, t, at):
        return T.Field(e, CELL, cls_of(t), field_kind(t), at=at)

    def copied(self, e, st, at):
        """A new record that holds what the record e holds: Go copies a struct wherever it is stored, passed or
        returned. e is read once for each field; it has no effect."""
        fields = self.leaves(st)
        items = []
        for n, ft in fields:
            f = self.field(copy.deepcopy(e), st, n, ft, at)
            items.append(self.copied(f, ft, at) if ft[0] == "struct" else self.value(f, ft))
        return T.Record(st[1], tuple((f"{st[1]}.{n}", cls_of(ft)) for n, ft in fields), tuple(items), at=at)

    def fill(self, place, src, st, at):
        """The stores that write each field of the record src into the record that is at `place`."""
        out = []
        for n, ft in self.leaves(st):
            if ft[0] == "array":                 # Go writes the items in place, and a slice of the array would see it
                self.no(ARRAY_FIELD)
                continue
            p, v = self.field(copy.deepcopy(place), st, n, ft, at), self.field(copy.deepcopy(src), st, n, ft, at)
            out += self.fill(p, v, ft, at) if ft[0] == "struct" else [T.Assign((p,), v, at=at)]
        return out

    def put(self, target, tt, e, at):
        """The statements that store the value e (already a value: self.value) in a target of self.target."""
        if isinstance(target, Boxed):
            return [T.Assign((target.name,), self.box(e, tt, at), at=at)]
        if isinstance(target, Fresh):
            if isinstance(e, T.Record):
                return [T.Assign((target.name,), e, at=at)]
            tmp = T.Name(self.temp(), "local", at=at)
            return [T.Assign((tmp,), e, at=at), T.Assign((target.name,), self.copied(tmp, tt, at), at=at)]
        if isinstance(target, Whole):
            tmp = T.Name(self.temp(), "local", at=at)
            return [T.Assign((tmp,), e, at=at), *(self.fill(target.place, tmp, tt, at) or [T.Do(copy.deepcopy(target.place), at=at)])]
        return [T.Assign((target,), e, at=at)]

    def several(self, targets, e, at):
        """targets = e, with e a tuple of as many values. A target that is no plain place gets its value through a
        temporary, after the others: such a value is new (a result of a call), and the stores cannot fail."""
        plain, after = [], []
        for target, tt in targets:
            if isinstance(target, (Whole, Boxed, Fresh)):
                if isinstance(target, Whole) and failures(target.place):
                    self.no(ORDER)
                tmp = T.Name(self.temp(), "local", at=at)
                plain.append(tmp)
                after += self.put(target, tt, tmp, at)
            else:
                plain.append(target)
        return [T.Assign((T.Make("tuple", tuple(plain), at=at),), e, at=at), *after]

    def deref(self, e, pt, x):
        """*e, for e of the pointer type pt: (the place, its type). A struct: the record itself. Anything else: the
        one field of the box that the pointer points to. Go panics if e is nil: the obligation NonNil."""
        at, elem = self.at(x), pt[1]
        if elem[0] == "bad":
            self.why[elem[1]] += 1
            return T.Const(None), BAD
        if elem[0] == "array":
            return self.no("a pointer to an array")
        rec = T.NonNil(e, at=at) if "nil dereference unchecked" not in ACTIVE else e
        if elem[0] == "struct":
            return rec, elem
        return self.cell(rec, elem, at), elem

    def value(self, e, t, et=None):
        """e as a value that is stored, passed or returned as a t: an array is copied, unless it was just made, and so
        is a struct. et: the type of e itself, where the place has a type of its own: Go converts then, and only
        nil to a pointer or an error is in the subset."""
        if t is BAD or et is BAD:
            return e
        if et is not None and et != t:
            if t[0] == "error" and et[0] != "nil":
                self.no(IFACE)
            elif et[0] == "nil" and t[0] in ("slice", "map"):
                return self.zero(t, e.at)            # the nil slice and the nil map are the zero values
            elif et[0] == "nil" and t[0] not in REFS and t[0] != "blank":
                self.no(NIL_VALUE)
        if t[0] == "struct" and not isinstance(e, (T.Record, T.Call)) and "struct shared" not in ACTIVE:
            return self.copied(e, t, e.at)
        if t[0] == "array" and "array shared" not in ACTIVE and not isinstance(e, (T.Make, T.Op, T.Call)) \
                and not (isinstance(e, T.Prim) and e.op == "copy"):
            return T.Prim("copy", (e,), "list", at=e.at)
        return e

    # ---- a function
    def function(self, fn):
        self.why = collections.Counter()
        self.names, self.count, self.temps, self.results = {}, collections.Counter(), 0, None
        self.calls_ok, self.pre = False, []
        d, sig = fn["decl"], fn.get("sig")
        self.boxed = self.addressed(d)
        self.sliced = self.slices_of_arrays(d)
        name = fn["name"]
        if not fn["body"]:
            self.no("no body (assembly, or linked from elsewhere)")
        if sig is None:
            self.no("a function that Go's type checker gave no signature")
            return None
        if sig["generic"]:
            self.no("generics")
        if sig["variadic"]:
            self.no("variadic parameters")
        params, claims, entry, given = [], {}, [], []
        stored = self.stores(d["Body"]["List"]) if fn["body"] else set()
        self.fixed_params = {i["o"]["id"] for part in (d["Recv"], d["Type"]["Params"]) if part for f in part["List"] for i in f["Names"] or ()
                             if i.get("o") and i["o"]["id"] not in stored and i["o"]["id"] not in self.boxed}

        def take(fields, types, how):
            """The names of a field list, with the types that the signature gives them, in order."""
            names, types = [], iter(types)
            for f in fields:
                for ident in f["Names"] or [None]:
                    t = self.known(self.types.get(next(types, None)))
                    n = self.temp() if ident is None or ident["Name"] == "_" else self.local(ident)
                    names.append((n, t, False))
                    if t is BAD:
                        continue
                    box = ident is not None and ident.get("o") and ident["o"]["id"] in self.boxed and t[0] != "struct"
                    names[-1] = (n, t, box)
                    here = T.Name(n, "local", at=self.at(f))
                    if how == "named result":
                        zero = self.zero(t, f)
                        entry.append(T.Assign((here,), self.box(zero, t, self.at(f)) if box else zero, at=self.at(f)))
                    elif how == "parameter":
                        params.append((n, kind_of(t), "plain"))
                        claims[n] = (ty_of(t), ())
                        if isinstance(t, Must):
                            given.extend((op, here, T.Const(c, at=here.at), refine.claim(t.name, t.conds, n)) for op, c in t.conds)
                        if box:                    # its address is taken: from here on the parameter lives in a box
                            entry.append(T.Assign((here,), self.box(T.Name(n, "local", at=self.at(f)), t, self.at(f)), at=self.at(f)))
                        elif t[0] == "struct" and ident is not None and ident.get("o") and ident["o"]["id"] in self.boxed:
                            # the callee's own copy, said once more: a record made here, so a pointer to it is not nil
                            entry.append(T.Assign((here,), self.copied(T.Name(n, "local", at=self.at(f)), t, self.at(f)), at=self.at(f)))
            return names
        if d["Recv"] is not None:
            recv = self.types.table[sig["recv"]]
            if recv["k"] == "ptr":
                recv = self.types.table[recv["e"]]
            name = f"{recv.get('n', '?').rsplit('.', 1)[-1]}.{name}"
            take(d["Recv"]["List"], [sig["recv"]], "parameter")
        take(d["Type"]["Params"]["List"], sig["params"], "parameter")
        res = d["Type"]["Results"]
        self.result_types = []
        if res is not None:
            named = any(f["Names"] for f in res["List"])
            got = take(res["List"], sig["results"], "named result" if named else "result")
            self.results = got if named else None
            self.result_types = [t for _, t, _ in got]
        body = tuple(entry) + (self.block(d["Body"]["List"]) if fn["body"] else ())
        if not self.why and any(order_open(u) for u in units(body)):
            self.no(EXPR_ORDER)
        if self.why:
            return None
        f = T.Function(f"{self.pkg}.{name}", tuple(params), body, False, frozenset(), {}, at=self.at(d), claims=Claims(claims), given=tuple(given))
        return number_sites(f)

    def addressed(self, d):
        """The ids of the local variables whose address is taken: by &x, or by a call x.M() of a method with a pointer
        receiver. Such a variable can change through a pointer, so no fact about it outlives a store or a call that
        the checker cannot tell apart from it; a variable that is no struct lives in a box."""
        out = set()
        for n in find(d, lambda n: n.get("k") in ("UnaryExpr", "CallExpr")):
            y = None
            if n["k"] == "UnaryExpr" and n["Op"] == "&":
                y = unparen(n["X"])
            elif n["k"] == "CallExpr":
                fun = unparen(n["Fun"])
                if fun["k"] == "SelectorExpr" and fun.get("sel") == "method" and self.by_pointer(fun) \
                        and self.types.get(fun["X"].get("t"))[0] != "ptr":
                    y = unparen(fun["X"])
            while y is not None and y["k"] == "SelectorExpr" and y.get("sel") == "field":
                y = unparen(y["X"])                # &x.f.g: a pointer into x, if x is a struct and no pointer
                if y["k"] == "Ident" and self.types.get((y.get("o") or {}).get("t"))[0] != "struct":
                    y = None
            if y is not None and y["k"] == "Ident" and y.get("o") and y["o"].get("k") == "var":
                out.add(y["o"]["id"])
        return out

    def address(self, y, at):
        """&y as a reference to a record, or None with the reason: y is a local variable (its record, or its box),
        or a field that holds a struct (the record inside the outer one: it is one object for as long as the outer
        one lives, since a store into a struct writes field by field). A pointer to a field that is no struct, or to
        an element, would need a box inside the record: refused."""
        y = unparen(y)
        if y["k"] == "SelectorExpr" and y.get("sel") == "field":
            e, te = self.ex(y)
            if te is BAD:
                return None
            if te[0] != "struct":
                self.no(INNER)
                return None
            return T.Ref(e, at=at)
        o = y.get("o") if y["k"] == "Ident" else None
        if o is None or o["k"] != "var" or o["where"] != "local":
            self.no("package-level variable" if o is not None and o["k"] == "var" else INNER)
            return None
        te = self.known(self.types.get(o["t"]))
        if te is BAD:
            return None
        if te[0] == "array":
            self.no("a pointer to an array")
            return None
        return T.Ref(T.Name(self.local(y), "local", at=at), at=at)

    def slices_of_arrays(self, d):
        """The ids of the local variables that hold an array of which some a[lo:hi] is taken in this function. Go
        assigns an array in place, so such a slice sees a later `a = b`; the tree's assignment gives the name a new
        list, which is the same thing only while nothing else holds the old one."""
        out = set()
        for n in find(d, lambda n: n.get("k") == "SliceExpr"):
            y = unparen(n["X"])
            if self.types.get(y.get("t") if y.get("t") is not None else (y.get("o") or {}).get("t"))[0] != "array":
                continue
            while y is not None and y["k"] in ("IndexExpr", "SelectorExpr"):
                y = unparen(y["X"])
            if y is not None and y["k"] == "Ident" and y.get("o"):
                out.add(y["o"]["id"])
        return out

    def by_pointer(self, fun):
        """Does the method that this selector names have a pointer receiver?"""
        o = fun["Sel"].get("o") or {}
        sig = self.types.table[o["t"]] if o.get("t") is not None else {}
        return sig.get("recv") is not None and self.types.table[sig["recv"]]["k"] == "ptr"

    def block(self, stmts):
        out = []
        for s in stmts:
            out += self.stmt(s)
        return tuple(out)

    # ---- statements
    def stmt(self, s):
        if s is None:
            return []
        k, at = s["k"], self.at(s)
        if k == "BlockStmt":
            return list(self.block(s["List"]))
        if k == "EmptyStmt":
            return []
        if k == "ExprStmt":
            return self.effect(s["X"])
        if k == "AssignStmt":
            return self.assign(s)
        if k == "IncDecStmt":
            one = {"k": "BasicLit", "@": s.get("@"), "t": s["X"].get("t"), "v": ["i", "1"]}
            return self.update(s["X"], "+" if s["Tok"] == "++" else "-", one, s)
        if k == "DeclStmt":
            return self.declare(s["Decl"])
        if k == "IfStmt":
            init = self.stmt(s["Init"])
            c = self.test(s["Cond"])
            return [*init, T.If(c, self.block(s["Body"]["List"]), tuple(self.stmt(s["Else"])), at=at)]
        if k == "ForStmt":
            return self.for_loop(s)
        if k == "RangeStmt":
            return self.range_loop(s)
        if k == "SwitchStmt":
            return self.switch(s)
        if k == "ReturnStmt":
            return self.return_(s)
        if k == "BranchStmt":
            if s["Label"] is not None:
                self.no("labels and goto")
                return []
            if s["Tok"] == "break":
                return [T.Break(at=at)]
            if s["Tok"] == "continue":
                return [T.Continue(at=at)]
            self.no("fallthrough" if s["Tok"] == "fallthrough" else "labels and goto")
            return []
        self.no({"GoStmt": "goroutines", "DeferStmt": "defer", "SendStmt": "channels", "SelectStmt": "select",
                 "TypeSwitchStmt": "type switch", "LabeledStmt": "labels and goto"}.get(k, f"statement {k}"))
        return []

    def flush(self, stmts):
        """The statements, after those that an expression in them needed first."""
        pre, self.pre = self.pre, []
        return [*pre, *stmts]

    def effect(self, x):
        x, at = unparen(x), self.at(x)
        if x["k"] == "CallExpr" and unparen(x["Fun"]).get("mode") == "builtin" and unparen(x["Fun"]).get("Name") != "append":
            name = unparen(x["Fun"]).get("Name")
            if name == "panic":
                a = unparen(x["Args"][0])
                if a.get("v") and a["v"][0] == "s":
                    return [T.Raise((T.Const("panic", at=at),), at=at)]
                self.no("panic of a value that is no constant string")
                return []
            if name == "delete":
                m, mt = self.ex(x["Args"][0])
                key, _ = self.ex(x["Args"][1])
                return [T.Do(T.Method(m, "delete", (key,), at=at), at=at)]
            self.no(f"builtin {name}")
            return []
        if not is_call(x):
            self.ex(x)
            if not self.why:
                self.no(f"statement of a {x['k']}")
            return []
        e, _ = self.top(x)
        return self.flush([T.Do(e, at=at)])

    def declare(self, d):
        out = []
        if d["k"] != "GenDecl" or d["Tok"] not in ("var", "const", "type"):
            self.no("a declaration inside a function that is no var, const or type")
            return out
        if d["Tok"] != "var":                    # a constant's uses carry its value; a type's uses carry the type
            return out
        for spec in d["Specs"]:
            names, values = spec["Names"], spec["Values"] or []
            if values and len(values) != len(names):
                out += self.spread(names, values[0], spec, define=True)
                continue
            for i, ident in enumerate(names):
                t = self.types.get(ident["o"]["t"]) if ident.get("o") else BAD
                if t[0] == "bad":
                    self.why[t[1] if len(t) > 1 else "an expression without a type"] += 1
                    continue
                if values:
                    e, et = self.top(values[i], whole=True)
                    e = self.value(e, t, et)
                else:
                    e = self.zero(t, spec)
                target = T.Name(self.temp() if ident["Name"] == "_" else self.local(ident), "local", at=self.at(ident))
                if ident["o"]["id"] in self.boxed:
                    target = (Fresh if t[0] == "struct" else Boxed)(target)
                out += self.flush(self.put(target, t, e, self.at(spec)))
        return out

    def assign(self, s):
        at, tok, lhs, rhs = self.at(s), s["Tok"], s["Lhs"], s["Rhs"]
        if tok not in ("=", ":="):
            if len(lhs) != 1:
                self.no("an assignment that Go's grammar does not have")
                return []
            return self.update(lhs[0], tok[:-1], rhs[0], s)
        if len(lhs) != len(rhs):
            return self.spread(lhs, rhs[0], s)
        if len(lhs) == 1:
            called = any(find(rhs[0], is_call))
            target, tt = self.target(lhs[0], strict=called)
            e, et = self.top(rhs[0], whole=True)
            if tt is BAD or et is BAD:
                return []
            place = target.place if isinstance(target, Whole) else target
            if isinstance(place, (T.Item, T.Field, T.NonNil)) and not at_store(place):
                # Go fixes that the store comes last, not which of the two sides runs first
                mine = failures((place.seq, place.i)) if isinstance(place, T.Item) else failures(place)
                other = failures(e)
                if mine and other and len(mine | other) > 1:
                    if self.no(ORDER)[1] is BAD:
                        return []
            return self.flush(self.put(target, tt, self.value(e, tt, et), at))
        if any(find(rhs, is_call)):
            self.no(CALL_ORDER)
            return []
        if "tuple assign in sequence" in ACTIVE:
            out = []
            for l, r in zip(lhs, rhs):
                target, tt = self.target(l)
                out += self.put(target, tt, self.value(self.ex(r)[0], tt), at)
            return out
        # Go: the operands of the index expressions on the left and the right side first, then the stores in order.
        # In which order the first part runs, Go does not say, and gc does not go left to right: so this is taken
        # only if all that can fail in the statement fails in one and the same way
        targets, values, kinds = [], [], set()
        for l in lhs:
            target, tt = self.target(l)
            if isinstance(target, T.Item):
                kinds |= failures((target.seq, target.i))
                kinds.add("nilmap" if self.types.get(unparen(l)["X"].get("t"))[0] == "map" else "index")
            elif isinstance(target, T.Field):
                kinds |= failures(target)
            elif isinstance(target, (Whole, Fresh)):
                self.no("a struct whose address is taken, in an assignment of several values")
                return []
            targets.append((target, tt))
        for k, ((target, tt), r) in enumerate(zip(targets, rhs)):
            e, et = self.ex(r)
            kinds |= failures(e)
            e = self.value(e, tt, et) if tt is not BAD else e
            if isinstance(target, Boxed):        # a new variable in a box: the box is made with the value in it
                targets[k], e = (target.name, tt), self.box(e, tt, at)
            values.append(e)
        if len(kinds) > 1:
            if self.no(ORDER)[1] is BAD:
                return []
        # the tree stores from left to right and reads a target's operands at its store: an operand that reads a
        # name which this statement assigns is read before, into a temporary
        assigned = {t.id for t, _ in targets if isinstance(t, T.Name)}
        pre = []
        for k, (target, tt) in enumerate(targets):
            if isinstance(target, T.Item):
                parts = []
                for part in (target.seq, target.i):
                    if any(isinstance(n, T.Name) and n.id in assigned for n in T.walk(part)):
                        n = T.Name(self.temp(), "local", at=at)
                        pre.append(T.Assign((n,), part, at=at))
                        part = n
                    parts.append(part)
                targets[k] = (T.Item(*parts, at=target.at), tt)
            elif isinstance(target, T.Field) and any(isinstance(n, T.Name) and n.id in assigned for n in T.walk(target.e)):
                n = T.Name(self.temp(), "local", at=at)
                pre.append(T.Assign((n,), target.e, at=at))
                targets[k] = (T.Field(n, target.name, target.cls, target.kind, at=target.at), tt)
        return [*pre, T.Assign((T.Make("tuple", tuple(t for t, _ in targets), at=at),), T.Make("tuple", tuple(values), at=at), at=at)]

    def spread(self, lhs, r, s, define=False):
        """a, b = one expression of two values: a call, or m[k] with its `ok`."""
        at, r = self.at(s), unparen(r)
        targets = []
        for l in lhs:
            if define:                           # var a, b = f(): the names are new
                t = self.types.get(l["o"]["t"]) if l.get("o") else BAD
                if t[0] == "bad":
                    self.why[t[1] if len(t) > 1 else "an expression without a type"] += 1
                    t = BAD
                name = T.Name(self.temp() if l["Name"] == "_" else self.local(l), "local", at=at)
                boxed = t is not BAD and l["o"]["id"] in self.boxed
                targets.append(((Fresh if t[0] == "struct" else Boxed)(name) if boxed else name, t))
            else:
                targets.append(self.target(l, strict=is_call(r)))
        if r["k"] == "IndexExpr" and self.types.get(r["X"].get("t"))[0] == "map":
            m, mt = self.ex(r["X"])
            key, kt = self.ex(r["Index"])
            if mt is BAD or kt is BAD:
                return []
            pre = []
            if not isinstance(key, (T.Const, T.Name)):
                n = T.Name(self.temp(), "local", at=at)
                pre, key = [T.Assign((n,), key, at=at)], n
            got = self.value(T.Method(m, "get", (key, self.zero(mt[2], r)), at=self.at(r)), mt[2])
            has = T.Cmp(key, ("in",), (m,), at=self.at(r))
            return [*pre, *self.several(targets, T.Make("tuple", (got, has), at=at), at)]
        if is_call(r):
            e, et = self.top(r, whole=True)
            if et is BAD:
                return []
            return self.flush(self.several(targets, e, at))
        if r["k"] == "IndexExpr":                # v, ok := m[k] on a map outside the subset: its own reason says why
            self.ex(r["X"])
            if not self.why:
                self.no("two values from an index into a value that is no map of the subset")
            return []
        self.no({"TypeAssertExpr": "type assertion", "UnaryExpr": "channels"}.get(r["k"], f"two values from a {r['k']}"))
        return []

    def target(self, v, strict=False):
        """A place to store: (node, its type). strict: the right side has a call, so the place must be one that no
        callee and no order of evaluation can touch: a local, or an item of a local by a constant or a local number."""
        v, at = unparen(v), self.at(v)
        if v["k"] == "Ident":
            if v["Name"] == "_":
                return T.Name(self.temp(), "local", at=at), ("blank",)
            o = v.get("o")
            if o is None or o["k"] != "var" or o["where"] != "local":
                return self.no("package-level variable")
            t = self.types.get(o["t"])
            if t[0] == "bad":
                self.why[t[1]] += 1
                return T.Name(self.local(v), "local", at=at), BAD
            name = T.Name(self.local(v), "local", at=at)
            if t[0] == "array" and not o.get("def") and o["id"] in self.sliced:
                return self.no(ARRAY_LIVE)
            if o["id"] in self.boxed:
                if t[0] == "struct":              # it is shared: a store writes into the record that is there
                    return (Fresh(name) if o.get("def") else Whole(name)), t
                return (Boxed(name) if o.get("def") else self.cell(name, t, at)), t
            return name, t
        if v["k"] in ("SelectorExpr", "StarExpr") and (v["k"] == "StarExpr" or v.get("sel") == "field"):
            if strict and not self.leaf(v["X"], scalar=False):
                return self.no(CALL_ORDER)
            place, t = self.ex_(v)
            if t is BAD:
                return T.Const(None), BAD
            if t[0] == "array":
                return self.no(ARRAY_FIELD)
            return (Whole(place) if t[0] == "struct" else place), t
        if v["k"] == "IndexExpr":
            if strict and not (self.leaf(v["X"], scalar=False) and self.leaf(v["Index"])):
                return self.no(CALL_ORDER)
            seq, st = self.ex(v["X"])
            i, it = self.ex(v["Index"])
            if st is BAD or it is BAD:
                return T.Const(None), BAD
            if st[0] == "string":
                return self.no("a store into a string")
            if st[0] in ("slice", "array") and st[-1][0] == "array":
                return self.no(ARRAY_LIVE)       # an array in a slice: any slice of it, made anywhere, would see the store
            return T.Item(seq, i, at=at), st[-1]
        return self.no({"SelectorExpr": "package-level variable"}.get(v["k"], f"a store into a {v['k']}"))

    def update(self, v, op, r, s):
        """x op= e, x++: x = x op e, at x's own width. x's operands run twice; they have no effect, so that is the same."""
        at = self.at(s)
        if any(find(r, is_call)) and not self.leaf(v):
            self.no(CALL_ORDER)
            return []
        target, tt = self.target(v)
        if tt is BAD:
            self.ex(r)
            return []
        old, _ = self.ex(v)
        self.calls_ok = any(find(r, is_call)) and self.tame(r)
        e, et = self.operand(r)
        self.calls_ok = False
        if et is BAD:
            return []
        if op == "+" and tt[0] == "string":
            return [T.Assign((target,), T.Op("add", old, e, at=at), at=at)]
        if tt[0] != "int":
            self.no(f"{op}= on a value that is no integer or string")
            return []
        return [T.Assign((target,), self.made(tt, self.binary(op, old, tt, e, et, s), s), at=at)]

    def return_(self, s):
        at, rs = self.at(s), s["Results"]
        if not rs:
            if self.results:
                e = tuple(self.value(self.cell(T.Name(n, "local", at=at), t, at) if box else T.Name(n, "local", at=at), t) for n, t, box in self.results)
                return [T.Return(e[0] if len(e) == 1 else T.Make("tuple", e, at=at), at=at)]
            return [T.Return(T.Const(None, at=at), at=at)]
        if len(rs) == 1:
            e, et = self.top(rs[0], whole=True)
            if et is BAD:
                return []
            if et[0] != "tuple" and len(self.result_types) == 1 and self.result_types[0] is not BAD:
                e = self.value(e, self.result_types[0], et)
            return self.flush([T.Return(e, at=at)])
        if any(find(rs, is_call)):               # return f(x), nil: one call, and the rest constants and locals
            if not self.one_call(rs):
                self.no(CALL_ORDER)
                return []
            self.calls_ok = True
        out = []
        for r, rt in zip(rs, self.result_types):
            e, et = self.ex(r)
            out.append(self.value(e, rt, et) if rt is not BAD else e)
        self.calls_ok = False
        if self.results and len(failures(tuple(out))) > 1:
            if self.no(ORDER)[1] is BAD:                       # with named results this is a parallel assignment to them (see assign)
                return []
        return [T.Return(T.Make("tuple", tuple(out), at=at), at=at)]

    # ---- loops
    def stores(self, x):
        """The ids of the variables that x may assign."""
        out = set()
        for n in find(x, lambda n: n.get("k") in ("AssignStmt", "IncDecStmt", "RangeStmt"), stop=("FuncLit",)):
            for t in n["Lhs"] if n["k"] == "AssignStmt" else [n["X"]] if n["k"] == "IncDecStmt" else [n["Key"], n["Value"]]:
                t = unparen(t)
                if t is not None and t["k"] == "Ident" and t.get("o"):
                    out.add(t["o"]["id"])
        return out

    def jumps(self, body, tok, inside):
        """Is there a `break` or `continue` in these statements that leaves them: not one of a statement inside that
        takes it itself (`inside`: the kinds that do)?"""
        return any(find(body, lambda n: n.get("k") == "BranchStmt" and n["Tok"] == tok and n["Label"] is None, stop=inside))

    def loop_variable(self, idents):
        """Go makes a new variable for every turn of a loop: one whose address is taken is refused."""
        for i in idents:
            i = unparen(i)
            if i is not None and i["k"] == "Ident" and i.get("o") and i["o"].get("def") and i["o"]["id"] in self.boxed:
                self.no("the address of a loop variable")

    def for_loop(self, s):
        at = self.at(s)
        init, cond, post, body = s["Init"], s["Cond"], s["Post"], s["Body"]["List"]
        if init is not None and init["k"] == "AssignStmt":
            self.loop_variable(init["Lhs"])
        got = self.counting(init, cond, post, body)
        if got:
            ident, lo, hi, step, closed = got
            lo_e, _ = self.ex(lo)
            hi_e, _ = self.ex(hi)
            name = self.local(ident)
            if closed:
                hi_e = T.Const(hi_e.v + step, at=at)
            args = (lo_e, hi_e) if step == 1 else (lo_e, hi_e, T.Const(-1, at=at))
            if step == 1 and isinstance(lo_e, T.Const) and lo_e.v == 0:
                args = (hi_e,)                   # range(n), as Python spells it: the same tree for the same loop
            return [T.For(T.Name(name, "local", at=at), T.Prim("range", args, at=at), self.block(body), (), at=at)]
        out = self.stmt(init)
        c = self.test(cond) if cond is not None else T.Const(True, at=at)
        steps = self.stmt(post)
        inner = self.block(body)
        if not steps or not self.jumps(body, "continue", LOOPS + ("FuncLit",)):
            return out + [T.While(c, (*inner, *steps), (), at=at)]
        # a continue goes to the post statement: run it at the top of every turn but the first
        first = T.Name(self.temp(), "local", at=at)
        head = T.If(T.Prim("truth", (first,), at=at), (T.Assign((first,), T.Const(False, at=at), at=at),), tuple(steps), at=at)
        check = T.If(c, (), (T.Break(at=at),), at=at)
        return out + [T.Assign((first,), T.Const(True, at=at), at=at), T.While(T.Const(True, at=at), (head, check, *inner), (), at=at)]

    def counting(self, init, cond, post, body):
        """for i := a; i < b; i++ with b the same at every test and i not assigned in the body: a range. Returns
        (i, a, b, step, closed) or None. <= and >= only with a constant bound that is not the end of i's width, since
        `i <= MaxInt` never ends."""
        if init is None or cond is None or post is None or init["k"] != "AssignStmt" or init["Tok"] != ":=":
            return None
        if len(init["Lhs"]) != 1 or len(init["Rhs"]) != 1 or init["Lhs"][0]["k"] != "Ident" or any(find(init["Rhs"], is_call)):
            return None
        i = init["Lhs"][0]
        t = self.types.get(i["o"]["t"]) if i.get("o") else BAD
        if t[0] != "int" or isinstance(t, Must):       # i++ makes a value of the type: it must stay in the tree
            return None
        cond = unparen(cond)
        if cond["k"] != "BinaryExpr" or cond["Op"] not in ("<", "<=", ">", ">="):
            return None
        l, r = unparen(cond["X"]), unparen(cond["Y"])
        same = lambda n: n["k"] == "Ident" and n.get("o") and n["o"]["id"] == i["o"]["id"]
        if not same(l):
            return None
        step = None
        if post["k"] == "IncDecStmt" and same(unparen(post["X"])):
            step = 1 if post["Tok"] == "++" else -1
        if post["k"] == "AssignStmt" and post["Tok"] in ("+=", "-=") and same(unparen(post["Lhs"][0])) and post["Rhs"][0].get("v") == ["i", "1"]:
            step = 1 if post["Tok"] == "+=" else -1
        if step is None or (step == 1) != (cond["Op"] in ("<", "<=")):
            return None
        changed = self.stores(body)
        if i["o"]["id"] in changed:
            return None
        closed = cond["Op"] in ("<=", ">=")
        lo, hi = span(t)
        if closed:
            if not r.get("v") or r["v"][0] != "i" or not lo < int(r["v"][1]) < hi:
                return None
        elif not self.fixed(r, changed):
            return None
        return i, init["Rhs"][0], r, step, closed

    def fixed(self, r, changed):
        """Does r have the same value at every test of the loop, and can it not fail? A constant, a local that the
        body does not assign, or the length of such a local."""
        r = unparen(r)
        if r.get("v"):
            return True
        if r["k"] == "Ident":
            o = r.get("o")
            return bool(o) and o["k"] == "var" and o["where"] == "local" and o["id"] not in changed and o["id"] not in self.boxed
        if r["k"] == "CallExpr" and unparen(r["Fun"]).get("mode") == "builtin" and unparen(r["Fun"]).get("Name") == "len" and len(r["Args"]) == 1:
            a = unparen(r["Args"][0])
            return a["k"] == "Ident" and self.fixed(a, changed)
        return False

    def range_loop(self, s):
        at, body = self.at(s), s["Body"]["List"]
        key, value, x = s["Key"], s["Value"], s["X"]
        self.loop_variable([key, value])
        xt = self.types.get(x.get("t"))
        if xt[0] == "bad":
            self.why[xt[1]] += 1
            self.block(body)
            return []
        if xt[0] not in ("slice", "array", "int", "const"):
            self.no({"string": "range over a string (it decodes UTF-8)", "map": "range over a map (the order is not fixed)"}.get(xt[0], "range over a function"))
            self.block(body)
            return []
        seq, _ = self.top(x)

        def name(ident):
            if ident is None or unparen(ident)["k"] == "Ident" and unparen(ident)["Name"] == "_":
                return None
            if s["Tok"] == ":=":
                return T.Name(self.local(ident), "local", at=at)
            target, tt = self.target(ident)
            if not isinstance(target, T.Name):
                self.no("range with a target that is no local")
                return None
            return target
        k, v = name(key), name(value)
        if isinstance(xt, Must):
            self.no("a range over a number whose type has a condition")
        if xt[0] in ("int", "const"):
            return [T.For(k or T.Name(self.temp(), "local", at=at), T.Prim("range", (seq,), at=at), self.block(body), (), at=at)]
        if v is None:                            # the keys only: the length is read once, as Go does
            n = T.Prim("len", (seq,), at=at)
            return [T.For(k or T.Name(self.temp(), "local", at=at), T.Prim("range", (n,), at=at), self.block(body), (), at=at)]
        if xt[0] == "array" and "range array live" not in ACTIVE:
            seq = self.value(seq, xt)            # Go ranges over a copy of an array
        if xt[-1][0] == "array":
            self.no("range with a value over arrays in a slice")
        if k is None:
            return [T.For(v, seq, self.block(body), (), at=at)]
        return [T.For(T.Make("tuple", (k, v), at=at), T.Prim("enumerate", (seq,), at=at), self.block(body), (), at=at)]

    def switch(self, s):
        """A switch is a chain of ifs: the cases are tried in order, each case's values from left to right, and the
        first that matches runs alone. A `break` leaves the switch: the chain then runs inside a loop of one turn."""
        at = self.at(s)
        out = self.stmt(s["Init"])
        clauses = s["Body"]["List"]
        if any(find(clauses, lambda n: n.get("k") == "BranchStmt" and n["Tok"] == "fallthrough", stop=("FuncLit",))):
            self.no("fallthrough")
            return out
        tag = None
        if s["Tag"] is not None:
            e, tt = self.top(s["Tag"], whole=True)
            if tt is not BAD and tt[0] in ("ptr", "error", "struct", "nil"):
                self.no("a switch on a pointer, an error or a struct")
                tt = BAD
            if tt is BAD:
                tag = T.Const(None)
            elif isinstance(e, T.Const):
                tag = e
            else:
                tag = T.Name(self.temp(), "local", at=at)
                out += self.flush([T.Assign((tag,), e, at=at)])
        arms, default = [], None
        for c in clauses:
            body = self.block(c["Body"])
            if not c["List"]:
                default = body
                continue
            tests = []
            for v in c["List"]:
                if any(find(v, is_call)):
                    self.no(CALL_ORDER)
                    continue
                if tag is None:
                    tests.append(self.test(v))
                else:
                    e, et = self.operand(v)
                    if et is not BAD and et[0] == "nil":
                        self.no(NIL_SLICE)
                    again = T.Const(tag.v, at=at) if isinstance(tag, T.Const) else T.Name(tag.id, "local", at=at)
                    tests.append(T.Cmp(again, ("eq",), (e,), at=self.at(v)))
            arms.append((tests[0] if len(tests) == 1 else T.Logic("or_value", tuple(tests), at=self.at(c)), body))
        chain = default or ()
        for c, body in reversed(arms):
            chain = (T.If(c, body, chain, at=at),)
        if not self.jumps(clauses, "break", BREAKABLE):
            return out + list(chain)
        if self.jumps(clauses, "continue", LOOPS + ("FuncLit",)):
            self.no("a switch with both break and continue in its cases")
            return out
        return out + [T.While(T.Const(True, at=at), (*chain, T.Break(at=at)), (), at=at)]

    # ---- expressions: (node, type)
    def test(self, x):
        """A condition. A bool that is no comparison is asked for its truth, as the tree wants."""
        e, t = self.top(x)
        if isinstance(e, (T.Cmp, T.Logic)) or isinstance(e, T.Un) and e.op == "not" or isinstance(e, T.Const) and isinstance(e.v, bool):
            return e
        return T.Prim("truth", (e,), at=e.at)

    def leaf(self, x, scalar=True, copied=False):
        """A constant, nil, or a local variable (scalar: of an int, bool or string type, a pointer or an error: a
        value that no call can change, whatever it does to what a pointer points to)."""
        x = unparen(x)
        if x.get("v"):
            return True
        o = x.get("o") if x["k"] == "Ident" else None
        if o and o["k"] == "nil":
            return True
        if not o or o["k"] != "var" or o["where"] != "local":
            return False
        if o["id"] in self.boxed:                 # a callee that has its address can change it
            return False
        if copied and o["id"] in self.sliced:     # an array that is read as a whole, and a callee may hold a slice of it
            return False
        return not scalar or self.types.get(o["t"])[0] in ("int", "bool", "string", "ptr", "error")

    def one_call(self, parts):
        """Parts that run one after the other: at most one holds a call, that one is tame, and the others are
        constants and locals (of any type: what a local holds is the same before and after the call)."""
        calls = [p for p in parts if any(find(p, is_call))]
        return len(calls) <= 1 and all(self.stable(p, whole=True) for p in parts if not any(find(p, is_call))) \
            and all(self.tame(p) for p in calls)

    def stable(self, x, whole=False):
        """An expression that cannot fail and that no call can change: constants and the locals of `leaf` under
        operators that never panic. whole: it may also be a local of any type, read as it is."""
        x = unparen(x)
        if self.leaf(x, scalar=not whole, copied=True):
            return True
        if x["k"] == "BinaryExpr" and x["Op"] in ("+", "-", "*", "&", "|", "^", "&^", "==", "!=", "<", "<=", ">", ">="):
            return self.stable(x["X"]) and self.stable(x["Y"])
        if x["k"] == "UnaryExpr" and x["Op"] in ("-", "+", "^", "!"):
            return self.stable(x["X"])
        if x["k"] == "CallExpr" and unparen(x["Fun"]).get("mode") == "type" and len(x["Args"]) == 1 \
                and self.types.get(x.get("t"))[0] in ("int", "bool"):
            return self.stable(x["Args"][0])
        return False

    def tame(self, x):
        """An expression with one call in it, where no order of evaluation shows: whatever stands beside the call is a
        leaf (it cannot fail, and no callee can change it), so the call comes before every operator that could fail.
        The call's own arguments are free of calls."""
        x = unparen(x)
        if is_call(x):
            fun = unparen(x["Fun"])
            if not any(find(x["Args"], is_call)) and not any(find(fun, is_call)):
                return True
            # f(a, g(b)) and g(b).M(a): one call among the receiver and the arguments, the rest constants and locals.
            # Go runs calls in the order of the text, and nothing else here can fail or change
            recv = [fun["X"]] if fun["k"] == "SelectorExpr" and fun.get("sel") == "method" else []
            if any(find(fun, is_call)) and not recv:
                return False
            return self.one_call([*recv, *x["Args"]])
        if x["k"] == "UnaryExpr" and x["Op"] in ("-", "+", "^", "!"):
            return self.tame(x["X"])
        if x["k"] == "UnaryExpr" and x["Op"] == "&" and unparen(x["X"])["k"] == "CompositeLit":
            return self.tame(x["X"])
        if x["k"] == "CompositeLit" and self.types.get(x.get("t"))[0] == "struct":
            return self.one_call([e["Value"] if e["k"] == "KeyValueExpr" else e for e in x["Elts"]])
        if x["k"] == "CallExpr" and unparen(x["Fun"]).get("mode") == "builtin" and unparen(x["Fun"]).get("Name") in ("len", "cap") and len(x["Args"]) == 1:
            return self.tame(x["Args"][0])
        if x["k"] == "BinaryExpr":
            a, b = x["X"], x["Y"]
            ca, cb = any(find(a, is_call)), any(find(b, is_call))
            if x["Op"] in ("&&", "||"):          # Go fixes it: the left operand, then the right one if it is needed
                return (not ca or self.tame(a)) and (not cb or self.tame(b))
            if ca and cb:                        # two calls run in the order of the text, then the operator
                return self.tame(a) and self.tame(b)
            if ca:
                return self.stable(b) and self.tame(a)
            return self.stable(a) and self.tame(b)
        if x["k"] == "CallExpr" and unparen(x["Fun"]).get("mode") == "type" and len(x["Args"]) == 1:
            return self.tame(x["Args"][0])
        return False

    def top(self, x, whole=False):
        """An expression that stands directly in a statement: here a call may be lowered, if it is tame. whole: the
        expression is a whole right side, so it may be a `make`."""
        y = unparen(x)
        if whole and y["k"] == "CallExpr" and unparen(y["Fun"]).get("mode") == "builtin" and unparen(y["Fun"]).get("Name") == "make":
            return self.make(y)
        if any(find(x, is_call)):
            if not self.tame(x):
                self.no(CALL_ORDER)                # and go on, for the other reasons
            else:
                self.calls_ok = True
        try:
            return self.ex(x)
        finally:
            self.calls_ok = False

    def const(self, x, t):
        kind, v = x["v"]
        at = self.at(x)
        if kind == "i":
            return T.Const(int(v), at=at), t
        if kind == "b":
            return T.Const(bool(v), at=at), t
        if kind == "s":
            return T.Const(bytes.fromhex(v), at=at), t
        return self.no("floating point")

    def ex(self, x, part=False):
        """An expression, lowered: (node, type). part: it is an operand, so it need not meet its type's condition."""
        x = unparen(x)
        e, t = self.ex_(x)
        if not isinstance(t, Must):
            return e, t
        fun = unparen(x["Fun"]) if x["k"] == "CallExpr" else {}
        if fun.get("mode") == "type":                # T(e): always checked, unless e has the type already
            arg = self.types.get(x["Args"][0].get("t"))
            return (e if isinstance(arg, Must) and arg.name == t.name and x["Args"][0].get("v") is None else self.made(t, e, x)), t
        makes = x.get("v") is not None or x["k"] in ("BinaryExpr", "UnaryExpr")
        if makes:
            return (e if part else self.made(t, e, x)), t
        if isinstance(e, T.Name) and x["k"] == "Ident" and x["o"]["id"] in self.fixed_params or isinstance(e, (refine.Meets, refine.Known)):
            return e, t                              # a parameter that keeps its value: Function.given says it once
        return refine.Known(e, t.name, t.conds, at=self.at(x)), t

    def ex_(self, x):
        k, at = x["k"], self.at(x)
        if k == "FuncLit":
            return self.no("function literal")
        t = self.type(x)
        if t is BAD:
            if k in ("BinaryExpr", "UnaryExpr", "CallExpr", "IndexExpr", "SliceExpr", "CompositeLit", "SelectorExpr", "StarExpr", "TypeAssertExpr"):
                self.inside(x)
            return T.Const(None), BAD
        inexact = "constants not exact" in ACTIVE and k == "BinaryExpr" and (t[0] == "int" or t == ("const", "int")) \
            and x["Op"] not in ("<<", ">>")
        if inexact and t[0] == "const":
            t = ("int", 64, True)                # the fault: an untyped constant worked out as an int64 at run time
        if x.get("v") is not None and not inexact:
            return self.const(x, t)
        if k == "Ident":
            o = x.get("o")
            if o is not None and o["k"] == "nil":
                return T.Const(None, at=at), NIL
            if o is None or o["k"] != "var":
                return self.no("function value" if o and o["k"] == "func" else f"a name that is no variable or constant")
            if o["where"] != "local":
                return self.no("package-level variable")
            if o["id"] in self.boxed and t[0] != "struct":
                return self.cell(T.Name(self.local(x), "local", at=at), t, at), t
            return T.Name(self.local(x), "local", at=at), t
        if k == "BinaryExpr":
            op = x["Op"]
            a, ta = self.operand(x["X"])
            b, tb = self.operand(x["Y"])
            if ta is BAD or tb is BAD:
                return T.Const(None), BAD
            if op in ("&&", "||"):
                as_test = lambda e: e if isinstance(e, (T.Cmp, T.Logic, T.Const)) or isinstance(e, T.Un) and e.op == "not" else T.Prim("truth", (e,), at=e.at)
                return T.Logic("and_value" if op == "&&" else "or_value", (as_test(a), as_test(b)), at=at), BOOL
            if op in ("==", "!=") and (ta[0] in REFS or tb[0] in REFS):
                if {ta[0], tb[0]} not in ({"ptr"}, {"ptr", "nil"}, {"error", "nil"}):
                    return self.no("== on two interface values")       # it compares what they hold, and can panic
                return T.Cmp(a, ("same" if op == "==" else "notsame",), (b,), at=at), BOOL
            if op in COMPARE and "nil" in (ta[0], tb[0]):
                return self.no(NIL_SLICE)
            if op in COMPARE:
                ok = ("int", "const", "string", "bool") if op in ("==", "!=") else ("int", "const", "string")
                if ta[0] == "array" and tb[0] == "array" and op in ("==", "!=") and ta[2][0] in ("int", "bool", "string"):
                    return T.Cmp(a, (COMPARE[op],), (b,), at=at), BOOL
                if ta[0] not in ok or tb[0] not in ok:
                    return self.no(f"{op} on values that are no integers, bools or strings")
                return T.Cmp(a, (COMPARE[op],), (b,), at=at), BOOL
            if t[0] == "string" and op == "+":
                return T.Op("add", a, b, at=at), t
            if t[0] != "int":
                return self.no(f"operator {op} on a value that is no integer")
            return self.binary(op, a, t if op in ("<<", ">>") else ta if ta[0] == "int" else t, b, tb, x), t
        if k == "UnaryExpr":
            op = x["Op"]
            if op == "<-":
                return self.no("channels")
            if op == "&":
                y = unparen(x["X"])
                if y["k"] == "CompositeLit":
                    e, te = self.literal(y, self.type(y))
                    if te is BAD:
                        return T.Const(None), BAD
                    return T.Ref(e if te[0] == "struct" else self.box(e, te, at), at=at), t
                ref = self.address(y, at)
                return (ref, t) if ref is not None else (T.Const(None), BAD)
            e, te = self.operand(x["X"])
            if te is BAD:
                return T.Const(None), BAD
            if op == "!":
                e = e if isinstance(e, (T.Cmp, T.Logic, T.Const)) or isinstance(e, T.Un) and e.op == "not" else T.Prim("truth", (e,), at=e.at)
                return T.Un("not", e, at=at), BOOL
            if t[0] != "int":
                return self.no(f"unary {op} on a value that is no integer")
            if op == "+":
                return e, t
            if op == "^":
                return (T.Un("inv", e, at=at) if t[2] else self.wrap(t, T.Un("inv", e, at=at), x)), t
            return self.wrap(t, T.Un("neg", e, at=at), x), t
        if k == "IndexExpr":
            if x["X"].get("inst") or unparen(x["X"]).get("mode") == "type":
                return self.no("generics")
            seq, st = self.ex(x["X"])
            i, it = self.ex(x["Index"])
            if st is BAD or it is BAD:
                return T.Const(None), BAD
            if st[0] == "map":
                zero = self.zero(st[2], x) if "map read fails" not in ACTIVE else None
                return (T.Method(seq, "get", (i, zero), at=at) if zero is not None else T.Item(seq, i, at=at)), t
            if st[0] not in ("slice", "array", "string") and st != ("const", "string"):
                return self.no("an index into a value that is no slice, array, string or map")
            return T.Item(seq, i, at=at), t
        if k == "SliceExpr":
            seq, st = self.ex(x["X"])
            parts, fine = [], st is not BAD
            for p in (x["Low"], x["High"], x["Max"]):
                e, et = self.ex(p) if p is not None else (None, None)
                parts.append(e)
                fine = fine and et is not BAD
            if not fine:
                return T.Const(None), BAD
            if st[0] not in ("slice", "array", "string") and st != ("const", "string"):
                return self.no("a slice of a value that is no slice, array or string")
            return Reslice(seq, *parts, at=at), t
        if k == "CallExpr":
            return self.call(x, t)
        if k == "CompositeLit":
            return self.literal(x, t)
        if k == "SelectorExpr":
            if x.get("sel") != "field":
                return self.no("package-level variable" if x.get("sel") is None else "function value")
            if x.get("depth", 1) != 1:
                return self.no(PROMOTED)
            base, bt = self.ex(x["X"])
            if bt is not BAD and bt[0] == "ptr":
                base, bt = self.deref(base, bt, x)
            if bt is BAD:
                return T.Const(None), BAD
            if bt[0] != "struct":
                return self.no("a field of a value that is no struct of the subset")
            return self.field(base, bt, x["Sel"]["Name"], t, at), t
        if k == "StarExpr":
            e, te = self.ex(x["X"])
            if te is BAD:
                return T.Const(None), BAD
            if te[0] != "ptr":
                return self.no("* of a value that is no pointer")
            return self.deref(e, te, x)
        return self.no({"TypeAssertExpr": "type assertion", "KeyValueExpr": "composite literal with keys"}.get(k, f"expression {k}"))

    def inside(self, x):
        """x has a type outside the subset. Its parts are still read, so that their own reasons are found."""
        for key in ("X", "Y", "Index", "Low", "High", "Max", "Fun"):
            if isinstance(x.get(key), dict) and x[key].get("mode") != "type" and x[key]["k"] not in ("Ident", "SelectorExpr"):
                self.ex(x[key])
        if x["k"] == "CallExpr":
            fun = unparen(x["Fun"])
            if fun.get("mode") not in ("type", "builtin"):
                self.callee(x)
            for a in x["Args"]:
                self.ex(a)

    def binary(self, op, a, t, b, tb, x):
        """An arithmetic operator on lowered integer operands, at the width of t."""
        at = self.at(x)
        if op == "&^":
            return T.Op("bitand", a, T.Un("inv", b, at=at), at=at)
        name = ARITH[op]
        if name in ("shl", "ashr"):
            if "shift masked" in ACTIVE:
                b = T.Op("bitand", b, T.Const(t[1] - 1, at=at), at=at)
            e = T.Op(name, a, b, at=at)
            return self.wrap(t, e, x) if name == "shl" else e
        if "floor for trunc" in ACTIVE and name in ("truncdiv", "truncmod"):
            name = name.replace("trunc", "floor")
        e = T.Op(name, a, b, at=at)
        return self.wrap(t, e, x) if name in WRAPS or name == "floordiv" else e

    def callee(self, x):
        """The function or method that a call names, as go/types resolved it: (the unit's name, the receiver's
        expression or None, its signature in the type table, what kind of call it is); else None, and the reason.
        A method of a concrete type is one unit; a method of an interface is none."""
        fun = unparen(x["Fun"])
        if fun["k"] in ("IndexExpr", "IndexListExpr") or fun.get("inst"):
            self.no("generics")
            return None
        o = fun.get("o") if fun["k"] == "Ident" else None
        recv = None
        if fun["k"] == "SelectorExpr":
            o = fun["Sel"].get("o") or {}
            if fun.get("sel") == "methodexpr":
                self.no("call of a method expression")
                return None
            if fun.get("sel") == "method" and o.get("k") == "func":
                sig = self.types.table[o["t"]]
                rt = self.types.get(sig.get("recv"))
                if rt[0] == "error" or self.types.table[sig["recv"]]["k"] == "iface" or rt[0] == "bad" and "interface" in rt[1]:
                    self.no("call of a method of an interface")
                    return None
                if "method call unresolved" in ACTIVE:
                    self.no("call of a method")
                    return None
                if fun.get("depth", 1) != 1:
                    self.no(PROMOTED)
                    return None
                recv = fun["X"]
            elif fun.get("sel") is not None or o.get("k") != "func":
                self.no("call of a function value")
                return None
        elif fun["k"] == "FuncLit":
            self.no("function literal")
            return None
        if o is None or o["k"] != "func":
            self.no("call of a function value")
            return None
        if o["generic"]:
            self.no("generics")
            return None
        if o["variadic"]:
            self.no("call of a variadic function")
            return None
        sig = self.types.table[o["t"]]
        if recv is not None:                     # "(*bytes.Buffer).Len": the unit is the method of the named type
            owner, method = o["full"][1:].split(").", 1)
            owner = owner.lstrip("*")
            if "method of another type" in ACTIVE:
                owner = WRONG_OWNER.get(owner.rsplit(".", 1)[-1], owner)
            name = f"{self.pkg}.{owner.rsplit('.', 1)[-1]}.{method}" if o["same"] else f"{owner}.{method}"
            return name, recv, sig, "a method"
        if not o["same"]:
            return o["full"], None, sig, "a function of another package"
        return f"{self.pkg}.{fun['Name']}", None, sig, "a function of the package"

    def receiver(self, recv, sig):
        """The first argument of a method call x.M(): x itself or its address or what it points to, as the method's
        receiver says. Go takes the address of a variable for a pointer receiver, and copies for a value receiver;
        a nil pointer panics only where it is followed."""
        at = self.at(recv)
        mt = self.types.get(sig["recv"])
        r, rt = self.ex(recv)
        if rt is BAD or self.known(mt) is BAD:
            return r
        if mt[0] == "ptr" and "pointer receiver by value" not in ACTIVE:
            if rt[0] == "ptr":
                return r
            ref = self.address(recv, at)
            return ref if ref is not None else r
        if rt[0] == "ptr":
            r, rt = self.deref(r, rt, recv)
            if rt is BAD:
                return r
        return self.value(r, rt)

    def call(self, x, t):
        at, fun = self.at(x), unparen(x["Fun"])
        args = x["Args"]
        if fun.get("mode") == "type":
            e, et = self.ex(args[0])
            if et is BAD:
                return T.Const(None), BAD
            if t[0] == "int" and et[0] in ("int", "const"):
                if et[0] == "const" or fits(et, t) or "conversion without wrap" in ACTIVE:
                    return e, t
                return self.wrap(t, e, x), t
            if t == et or t[0] == et[0] and t[0] in ("bool", "string"):
                return e, t
            if t == ("slice", ("int", 8, False)) and et[0] == "string":
                return T.Prim("copy", (e,), "list", at=at), t
            if t[0] == "string":
                return self.no("conversion to a string")
            if t[0] == "ptr" and getattr(t[1], "name", None) != getattr(et[1], "name", None):
                return self.no("a pointer made to point to a type with a condition, or away from one")
            if t[0] == et[0] and t[1:] == et[1:]:
                return e, t
            return self.no("conversion between types that are no integers")
        if fun.get("mode") == "builtin":
            if fun["k"] != "Ident":              # unsafe.Sizeof and its kin
                return self.no("unsafe")
            name = fun["Name"]
            if x.get("Ellipsis") and name != "append":
                return self.no(f"builtin {name}")
            got = [self.ex(a) for a in args] if name in ("len", "cap", "append", "min", "max") else []
            if any(gt is BAD for _, gt in got):
                return T.Const(None), BAD
            if name == "len" and got[0][1][0] in ("slice", "array", "string", "map"):
                return T.Prim("len", (got[0][0],), at=at), t
            if name == "cap" and got[0][1][0] in ("slice", "array"):
                return T.Prim("cap" if got[0][1][0] == "slice" else "len", (got[0][0],), at=at), t
            if name == "append":
                if not self.calls_ok:
                    return self.no(CALL_ORDER)
                st = got[0][1]
                items = [self.value(e, st[1], et) for e, et in got[1:]]
                if x.get("Ellipsis"):
                    items[-1] = T.Star(got[-1][0], at=at)
                return T.Prim("append", (got[0][0], *items), at=at), t
            if name in ("min", "max") and t[0] == "int":
                e = got[0][0]
                for more, _ in got[1:]:
                    e = T.Prim(name, (e, more), at=at)
                return e, t
            if name == "new":
                elem = self.known(t[1])
                if elem is BAD:
                    return T.Const(None), BAD
                if elem[0] == "array":
                    return self.no("a pointer to an array")
                zero = self.zero(elem, x)
                return T.Ref(zero if elem[0] == "struct" else self.box(zero, elem, at), at=at), t
            if name == "make":
                return self.no("make inside a larger expression")
            return self.no({"recover": "recover", "panic": "panic inside an expression"}.get(name, f"builtin {name}"))
        got = self.callee(x)
        name, recv, sig, what = got or (None, None, None, None)
        if any(find(args, is_call)) and not self.tame(x):
            self.no(CALL_ORDER)
        reads = [self.receiver(recv, sig)] if recv is not None else []
        wants = [self.types.get(i) for i in sig["params"]] if sig is not None and len(sig["params"]) == len(args) else [None] * len(args)
        for a, want in zip(args, wants):
            e, et = self.ex(a)
            if want is None or want[0] == "bad":
                want = et
            reads.append(self.value(e, want, et) if et is not BAD else e)
        if name is None:
            return T.Const(None), BAD
        if not self.calls_ok:
            return self.no(CALL_ORDER)
        if t[0] == "tuple" and any(i[0] == "bad" for i in t[1]):
            for i in t[1]:
                if i[0] == "bad":
                    self.why[i[1]] += 1
            return T.Const(None), BAD
        claim = (ty_of(t), ()) if t[0] != "tuple" or t[1] else None
        short = name.removeprefix(f"{self.pkg}.") if what == "a function of the package" else name
        return T.Call(name, tuple(reads), f"call of {what}", f"the result of {short}()", claim=claim, at=at), t

    def make(self, x):
        """make([]T, n), make([]T, n, c), make(map[K]V): a whole right side. A length that is negative or above the
        capacity panics; the test stands before the statement."""
        at, args = self.at(x), x["Args"]
        t = self.type(x)
        if t is BAD:
            return T.Const(None), BAD
        if t[0] == "map":
            if len(args) > 1:
                return self.no("make of a map with a size")
            return T.Make("map", (), at=at), t
        if t[0] != "slice":
            return self.no("channels")
        if t[1][0] == "array":
            return self.no("make of a slice of arrays")
        if any(find(args[1:], is_call)):
            return self.no(CALL_ORDER)
        sizes = []
        for a in args[1:]:
            e, et = self.ex(a)
            if et is BAD:
                return T.Const(None), BAD
            if not isinstance(e, T.Const):
                n = T.Name(self.temp(), "local", at=at)
                self.pre.append(T.Assign((n,), e, at=at))
                e = n
            sizes.append(e)
        n, c = sizes[0], sizes[-1]
        bad = [T.Cmp(n, ("lt",), (T.Const(0, at=at),), at=at)]
        if len(sizes) == 2:
            bad.append(T.Cmp(n, ("gt",), (c,), at=at))
        known = [b for b in bad if isinstance(b.first, T.Const) and isinstance(b.rest[0], T.Const)]
        if len(known) < len(bad):                # a constant size is checked by Go's compiler
            test = bad[0] if len(bad) == 1 else T.Logic("or_value", tuple(bad), at=at)
            self.pre.append(T.If(test, (T.Raise((T.Const("size", at=at),), at=at),), (), at=at))
        zero = self.zero(t[1], x)
        if isinstance(zero, refine.Meets) and isinstance(c, T.Const) and c.v == 0:
            return T.Make("list", (), at=at), t      # no item is made, so none has to meet the type's condition
        made = T.Op("mul", T.Make("list", (zero,), at=at), c, at=at)
        if len(sizes) == 2:
            made = Reslice(made, None, n, None, at=at)
        return made, t

    def literal(self, x, t):
        at, elts = self.at(x), x["Elts"]
        if t[0] == "map":
            items = []
            for e in elts:
                if e["k"] != "KeyValueExpr":
                    return self.no("composite literal of a map without keys")
                key, kt = self.ex(e["Key"])
                v, vt = self.ex(e["Value"])
                if kt is BAD or vt is BAD:
                    return T.Const(None), BAD
                items += [key, self.value(v, t[2])]
            return T.Make("map", tuple(items), at=at), t
        if t[0] == "struct":
            fields = self.leaves(t)
            names = [n for n, _ in fields]
            given, order = {}, []
            for k, e in enumerate(elts):
                keyed = e["k"] == "KeyValueExpr"
                n = e["Key"]["Name"] if keyed else self.types.structs[t[1]][k]["n"]
                v, vt = self.ex(e["Value"] if keyed else e)
                if vt is BAD or n not in names:
                    return T.Const(None), BAD
                given[n] = self.value(v, fields[names.index(n)][1], vt)
                order.append(names.index(n))
            if order != sorted(order) and any(failures(v) for v in given.values()):
                return self.no("a composite literal whose keys are not in the order of the fields, with a part that can fail")
            items = tuple(given[n] if n in given else self.zero(ft, x) for n, ft in fields)
            return T.Record(t[1], tuple((f"{t[1]}.{n}", cls_of(ft)) for n, ft in fields), items, at=at), t
        if t[0] not in ("slice", "array"):
            return self.no("a composite literal of a type outside the subset")
        items = []
        for e in elts:
            if e["k"] == "KeyValueExpr":
                return self.no("composite literal with keys")
            v, vt = self.ex(e)
            if vt is BAD:
                return T.Const(None), BAD
            items.append(self.value(v, t[-1], vt))
        if t[0] == "array":
            items += [self.zero(t[2], x) for _ in range(t[1] - len(items))]
        return T.Make("list", tuple(items), at=at), t


CRASH = "THE LOWERING CRASHED"


def functions(dump, crashes=False):
    """[(qualified name, the dumped record, checking tree or None, reasons)] of one dumped package. A tree, or the
    reasons why the function is outside the subset: never both. With `crashes`, an exception in the lowering of one
    function is its one reason, starting with CRASH, so that a run over real code can count them."""
    types = Types(dump["types"], dump["header"])
    out = []
    for fn in dump["funcs"]:
        low = Lowering(types, dump["path"])
        try:
            f = low.function(fn)
        except Exception as e:                   # a fault of the lowering itself: never a tree, and never hidden
            if not crashes:
                raise
            f, low.why = None, {f"{CRASH}: {type(e).__name__}: {e}": 1}
        name = f.name if f is not None else f"{dump['path']}.{fn['name']}"
        out.append((name, fn, f, dict(low.why)))
    return out

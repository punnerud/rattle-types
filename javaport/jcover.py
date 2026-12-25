"""Java (the attributed javac tree of jvm/AttrDump.java) to the checking tree, for Rattle types (cli/app/jtypes.py).

jlower.py lowers for porting: what it cannot say is an `Unknown`, and it claims nothing about null, casts or array
stores. Here a method is lowered to PROVE that no exception can come out of it, so this is a lowering of its own with the
opposite default: only what is named below is read, and everything else is a message at its place (`Lowering.no`).

What a value is. javac gives the type of every expression, so no kind is ever guessed:

    byte short char int long   a number with the range of its type; arithmetic is followed by Wrap
    boolean, float, double     a boolean; a value that is never a number (a float compared as one would give false facts)
    any reference              a `ref`, null or not; a place where Java would follow it is a NonNil obligation
    an array, a String         a ref, and beside it in a name of its own (`x#`) a tuple of as many items: the length
                               of a Java array or String never changes, so no call and no store loses it
    a record with a condition  a ref, and beside it the number that it holds (`x#`), read as refine.Known

Nothing that is in a field or in an array is followed: every read is a new value of its type. So there is no question of
aliases or other threads, and a field that was tested has to be copied to a local first.

Everything is one expression in Java's order of evaluation. `seq(a, b, value)` (item 2 of the tuple (a, b, value))
runs a and b and gives value.
"""
from dataclasses import dataclass, field

from shared import refine
from shared import tree as T

from .jlower import ARITH, COMPARE, COMPOUND, LOOPS, WRAPS, fits, span
from .rules import INT_BITS, SIGNED
from . import resolve as R

INTS = frozenset(INT_BITS)
FLOATS = frozenset({"float", "double"})
STRING = "java.lang.String"
MAX_LENGTH = 2**31 - 1
STEPS = ("PREFIX_INCREMENT", "PREFIX_DECREMENT", "POSTFIX_INCREMENT", "POSTFIX_DECREMENT")
CLASSES = ("CLASS", "INTERFACE", "ENUM", "RECORD", "ANNOTATION_TYPE")
# Superclass constructors that do nothing
ROOTS = ("java.lang.Object", "java.lang.Record", "java.lang.Enum")

# Methods of the JDK that throw nothing for any argument of their (primitive) types. Trusted, not proved. A method that
# throws for some argument (Math.addExact, Integer.parseInt, String.substring) or takes a reference that it follows is
# not here. abs, min, max, floorDiv and floorMod of Math are read as operators (Lowering.math).
PRIMITIVE_STATICS = {f"java.lang.{c}.{n}" for c, names in {
    "Math": "signum sqrt cbrt pow exp log log10 floor ceil round rint sin cos tan atan atan2 hypot",
    "Integer": "compare compareUnsigned signum bitCount reverse reverseBytes highestOneBit lowestOneBit numberOfLeadingZeros "
               "numberOfTrailingZeros rotateLeft rotateRight min max sum toString hashCode toUnsignedLong",
    "Long": "compare compareUnsigned signum bitCount reverse reverseBytes highestOneBit lowestOneBit numberOfLeadingZeros "
            "numberOfTrailingZeros rotateLeft rotateRight min max sum toString hashCode",
    "Boolean": "compare toString hashCode logicalAnd logicalOr logicalXor",
    "Double": "compare isNaN isInfinite isFinite doubleToLongBits doubleToRawLongBits longBitsToDouble toString hashCode min max sum",
    "Float": "compare isNaN isInfinite isFinite floatToIntBits floatToRawIntBits intBitsToFloat toString hashCode min max sum",
    "Character": "isDigit isLetter isLetterOrDigit isWhitespace isUpperCase isLowerCase toUpperCase toLowerCase compare "
                 "toString hashCode",
    }.items() for n in names.split()}


@dataclass
class Must:
    """A record with a condition on its one component."""
    name: str            # as a person reads it
    conds: tuple         # as refine.Meets.conds
    component: str       # the component's name
    type: str            # byte, short, char, int or long


@dataclass
class Class:
    node: dict
    name: str            # the binary name: p.Outer$Inner
    file: str
    final: bool
    record: bool
    generic: bool
    supers: tuple        # the binary names that its extends and implements clauses name, and its superclass
    plain: bool          # no extends or implements clause, and nothing here extends it: only it calls its methods
    components: tuple = ()
    clinit: str = ""     # the unit of its static initializer, or ""


@dataclass
class Method:
    node: dict
    cls: Class
    unit: str
    nonnull: bool        # parameters of a type with a condition are not null: every call is seen (see nonnull_params)
    nullable: bool       # it writes `return null`: a caller has to test what it gives


@dataclass
class World:
    classes: dict = field(default_factory=dict)      # binary name -> Class
    must: dict = field(default_factory=dict)         # binary name -> Must
    methods: dict = field(default_factory=dict)      # unit -> Method
    clinits: dict = field(default_factory=dict)      # unit -> Class


def pretty(owner):
    return owner.replace("$", ".")


def unit_name(owner, name, sig):
    return f"{pretty(owner)}.{name}{sig}"


def walk(x):
    """Every node of a dumped tree, in the order of the text where the dumper keeps it."""
    todo = [x]
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            yield x
            todo += reversed([v for k, v in x.items() if k not in ("sym", "cls", "call")])
        elif isinstance(x, list):
            todo += reversed(x)


def place(x):
    p = x.get("@") if isinstance(x, dict) else None
    return (p[0], p[1]) if p else (0, 0)


def gives_null(method):
    """Does the method write `return null`, also as an arm of ?: or of a switch? Then what it returns may be null."""
    def null(e):
        k = e["k"] if e else None
        if k == "PARENTHESIZED":
            return null(e["expression"])
        if k == "CONDITIONAL_EXPRESSION":
            return null(e["trueExpression"]) or null(e["falseExpression"])
        if k == "SWITCH_EXPRESSION":
            return any(c["caseKind"] == "RULE" and c.get("body") and c["body"]["k"] != "BLOCK" and null(c["body"])
                       or any(y.get("k") == "YIELD" and null(y["value"]) for y in walk(c)) for c in e["cases"])
        return k == "NULL_LITERAL"

    def go(x):
        if isinstance(x, dict):
            if x.get("k") in ("LAMBDA_EXPRESSION", "NEW_CLASS", *CLASSES):
                return False
            if x.get("k") == "RETURN":
                return null(x["expression"])
            return any(go(v) for k, v in x.items() if k not in ("sym", "cls", "call"))
        return isinstance(x, list) and any(go(v) for v in x)
    return go(method.get("body"))


def params_of(sym):
    """The erased parameter types of a method symbol, as javac names them."""
    inner = sym["sig"][1:-1]
    return inner.split(",") if inner else []


def is_int(x):
    return isinstance(x, T.Const) and type(x.v) is int


def as_statements(node, at):
    """The statements that do what an expression does whose value nobody reads. A loop's invariants are found far
    better for `lo = m + 1` than for a value that goes through a name of the lowering's own."""
    items = [node]
    if isinstance(node, T.Item) and isinstance(node.seq, T.Make) and isinstance(node.i, T.Const) \
            and node.i.v == len(node.seq.items) - 1:
        items = node.seq.items
    out = []
    for x in items:
        if isinstance(x, T.Walrus):
            last = out[-1] if out else None
            if isinstance(x.e, T.Name) and x.e.id.startswith("~") and isinstance(last, T.Assign) \
                    and isinstance(last.targets[0], T.Name) and last.targets[0].id == x.e.id:
                out[-1] = T.Assign((T.Name(x.name, "local", at=x.at),), last.e, at=at)       # ~n is read nowhere else
            else:
                out.append(T.Assign((T.Name(x.name, "local", at=x.at),), x.e, at=at))
        elif not isinstance(x, (T.Name, T.Const)):
            out += [T.Do(x, at=at)] if x is node else as_statements(x, at)
    return out


def seq(at, *items):
    """Run all of the items in order; the value is the last one's."""
    if len(items) == 1:
        return items[0]
    return T.Item(T.Make("tuple", items, at=at), T.Const(len(items) - 1, at=at), at=at)


class Lowering:
    """One unit. what: a short name of it for messages. `inside` collects what is not read, `calls` what it names."""

    def __init__(self, world, cls, unit):
        self.w, self.c, self.unit = world, cls, unit
        self.inside, self.calls = [], {}
        self.env, self.count, self.temps = {}, {}, 0        # source name of a local -> (tree name, type)
        self.ret, self.must_return = None, False

    # ---- what is said and what is called
    def no(self, x, why):
        line, col = place(x) if isinstance(x, dict) else x
        self.inside.append((line, col, why))

    def calls_(self, fn, how=""):
        self.calls.setdefault(fn, how)

    def initializes(self, owner):
        """Running code of this class, or making one, runs its static initializer and those of its supertypes first."""
        todo, seen = [owner], set()
        while todo:
            c = self.w.classes.get(todo.pop())
            if c is None or c.name in seen:
                continue
            seen.add(c.name)
            if c.clinit and c.clinit != self.unit:
                self.calls_(c.clinit)
            todo += c.supers

    # ---- types
    def cat(self, t):
        if t in INTS:
            return "int"
        if t == "boolean":
            return "bool"
        if t in FLOATS:
            return "float"
        if t is None or t == "?":
            return None
        if t in ("void", "null"):
            return t
        if t == STRING or t.endswith("[]"):
            return "seq"
        return "must" if t in self.w.must else "ref"

    def final_type(self, t):
        """Can a value of this static type only be of this class? Then a store into an array of it cannot fail."""
        while t.endswith("[]"):
            t = t[:-2]
        if t in INT_BITS or t in FLOATS or t == "boolean" or t == STRING or t in R.BOXED:
            return True
        c = self.w.classes.get(t)
        return c is not None and (c.final or c.record)

    def temp(self):
        """A name of the lowering's own. It sorts after every name of the source: the checker looks for the facts of a
        loop among the first few names."""
        self.temps += 1
        return f"~{self.temps}"

    def name(self, n, at):
        return T.Name(n, "local", at=at)

    def set(self, n, e, at):
        return T.Walrus(n, e, at=at)

    # ---- values: (node, the name of the value beside it or None)
    def opaque(self, t, at, fresh=False):
        """Any value of the type t. fresh: a reference that is not null, and no other one."""
        c = self.cat(t)
        if c == "int":
            return T.Apply(T.Sig("int", value=span(t)), (), "a value", at=at), None
        if c == "bool":
            return T.Apply(T.Sig("bool"), (), "a value", at=at), None
        if c == "float":
            return T.Apply(T.Sig("float"), (), "a number", at=at), None
        if c in ("void", "null", None):
            return T.Const(None, at=at), None
        ref = T.Record(pretty(t), (), (), at=at) if fresh else T.Apply(T.Sig("ref"), (), "a reference", at=at)
        if c == "ref":
            return ref, None
        beside = self.temp() + "#"
        of = T.Apply(T.Sig("tuple", length=(0, MAX_LENGTH)), (), "the items", at=at) if c == "seq" else \
            T.Apply(T.Sig("int", value=span(self.w.must[t].type)), (), "a value", at=at)
        return seq(at, self.set(beside, of, at), ref), beside

    def sequence(self, length, t, at, *before):
        """A new array or String of this length (a node that gives a number that is 0 or more). The checker is told the
        length (Known), since a tuple made by repeating one would fork into a path that no run takes."""
        beside = self.temp() + "#"
        of = T.Apply(T.Sig("tuple", length=(0, MAX_LENGTH)), (), "the items", at=at)
        gap = T.Op("sub", T.Prim("len", (self.name(beside, at),), at=at), length, at=at)
        same = refine.Known(gap, "the length of a new array", (("eq", 0),), at=at)
        return seq(at, *before, self.set(beside, of, at), same, T.Record(pretty(t), (), (), at=at)), beside

    def hold(self, v, at, after=None):
        """(the items that bind v to a new name now, the same value read from the names). after: the syntax that runs
        between now and the use; a local that it does not assign is read where it is used, and needs no new name."""
        node, beside = v
        if after is not None and (isinstance(node, T.Const) or isinstance(node, T.Name) and node.id.split("·")[0] not in assigned(after)):
            return [], v
        n = self.temp()
        items = [self.set(n, node, at)]
        if beside is not None:
            items.append(self.set(n + "#", self.name(beside, at), at))
        return items, (self.name(n, at), n + "#" if beside is not None else None)

    def convert(self, v, src, dst, at):
        """The value v of type src, stored or passed as a dst."""
        node, beside = v
        a, b = self.cat(src), self.cat(dst)
        if b is None or a is None:
            self.no(at, "javac gave no type here")
            return v
        if b == "void":
            return v
        if a in ("int", "bool", "float"):
            if b == a:
                if a == "int" and src != dst and not fits(src, dst):
                    return self.wrap(dst, node, at), None
                return node, None
            if b in ("int", "float") and a in ("int", "float"):
                return seq(at, node, self.opaque(dst, at)[0]), None
            return seq(at, node, T.Record("Box", (), (), at=at)), None        # boxing: a new object, never null
        if b in ("int", "bool", "float"):
            if src not in R.BOXED:
                self.no(at, f"a {pretty(src)} used as a {dst}")
            return seq(at, T.NonNil(node, at=at), self.opaque(dst, at)[0]), None
        if b in ("seq", "must"):
            if a == b and beside is not None:
                return v
            fresh = self.opaque(dst, at)[1]
            of = T.Apply(T.Sig("tuple", length=(0, MAX_LENGTH)), (), "the items", at=at) if b == "seq" else \
                T.Apply(T.Sig("int", value=span(self.w.must[dst].type)), (), "a value", at=at)
            out = self.temp()
            return seq(at, self.set(out, node, at), self.set(fresh, of, at), self.name(out, at)), fresh
        return node, None

    def val(self, x, dst=None):
        """The expression x, as a value of type dst (default: its own)."""
        src = x.get("ty")
        v = self.ex(x)
        return v if dst is None else self.convert(v, src, dst, place(x))

    def node(self, x, dst=None):
        return self.val(x, dst)[0]

    def wrap(self, t, e, at):
        return T.Wrap(INT_BITS[t], SIGNED[t], e, at=at)

    def test(self, x):
        if x.get("ty") != "boolean":
            e = self.node(x, "boolean")
        else:
            e = self.node(x)
        if isinstance(e, (T.Cmp, T.Logic)) or isinstance(e, T.Un) and e.op == "not":
            return e
        return T.Prim("truth", (e,), at=e.at)

    # ---- expressions
    def ex(self, x):
        k, at, t = x["k"], place(x), x.get("ty")
        if k == "PARENTHESIZED":
            return self.ex(x["expression"])
        if k in ("INT_LITERAL", "LONG_LITERAL", "CHAR_LITERAL"):
            return T.Const(int(x["value"]["v"]), at=at), None
        if k == "BOOLEAN_LITERAL":
            v = x["value"]
            return T.Const(v if isinstance(v, bool) else v["v"] == "true", at=at), None
        if k == "NULL_LITERAL":
            return T.Const(None, at=at), None
        if k == "STRING_LITERAL":
            return self.sequence(T.Const(len(x["value"]["v"].encode("utf-16-le", "surrogatepass")) // 2, at=at), STRING, at)
        if k in ("FLOAT_LITERAL", "DOUBLE_LITERAL"):
            return self.opaque(t, at)
        if k == "IDENTIFIER":
            return self.ident(x)
        if k == "MEMBER_SELECT":
            return self.member(x)
        if k in ARITH:
            return self.binary(x)
        if k in COMPARE:
            return self.compare(x)
        if k in ("CONDITIONAL_AND", "CONDITIONAL_OR"):
            a, b = self.test(x["leftOperand"]), self.test(x["rightOperand"])
            return T.Logic("and_value" if k == "CONDITIONAL_AND" else "or_value", (a, b), at=at), None
        if k == "LOGICAL_COMPLEMENT":
            return T.Un("not", self.test(x["expression"]), at=at), None
        if k in ("UNARY_MINUS", "UNARY_PLUS", "BITWISE_COMPLEMENT"):
            e = self.node(x["expression"], t)
            if t in FLOATS:
                return seq(at, e, self.opaque(t, at)[0]), None
            if k == "UNARY_PLUS":
                return e, None
            return (T.Un("inv", e, at=at) if k == "BITWISE_COMPLEMENT" else self.wrap(t, T.Un("neg", e, at=at), at)), None
        if k in STEPS or k in COMPOUND or k == "ASSIGNMENT":
            return self.assign(x)
        if k == "CONDITIONAL_EXPRESSION":
            return self.choose(self.test(x["condition"]), x["trueExpression"], x["falseExpression"], t, at)
        if k == "TYPE_CAST":
            return self.cast(x)
        if k == "ARRAY_ACCESS":
            items, element = self.element(x)
            v, beside = self.opaque(element, at)
            return seq(at, *items, v), beside
        if k == "METHOD_INVOCATION":
            return self.call(x)
        if k == "NEW_CLASS":
            return self.new_object(x)
        if k == "NEW_ARRAY":
            return self.new_array(x, t)
        if k == "INSTANCE_OF":
            if x.get("pattern") is not None:
                self.no(x, "instanceof with a pattern is not read")
            return seq(at, self.node(x["expression"]), self.opaque("boolean", at)[0]), None
        if k == "SWITCH_EXPRESSION":
            return self.switch_value(x)
        if k in ("LAMBDA_EXPRESSION", "MEMBER_REFERENCE"):
            self.no(x, "a lambda or method reference: it runs at another time, with values that are not seen")
        else:
            self.no(x, f"an expression of a kind that is not read ({k})")
        return self.opaque(t, at)

    def choose(self, c, a, b, t, at):
        """c ? a : b, both as a t."""
        arms, beside = [], None
        for x in (a, b):
            v = x(t) if callable(x) else self.val(x, t)
            if v[1] is not None:
                beside = beside or self.temp() + "#"
                n = self.temp()
                arms.append(seq(at, self.set(n, v[0], at), self.set(beside, self.name(v[1], at), at), self.name(n, at)))
            else:
                arms.append(v[0])
        return T.Choose(c, arms[0], arms[1], at=at), beside

    def ident(self, x):
        n, at, sym = x["name"], place(x), x.get("sym") or {}
        t = x.get("ty")
        if n == "this":
            return self.this(at)
        if "cv" in x:
            return T.Const(x["cv"] if isinstance(x["cv"], bool) else int(x["cv"]), at=at), None
        if sym.get("k") in R.LOCALS:
            got = self.env.get(n)
            if got is None:
                self.no(x, f"`{n}` is a variable of another method")
                return self.opaque(t, at)
            return self.name(got[0], at), got[0] + "#" if self.cat(got[1]) in ("seq", "must") else None
        if sym.get("k") in ("field", "enum_constant"):
            if sym.get("via") == "outer" and not sym["static"]:
                self.no(x, "a field of an enclosing instance is not read")
                return self.opaque(t, at)
            return self.field(None if sym["static"] else self.this(at), sym, n, t, at, x)
        self.no(x, f"`{n}` is not read as a value")
        return self.opaque(t, at)

    def this(self, at):
        c = self.c.name
        return self.name("this", at), "this#" if c in self.w.must else None

    def field(self, obj, sym, n, t, at, x):
        """A read of a field: of the object obj = a value, or a static one (obj None)."""
        owner = sym["owner"]
        c = self.w.classes.get(owner)
        if c is not None and c.generic:
            self.no(x, "a field of a generic class: reading it may throw ClassCastException")
        if sym["static"]:
            if c is None and not owner.startswith("java."):
                self.no(x, f"a static field of {pretty(owner)}, whose initializer is not seen")
            self.initializes(owner)
            return self.opaque(t, at)
        node, beside = obj
        check = [] if isinstance(node, T.Name) and node.id == "this" else [T.NonNil(node, at=at)]
        must = self.w.must.get(owner)
        if must is not None and n == must.component:
            if beside is None:
                self.no(x, "the value of this record is not followed here")
                return self.opaque(t, at)
            return seq(at, *check, refine.Known(self.name(beside, at), must.name, must.conds, at=at)), None
        v, out = self.opaque(t, at)
        return seq(at, *(check or [node]), v), out

    def member(self, x):
        at, e, n, t = place(x), x["expression"], x["identifier"], x.get("ty")
        sym = x.get("sym") or {}
        named = (e.get("sym") or {}).get("k") == "class"
        if "cv" in x and (named or e["k"] == "IDENTIFIER" and e["name"] == "this"):
            return T.Const(x["cv"] if isinstance(x["cv"], bool) else int(x["cv"]), at=at), None
        if n == "length" and (e.get("ty") or "").endswith("[]"):
            items, (node, beside) = self.hold(self.val(e), at, [])
            return seq(at, *items, T.NonNil(node, at=at), T.Prim("len", (self.name(beside, at),), at=at)), None
        if n == "class":
            return self.opaque(t, at, fresh=True)
        if n in ("this", "super"):
            self.no(x, "Outer.this and Outer.super are not read")
            return self.opaque(t, at)
        if sym.get("k") not in ("field", "enum_constant"):
            self.no(x, "a member that is no field")
            return self.opaque(t, at)
        if sym["static"]:
            v = self.field(None, sym, n, t, at, x)
            return v if named else (seq(at, self.node(e), v[0]), v[1])
        return self.field(self.val(e), sym, n, t, at, x)

    def binary(self, x):
        k, at, t = x["k"], place(x), x.get("ty")
        left, right = x["leftOperand"], x["rightOperand"]
        if t == STRING:
            return self.concat(self.text_operand(left), self.text_operand(right), at)
        if t == "boolean":                   # & | ^ of booleans: both run
            a, b = self.node(left, t), self.node(right, t)
            return seq(at, a, b, self.opaque(t, at)[0]), None
        if ARITH[k] in ("shl", "ashr", "lshr"):
            a = self.node(left, t)
            lt = right.get("ty")
            b = self.node(right, R.BOXED.get(lt, lt))
            return self.arith(ARITH[k], a, b, t, at), None
        return self.arith(ARITH[k], self.node(left, t), self.node(right, t), t, at), None

    def arith(self, op, a, b, t, at):
        """a op b in the type t (int, long, float or double; boolean for & | ^)."""
        if t not in INTS:
            return seq(at, a, b, self.opaque(t, at)[0])
        if op in ("shl", "ashr", "lshr"):
            w = INT_BITS[t]
            count = T.Op("bitand", b, T.Const(w - 1, at=at), at=at)
            if op == "lshr":
                return self.wrap(t, T.Op("ashr", T.Op("bitand", a, T.Const(2**w - 1, at=at), at=at), count, at=at), at)
            return T.Op("ashr", a, count, at=at) if op == "ashr" else self.wrap(t, T.Op("shl", a, count, at=at), at)
        e = T.Op(op, a, b, at=at)
        if op in ("add", "sub"):
            return self.step(op, a, b, t, at, e)
        if op == "truncmod" or op == "truncdiv" and is_int(b) and b.v != -1:
            return e                        # cannot leave the width, and a Wrap is a path more that a loop keeps apart
        return self.wrap(t, e, at) if op in WRAPS else e

    def step(self, op, a, b, t, at, e):
        """x + c and x - c of a name and a constant leave the width at one end only, and the result there is known:
        two paths where Wrap makes three. Every path is one more that a loop has to keep apart."""
        if op == "add" and isinstance(a, T.Const):
            a, b = b, a
        if not (isinstance(a, T.Name) and is_int(b)):
            return self.wrap(t, e, at)
        c = b.v if op == "add" else -b.v
        lo, hi = span(t)
        if not c or not -(1 << 16) < c < (1 << 16):
            return self.wrap(t, e, at) if c else a
        over = T.Cmp(a, ("gt" if c > 0 else "lt",), (T.Const((hi if c > 0 else lo) - c, at=at),), at=at)
        round_ = T.Op("sub" if c > 0 else "add", e, T.Const(1 << INT_BITS[t], at=at), at=at)
        return T.Choose(over, round_, e, at=at)

    def text_operand(self, x):
        """An operand of a string concatenation. toString() of another object is code that is not seen."""
        t = x.get("ty")
        if self.cat(t) in ("int", "bool", "float", "null") or t == STRING or t in R.BOXED:
            return self.node(x)
        self.no(x, f"string concatenation calls toString() of a {pretty(t or 'value of unknown type')}, which is not seen")
        return self.node(x)

    def concat(self, a, b, at):
        length = T.Apply(T.Sig("int", value=(0, MAX_LENGTH)), (), "a length", at=at)
        return self.sequence(length, STRING, at, a, b)

    def compare(self, x):
        k, at = x["k"], place(x)
        left, right = x["leftOperand"], x["rightOperand"]
        a, b = left.get("ty"), right.get("ty")
        ca, cb = self.cat(a), self.cat(b)
        op = COMPARE[k]
        if ca is None or cb is None:
            self.no(x, "javac gave no type to an operand")
        prim = ("int", "bool", "float")
        if k not in ("EQUAL_TO", "NOT_EQUAL_TO") or ca in prim or cb in prim:       # values: a box is opened
            u, v = R.BOXED.get(a, a), R.BOXED.get(b, b)
            p, q = self.node(left, u), self.node(right, v)
            if "float" in (self.cat(u), self.cat(v)):                              # never a number to the checker
                return seq(at, p, q, self.opaque("boolean", at)[0]), None
            return T.Cmp(p, (op,), (q,), at=at), None
        p, q = self.node(left), self.node(right)
        return T.Cmp(p, ("same" if k == "EQUAL_TO" else "notsame",), (q,), at=at), None

    def cast(self, x):
        at, t, e = place(x), x.get("ty"), x["expression"]
        s = e.get("ty")
        a, b = self.cat(s), self.cat(t)
        if b in ("int", "bool", "float"):
            if a in ("int", "bool", "float") or s in R.BOXED:
                return self.convert(self.val(e), s, t, at)
            self.no(x, f"a cast to {t} may throw ClassCastException or NullPointerException")
            return self.opaque(t, at)
        if a in ("int", "bool", "float"):
            v = self.val(e)
            return seq(at, v[0], T.Record("Box", (), (), at=at)), None
        if a == "null" or s == t or t == "java.lang.Object":
            return self.convert(self.val(e), s, t, at)
        self.no(x, f"a cast from {pretty(s or '?')} to {pretty(t or '?')} may throw ClassCastException")
        v, beside = self.opaque(t, at)
        return seq(at, self.node(e), v), beside

    def element(self, x):
        """a[i]: (the items that run it up to and with the bounds check, the type of the element). A check that only
        looks can stand in any order with another: one that fails is reported itself."""
        at = place(x)
        i = x["index"]
        it = i.get("ty")
        items, (node, beside) = self.hold(self.val(x["expression"]), at, i)
        if beside is None:
            self.no(x, "an array whose length is not followed")
            beside = self.opaque("int[]", at)[1]
        items += [T.NonNil(node, at=at), T.Item(self.name(beside, at), self.node(i, R.BOXED.get(it, it)), at=at)]
        return items, x.get("ty")

    def array_store(self, x, target, tt, used=True):
        """a[i] = v. The index runs before the value: it gets a name where one of them assigns something."""
        at = place(x)
        i, value = target["index"], x["expression"]
        items, (node, beside) = self.hold(self.val(target["expression"]), at, [i, value])
        if beside is None:
            self.no(x, "an array whose length is not followed")
            beside = self.opaque("int[]", at)[1]
        it = i.get("ty")
        index = self.node(i, R.BOXED.get(it, it))
        if assigned(i) or assigned(value):
            n = self.temp()
            items.append(self.set(n, index, at))
            index = self.name(n, at)
        if self.cat(tt) not in ("int", "bool", "float") and value.get("ty") != "null" and not self.final_type(tt):
            self.no(x, f"a store into an array of {pretty(tt)} may throw ArrayStoreException: the array may be of a subclass")
        v = self.val(value, tt)
        check = [T.NonNil(node, at=at), T.Item(self.name(beside, at), index, at=place(target))]
        if not used:
            return seq(at, *items, v[0], *check, T.Const(None, at=at)), None
        held, v = self.hold(v, at)
        return seq(at, *items, *held, *check, v[0]), v[1]

    def assign(self, x):
        """=, op=, ++ and --: the value of the expression, with what it does before it."""
        k, at = x["k"], place(x)
        target = x["expression"] if k in STEPS else x["variable"]
        while target["k"] == "PARENTHESIZED":
            target = target["expression"]
        tt = target.get("ty")
        sym = target.get("sym") or {}
        before, store, old = [], None, None      # store(value): the items that keep it; old(): the value now

        if target["k"] == "IDENTIFIER" and sym.get("k") in R.LOCALS:
            got = self.env.get(target["name"])
            if got is None:
                self.no(x, "a variable of another method")
                return self.opaque(tt, at)
            n = got[0]
            if tt in INTS and (k in STEPS or k in COMPOUND):
                return self.count_local(x, n, tt, at), None
            old = lambda: (self.name(n, at), n + "#" if self.cat(tt) in ("seq", "must") else None)
            store = lambda v: [self.set(n, v[0], at)] + ([self.set(n + "#", self.name(v[1], at), at)] if v[1] is not None else [])
            result = lambda v: old()
        elif target["k"] == "ARRAY_ACCESS":
            if k == "ASSIGNMENT":                # the array and the index, then the value, then both checks
                return self.array_store(x, target, tt)
            items, _ = self.element(target)
            before = items
            old = lambda: self.opaque(tt, at)
            store = lambda v: [v[0]]
            result = None
        elif sym.get("k") == "field":
            obj = None
            if not sym["static"]:
                if target["k"] == "MEMBER_SELECT":
                    held, obj = self.hold(self.val(target["expression"]), at, x.get("expression") if k not in STEPS else [])
                    before += held
                else:
                    if sym.get("via") == "outer":
                        self.no(x, "a field of an enclosing instance is not read")
                    obj = self.this(at)
            else:
                self.initializes(sym["owner"])
                if sym["owner"] not in self.w.classes:
                    self.no(x, "a store into a static field of a library class")
                if target["k"] == "MEMBER_SELECT" and (target["expression"].get("sym") or {}).get("k") != "class":
                    before.append(self.node(target["expression"]))
            check = [] if obj is None or isinstance(obj[0], T.Name) and obj[0].id == "this" else [T.NonNil(obj[0], at=at)]
            if k != "ASSIGNMENT":
                before += check
                check = []
            old = lambda: self.opaque(tt, at)
            store = lambda v: [v[0], *check]
            result = None
        else:
            self.no(x, "a store into something that is no variable, field or array item")
            return self.opaque(tt, at)

        if k == "ASSIGNMENT":
            value = x["expression"]
            held, v = self.hold(self.val(value, tt), at, [])
            items = [*before, *held, *store(v)]
            v = result(v) if result else v
            return seq(at, *items, v[0]), v[1]

        if k in STEPS:
            prim = R.BOXED.get(tt, tt)
            was = self.temp()
            now = self.temp()
            start = self.convert(old(), tt, prim, at)[0]
            new = seq(at, self.name(was, at), self.opaque(prim, at)[0]) if prim in FLOATS else \
                self.wrap(prim, T.Op("add" if "INCREMENT" in k else "sub", self.name(was, at), T.Const(1, at=at), at=at), at)
            keep = self.convert((self.name(now, at), None), prim, tt, at)
            items = [*before, self.set(was, start, at), self.set(now, new, at), *store(keep)]
            return seq(at, *items, self.name(now if k.startswith("PREFIX") else was, at)), None

        value = x["expression"]
        vt = value.get("ty")
        op = COMPOUND[k]
        if tt == STRING:
            a = self.hold(old(), at)
            text = self.concat(a[1][0], self.text_operand(value), at)
            held, v = self.hold(text, at)
            items = [*before, *a[0], *held, *store(v)]
            v = result(v) if result else v
            return seq(at, *items, v[0]), v[1]
        prim, uv = R.BOXED.get(tt, tt), R.BOXED.get(vt, vt)
        was = self.temp()
        first = self.convert(old(), tt, prim, at)[0]
        shift = ARITH[op] in ("shl", "ashr", "lshr")
        if prim == "boolean":
            common = "boolean"
        elif shift:
            common = "long" if prim == "long" else "int"
        else:
            common = next((c for c in ("double", "float", "long") if c in (prim, uv)), "int")
        items = [*before, self.set(was, first, at)]
        a = self.convert((self.name(was, at), None), prim, common, at)[0]
        b = self.node(value, uv) if shift else self.node(value, common)
        computed = seq(at, a, b, self.opaque("boolean", at)[0]) if common == "boolean" else self.arith(ARITH[op], a, b, common, at)
        now = self.temp()
        items.append(self.set(now, computed, at))
        kept = self.temp()
        items.append(self.set(kept, self.convert((self.name(now, at), None), common, prim, at)[0], at))
        items += store(self.convert((self.name(kept, at), None), prim, tt, at))
        return self.convert((seq(at, *items, self.name(kept, at)), None), prim, tt, at)

    def count_local(self, x, n, tt, at):
        """++, -- and op= on a local integer, with no name of the lowering's own: every such name keeps the states of
        a loop apart. Java reads the local before it runs the other operand, and so does Op."""
        k = x["k"]
        if k in STEPS:
            new = self.set(n, self.arith("add" if "INCREMENT" in k else "sub", self.name(n, at), T.Const(1, at=at), tt, at), at)
            if k.startswith("PREFIX"):
                return new
            was = self.temp()
            return seq(at, self.set(was, self.name(n, at), at), new, self.name(was, at))
        op = ARITH[COMPOUND[k]]
        value = x["expression"]
        vt = R.BOXED.get(value.get("ty"), value.get("ty"))
        shift = op in ("shl", "ashr", "lshr")
        common = "long" if tt == "long" else "int"
        if not shift:
            common = next((c for c in ("double", "float", "long") if c in (tt, vt)), "int")
        a = self.convert((self.name(n, at), None), tt, common, at)[0]
        b = self.node(value, vt) if shift else self.node(value, common)
        return self.set(n, self.convert((self.arith(op, a, b, common, at), None), common, tt, at)[0], at)

    # ---- calls
    def arguments(self, x, sym, method):
        """The nodes of the arguments, each converted to its parameter's type. method: the unit that is called, if it
        is one: an argument for a parameter that it takes to be not null is shown to be so."""
        params, args = params_of(sym), x["arguments"]
        varargs = (x.get("call") or {}).get("varargs", x.get("varargs", False))
        fixed = len(params) - 1 if varargs else len(params)
        if len(args) < fixed or not varargs and len(args) != fixed:
            self.no(x, "a call with hidden arguments is not read")
            return [self.node(a) for a in args]
        reads = []
        for a, p in zip(args[:fixed], params):
            node = self.node(a, p)
            reads.append(T.NonNil(node, at=place(a)) if method is not None and method.nonnull and p in self.w.must else node)
        if varargs:
            rest = [self.node(a, params[-1][:-2]) for a in args[fixed:]]
            reads.append(self.sequence(T.Const(len(rest), at=place(x)), params[-1], place(x), *rest)[0])
        return reads

    def left(self, x, what, known="known"):
        """A call that leaves what is covered: cover.leaves says so."""
        self.calls_(what, known)
        return T.Call(what, (), f"call of {what}", f"the result of {what}", at=place(x))

    def call(self, x):
        at, sel, t = place(x), x["methodSelect"], x.get("ty")
        sym = sel.get("sym") or {}
        q = sel["expression"] if sel["k"] == "MEMBER_SELECT" else None

        def refuse(why):
            self.no(x, why)
            v, beside = self.opaque(t, at)
            return seq(at, *([self.node(q)] if q is not None and (q.get("sym") or {}).get("k") not in ("class", "package") else []),
                       *(self.node(a) for a in x["arguments"]), v), beside

        if sym.get("k") not in ("method", "ctor"):
            return refuse("a call that javac did not resolve")
        owner, name, static = sym["owner"], sym["name"], "static" in sym["mods"]
        full = f"{pretty(owner)}.{name}"
        receiver = q is not None and (q.get("sym") or {}).get("k") not in ("class", "package") \
            and not (q["k"] == "IDENTIFIER" and q["name"] == "super")
        if sym["k"] == "ctor" and owner in ROOTS:
            return T.Const(None, at=at), None
        cls = self.w.classes.get(owner)
        params = params_of(sym)
        if owner == "java.lang.Math" and name in ("abs", "min", "max", "floorDiv", "floorMod") and all(p in INTS for p in params):
            return self.math(name, x, sym, t, at)
        if full in PRIMITIVE_STATICS and static and all(self.cat(p) in ("int", "bool", "float") for p in params):
            reads = self.arguments(x, sym, None)
            v, beside = self.opaque(t, at, fresh=True)
            return seq(at, *reads, v), beside
        if owner == STRING and receiver and (name, sym["sig"]) in (("length", "()"), ("charAt", "(int)"), ("isEmpty", "()"),
                                                                  ("equals", "(java.lang.Object)"), ("hashCode", "()")):
            items, (node, beside) = self.hold(self.val(q), at, x["arguments"])
            reads = self.arguments(x, sym, None)
            items.append(T.NonNil(node, at=at))
            of = self.name(beside, at)
            if name == "charAt":
                return seq(at, *items, T.Item(of, reads[0], at=at), self.opaque(t, at)[0]), None
            items += reads
            if name == "length":
                return seq(at, *items, T.Prim("len", (of,), at=at)), None
            if name == "isEmpty":
                return seq(at, *items, T.Cmp(T.Prim("len", (of,), at=at), ("eq",), (T.Const(0, at=at),), at=at)), None
            return seq(at, *items, self.opaque(t, at)[0]), None
        if cls is not None and cls.node["k"] == "ENUM" and name == "values" and static and not params:
            self.initializes(owner)
            return self.opaque(t, at)
        if owner == "java.lang.Enum" and receiver and name in ("ordinal", "name") and not params:
            node = self.node(q)
            v, beside = self.opaque(t, at, fresh=True)
            return seq(at, T.NonNil(node, at=at), v), beside
        got = R.target(x)
        if got[0] == "refuse":
            return refuse(f"the call of {full}() is not read: {got[1]}")
        _, fn, how = got
        head, _, sig = fn.partition(":")
        impl_name, _, impl_sig = sig.partition("(")
        unit = unit_name(head, impl_name, "(" + impl_sig)
        method = self.w.methods.get(unit)
        c = self.w.classes.get(head)
        if method is None and c is not None and c.record and name in c.components and not params and (receiver or how == "this"):
            v = self.val(q) if receiver else self.this(at)       # the accessor that javac writes: a read of the field
            return self.field(v, {"owner": head, "static": False}, name, t, at, x)
        if c is not None and c.generic or method is not None and method.node.get("typeParameters"):
            return refuse(f"the call of {full}() is not read: generic code may throw ClassCastException")
        first = []
        if how == "expr" and receiver:
            first = [T.NonNil(self.node(q), at=at)]
        elif how == "this":
            first = [self.name("this", at)]
        reads = self.arguments(x, sym, method)
        if static:
            self.initializes(head)
        if method is None:                   # not a unit: cover.leaves says so
            call = seq(at, *first, *reads, self.left(x, unit))
        else:
            self.calls_(unit)
            call = T.Call(unit, (*first, *reads), f"call of {unit}", f"the result of {name}()", at=at)
        if sym["k"] == "ctor":
            return call, None
        fresh = method is not None and t in self.w.must and not method.nullable
        v, beside = self.opaque(t, at, fresh=fresh)
        return seq(at, call, v), beside

    def math(self, name, x, sym, t, at):
        reads = self.arguments(x, sym, None)
        rt = sym["ret"]
        if name == "abs":
            e = self.wrap(rt, T.Prim("abs", tuple(reads), at=at), at)
        elif name in ("min", "max"):
            e = T.Prim(name, tuple(reads), at=at)
        else:
            e = T.Op("floordiv" if name == "floorDiv" else "floormod", *reads, at=at)
            e = self.wrap(rt, e, at) if name == "floorDiv" else e
        return e, None

    def new_object(self, x):
        at, t, cls, sym = place(x), x.get("ty"), x.get("cls"), x.get("sym")

        def refuse(why):
            self.no(x, why)
            return seq(at, *(self.node(a) for a in x["arguments"]), self.opaque(t, at, fresh=True)[0]), None

        if x.get("classBody") is not None:
            return refuse("an anonymous class: its methods run at another time")
        got = R.new_target(x)
        if got[0] == "refuse":
            return refuse(got[1])
        owner = cls["name"]
        must = self.w.must.get(owner)
        if must is not None:
            if len(x["arguments"]) != 1 or params_of(sym) != [must.type]:
                return refuse(f"a constructor of {must.name} that is not its canonical one")
            self.initializes(owner)
            a = x["arguments"][0]
            value = self.node(a, must.type)
            beside = self.temp() + "#"
            made = refine.Meets(value, must.name, must.conds, at=at)
            return seq(at, self.set(beside, made, at), T.Record(must.name, (), (), at=at)), beside
        unit = unit_name(owner, "<init>", sym["sig"])
        method = self.w.methods.get(unit)
        reads = self.arguments(x, sym, method)
        items = []
        if method is None:
            items = [*reads, self.left(x, unit)] if owner != "java.lang.Object" else reads
        else:
            self.initializes(owner)
            self.calls_(unit)
            items = [T.Call(unit, tuple(reads), f"call of {unit}", "nothing", at=at)]
        v, beside = self.opaque(t, at, fresh=True)
        return seq(at, *items, v), beside

    def new_array(self, x, t):
        at = place(x)
        if t is None or not t.endswith("[]"):
            self.no(x, "an array whose type javac did not give")
            return self.opaque("int[]", at)
        if x.get("initializers") is not None:
            element = t[:-2]
            items = [self.new_array(i, element)[0] if i["k"] == "NEW_ARRAY" and i.get("type") is None else self.node(i, element)
                     for i in x["initializers"]]
            return self.sequence(T.Const(len(items), at=at), t, at, *items)
        items, sizes = [], []
        for d in x["dimensions"]:
            dt = d.get("ty")
            n = self.temp()
            items.append(self.set(n, self.node(d, R.BOXED.get(dt, dt) if dt in R.BOXED else "int"), place(d)))
            sizes.append(n)
        for d, n in zip(x["dimensions"], sizes):        # NegativeArraySizeException: after every size was run
            items.append(T.Fits(31, False, self.name(n, place(d)), "overflow", at=place(d)))
        return self.sequence(self.name(sizes[0], at), t, at, *items)

    # ---- switch
    def label(self, sel, x, at):
        """The test of one case label of a switch over an integer."""
        e = x["constantExpression"]
        v = None
        if "cv" in e:
            v = int(e["cv"])
        elif e["k"] in ("INT_LITERAL", "CHAR_LITERAL"):
            v = int(e["value"]["v"])
        elif e["k"] == "UNARY_MINUS" and e["expression"]["k"] == "INT_LITERAL":
            v = -int(e["expression"]["value"]["v"])
        if v is None:
            return T.Prim("truth", (self.opaque("boolean", at)[0],), at=at)
        return T.Cmp(self.name(sel, at), ("eq",), (T.Const(v, at=at),), at=at)

    def selector(self, x):
        """(the statement or item that binds the selector, its name, is it a number)."""
        at = place(x)
        t = x.get("ty")
        prim = R.BOXED.get(t, t)
        name = self.temp()
        if prim in INTS:
            return self.set(name, self.node(x, prim), at), name, True
        return self.set(name, T.NonNil(self.node(x), at=at), at), name, False

    def tests(self, sel, number, case, at):
        labels = [l for l in case["labels"] if l["k"] != "DEFAULT_CASE_LABEL"]
        if any(l["k"] != "CONSTANT_CASE_LABEL" for l in labels) or case.get("guard"):
            self.no(case, "a switch with patterns is not read")
        if not number:
            return T.Prim("truth", (self.opaque("boolean", at)[0],), at=at)
        got = [self.label(sel, l, place(case)) for l in labels if l["k"] == "CONSTANT_CASE_LABEL"]
        if not got:
            return T.Const(False, at=at)
        return got[0] if len(got) == 1 else T.Logic("or_value", tuple(got), at=place(case))

    def switch_value(self, x):
        at, t = place(x), x.get("ty")
        bind, sel, number = self.selector(x["expression"])
        arms, default = [], None
        for c in x["cases"]:
            body = c.get("body")
            if c["caseKind"] == "RULE" and body["k"] == "BLOCK" and len(body["statements"]) == 1 and body["statements"][0]["k"] in ("YIELD", "THROW"):
                body = body["statements"][0]
                body = body["value"] if body["k"] == "YIELD" else body
            if c["caseKind"] != "RULE" or body["k"] == "BLOCK":
                self.no(c, "a switch expression is read only with `case X -> value;` or `-> throw`")
                v, beside = self.opaque(t, at)
                return seq(at, bind, v), beside
            if body["k"] == "THROW":
                def value(t, body=body):                # no run may reach it
                    at = place(body)
                    v, beside = self.opaque(t, at)
                    return seq(at, refine.Never(at=at), v), beside
            else:
                value = body
            is_default = any(l["k"] == "DEFAULT_CASE_LABEL" for l in c["labels"])
            test = None if is_default else self.tests(sel, number, c, at)
            if is_default:
                default = value
            else:
                arms.append((test, value))
        if default is None:                              # exhaustive by javac: the last arm is what is left
            if not arms:
                self.no(x, "a switch expression with no arm")
                return self.opaque(t, at)
            default = arms.pop()[1]
        out = default
        for test, value in reversed(arms):
            out = (lambda test, value, rest: lambda t: self.choose(test, value, rest, t, at))(test, value, out)
        v, beside = out(t) if callable(out) else self.val(out, t)
        return seq(at, bind, v), beside

    def switch(self, s):
        at = place(s)
        bind, sel, number = self.selector(s["expression"])
        groups, cases = [], []
        for i, c in enumerate(s["cases"]):
            cases.append(c)
            if c["caseKind"] == "RULE":
                b = c["body"]
                stmts = b["statements"] if b["k"] == "BLOCK" else [b if b["k"] in ("THROW", "EXPRESSION_STATEMENT") else
                                                                  {"k": "EXPRESSION_STATEMENT", "@": b.get("@"), "expression": b}]
                stmts = list(stmts)
                if stmts and stmts[-1]["k"] == "BREAK" and not stmts[-1].get("label"):
                    stmts.pop()
            else:
                stmts = list(c.get("statements") or [])
                if not stmts and i + 1 < len(s["cases"]):
                    continue
                if stmts and stmts[-1]["k"] == "BREAK" and not stmts[-1].get("label"):
                    stmts.pop()
                elif i + 1 < len(s["cases"]) and not (stmts and stmts[-1]["k"] in ("RETURN", "THROW", "CONTINUE")):
                    self.no(c, "a switch that falls through from one case to the next is not read")
            if breaks(stmts):
                self.no(c, "a break inside a case that leaves the switch is not read")
            groups.append((cases, stmts))
            cases = []
        arms, default = [], ()
        for cs, stmts in groups:
            body = self.block(stmts)
            if any(l["k"] == "DEFAULT_CASE_LABEL" for c in cs for l in c["labels"]):
                default = body
                for c in cs:
                    self.tests(sel, number, c, at)      # only to refuse patterns
                continue
            tests = [self.tests(sel, number, c, at) for c in cs]
            arms.append((tests[0] if len(tests) == 1 else T.Logic("or_value", tuple(tests), at=at), body))
        first = [T.Do(bind, at=at)]
        if not number:
            return first + [T.Cases(T.Const(None, at=at), tuple(((), None, body) for _, body in arms) + (((), None, default),), at=at)]
        rest = default
        for test, body in reversed(arms):
            rest = (T.If(test, body, rest, at=at),)
        return first + list(rest)

    # ---- statements
    def block(self, stmts):
        out = []
        for s in stmts:
            out += self.stmt(s)
        return tuple(out)

    def sub(self, s):
        return self.block(s["statements"]) if s["k"] == "BLOCK" else tuple(self.stmt(s))

    def declare(self, v, t):
        n = v["name"]
        self.count[n] = self.count.get(n, 0) + 1
        tree = n if self.count[n] == 1 else f"{n}·{self.count[n]}"
        self.env[n] = tree, t
        return tree

    def bind(self, n, v, at):
        """The statements that give the local n the value v."""
        node, beside = v
        out = [T.Assign((self.name(n, at),), node, at=at)]
        if beside is not None:
            out.append(T.Assign((self.name(n + "#", at),), self.name(beside, at), at=at))
        return out

    def stmt(self, s):
        k, at = s["k"], place(s)
        if k == "BLOCK":
            return list(self.block(s["statements"]))
        if k == "EMPTY_STATEMENT":
            return []
        if k == "VARIABLE":
            t, init = s.get("ty"), s.get("initializer")
            if init is None:
                self.declare(s, t)
                return []
            v = self.new_array(init, t) if init["k"] == "NEW_ARRAY" and init.get("type") is None else self.val(init, t)
            return self.bind(self.declare(s, t), v, at)
        if k == "EXPRESSION_STATEMENT":
            e = s["expression"]
            if e["k"] in ("POSTFIX_INCREMENT", "POSTFIX_DECREMENT"):        # the value is not read: as ++x, --x
                e = {**e, "k": e["k"].replace("POSTFIX", "PREFIX")}
            target = e.get("variable") or {}
            while target.get("k") == "PARENTHESIZED":
                target = target["expression"]
            if e["k"] == "ASSIGNMENT" and target.get("k") == "ARRAY_ACCESS":
                return as_statements(self.array_store(e, target, target.get("ty"), used=False)[0], at)
            return as_statements(self.node(e), at)
        if k == "IF":
            c = self.test(s["condition"])
            return [T.If(c, self.sub(s["thenStatement"]), self.sub(s["elseStatement"]) if s["elseStatement"] else (), at=at)]
        if k == "WHILE_LOOP":
            c = self.test(s["condition"])
            return [T.While(c, self.sub(s["statement"]), (), at=at)]
        if k == "DO_WHILE_LOOP":
            if not continues(s["statement"]) and not breaks([s["statement"]]):
                # the body, and then the same while loop: the first turn is seen as what it is
                once = self.sub(s["statement"])
                return [*once, T.While(self.test(s["condition"]), self.sub(s["statement"]), (), at=at)]
            first = self.temp()
            body = self.sub(s["statement"])
            again = T.If(self.name(first, at), (T.Assign((self.name(first, at),), T.Const(False, at=at), at=at),),
                         (T.If(self.test(s["condition"]), (), (T.Break(at=at),), at=at),), at=at)
            return [T.Assign((self.name(first, at),), T.Const(True, at=at), at=at), T.While(T.Const(True, at=at), (again, *body), (), at=at)]
        if k == "FOR_LOOP":
            return self.for_loop(s)
        if k == "ENHANCED_FOR_LOOP":
            return self.for_each(s)
        if k == "RETURN":
            e = s["expression"]
            if e is None:
                return [T.Return(T.Const(None, at=at), at=at)]
            node = self.node(e, self.ret)
            if self.must_return:
                node = T.NonNil(node, at=place(e))
            return [T.Return(node, at=at)]
        if k in ("BREAK", "CONTINUE"):
            if s.get("label"):
                self.no(s, f"{k.lower()} with a label is not read")
            return [T.Break(at=at) if k == "BREAK" else T.Continue(at=at)]
        if k == "THROW":                     # what is thrown is not run here: cover.py asks that no run comes here
            return [T.Raise((), at=at)]
        if k == "TRY":
            return self.try_(s)
        if k == "SWITCH":
            return self.switch(s)
        if k == "SYNCHRONIZED":
            lock = self.node(s["expression"])
            return [T.Do(T.NonNil(lock, at=place(s["expression"])), at=at), *self.block(s["block"]["statements"])]
        if k == "ASSERT":                    # runs only with -ea, so nothing follows from it, and it must not fail
            fails = (T.If(self.test(s["condition"]), (), (T.Raise((), at=at),), at=at),)
            return [T.Cases(T.Const(None, at=at), (((), None, ()), ((), None, fails)), at=at)]
        if k == "LABELED_STATEMENT":
            return self.stmt(s["statement"])
        self.no(s, "a local class, record, enum or interface is not read" if k in CLASSES else f"a statement of a kind that is not read ({k})")
        return []

    def try_(self, s):
        at = place(s)
        if s["resources"]:
            self.no(s, "try with resources: close() is code that is not seen")
        body = self.block(s["block"]["statements"])
        handlers = []
        for c in s["catches"]:
            p = c["parameter"]
            n = self.declare(p, p.get("ty"))
            handlers.append(((), n, self.block(c["block"]["statements"])))
        final = self.block(s["finallyBlock"]["statements"]) if s["finallyBlock"] else ()
        return [T.Try(body, tuple(handlers), (), final, at=at)]

    def for_loop(self, s):
        at = place(s)
        init, cond, update, body = s["initializer"], s["condition"], s["update"], s["statement"]
        if self.counting(init, cond, update, body):
            v = init[0]
            step = 1 if cond["k"].startswith("LESS") else -1
            lo = self.node(v["initializer"], v["ty"])
            n = self.declare(v, v["ty"])
            hi = self.node(cond["rightOperand"], v["ty"])
            if cond["k"] == "LESS_THAN_EQUAL":
                hi = T.Op("add", hi, T.Const(1, at=at), at=at)
            if cond["k"] == "GREATER_THAN_EQUAL":
                hi = T.Op("sub", hi, T.Const(1, at=at), at=at)
            args = (lo, hi) if step == 1 else (lo, hi, T.Const(-1, at=at))
            return [T.For(self.name(n, at), T.Prim("range", args, at=at), self.sub(body), (), at=at)]
        out = []
        for x in init:
            out += self.stmt(x)
        c = self.test(cond) if cond is not None else T.Const(True, at=at)
        inner = self.sub(body)
        steps = []
        for u in update:
            steps += self.stmt(u)
        if not steps or not continues(body):
            return out + [T.While(c, (*inner, *steps), (), at=at)]
        # a continue goes to the update: it runs at the top of every turn but the first
        first = self.temp()
        head = T.If(self.name(first, at), (T.Assign((self.name(first, at),), T.Const(False, at=at), at=at),), tuple(steps), at=at)
        check = T.If(c, (), (T.Break(at=at),), at=at)
        return out + [T.Assign((self.name(first, at),), T.Const(True, at=at), at=at),
                      T.While(T.Const(True, at=at), (head, check, *inner), (), at=at)]

    def counting(self, init, cond, update, body):
        """for (int i = a; i < b; i++) with b fixed and i not assigned in the body: the loop of a range. <= and >= only
        with a literal away from the end of the width, since i <= Integer.MAX_VALUE never ends."""
        if len(init) != 1 or init[0]["k"] != "VARIABLE" or len(update) != 1 or cond is None:
            return False
        v = init[0]
        if v.get("ty") not in ("int", "long") or v.get("initializer") is None or cond["k"] not in COMPARE:
            return False
        i = v["name"]
        if cond["k"] in ("EQUAL_TO", "NOT_EQUAL_TO") or cond["leftOperand"]["k"] != "IDENTIFIER" or cond["leftOperand"]["name"] != i:
            return False
        u = update[0]["expression"]
        up = cond["k"].startswith("LESS")
        if u["k"] not in (("POSTFIX_INCREMENT", "PREFIX_INCREMENT") if up else ("POSTFIX_DECREMENT", "PREFIX_DECREMENT")) \
                or u["expression"]["k"] != "IDENTIFIER" or u["expression"]["name"] != i:
            return False
        changed = assigned(body) | assigned(cond)
        if i in changed:
            return False
        r = cond["rightOperand"]
        if r.get("ty") not in ("int", v["ty"], "short", "byte", "char"):
            return False
        if cond["k"].endswith("EQUAL"):
            return r["k"] == "INT_LITERAL" and abs(int(r["value"]["v"])) < 2**31 - 1
        local = lambda y: y["k"] == "IDENTIFIER" and (y.get("sym") or {}).get("k") in R.LOCALS and y["name"] not in changed
        return r["k"] == "INT_LITERAL" or "cv" in r or local(r) or \
            r["k"] == "MEMBER_SELECT" and r["identifier"] == "length" and local(r["expression"])

    def for_each(self, s):
        at = place(s)
        v, e = s["variable"], s["expression"]
        st = e.get("ty") or ""
        if not st.endswith("[]"):
            self.no(s, "a for-each loop over something that is no array calls iterator(), hasNext() and next(), which are not seen")
            return [T.Do(self.node(e), at=at)]
        items, (node, beside) = self.hold(self.val(e), place(e))     # the array that the loop started with
        length = self.temp()
        items.append(T.NonNil(node, at=place(e)))
        items.append(self.set(length, T.Prim("len", (self.name(beside, at),), at=at), at))
        counter = self.temp()
        element = self.convert(self.opaque(st[:-2], at), st[:-2], v.get("ty"), at)
        n = self.declare(v, v.get("ty"))
        body = (*self.bind(n, element, at), *self.sub(s["statement"]))
        return [T.Do(seq(at, *items), at=at),
                T.For(self.name(counter, at), T.Prim("range", (self.name(length, at),), at=at), body, (), at=at)]

    # ---- units
    def function(self, params, body_of, at, this):
        """params: the VARIABLE nodes; body_of(): the statements. this: has a receiver."""
        head, out, given = [], [], []
        nothing = lambda c: T.If(c, (T.Return(T.Const(None, at=at), at=at),), (), at=at)   # no run is like this
        if this:
            out.append(("this", "ref", "plain"))
            head.append(nothing(T.Cmp(self.name("this", at), ("same",), (T.Const(None, at=at),), at=at)))
            if self.c.name in self.w.must:
                must = self.w.must[self.c.name]
                head.append(T.Assign((self.name("this#", at),), self.opaque(must.type, at)[0], at=at))
        method = self.w.methods.get(self.unit)
        for p in params:
            t, pat = p.get("ty"), place(p)
            n = self.declare(p, t)
            c = self.cat(t)
            out.append((n, {"int": "int", "bool": "bool", "float": "float"}.get(c, "ref"), "plain"))
            if c == "int":
                lo, hi = span(t)
                here = T.Name(n, "local", at=pat)
                given += [("ge", here, T.Const(lo, at=pat), ("declared", f"{n}: {t}")), ("le", here, T.Const(hi, at=pat), ("declared", f"{n}: {t}"))]
            elif c in ("seq", "must"):
                of = T.Apply(T.Sig("tuple", length=(0, MAX_LENGTH)), (), "the items", at=pat) if c == "seq" else \
                    T.Apply(T.Sig("int", value=span(self.w.must[t].type)), (), "a value", at=pat)
                head.append(T.Assign((self.name(n + "#", pat),), of, at=pat))
                if c == "must" and method is not None and method.nonnull:
                    head.append(nothing(T.Cmp(self.name(n, pat), ("same",), (T.Const(None, at=pat),), at=pat)))
            elif c is None:
                self.no(p, "javac gave a parameter no type")
        body = body_of()
        # With one Known in it, the checker takes care that a fixed width makes no path that it cannot see to be empty
        head.append(T.Do(refine.Known(T.Const(0, at=at), "nothing", (("eq", 0),), at=at), at=at))
        return T.Function(self.unit, tuple(out), (*head, *body), False, frozenset(), {}, at=at, given=tuple(given))


def breaks(stmts):
    """Is there a break without a label that would leave a switch around these statements?"""
    def go(x):
        if isinstance(x, dict):
            k = x.get("k")
            if k == "BREAK" and not x.get("label"):
                return True
            if k in ("LAMBDA_EXPRESSION", "SWITCH", "SWITCH_EXPRESSION", *LOOPS, *CLASSES):
                return False
            return any(go(v) for key, v in x.items() if key not in ("sym", "cls", "call"))
        return isinstance(x, list) and any(go(v) for v in x)
    return go(stmts)


def continues(body):
    """Is there a continue of this loop in its body?"""
    def go(x):
        if isinstance(x, dict):
            k = x.get("k")
            if k == "CONTINUE":
                return True
            if k in ("LAMBDA_EXPRESSION", *LOOPS, *CLASSES):
                return False
            return any(go(v) for key, v in x.items() if key not in ("sym", "cls", "call"))
        return isinstance(x, list) and any(go(v) for v in x)
    return go(body)


def assigned(x):
    """The names that x may assign."""
    out = set()
    for y in walk(x):
        k = y.get("k")
        if k in ("ASSIGNMENT", *COMPOUND):
            v = y["variable"]
        elif k in STEPS:
            v = y["expression"]
        else:
            continue
        while v["k"] == "PARENTHESIZED":
            v = v["expression"]
        if v["k"] == "IDENTIFIER":
            out.add(v["name"])
    return out

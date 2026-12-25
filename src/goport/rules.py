"""The rules of Go, each stated (DESIGN.md section 13), and a reference implementation of them.

Every rule that differs between languages is written down here, none is left to a default. The reference functions are
what the lowering's nodes mean for Go; goport/harness.py runs them against real Go binaries on edge and random values.
They are trusted only as far as those runs go.

How the rules reach the checking tree:

  fixed width     arithmetic is unbounded `Op`, and the adapter puts a `Wrap(bits, signed, e)` around every result that
                  can leave its width: + - * / and unary minus on every type, << on every type, ^x on an unsigned type,
                  and a conversion to a type that does not hold every value of the source. Signed and unsigned overflow
                  both wrap; nothing traps
  int             `int` and `uint` are as wide as the platform says. The width is read from go/types (types.SizesFor
                  "gc", GOARCH) by the dumper and is 64 here (darwin/arm64). It is a platform fact, recorded in the
                  Language's version, and not a fact of Go
  division        `/` is `truncdiv`, `%` is `truncmod` (the sign of the dividend). MinInt / -1 wraps to MinInt. A zero
                  divisor panics (obligation divisor)
  shifts          the count is NOT masked. A negative count panics (obligation shift, as in Python). A count at or
                  above the width gives 0 for << and for >> of an unsigned value, and 0 or -1 for >> of a signed value:
                  that is what the unbounded `shl` followed by `Wrap`, and the unbounded `ashr`, already say. An
                  unsigned value is never negative here, so its >> is `ashr` too
  index           from the start only: 0 <= i < len, else a panic (obligation index). The same for a byte of a string
  slice           s[lo:hi:max] is `Reslice`: 0 <= lo <= hi <= max <= cap(s), else a panic (obligation index). The
                  upper bound is the capacity, not the length; for a string and an array it is the length. Never clamped
  bool            not an int. A condition is a bool
  text            a string is a sequence of bytes (kind bytes): len counts bytes, s[i] is a byte, + concatenates.
                  `%` on a string does not exist
  constants       a constant expression is exact, of any size, and Go's own type checker has worked it out: the lowering
                  takes go/types' value and never evaluates one itself
  maps            m[k] of a missing key is the zero value, never an error; a store into a nil map panics (kind nilmap,
                  which is no obligation of the shared part); delete of a missing key does nothing
  values          an array is a value: assigning, passing, returning and ranging over one copies it. A slice shares its
                  array with whatever it was cut from
  append          writes into the spare capacity of its first argument if the items fit, else it makes a new array.
                  How large the new array is, Go does not say: the evaluator ends the run as "open" where a result
                  would depend on it
  order           Go fixes the order of function calls, and of nothing else that matters here: which of two
                  panics of one statement comes first is open, and gc does not always go left to right (it checks
                  the index of a store's target after the right side, works out min, max, && and ||, a slice
                  expression, a map read and a literal before the arithmetic beside them, and so on). The tree is
                  evaluated left to right. So the lowering takes a statement only if that cannot be told apart:
                  a call (and append, which writes) only where nothing beside it could be seen to run before or
                  after it; an assignment through an index, a parallel assignment and a return with named results
                  only if all that can fail in it fails in one way; any other statement only if no part that gc
                  works out early can fail in another way than something beside it. Everything else is refused by
                  name ("Go leaves the order of evaluation open"). What is left, arithmetic, indexing, comparisons,
                  len and cap, gc evaluates left to right: that is measured by the harness, not promised by Go
"""
from shared.tree import Language, Sig

INT_NAMES = {"int8": (8, True), "int16": (16, True), "int32": (32, True), "int64": (64, True),
             "uint8": (8, False), "uint16": (16, False), "uint32": (32, False), "uint64": (64, False),
             "byte": (8, False), "rune": (32, True)}
PLATFORM = ("int", "uint", "uintptr")             # as wide as the platform says: (bits, signed) comes from the dumper's header

# The panic that a failed obligation raises, per kind of obligation, and the kinds of panic that are no obligation
ERRORS = {"divisor": "runtime error: integer divide by zero",
          "shift": "runtime error: negative shift amount",
          "overflow": None,                       # signed arithmetic wraps in Go: no such obligation
          "index": "runtime error: index out of range, or slice bounds out of range",
          "nil": "runtime error: invalid memory address or nil pointer dereference"}
MORE = {"nilmap": "assignment to entry in nil map", "size": "runtime error: makeslice: len out of range (or cap)",
        "panic": "a call of panic"}

# What a method name on a map means in a tree that this adapter writes. All of it is trusted, and tested by the harness
METHODS = {("map", "get"): Sig("any"),                       # m[k]: the value, or the second argument (the zero value)
           ("map", "delete"): Sig("none", change=("any",))}  # delete(m, k): nothing if k is not there

RULES = {
    "ints": "fixed width, wrapping, signed and unsigned: int8 .. int64, uint8 .. uint64; int, uint and uintptr as wide as the platform (64 bits on darwin/arm64)",
    "division": "/ truncates toward zero (truncdiv), % has the sign of the dividend (truncmod); MinInt / -1 == MinInt; a zero divisor panics",
    "shifts": "the count is not masked; a negative count panics; a count >= the width gives 0, or -1 for >> of a negative value",
    "index": "from the start only: 0 <= i < len, else a panic",
    "slice": "s[lo:hi:max]: 0 <= lo <= hi <= max <= cap(s), else a panic; the bound is the length for a string and an array",
    "bool_is_int": "no",
    "text_mod": "no such operator on a string",
    "constants": "exact, worked out by go/types",
    "maps": "a missing key reads as the zero value; a store into a nil map panics",
    "arrays": "values: copied by assignment, call, return and range",
    "structs": "values: copied by assignment, call, return and a value receiver; a struct inside a struct is part of it",
    "pointers": "nil or the address of a variable; p.f and *p panic if p is nil; a call of a method with a pointer receiver on nil panics only where the method follows it; == is identity",
    "errors": "an interface: here an opaque reference that may be nil, only compared with nil and passed on",
    "evaluation": "left to right, and a statement in which another order could be seen is refused",
}


def language(header):
    """The shared Language for Go as the dumper's header describes it: the Go version and the platform's int width
    are part of the version, so no result crosses between platforms. Building the object never calls check()."""
    import dataclasses
    version = f"{header['go']} {header['os']}/{header['arch']} int{header['int_bits']}"
    extra = {"division": "trunc"} if "division" in {f.name for f in dataclasses.fields(Language)} else {}
    return Language(name="go", version=version, ints="wrap", index="from_start", text_mod="error", bool_is_int=False,
                    errors=dict(ERRORS), methods=dict(METHODS), only={}, **extra)


# ---- the reference implementation. Python ints are unbounded; these say what Go does with them

class Raised(Exception):
    """A panic: kind is divisor, shift, index (an obligation failed), slice (also the index obligation, told apart
    only so that the harness can compare Go's two messages), nilmap, size or panic."""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


def wrap(v, bits, signed=True):
    v &= (1 << bits) - 1
    return v - (1 << bits) if signed and v >> (bits - 1) else v


def truncdiv(a, b):
    if b == 0:
        raise Raised("divisor")
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def truncmod(a, b):
    if b == 0:
        raise Raised("divisor")
    return a - b * truncdiv(a, b)


def floordiv(a, b):
    if b == 0:
        raise Raised("divisor")
    return a // b


def floormod(a, b):
    if b == 0:
        raise Raised("divisor")
    return a % b


def shl(x, n, bits, signed):
    """x << n at a width: what Wrap(shl(x, n)) means, without building a number of n bits."""
    if n < 0:
        raise Raised("shift")
    return 0 if n >= bits else wrap(x << n, bits, signed)


def shr(x, n):
    if n < 0:
        raise Raised("shift")
    return (0 if x >= 0 else -1) if n > 4096 else x >> n

"""The rules of Java and Kotlin, each stated (DESIGN.md section 13), and a reference implementation of them.

Every rule that differs between languages is written down here, none is left to a default. The reference functions
(`wrap`, `truncdiv`, ..) are what the lowering's nodes mean for these languages; javaport/harness.py runs them against
the JVM on edge and random values. They are trusted only as far as those runs go.

How the rules reach the checking tree (shared/tree.py, extended by javaport/proposed.py until shared takes the patch):

  fixed width     arithmetic is unbounded `Op`, and the adapter puts a `Wrap(bits, signed, e)` around every
                  result that can leave its width (+ - * / unary minus, abs, shifts left, casts). So `Op` keeps one
                  meaning in every language, and the width is a node of its own
  division        `/` is `truncdiv`, `%` is `truncmod`; Math.floorDiv / floorMod and Kotlin's floorDiv / mod are
                  `floordiv` / `floormod`. Never one for the other
  shifts          the count is masked by the width: `x << n` on int is `Wrap(32, shl(x, bitand(n, 31)))`; `>>` is
                  `ashr`; `>>>` (Kotlin `ushr`) is `ashr(bitand(x, 2**w - 1), bitand(n, w - 1))`, wrapped
  index           from the start only: 0 <= i < n, else IndexOutOfBoundsException (ArrayIndexOutOfBoundsException
                  for arrays, StringIndexOutOfBoundsException for String.charAt)
  bool            not an int. `true + 1` does not compile; a condition is a boolean, never a truth test of a number
  text            `+` with a String operand concatenates; Java's String is a sequence of UTF-16 code units, so its
                  length is not Python's len of the same text. `%` on a text does not exist
  null            Java: every reference (arrays, String, boxed numbers, objects) may be null. Kotlin: only `T?`
"""
from shared.tree import Language

INT_BITS = {"byte": 8, "short": 16, "char": 16, "int": 32, "long": 64}
SIGNED = {"byte": True, "short": True, "char": False, "int": True, "long": True}

# The error that a failed obligation raises, per kind of obligation, and the extra kinds that the JVM languages have
JAVA_ERRORS = {
    "divisor": "java.lang.ArithmeticException",          # integer / and % by zero; floating division never raises
    "index": "java.lang.IndexOutOfBoundsException",      # arrays: ArrayIndexOutOfBoundsException, String: StringIndexOutOf..
    "shift": None,                                       # never: the count is masked
    "overflow": None,                                    # never: fixed-width arithmetic wraps
}
JAVA_MORE = {"null": "java.lang.NullPointerException", "cast": "java.lang.ClassCastException",
             "size": "java.lang.NegativeArraySizeException"}
KOTLIN_ERRORS = {"divisor": "java.lang.ArithmeticException", "index": "java.lang.IndexOutOfBoundsException", "shift": None,
                 "overflow": None}
KOTLIN_MORE = {"null": "java.lang.NullPointerException",            # `!!` on null; a platform type from Java
               "step": "java.lang.IllegalArgumentException",        # `step k` with k <= 0
               "cast": "java.lang.ClassCastException"}

RULES = {
    "java": {
        "ints": "fixed width, wrapping: byte 8, short 16, char 16 unsigned, int 32, long 64; no trap on overflow",
        "division": "/ truncates toward zero (truncdiv), % has the sign of the dividend (truncmod); "
                    "Integer.MIN_VALUE / -1 == Integer.MIN_VALUE (wraps); Math.floorDiv/floorMod round down",
        "shifts": "the count is masked: & 31 for int, & 63 for long; >> is arithmetic, >>> logical",
        "index": "from the start only: 0 <= i < length, else IndexOutOfBoundsException",
        "bool_is_int": "no",
        "text_mod": "no such operator on String",
        "text_plus": "String + anything concatenates, the other operand converted by String.valueOf",
        "null": "any reference may be null; a dereference of null throws NullPointerException",
        "char": "char is an unsigned 16-bit integer; arithmetic on it promotes to int",
        "promotion": "binary numeric promotion: double > float > long > int; byte, short, char promote to int",
        "compound": "x op= e means x = (T) (x op e), with the cast to x's own type T",
        "evaluation": "left to right; for a[i] = e, a and i are evaluated before e, and the bounds check comes after e",
    },
    "kotlin": {
        "ints": "fixed width, wrapping: Byte 8, Short 16, Int 32, Long 64; Char is no number",
        "division": "/ truncates toward zero, % (rem) has the sign of the dividend; floorDiv rounds down, mod has the "
                    "sign of the divisor; Int.MIN_VALUE / -1 == Int.MIN_VALUE",
        "shifts": "shl, shr, ushr mask the count like Java (& 31, & 63)",
        "index": "from the start only; arrays throw ArrayIndexOutOfBoundsException, lists IndexOutOfBoundsException",
        "bool_is_int": "no",
        "text_mod": "no such operator on String",
        "text_plus": "String + Any? concatenates; Int + String does not compile",
        "null": "only a value of a type T? may be null; !! throws NullPointerException on null; ?. gives null; ?: the "
                "right side on null",
        "char": "Char - Char is Int, Char + Int is Char, c.code is its Int",
        "ranges": "a until b, a..b, a downTo b, step k (k > 0, else IllegalArgumentException)",
        "evaluation": "left to right",
    },
}


def language(name, version):
    """The shared Language for this JVM language. Its rules are stated; today shared/tree.py refuses
    ints="wrap", index="from_start" and bool_is_int=False (Language.check raises Unsupported), and has no field
    `division`; javaport/shared-changes.patch adds it (division="trunc" here) and lifts the refusals.
    Building the object never calls check()."""
    import dataclasses
    errors = JAVA_ERRORS if name == "java" else KOTLIN_ERRORS
    extra = {"division": "trunc"} if "division" in {f.name for f in dataclasses.fields(Language)} else {}
    return Language(name=name, version=version, ints="wrap", index="from_start", text_mod="error", bool_is_int=False,
                    errors=dict(errors), methods={}, only={}, **extra)


# ---- the reference implementation. Python ints are unbounded; these say what the JVM does with them

def wrap(v, bits, signed=True):
    v &= (1 << bits) - 1
    return v - (1 << bits) if signed and v >> (bits - 1) else v


class Raised(Exception):
    """An obligation failed: kind is divisor, index, null, step, size."""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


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


def shl(x, n, bits):
    return wrap(x << (n & (bits - 1)), bits)


def shr(x, n, bits):
    return x >> (n & (bits - 1))


def ushr(x, n, bits):
    return wrap((x & ((1 << bits) - 1)) >> (n & (bits - 1)), bits)


def index(seq, i):
    if not 0 <= i < len(seq):
        raise Raised("index")
    return seq[i]

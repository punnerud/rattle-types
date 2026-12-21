"""The rules of the C subset, each stated, the platform facts they rest on (asked of clang, never assumed), and a
reference implementation of them.

C has no safe subset by itself. So the mapping to the checking tree is the type checker: each piece of undefined
behaviour (UB) that an operator of the subset can have is an obligation in the tree, and whatever the tree cannot say
is refused by name (clower.Refused). How each rule reaches the tree (shared/tree.py, with cport/proposed.py):

  widths            asked of clang (`clang -dM -E`): arm64 macOS is LP64, char is signed. A platform fact, part of the
                    Language's version, so no result crosses to another target
  promotions        never worked out here: clang's AST shows every integer promotion and usual arithmetic conversion
                    as an ImplicitCastExpr, and the lowering follows those nodes one by one
  signed + - *      `Fits(bits, signed, Op)`: the unbounded result must lie in the width. UB, so an obligation of
  unary minus, ++   kind `overflow`, never a Wrap
  unsigned + - *    `Wrap(bits, unsigned, Op)`: defined to wrap
  / and %           `truncdiv`, `truncmod` (toward zero; the divisor obligation is the operator's own). On signed
                    operands that may be the least value and -1: `Choose(r == -1, Fits(neg(l)), truncdiv(l, r))`, since
                    l / -1 is -l; and for %, `Choose(r == -1, mul(Fits(neg(l)), 0), truncmod(l, r))`: INT_MIN % -1 is
                    UB although its value would be 0
  shifts            count: `Fits(5 or 6, unsigned, n, shift)`, that is 0 <= n < width, on signed and unsigned alike.
                    `<<` on a signed value: `Fits(bits - 1, unsigned, shl(x, n), shift)`: the result lies in
                    [0, greatest], which says both that x is not negative and that x * 2^n is representable
                    (C17 6.5.7p4; shifting into the sign bit is UB). One obligation after both operands, as clang checks.
                    `>>` of a negative value is implementation-defined: clang shifts arithmetically, `ashr`
  conversions       to an unsigned type: `Wrap` (defined, modulo 2^N). To a narrower signed type:
                    implementation-defined; clang reduces modulo 2^N, so `Wrap(bits, signed, e)`. To _Bool: `e != 0`
  comparisons       at the type clang's casts give the operands; the result is a bool in the tree and `Prim int` where
                    C uses it as an int. `&&`, `||`, `!`, `?:` test `!= 0`
  index             `a[i]`: 0 <= i < n. n is the constant size of a local array, or what the declaration of an array
                    parameter claims: `T a[static n]` and `T a[n]` (n a parameter or a constant) say "at least n
                    items". The claim is a fact at entry of class `declared` (Function.given), never silent. A pointer
                    parameter with no such claim is a list of unknown length; a null pointer is one of length 0
  uninitialised     a local that may be read before it is assigned: refused. A local array needs an initialiser
  unsequenced       a side effect (=, op=, ++, --) is a statement of its own or a clause of `for`; inside a larger
                    expression it is refused. So no object is modified twice, or modified and read, without a sequence
                    point. A call beside another call or a memory read in one expression is refused too: C leaves
                    their order open
  evaluation order  left to right for operands, and for `a[i] = e` and `a[i] op= e` the right side first: the order
                    clang's code has. C leaves it open; in the subset it only decides which of two failing
                    obligations is met first
"""
import os
import re
import subprocess
from pathlib import Path

from shared.tree import Language

CLANG = "/usr/bin/clang"
ROOT = Path(__file__).resolve().parent.parent
SCRATCH = ROOT / "scratch" / "cport"
TMP = Path("/Volumes/StorSSD/cache/cport-tmp")

_PLATFORM = {}


def clang_env():
    TMP.mkdir(parents=True, exist_ok=True)
    return {**os.environ, "TMPDIR": str(TMP), "ASAN_OPTIONS": "detect_leaks=0:abort_on_error=0:allocator_may_return_null=1",
            "UBSAN_OPTIONS": "print_stacktrace=0"}


def platform(target=()):
    """What clang says of its target: {"version", "target", "bits": {type name: bits}, "char_signed", "model"}.
    target: the flags that choose another target than the host (("-target", "aarch64-linux-musl")), for a corpus
    that is written for one."""
    target = tuple(target)
    if target not in _PLATFORM:
        v = subprocess.run([CLANG, *target, "--version"], capture_output=True, text=True, check=True, env=clang_env()).stdout
        version = v.splitlines()[0].strip()
        triple = re.search(r"Target: (\S+)", v).group(1)
        m = subprocess.run([CLANG, *target, "-dM", "-E", "-x", "c", "/dev/null"], capture_output=True, text=True, check=True, env=clang_env()).stdout
        macros = dict(re.findall(r"#define (\w+) ?(.*)", m))
        char = int(macros["__CHAR_BIT__"])
        size = {t: int(macros[f"__SIZEOF_{n}__"]) * char for t, n in
                (("short", "SHORT"), ("int", "INT"), ("long", "LONG"), ("long long", "LONG_LONG"), ("pointer", "POINTER"))}
        size["char"] = char
        model = "LP64" if "__LP64__" in macros else "ILP32" if size["long"] == 32 and size["pointer"] == 32 else "other"
        _PLATFORM[target] = {"version": version, "target": triple, "bits": size, "char_signed": "__CHAR_UNSIGNED__" not in macros,
                             "model": model, "stdc": macros.get("__STDC_VERSION__", "")}
    return _PLATFORM[target]


# ---- types. An integer type is ("int", bits, signed); the others ("bool",), ("void",), ("ptr", item), ("arr", item, n),
# ("struct", name)
BOOL, VOID = ("bool",), ("void",)


def int_types(target=()):
    """{clang's spelling of a builtin integer type: ("int", bits, signed)} on this target."""
    p = platform(target)
    b = p["bits"]
    out = {"char": ("int", b["char"], p["char_signed"]), "signed char": ("int", b["char"], True), "unsigned char": ("int", b["char"], False)}
    for t in ("short", "int", "long", "long long"):
        out[t] = ("int", b[t], True)
        out["unsigned " + t] = ("int", b[t], False)
    return out


def limits(t):
    """(least, greatest) value of an integer type, or (0, 1) of _Bool."""
    if t == BOOL:
        return 0, 1
    _, bits, signed = t
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)


ERRORS = {  # what a failed obligation is in C: undefined behaviour. The text is what the sanitizers call it
    "divisor": "undefined behaviour: division by zero",
    "shift": "undefined behaviour: shift by a negative count or by the width or more, or a left shift of a negative "
             "value or into the sign bit",
    "index": "undefined behaviour: access outside the array",
    "overflow": "undefined behaviour: signed integer overflow",
}

RULES = {
    "ints": "fixed width, taken from clang for the target; signed overflow is UB (an obligation), unsigned wraps",
    "division": "/ truncates toward zero, % has the sign of the dividend; by zero is UB; least / -1 and least % -1 are UB",
    "shifts": "count < 0 or >= width is UB for every type; << of a negative signed value, or one whose result is not "
              "representable, is UB; >> of a negative value is implementation-defined, arithmetic in clang",
    "narrowing": "to unsigned: modulo 2^N (defined). To signed: implementation-defined; clang: modulo 2^N",
    "index": "from the start only: 0 <= i < n; the length of an array parameter is a declared claim",
    "bool_is_int": "no: _Bool holds 0 or 1 and converts by != 0; a comparison is a bool that C reads as int through Prim int",
    "promotion": "as clang's AST shows it: every ImplicitCastExpr is lowered, none is inferred",
    "uninitialised": "refused: a local that may be read before it is assigned; a local array without an initialiser",
    "unsequenced": "refused: a side effect inside a larger expression",
    "evaluation": "operands left to right; the right side of an assignment to a[i] before a and i (clang's order)",
}


def language():
    """The shared Language for C on this target. Building it never calls check(): today's shared refuses the
    obligation kind `overflow` until cport/shared-changes.patch is in."""
    import dataclasses
    from shared import tree as T
    p = platform()
    errors = {k: v for k, v in ERRORS.items() if k in T.OBLIGATIONS}
    return Language(name="c", version=f"{p['version']}; {p['target']}; {p['model']}", ints="wrap", index="from_start",
                    text_mod="error", bool_is_int=False, division="trunc", errors=errors, methods={}, only={})


# ---- the reference implementation: what the nodes mean. Python ints are unbounded

class Raised(Exception):
    """An obligation failed: kind is divisor, shift, index or overflow."""

    def __init__(self, kind):
        super().__init__(kind)
        self.kind = kind


def wrap(v, bits, signed=True):
    v &= (1 << bits) - 1
    return v - (1 << bits) if signed and v >> (bits - 1) else v


def fits(v, bits, signed=True):
    lo, hi = limits(("int", bits, signed))
    return lo <= v <= hi


def truncdiv(a, b):
    if b == 0:
        raise Raised("divisor")
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def truncmod(a, b):
    if b == 0:
        raise Raised("divisor")
    return a - b * truncdiv(a, b)

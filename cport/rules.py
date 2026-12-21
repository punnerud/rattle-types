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

Structs and pointers to structs (the record model of shared/tree.py: Record, Field, Ref, NonNil). A function that the
rules above lower is lowered exactly as before (a struct of integers by value is one variable per field); only a
function that they refuse is tried again with every struct as a record:

  struct values     a struct is a VALUE: a variable holds its own record, and every copy is a new `Record` of the
                    fields read: an initialiser from another struct, an argument, a result, a by-value parameter
                    at entry. An assignment to a struct that exists (`s = t`, `*p = *q`, `p->in = s`) is a store
                    into each of its fields, since other pointers to it must see the change
  fields            `Field(e, "S.f", class, kind)`; kind is int, bool, ref (a pointer to a struct) or record (a
                    struct held by value inside this one)
  null              `p->f` and `*p` are `NonNil(p)`: an obligation of kind `nil`. NULL is `Const(None)`;
                    `p == q`, `p != NULL`, `!p`, `if (p)` are `same` / `notsame`
  address           `&x` is `Ref(x)`, only of a struct variable that lives for the whole call (a parameter, or a
                    local of the function's outermost block)
  lifetime          a pointer that may hold the address of a local (tracked through the local pointer variables,
                    without regard to order) is never returned, never stored in a field, and passed only to a
                    function of the same file that is lowered and keeps that parameter nowhere (does not return
                    it, store it in a field, or pass it on to a function that may). So no field ever holds the
                    address of a local, and no pointer outlives what it points to
  alias classes     C's effective-type rule (C17 6.5p7), which says what a store through one pointer may change
                    behind another: integer fields by width, signed and unsigned together (`i16`, `i32`, `i64`);
                    every character type `?` (a char lvalue may alias anything); `_Bool` is `bool`; every pointer is
                    `ptr`; a struct held by value is `rec` (nothing is ever stored to that place as a whole: a
                    struct assignment is a store to each field)
  order             `p->f = e` and `p->f op= e`: e first, then p (clang's order). `*p = e` for a struct: p first.
                    A struct argument read through a pointer is loaded when the call is made, after the other
                    arguments (clang passes it uncopied), so it is refused before an argument that can fail, and a
                    struct read counts as a memory read beside a call
  uninitialised     `struct S s;` is a record whose fields count as unassigned one by one: reading a field, or the
                    whole struct, before every field read is assigned is refused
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
    "nil": "undefined behaviour: a null pointer to a struct is dereferenced",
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
    "structs": "a value: every copy is a new record of the fields read; an assignment to an existing struct stores each field",
    "null": "p->f and *p on a pointer to a struct: an obligation of kind nil; NULL is none, pointers compare by identity",
    "address": "&x only of a struct variable that lives for the whole call (a parameter or a local of the outermost block)",
    "lifetime": "a pointer that may hold the address of a local is never returned or stored in a field, and is passed only "
                "to a lowered function of the same file that keeps that parameter nowhere",
    "alias classes": "C's effective-type rule: integers by width, signed and unsigned together (i16, i32, i64); every "
                     "character type ? (aliases anything); _Bool bool; every pointer ptr; a struct held by value rec",
}


def alias_class(ty, target=()):
    """The alias class of a place of this type (tree.Field.cls): which stores may change it. C17 6.5p7: an object is
    accessed through its own type, the signed or unsigned version of it, or a character type. Integer types of one
    width share a class (more than C asks: long and long long are apart in C), so nothing is kept that C lets a
    store change."""
    if ty == BOOL:
        return "bool"
    if ty[0] == "int":
        return "?" if ty[1] == platform(target)["bits"]["char"] else f"i{ty[1]}"
    if ty[0] == "ptr":
        return "ptr"
    if ty[0] == "struct":
        return "rec"
    raise ValueError(ty)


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
    """An obligation failed: kind is divisor, shift, index, overflow or nil."""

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

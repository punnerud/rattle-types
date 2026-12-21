"""The C rules against the real thing: compiled C under the sanitizers, and a plain -O2 build.

Functions of the subset are written to one C file per batch (edge cases aimed at one rule each, and random
programs). The same file is parsed by clang (cdump), lowered (clower) and run by the reference evaluator (evaluate)
with every obligation watched. A second file includes it and adds a driver: one stub per (function, input), and a
main that runs the stubs whose numbers it reads from standard input. The driver is compiled twice:

  san     -O0 -fsanitize=undefined,address -fno-sanitize-recover=all: each undefined behaviour is a trap. Arrays are
          handed over between poisoned guard regions of 64 KiB, so that an index outside the array is a trap as well
  plain   -O2, no sanitizer: run only on the inputs where the evaluator met no failed obligation

The two sides must agree on every input:
  the evaluator ends with a failed obligation of kind K  <=>  san traps with a report of kind K
  the evaluator gives a value (and the arrays' contents)  <=>  san and plain print the same
A trap ends the process, which is started again at the next stub: one process per trap, not per run.

Structs: a run has a pool of structs that the stub builds (`Input.pool`); a pointer argument, and a pointer field, is
NULL or the address of one of them, and two pointer parameters often get the same one. After the call the stub prints
every field of every struct of the pool (a pointer as the number of the struct it points to), and the evaluator must
agree on all of it. A run "exercised aliasing" if a field was read through another reference than the one it was last
written through (evaluate.Run.alias).

    python3 -m cport.harness [--programs N] [--runs M] [--seed S] [--batch B] [--fault NAME]
"""
import argparse
import collections
import json
import random
import re
import subprocess
import sys
import time

from .cdump import Unit
from .clower import functions
from .evaluate import Rec, Run
from .planted import ACTIVE
from .rules import CLANG, SCRATCH, clang_env, int_types, limits, platform

GUARD = 65536                    # bytes poisoned on each side of an array
I32, I64 = 2**31, 2**63
PRELUDE = "#include <stddef.h>\nstruct S { int x; unsigned char y; long z; };\nenum Tone { LOW, MID = 5, HIGH };\nstatic const int LIMIT = 7;\n" \
          "struct N { int v; unsigned char tag; long w; _Bool on; struct N *next; };\n" \
          "struct P { short a; struct S in; struct N *link; unsigned int u; };\n"
STRUCT_S = [("x", "int"), ("y", "unsigned char"), ("z", "long")]
RECORDS = {"S": STRUCT_S,                     # the structs of the prelude: a value is a tuple in this order, a struct
           "N": [("v", "int"), ("tag", "unsigned char"), ("w", "long"), ("on", "_Bool"), ("next", "struct N *")],   # inside it a
           "P": [("a", "short"), ("in", "struct S"), ("link", "struct N *"), ("u", "unsigned int")]}               # tuple, a pointer
                                              # None or the number of a struct of the run's pool


class Input(tuple):
    """The arguments of one run. pool: the structs that exist for it, [(struct name, value)]."""
    pool = ()


def W(pool, *args):
    x = Input(args)
    x.pool = tuple(pool)
    return x


KINDS = (  # a sanitizer report -> the kind of obligation. The first that matches; a run stops at its first report
    (re.compile(r"runtime error: member access within null pointer of type|runtime error: (load of|store to) null pointer of type '(const )?struct "
                r"|AddressSanitizer: SEGV on unknown address 0x0+ \("), "nil"),      # a whole struct read through NULL has no
                                                                                      # check of UBSan's: it faults at address 0
    (re.compile(r"runtime error: signed integer overflow|runtime error: negation of|runtime error: division of .* cannot be represented"), "overflow"),
    (re.compile(r"runtime error: division by zero"), "divisor"),
    (re.compile(r"runtime error: shift exponent|runtime error: left shift of"), "shift"),
    (re.compile(r"runtime error: index -?\d+ out of bounds|runtime error: variable length array bound|runtime error: (load|store).* null pointer"
                r"|runtime error: pointer index expression|runtime error: applying (non-)?zero offset"
                r"|runtime error: (addition|subtraction) of unsigned offset"), "index"),
    (re.compile(r"AddressSanitizer: (use-after-poison|heap-buffer-overflow|stack-buffer-overflow|stack-buffer-underflow|global-buffer-overflow|SEGV|BUS)"), "index"),
)

# ---- edge cases: (name, result type, parameters, body, inputs). An array argument is a list; its length parameter
# is given as an ordinary argument and must be the list's length where the test wants the claim to be true
EDGE = [
    ("add", "int", "int a, int b", "return a + b;", [(I32 - 1, 1), (-I32, -1), (I32 - 1, -1), (3, 4)]),
    ("sub", "int", "int a, int b", "return a - b;", [(-I32, 1), (0, -I32), (I32 - 1, -1), (-1, -I32)]),
    ("mul", "int", "int a, int b", "return a * b;", [(65536, 65536), (-I32, -1), (46341, 46341), (46340, 46340), (-I32, 1)]),
    ("ladd", "long", "long a, long b", "return a + b;", [(I64 - 1, 1), (-I64, -1), (I32, I32)]),
    ("lmul", "long", "long a, long b", "return a * b;", [(2**32, 2**32), (2**31, 2**31), (-I64, -1)]),
    ("uadd", "unsigned int", "unsigned int a, unsigned int b", "return a + b;", [(2**32 - 1, 1), (2**32 - 1, 2**32 - 1), (3, 4)]),
    ("usub", "unsigned int", "unsigned int a, unsigned int b", "return a - b;", [(0, 1), (5, 7), (7, 5)]),
    ("umul", "unsigned long", "unsigned long a, unsigned long b", "return a * b;", [(2**63, 2), (2**32, 2**32), (3, 5)]),
    ("neg", "int", "int a", "return -a;", [(-I32,), (I32 - 1,), (0,)]),
    ("uneg", "unsigned int", "unsigned int a", "return -a;", [(1,), (0,), (2**32 - 1,)]),
    ("inv", "unsigned int", "unsigned int a, int b", "return ~a + (unsigned int) ~b;", [(0, 0), (5, -1), (2**32 - 1, I32 - 1)]),
    ("charsum", "int", "char a, char b", "return a + b;", [(127, 127), (-128, -128), (100, 27)]),
    ("charwrap", "char", "char a, char b", "char c = a + b; return c;", [(127, 127), (-128, -128), (100, 27), (100, 28)]),
    ("ucharsum", "int", "unsigned char a, unsigned char b", "return a + b;", [(255, 255), (200, 100)]),
    ("ucharshift", "int", "unsigned char a", "return a << 24;", [(127,), (128,), (255,), (1,)]),
    ("shortmul", "int", "short a, short b", "return a * b;", [(32767, 32767), (-32768, -32768), (-32768, 32767)]),
    ("ushortmul", "int", "unsigned short a, unsigned short b", "return a * b;", [(65535, 65535), (46341, 46341), (46340, 46340)]),
    ("ucompare", "int", "int a, unsigned int b", "return a < b;", [(-1, 1), (1, 2), (-1, 2**32 - 1), (0, 0)]),
    ("lcompare", "int", "long a, unsigned int b", "return a < b;", [(-1, 1), (1, 2), (2**32, 2**32 - 1)]),
    ("ulcompare", "int", "long a, unsigned long b", "return a < b;", [(-1, 1), (1, 2), (-I64, 0)]),
    ("uccompare", "int", "signed char a, unsigned char b", "return a < b;", [(-1, 1), (-128, 255), (5, 4)]),
    ("mixed", "long", "int a, unsigned int b", "return a + b;", [(-1, 0), (-1, 1), (5, 2**32 - 1)]),
    ("mixedl", "long", "int a, long b", "return a * b;", [(I32 - 1, I32 - 1), (-I32, -I32), (I32 - 1, 2**33)]),
    ("div", "int", "int a, int b", "return a / b;", [(-I32, -1), (7, -2), (-7, 2), (-7, -2), (7, 0), (0, -1), (I32 - 1, -1), (-I32, 1)]),
    ("rem", "int", "int a, int b", "return a % b;", [(-I32, -1), (7, -2), (-7, 2), (-7, -2), (5, 0), (-1, I32 - 1), (-I32, 1), (-I32 + 1, -1)]),
    ("ldiv", "long", "long a, long b", "return a / b;", [(-I64, -1), (7, -2), (-7, 2), (I64 - 1, -1), (3, 0)]),
    ("lrem", "long", "long a, long b", "return a % b;", [(-I64, -1), (-7, 2), (7, -2), (3, 0)]),
    ("udiv", "unsigned int", "unsigned int a, unsigned int b", "return a / b + a % b;", [(2**32 - 1, 2**32 - 1), (7, 2), (7, 0), (2**31, 2**32 - 1)]),
    ("divexpr", "int", "int a, int b, int c", "return (a + 1) / (b - c);", [(I32 - 1, 1, 0), (-I32 - 1 + I32, 3, 3), (-I32 + -1 + 1, 0, 1), (8, 5, 3)]),
    ("remexpr", "int", "int a, int b, int c", "return (a - 1) % (b * c);", [(-I32 + 1, 1, -1), (9, 2, 2), (-I32, 1, 1), (5, 0, 9), (5, 65536, 65536)]),
    ("divconst", "int", "int a", "return a / 2 + a % 10 + a / -3;", [(-I32,), (I32 - 1,), (-7,), (7,)]),
    ("divneg1", "int", "int a", "return a / -1;", [(-I32,), (5,), (-I32 + 1,)]),
    ("chardiv", "int", "signed char a, signed char b", "return a / b + a % b;", [(-128, -1), (7, 0), (-7, 2)]),
    ("shl", "int", "int a, int b", "return a << b;", [(1, 31), (1, 30), (1, 32), (1, 33), (1, -1), (-1, 0), (-1, 1), (3, 30), (0, 31), (0, 32), (I32 - 1, 0)]),
    ("shr", "int", "int a, int b", "return a >> b;", [(-I32, 31), (-I32, 32), (-8, 1), (-8, -1), (I32 - 1, 30), (-1, 31), (1, 32), (0, 32)]),
    ("ushl", "unsigned int", "unsigned int a, int b", "return a << b;", [(1, 31), (3, 31), (1, 32), (1, -1), (2**32 - 1, 4)]),
    ("ushr", "unsigned int", "unsigned int a, int b", "return a >> b;", [(2**32 - 1, 31), (2**32 - 1, 32), (2**31, 1), (8, -1)]),
    ("lshl", "long", "long a, int b", "return a << b;", [(1, 63), (1, 62), (1, 64), (1, 32), (1, -1), (-1, 1)]),
    ("lshr", "long", "long a, long b", "return a >> b;", [(-I64, 63), (-I64, 64), (-8, 65), (-1, -1), (-8, 2)]),
    ("shlcount", "int", "int a, unsigned long b", "return a << b;", [(1, 2**63), (1, 31), (1, 30), (2, 2**32)]),
    ("shlconst", "int", "int a", "return (a << 3) + (1 << 30) + (a >> 31);", [(I32 // 8,), (I32 // 8 - 1,), (-1,), (5,)]),
    ("toschar", "int", "int a", "return (signed char) a;", [(128,), (255,), (-129,), (127,), (-128,), (256,)]),
    ("toint", "int", "long a", "return (int) a;", [(2**31,), (2**32 + 5,), (-2**31 - 1,), (I64 - 1,), (-I64,)]),
    ("toushort", "int", "int a", "return (unsigned short) a;", [(-1,), (65536,), (65,), (-I32,)]),
    ("toshort", "int", "unsigned int a", "short s = a; return s;", [(32768,), (65535,), (2**32 - 1,), (7,)]),
    ("tounsigned", "unsigned long", "int a", "return a;", [(-1,), (-I32,), (5,)]),
    ("tobool", "int", "int a, long b", "_Bool x = a; _Bool y = b; return x + y + (_Bool) 256;", [(0, 0), (2, 2**40), (-1, 0), (256, 1)]),
    ("boolret", "_Bool", "int a", "return a & 6;", [(1,), (2,), (8,), (-1,)]),
    ("boolparam", "int", "_Bool a, _Bool b", "return a + b + (a && b) + !a;", [(0, 0), (1, 0), (1, 1)]),
    ("inc", "int", "int a", "int x = a; x++; ++x; return x;", [(I32 - 1,), (I32 - 2,), (-1,), (I32 - 3,)]),
    ("dec", "int", "int a", "int x = a; x--; return x;", [(-I32,), (0,)]),
    ("shortinc", "short", "short a", "short s = a; s++; return s;", [(32767,), (-1,)]),
    ("uinc", "unsigned int", "unsigned int a", "unsigned int u = a; u++; u--; u--; return u;", [(2**32 - 1,), (0,), (9,)]),
    ("ucharinc", "int", "unsigned char a", "unsigned char c = a; c++; return c;", [(255,), (7,)]),
    ("compound", "int", "int a, int b", "int x = a; x *= b; x += 1; return x;", [(65536, 65536), (I32 - 1, 1), (3, 4)]),
    ("ccompound", "int", "int a", "signed char x = (signed char) a; x += 100; return x;", [(100,), (27,), (-128,), (28,)]),
    ("ccompound2", "int", "signed char a, long b", "signed char x = a; x *= b; x -= b; return x;", [(100, 3), (-128, -1), (5, 2**40), (5, I64 - 1)]),
    ("ucompound", "unsigned int", "unsigned char a, int b", "unsigned char c = a; c <<= b; c >>= 1; c /= 3; return c;", [(255, 1), (255, 8), (1, 31), (1, 32), (9, 0)]),
    ("shcompound", "int", "int a, int b", "int x = a; x <<= b; x >>= b; x %= b; return x;", [(1, 30), (1, 31), (3, 0), (-1, 1), (5, 2)]),
    ("index", "int", "int n, int xs[static n], int i", "return xs[i];", [(3, [1, 2, 3], 0), (3, [1, 2, 3], 2), (3, [1, 2, 3], 3), (3, [1, 2, 3], -1), (1, [9], 1), (3, [1, 2, 3], 7)]),
    ("indexplain", "int", "int n, int xs[n], long i", "return xs[i];", [(2, [1, 2], 1), (2, [1, 2], 2), (2, [1, 2], -1)]),
    ("indexconst", "int", "int xs[static 4], int i", "return xs[i] + xs[3];", [([1, 2, 3, 4], 0), ([1, 2, 3, 4], 4), ([1, 2, 3, 4], -1)]),
    ("deref", "int", "int n, int xs[static n]", "*xs = *xs + 1; return *xs;", [(2, [5, 6]), (1, [I32 - 1])]),
    ("bound", "int", "int n, int xs[static n]", "return n;", [(1, [4]), (0, []), (-1, []), (-I32, [])]),
    ("boundlong", "int", "unsigned long n, char xs[n]", "return xs[n - 1];", [(1, [4]), (0, []), (3, [1, 2, 3])]),
    ("store", "int", "int n, int xs[static n], int i", "xs[i] = 9; return xs[0];", [(2, [1, 2], 1), (2, [1, 2], 2), (2, [1, 2], -1), (2, [1, 2], 0)]),
    ("charstore", "int", "int n, unsigned char xs[static n], int v", "xs[0] = v; xs[n - 1] += 200; return xs[0] + xs[n - 1];", [(2, [1, 100], 300), (1, [0], -1), (3, [1, 2, 55], 7)]),
    ("local", "int", "int i, int v", "int b[4] = {1, 2}; b[i] = v; return b[0] + b[1] + b[2] + b[3];", [(0, 5), (3, 5), (4, 5), (-1, 5)]),
    ("localread", "long", "int i", "long b[3] = {10, 20, 30}; return b[i];", [(0,), (2,), (3,), (-1,), (I32 - 1,)]),
    ("order", "int", "int n, int xs[static n], int a, int b", "xs[a / b] = xs[a + 5]; return 0;", [(2, [1, 2], 1, 0), (2, [1, 2], 1, 1), (8, [1, 2, 3, 4, 5, 6, 7, 8], 2, 0), (8, [1, 2, 3, 4, 5, 6, 7, 8], 2, 1)]),
    ("order2", "int", "int n, int xs[static n], int a, int b", "xs[a] += a / b; return xs[0];", [(2, [1, 2], 9, 0), (2, [1, 2], 1, 1), (2, [1, 2], 9, 3), (2, [I32 - 1, 2], 0, 1)]),
    ("order3", "int", "int n, int xs[static n], int a, int b", "return (a / b) + xs[a] + (a << b);", [(2, [1, 2], 9, 0), (2, [1, 2], 9, 1), (2, [1, 2], 1, 40), (2, [1, 2], 1, 3)]),
    ("order4", "int", "int n, int xs[static n], int a, int b", "xs[a + b] *= xs[a - b]; xs[a]++; return xs[a];", [(3, [3, 4, 5], 1, 1), (3, [3, 4, 5], 2, 1), (3, [65536, 4, 65536], 1, 1), (3, [1, I32 - 1, 1], 1, 0)]),
    ("sum", "int", "int n, int xs[static n]", "int s = 0; for (int i = 0; i < n; i++) s += xs[i]; return s;", [(2, [I32 - 1, 1]), (3, [1, 2, 3]), (1, [7])]),
    ("down", "int", "int n, int xs[static n]", "int s = 0; for (int i = n - 1; i >= 0; i -= 2) s = s * 3 + xs[i]; return s;", [(5, [1, 2, 3, 4, 5]), (1, [7])]),
    ("downto", "int", "int n, int xs[static n]", "int s = 0; for (int i = n - 1; i > -1; i--) s = s * 2 + xs[i]; return s;", [(4, [1, 2, 3, 4]), (1, [7])]),
    ("closed", "int", "int a", "int s = 0; for (int i = 0; i <= a; i++) s += i; return s;", [(0,), (10,), (-1,)]),
    ("forout", "int", "int a", "int i; int s = 0; for (i = 0; i < a; i++) { if (i == 3) continue; s += i; } return s + i;", [(0,), (6,), (-1,)]),
    ("fortwo", "int", "int a", "int s = 0; int j = a; for (int i = 0; i < 5; i++, j--) { if (j % 2 == 0) continue; s += j; } return s;", [(10,), (-I32 + 3,), (0,)]),
    ("contin", "int", "", "int s = 0; for (int i = 0; i < 6; i += 1) { if (i % 2 == 0) continue; s += i; } return s;", [()]),
    ("dowhile", "int", "int a", "int i = a; do { i -= 3; } while (i > 0); return i;", [(10,), (0,), (-5,), (-I32 + 2,)]),
    ("docontinue", "int", "int a", "int i = a; int s = 0; do { i--; if (i % 2) continue; s += i; } while (i > 0); return s;", [(10,), (0,), (-5,)]),
    ("whilebreak", "int", "int a", "int i = 0; while (1) { if (i * i > a) break; i++; } return i;", [(10,), (0,), (-5,), (99,)]),
    ("forever", "int", "int a", "int i = a; for (;;) { i /= 2; if (!i) return 7; }", [(10,), (0,), (-5,)]),
    ("switch", "int", "int a", "int r = 0; switch (a) { case 1: r = 10; break; case 2: case 3: r = 20; break; case -1: return 5; default: r = a; } return r;",
     [(1,), (2,), (3,), (-1,), (9,)]),
    ("switchblock", "int", "int a", "int r = 0; switch (a) { case 1: { int t = a + 1; r = t; break; } case 2: { { r = 7; } break; } default: { r = -a; } } return r;",
     [(1,), (2,), (3,), (-I32,)]),
    ("switchexpr", "int", "int a, int b", "int r = 1; switch (a / b) { default: r = 9; break; case 0: r = 2; break; case LIMIT: r = 3; } return r;",
     [(1, 0), (1, 2), (14, 2), (5, 5)]),
    ("switchloop", "int", "int a", "int s = 0; for (int i = 0; i < a; i++) { switch (i & 3) { case 0: continue; case 1: s += 1; break; default: s += i; } s *= 2; } return s;",
     [(0,), (5,), (9,)]),
    ("switchchar", "int", "unsigned char c, long v", "switch (c) { case 'a': return 1; case 255: return 2; } switch (v) { case -1: return 3; case 4294967296: return 4; } return 0;",
     [(97, 0), (255, 0), (0, -1), (0, 2**32), (0, 0)]),
    ("enumuse", "int", "int a", "enum Tone t = (enum Tone) a; if (t == HIGH) return 1; return t < MID ? -1 : (int) t + LIMIT;", [(6,), (0,), (5,), (-1,), (7,)]),
    ("structuse", "long", "struct S q, int a", "struct S r = {a, 300, 2}; struct S t; t = q; t.y += r.y; r.z *= t.z; r = t; return r.x + r.y + r.z + q.y;",
     [((1, 2, 3), 4), ((I32 - 1, 255, I64 - 1), 0), ((0, 0, 2**62), 1)]),
    ("structover", "int", "struct S q", "q.x += 1; q.y += 1; return q.x + q.y;", [((I32 - 1, 0, 0),), ((5, 255, 0),)]),
    ("cond", "int", "int a", "return a < 0 ? -a : a;", [(-I32,), (-3,), (4,)]),
    ("guard", "int", "int a, int b", "return b != 0 && a / b > 1;", [(4, 0), (4, 2), (-I32, -1), (9, 2)]),
    ("guard2", "int", "int a, int b", "return b == 0 || b == -1 ? 0 : a % b;", [(4, 0), (-I32, -1), (9, 2), (-9, 2)]),
    ("logic", "int", "int a, int b", "return (a || b) + (a && !b) * 2 + !!a * 4 + (a > b) * 8 + (a == b) * 16;", [(0, 0), (1, 0), (0, 5), (7, 7), (-1, 3)]),
    ("sizes", "int", "", "int b[5] = {0}; return sizeof(int) + sizeof(long) * 10 + sizeof b * 100 + sizeof(short) * 10000 + (int) sizeof(char);", [()]),
    ("constglobal", "int", "int a", "return a * LIMIT + MID;", [(3,), (I32 // 7 + 1,), (-5,)]),
    ("late", "int", "int a", "int x; int y; if (a > 0) { x = 1; y = a; } else { x = 2; y = -1; } return x + y;", [(5,), (-5,), (I32 - 1,)]),
    ("bits", "long", "int a, unsigned int b, long c", "return (a & b) + (a | c) + (a ^ c) + ~a + (b ^ 1U) + (c & 255);", [(-1, 5, 7), (I32 - 1, 2**32 - 1, -I64), (0, 0, 0), (-5, 2**31, 2**40)]),
    ("charlit", "int", "char c", "return c - '0' + ('z' - 'a') + (c >= 'a' && c <= 'z');", [(48,), (57,), (97,), (-128,)]),
    ("ulong", "unsigned long", "unsigned long a, long b", "return a * 3 + b - (a > b);", [(2**64 - 1, -1), (2**63, 2**62), (1, 1)]),
    ("llong", "long long", "long long a, int b", "return a * b - b;", [(2**40, 2**22), (2**40, 2**23), (-I64, 1), (-I64, -1)]),
    ("ternarymix", "long", "int a, unsigned int b, long c", "return a ? b : c;", [(1, 2**32 - 1, -1), (0, 5, -1), (0, 5, -I64)]),
    ("ternaryint", "int", "int a, unsigned int b", "return (a ? a : b) < 0;", [(-1, 0), (0, 2**32 - 1), (5, 5)]),
    ("callee", "int", "int n, int xs[static n], int i", "xs[0] += 1; return xs[i] * 2;", [(2, [1, 2], 1), (2, [I32 - 1, 2], 0), (2, [1, 2], 2)]),
    ("caller", "int", "int n, int xs[static n], int i", "int r = callee(n, xs, i); r += xs[0]; return r + callee(n, xs, 0);", [(2, [1, 2], 1), (2, [1, 2], 5), (2, [I32 // 2, 2], 1), (2, [I32 - 2, 2], 1)]),
    ("voidcall", "void", "int n, int xs[static n], int v", "if (v < 0) return; xs[0] = v + 1;", [(1, [0], 5), (1, [0], -5), (1, [0], I32 - 1)]),
    ("usevoid", "int", "int n, int xs[static n], int v", "voidcall(n, xs, v); voidcall(n, xs, v + v); return xs[0];", [(1, [0], 5), (1, [0], -5), (1, [0], I32 // 2), (1, [0], I32 // 2 + 1)]),
    ("expect", "int", "int a, int b", "if (__builtin_expect(b == 0, 0)) return -1; return a / b;", [(1, 0), (7, 2), (-I32, -1)]),
]


def N(v=0, tag=0, w=0, on=0, nxt=None):
    return ("N", (v, tag, w, on, nxt))


def P(a=0, s=(0, 0, 0), link=None, u=0):
    return ("P", (a, s, link, u))


ONE, TWO = [N(5, 7, 9, 1)], [N(5, 7, 9, 1), N(3, 250, -4, 0)]
LIST = [N(1, 0, 0, 0, 1), N(2, 0, 0, 1, 2), N(I32 - 4, 0, 0, 0, None)]
# structs and pointers to structs. In an input a pointer is the number of a struct of the pool, or None for NULL
EDGE += [
    ("rget", "int", "struct N *p", "return p->v;", [W(ONE, 0), W(ONE, None)]),
    ("rstar", "long", "struct N *p", "return (*p).w + (*p).tag;", [W(ONE, 0), W(ONE, None)]),
    ("rset", "void", "struct N *p, int a, int b", "p->v = a / b;", [W(ONE, 0, 7, 2), W(ONE, None, 7, 0), W(ONE, None, 7, 2), W(ONE, 0, 7, 0), W(ONE, 0, -I32, -1)]),
    ("rsetall", "void", "struct N *p, int a", "p->v = a; p->tag = a; p->w = a; p->on = a; p->next = p;", [W(ONE, 0, 300), W(ONE, 0, 0), W(ONE, None, 1)]),
    ("rcompound", "int", "struct N *p, int a, int b", "p->v += a / b; p->tag += 200; p->w -= a; return p->v;",
     [W(ONE, 0, 7, 2), W(ONE, None, 7, 0), W(ONE, None, 7, 1), W([N(I32 - 1)], 0, 7, 7), W(ONE, 0, I32 - 1, 1)]),
    ("rshift", "long", "struct N *p, int b", "p->w <<= b; return p->w;", [W(ONE, 0, 2), W(ONE, None, 64), W(ONE, 0, 64), W(ONE, 0, -1), W([N(0, 0, -1)], 0, 1)]),
    ("rdiv", "int", "struct N *p, int b", "p->v /= b; p->v %= b; return p->v;", [W(ONE, 0, 2), W(ONE, None, 0), W(ONE, 0, 0), W([N(-I32)], 0, -1)]),
    ("rinc", "int", "struct N *p", "p->v++; --p->tag; p->w--; return p->v + p->tag;", [W(ONE, 0), W(ONE, None), W([N(I32 - 1)], 0), W([N(0, 0, -I64)], 0)]),
    ("rbool", "int", "struct N *p, int a", "p->on = a; _Bool b = p->on; return b + p->on;", [W(ONE, 0, 256), W(ONE, 0, 0), W(ONE, None, 0)]),
    ("rcopy", "int", "struct N *p", "struct N c = *p; c.v++; return c.v + p->v;", [W(ONE, 0), W(ONE, None), W([N(I32 - 1)], 0)]),
    ("rassign", "int", "struct N *p, struct N *q", "*p = *q; p->v++; return q->v;",
     [W(TWO, 0, 1), W(TWO, 0, 0), W(TWO, None, 1), W(TWO, 0, None), W(TWO, None, None), W([N(I32 - 1)], 0, 0)]),
    ("rassign2", "int", "struct N *p, struct N *q", "struct N c; c = *p; *q = c; c.v = 9; return q->v + p->v;", [W(TWO, 0, 1), W(TWO, 1, 1), W(TWO, None, 1), W(TWO, 0, None)]),
    ("probe", "int", "struct N *p, struct N *q", "p->v = 1; q->v = 0; return 10 / p->v;", [W(TWO, 0, 1), W(TWO, 0, 0), W(TWO, 1, 0), W(TWO, None, 0), W(TWO, 0, None)]),
    ("probewidth", "int", "struct N *p, struct N *q", "p->v = 1; q->w = 0; return 10 / p->v;", [W(TWO, 0, 1), W(TWO, 0, 0)]),
    ("probechar", "int", "struct N *p, struct N *q", "p->v = 1; q->tag = 0; return 10 / p->v;", [W(TWO, 0, 1), W(TWO, 0, 0)]),
    ("probebool", "int", "struct N *p, struct N *q", "p->on = 1; q->on = 0; return 10 / p->on;", [W(TWO, 0, 1), W(TWO, 0, 0)]),
    ("probelong", "long", "struct N *p, struct N *q", "p->w = 2; q->w = 0; return 10 / p->w;", [W(TWO, 0, 1), W(TWO, 0, 0)]),
    ("probeptr", "int", "struct N *p, struct N *q", "if (p->next != NULL) { q->next = NULL; return p->next->v; } return -1;",
     [W(LIST, 0, 1), W(LIST, 0, 0), W(LIST, 2, 0), W(LIST, 1, 1)]),
    ("probelocal", "int", "struct N *p, int a", "struct N s = {a, 1, 2, 1, NULL}; struct N *t = a ? &s : p; s.v = 1; t->v = 0; return 10 / s.v;",
     [W(ONE, 0, 0), W(ONE, 0, 1), W(ONE, None, 0), W(ONE, None, 5)]),
    ("probecopy", "int", "struct N *p", "struct N c = *p; c.v = 1; p->v = 0; return 10 / c.v;", [W(ONE, 0), W(ONE, None)]),
    ("probeitem", "int", "struct N *p, int n, int xs[static n]", "p->v = 1; xs[0] = 0; return 10 / p->v;", [W(ONE, 0, 2, [4, 5]), W(ONE, None, 1, [4])]),
    ("localalias", "int", "struct N *p", "struct N *q = p; q->v = 0; p->v = 3; return q->v;", [W(ONE, 0), W(ONE, None)]),
    ("nested", "long", "struct P *r, int a", "r->in.x += a; struct S s = r->in; s.y++; r->in = s; s.z = 77; return r->in.y + r->in.z;",
     [W([P(1, (2, 255, 4), None, 5)], 0, 3), W([P()], None, 3), W([P(1, (I32 - 1, 0, 0))], 0, 1)]),
    ("nestedlocal", "long", "struct P *r, int a", "struct P v = {a, {a, a, a}, NULL, a}; v.in.z *= 2; struct P w = v; w.in.x = 1; *r = w; return v.in.x + r->in.z + r->u;",
     [W([P(1, (2, 255, 4), None, 5)], 0, 3), W([P()], None, 3), W([P()], 0, -1)]),
    ("walk", "int", "struct N *p", "int n = 0; while (p) { n += p->v; p = p->next; } return n;", [W(LIST, 0), W(LIST, 1), W(LIST, None), W([N(I32 - 1, 0, 0, 0, 1), N(1)], 0)]),
    ("link", "int", "struct N *p, struct N *q", "p->next = q; q->next = NULL; return (p->next == q) + (p->next->next == NULL) * 2;",
     [W(TWO, 0, 1), W(TWO, 0, 0), W(TWO, 0, None), W(TWO, None, 1)]),
    ("nulls", "int", "struct N *p, struct N *q", "_Bool b = p; return (p == NULL) + (q != 0) * 2 + !p * 4 + (p && q) * 8 + (p == q) * 16 + (p ? 32 : 0) + b * 64 + (p != q) * 128;",
     [W(TWO, 0, 1), W(TWO, 0, 0), W(TWO, None, 1), W(TWO, None, None), W(TWO, 1, None)]),
    ("rmk", "struct N", "int a, int b", "struct N r; r.v = a / b; r.tag = a; r.w = 2; r.on = a; r.next = NULL; return r;", [(7, 2), (7, 0), (300, 1), (-I32, -1)]),
    ("rcp", "struct N", "struct N *p", "return *p;", [W(LIST, 0), W(LIST, None)]),
    ("rself", "struct N", "struct N *p, int a", "struct N c = {a, 1, 2, 1, p}; return c;", [W(ONE, 0, 4), W(ONE, None, 4)]),
    ("rnext", "struct N *", "struct N *p", "return p->next;", [W(LIST, 0), W(LIST, 2), W(LIST, None)]),
    ("rpick", "struct N *", "struct N *p, struct N *q, int a", "if (a) return p; return q;", [W(TWO, 0, 1, 1), W(TWO, 0, 1, 0), W(TWO, None, 1, 1)]),
    ("usepick", "int", "struct N *p, struct N *q, int a", "struct N *t = rpick(p, q, a); if (t == NULL) return -1; t->v = 9; return p->v;",
     [W(TWO, 0, 1, 1), W(TWO, 0, 1, 0), W(TWO, None, 1, 1), W(TWO, None, 1, 0), W(TWO, 0, None, 0)]),
    ("usemk", "long", "struct N *p, int a, int b", "struct N c = rmk(a, b); *p = rmk(a / b, 1); c = rmk(a, 1); return c.v + p->v + c.w;",
     [W(ONE, 0, 8, 2), W(ONE, None, 8, 0), W(ONE, None, 8, 2), W(ONE, 0, 8, 0)]),
    ("ordermk", "int", "struct N *p, int a, int b", "*p = rmk(a / b, 1); return p->v;", [W(ONE, 0, 8, 2), W(ONE, None, 8, 0), W(ONE, None, 8, 2), W(ONE, 0, 8, 0)]),
    ("partialn", "int", "int a", "struct N s; s.v = a; s.w = 3; s.tag = s.v + 1; s.on = 1; s.next = NULL; struct N t; t = s; t.v++; return t.v + s.v + t.tag;",
     [(3,), (I32 - 1,), (255,)]),
    ("rbump", "int", "struct N a", "a.v += 1; a.tag = 0; return a.v;", [((5, 1, 2, 1, None),), ((I32 - 1, 1, 2, 1, None),)]),
    ("usebump", "int", "struct N *p", "int r = rbump(*p); struct N s = *p; r += rbump(s); return r + p->v + s.v + p->tag + s.tag;", [W(ONE, 0), W(ONE, None), W([N(I32 // 2)], 0)]),
    ("rtwo", "int", "struct N a, int k", "return a.v + k;", [((5, 1, 2, 1, None), 3)]),
    ("usetwo", "int", "struct N *p, int a, int b", "int x = rtwo(*p, a); return x + rtwo(*p, 7);", [W(ONE, 0, 1, 1), W(ONE, None, 1, 0), W([N(I32 - 3)], 0, 1, 1)]),
    ("usetwo2", "int", "struct N *p, struct N *q, int a, int b", "struct N s = *q; return rtwo(s, a / b);", [W(TWO, 0, 1, 2, 1), W(TWO, 0, None, 2, 0), W(TWO, 0, 1, 2, 0)]),
    ("rsetv", "void", "struct N *p, int a", "if (p) p->v = a;", [W(ONE, 0, 4), W(ONE, None, 4)]),
    ("address", "int", "int a", "struct N s = {a, 1, 2, 1, NULL}; struct N *t = &s; t->v += 1; rsetv(&s, t->v * 2); rsetv(t, s.v + 1); return s.v + (t == &s);",
     [(3,), (I32 - 1,), (I32 // 2,)]),
    ("addressparam", "int", "struct N s, struct N *p", "struct N *t = &s; if (p) t = p; t->v = 44; return s.v;", [W(ONE, (1, 2, 3, 0, None), 0), W(ONE, (1, 2, 3, 0, 0), None)]),
    ("callwrite", "int", "struct N *p, struct N *q", "p->v = 1; rsetv(q, 0); return 10 / p->v;", [W(TWO, 0, 1), W(TWO, 0, 0), W(TWO, 0, None), W(TWO, None, 0)]),
    ("byvalueptr", "int", "struct N a", "if (a.next) { a.next->v += 1; return a.next->v; } return a.v;", [W(ONE, (1, 2, 3, 0, 0)), W(ONE, (1, 2, 3, 0, None)), W([N(I32 - 1)], (1, 2, 3, 0, 0))]),
    ("byvaluenested", "long", "struct P v, struct P *r", "v.in.x = 5; *r = v; v.u = 1; return r->in.x + (r->link == v.link) + r->u;",
     [W([P(), N(4)], (1, (2, 3, 4), 1, 9), 0), W([P(), N(4)], (1, (2, 3, 4), None, 9), None)]),
    ("toflat", "int", "struct P *r", "return structover(r->in);", [W([P(1, (2, 3, 4), None, 5)], 0), W([P()], None), W([P(1, (I32 - 1, 3, 4))], 0)]),
    ("partial", "int", "int a", "struct S s; s.x = a; s.z = 3; s.y = s.x + 1; struct S t; t = s; t.x++; return t.x + s.x + t.y;", [(3,), (I32 - 1,), (255,)]),
    ("fieldorder", "int", "struct N *p, struct N *q, int a, int b", "return p->v + a / b + q->v;",
     [W(TWO, 0, 1, 4, 2), W(TWO, None, 1, 4, 0), W(TWO, 0, None, 4, 0), W(TWO, 0, None, 4, 2), W([N(I32 - 1), N(1)], 0, 1, 2, 2)]),
    ("fieldorder2", "int", "struct N *p, int a, int b", "p->next->v = a / b; return 0;", [W(LIST, 0, 4, 2), W(LIST, 2, 4, 0), W(LIST, 2, 4, 2), W(LIST, None, 4, 0), W(LIST, None, 4, 1)]),
    ("fieldindex", "int", "struct N *p, int n, int xs[static n]", "xs[p->v] = xs[p->tag] + 1; p->v = xs[0]; return xs[p->v];",
     [W([N(1, 0)], 0, 2, [0, 5]), W([N(2, 0)], 0, 2, [0, 5]), W(ONE, None, 2, [0, 5]), W([N(0, 9)], 0, 2, [1, 5])]),
]
CALLEES = ("callee", "voidcall", "rmk", "rpick", "rbump", "rtwo", "rsetv", "structover")

# what must be refused, and under which name: (the function, the reason)
T_ = "#include <stddef.h>\nstruct T { int v; struct T *next; };\n"
REFUSALS = [
    ("int f(int a) { int x; if (a) x = 1; return x; }", "a local that may be read before it is assigned"),
    ("int f(int a) { int x; while (a--) x = 1; return x; }", "a side effect inside an expression"),
    ("int f(int a) { int x; for (int i = 0; i < a; i++) x = i; return x; }", "a local that may be read before it is assigned"),
    ("int f(int a) { int b[4]; b[0] = a; return b[0]; }", "a local array without an initialiser"),
    ("int f(int a) { if (a) return 1; }", "the end of a function with a result may be reached"),
    ("int f(int *p, int i) { return *(p + i); }", "pointer arithmetic"),
    ("int f(int *p) { p++; return *p; }", "a pointer or array as a value"),
    ("int f(int *p) { int *q = p; return q[0]; }", "a local pointer"),
    ("int f(char *p) { return *(int *) p; }", "a cast between pointer types"),
    ("int f(int a) { int *p = &a; return p[0]; }", "a local pointer"),
    ("int f(int a) { return *&a; }", "the address of a variable"),
    ("union U { int a; char b; }; int f(union U u) { return u.a; }", "a union"),
    ("int f(int (*g)(int), int a) { return g(a); }", "a function pointer"),
    ("int f(int a, ...) { return a; }", "varargs"),
    ("int f(int a) { if (a) goto out; a = 2; out: return a; }", "goto"),
    ("double f(double a) { return a + 1; }", "floating point"),
    ("int f(int a) { return a * 1.5; }", "floating point"),
    ("int f(volatile int a) { return a; }", "volatile"),
    ("int f(int a) { __asm__(\"nop\"); return a; }", "inline asm"),
    ("int f(int a) { int i = 0; return i++ + a; }", "a side effect inside an expression"),
    ("int f(int a) { int i = a; i = i++ + 1; return i; }", "a side effect inside an expression"),
    ("int f(int a, int b) { return (a = b) + a; }", "a side effect inside an expression"),
    ("int f(int n, int a[static n]) { int i = 0; a[i++] = i; return a[0]; }", "a side effect inside an expression"),
    ("int g(int *p); int f(int *p) { return g(p) + g(p); }", "a call beside another call or a memory read in one expression"),
    ("int g(int *p); int f(int *p) { return g(p) + p[0]; }", "a call beside another call or a memory read in one expression"),
    ("int g(int *p); int f(int *p) { p[0] += g(p); return 0; }", "a call beside another call or a memory read in one expression"),
    ("int g(int *p); int f(int *p) { return g(p) ? p[0] : g(p); }", None),
    ("int g(int *p); int f(int *p) { int b[2] = {g(p), g(p)}; return b[0]; }", "a call beside another call or a memory read in one expression"),
    ("int g(int *p); int f(int *p) { int b[2] = {g(p), 3}; return b[0]; }", None),
    ("int setjmp(int *); int f(int *env) { if (setjmp(env)) return 1; return 0; }", "setjmp or longjmp"),
    ("void longjmp(int *, int); int f(int *env) { longjmp(env, 1); return 0; }", "setjmp or longjmp"),
    ("int g(int) __attribute__((returns_twice)); int f(int a) { return g(a); }", "setjmp or longjmp"),
    ("int g(int *p); int f(int *p) { int r = g(p); p[1] = g(p); return r && g(p); }", None),
    ("int f(int a) { switch (a) { case 1: a = 2; case 2: a = 3; break; } return a; }", "a switch with fall-through"),
    ("int f(int a) { switch (a) { case 1: if (a) break; a = 3; break; } return a; }", "a break inside a switch arm"),
    ("int x; int f(int a) { return a + x; }", "a global variable"),
    ("int f(int a) { static int n; n += a; return n; }", "a static or extern local"),
    ("int f(const char *s) { return s == 0; }", "a pointer or array as a value"),
    ("int f(int a) { const char *s = \"ab\"; return s[a]; }", "a local pointer"),
    ("struct T { int v; }; int f(struct T *t) { return t->v; }", None),
    ("int f(int a) { int b[a]; b[0] = 1; return b[0]; }", "a variable-length array"),
    ("int f(int a, int b) { return (a, b); }", "a comma inside an expression"),
    ("__int128 f(__int128 a) { return a; }", "a 128-bit integer"),
    ("int f(int a) { return ({ int t = a; t; }); }", "a statement expression"),
    ("int *f(int *p) { return p; }", "a pointer as a result"),
    ("int f(int **p) { return p[0][0]; }", "a pointer to a pointer"),
    ("int f(void *p) { return p != 0; }", "a void pointer"),
    ("int f(int a[2][2]) { return a[0][0]; }", "an array of arrays"),
    ("int f(int a) { _Bool b = a; b++; return b; }", "++, -- or op= on a _Bool"),
    ("#include <stdio.h>\nint f(int a) { printf(\"%d\", a); return a; }", "a call of a variadic function"),
    ("struct T { int v : 3; }; int f(struct T t) { return t.v; }", "a bit-field"),
    ("typedef struct { int a; char *p; } LD; int f(LD d) { return d.a; }", "a pointer inside a struct that points to no struct"),
    ("typedef struct { int a; unsigned char b; } LD; typedef enum { X1, X2 } EN; int f(LD d, EN k) { LD e = d; e.a += k; return e.a + e.b; }", None),
    ("int f(int a) { int x; int y = 0; do { x = a; } while (y); return x; }", None),
    ("int f(int a) { int x; for (;;) { x = a; break; } return x; }", None),
    ("int f(int a) { int x; switch (a) { case 1: x = 1; break; default: x = 2; } return x; }", None),
    ("void f(int n, int a[static n]) { a[0] = 1; }", None),
    # structs as records, and pointers to them
    (T_ + "int f(struct T *p) { return (p + 1)->v; }", "pointer arithmetic"),
    (T_ + "int f(struct T *p) { p++; return p->v; }", "pointer arithmetic"),
    (T_ + "int f(struct T *p) { p += 1; return p->v; }", "pointer arithmetic"),
    (T_ + "long f(struct T *p, struct T *q) { return p - q; }", "pointer arithmetic"),
    (T_ + "int f(struct T *p) { return p[1].v; }", "a pointer to a struct used as an array"),
    (T_ + "struct U { int v; }; int f(struct U *p) { return ((struct T *) p)->v; }", "a cast between pointer types"),
    (T_ + "int f(void *p) { return ((struct T *) p)->v; }", "a void pointer"),
    (T_ + "void g(void *p); void f(struct T *p) { g(p); }", "a void pointer"),
    (T_ + "void *f(struct T *p) { return p; }", "a void pointer"),
    (T_ + "int f(struct T *p) { return (long) p == 0; }", "a cast between a pointer and an integer"),
    (T_ + "int f(struct T *p, struct T *q) { return p < q; }", "an ordered comparison of pointers"),
    (T_ + "int f(struct T *p) { int *q = &p->v; return q[0]; }", "a local pointer"),
    (T_ + "int g(int *a); int f(struct T *p) { return g(&p->v); }", "the address of a field"),
    (T_ + "int g(int *a); int f(int a) { return g(&a); }", "the address of a variable"),
    (T_ + "struct T *f(int a) { struct T s = {a, 0}; return &s; }", "the address of a local as a result"),
    (T_ + "struct T *f(int a) { struct T s = {a, 0}; struct T *t = &s; struct T *u = t; return u; }", "the address of a local as a result"),
    (T_ + "struct T *f(struct T *p, int a) { struct T s = {a, 0}; struct T *t = p; if (a) return t; t = &s; return 0; }", "the address of a local as a result"),
    (T_ + "void f(struct T *p, int a) { struct T s = {a, 0}; p->next = &s; }", "the address of a local stored in a field"),
    (T_ + "void f(struct T *p, int a) { struct T s = {a, 0}; struct T t = {a, &s}; *p = t; }", "the address of a local stored in a field"),
    (T_ + "void g(struct T *p); void f(int a) { struct T s = {a, 0}; g(&s); }", "the address of a local passed to a call that may keep it"),
    (T_ + "void g(struct T *p, struct T *q) { p->next = q; } void f(struct T *p, int a) { struct T s = {a, 0}; g(p, &s); }",
     "the address of a local passed to a call that may keep it"),
    (T_ + "void g(struct T *p, struct T *q) { p->next = q; } int f(struct T *p, int a) { struct T s = {a, 0}; g(&s, p); return s.next == p; }", None),
    (T_ + "struct T *g(struct T *p) { return p; } int f(int a) { struct T s = {a, 0}; return g(&s)->v; }", "the address of a local passed to a call that may keep it"),
    (T_ + "void h(struct T *p, struct T *q) { p->next = q; } void g(struct T *p, struct T *q) { h(p, q); } void f(struct T *p, int a) { struct T s = {a, 0}; g(p, &s); }",
     "the address of a local passed to a call that may keep it"),
    (T_ + "void g(struct T *p, int a) { p->v = a; } int f(int a) { struct T s = {a, 0}; g(&s, 1); return s.v; }", None),
    (T_ + "int f(int a) { struct T *t = 0; for (int i = 0; i < a; i++) { struct T s = {i, 0}; t = &s; } return t == 0; }",
     "the address of a variable that does not live for the whole call"),
    (T_ + "int f(int a) { struct T s; return s.v; }", "a local that may be read before it is assigned"),
    (T_ + "int f(int a) { struct T s; s.v = a; struct T t = s; return t.v; }", "a local that may be read before it is assigned"),
    (T_ + "int f(int a) { struct T s; if (a) s.v = 1; s.next = 0; return s.v; }", "a local that may be read before it is assigned"),
    (T_ + "void g(struct T *p, int a) { p->v = a; } int f(int a) { struct T s; g(&s, 1); return s.v; }", "a local that may be read before it is assigned"),
    (T_ + "int f(int a) { struct T s; s.v = a; s.next = 0; struct T t = s; return t.v; }", None),
    (T_ + "int g(struct T t, int a); int f(struct T *p, int a, int b) { return g(*p, a / b); }",
     "a struct argument read through a pointer before an argument that can fail"),
    (T_ + "int g(struct T t, int a); int f(struct T *p, int a, int b) { return g(*p, a); }", None),
    (T_ + "int g(int a, struct T t); int f(struct T *p, int a, int b) { return g(a / b, *p); }", None),
    (T_ + "int g(struct T t, struct T u); int f(struct T *p, struct T *q) { return g(*p, *q); }",
     "a struct argument read through a pointer before an argument that can fail"),
    (T_ + "int g(struct T *p); int f(struct T *p) { return g(p) + p->v; }", "a call beside another call or a memory read in one expression"),
    (T_ + "int h(struct T *p); int g(struct T t, int a); int f(struct T *p) { struct T s = *p; return g(s, h(&s)); }",
     "a call beside another call or a memory read in one expression"),
    (T_ + "int g(struct T *p); int f(struct T *p) { p->next->v = g(p); return 0; }", "a call beside another call or a memory read in one expression"),
    (T_ + "int g(struct T *p); int f(struct T *p) { p->v = g(p); return 0; }", None),
    (T_ + "struct T g(int a); int f(int a) { return g(a).v; }", "an expression outside the subset"),
    (T_ + "int f(struct T *p, int a) { *p = (struct T){a, 0}; return 0; }", "a compound literal"),
    (T_ + "int f(struct T *p, struct T *q, int a) { struct T s = a ? *p : *q; return s.v; }", "a conditional that gives a struct"),
    (T_ + "int f(int a) { struct T b[2] = {{a, 0}, {a, 0}}; return b[0].v; }", "an array of structs or pointers"),
    ("struct A { int n; int xs[4]; }; int f(struct A *p) { return p->xs[0]; }", "an array or pointer inside a struct"),
    ("struct A { int n; int xs[4]; }; int f(struct A *p) { struct A c = *p; return c.n; }", "an array inside a struct"),
    ("struct A { int n; int xs[4]; }; int f(struct A *p) { return p->n; }", None),
    ("struct A { int n; int *xs; }; int f(struct A *p) { return p->xs[0]; }", "an array or pointer inside a struct"),
    ("struct A { int n; int *xs; }; int f(struct A a) { return a.n; }", "a pointer inside a struct that points to no struct"),
    ("struct A { int n; void *x; }; void f(struct A *p, struct A *q) { *p = *q; }", "a void pointer"),
    ("struct A { int n; int (*g)(int); }; int f(struct A *p) { return p->g(p->n); }", "a call through a function pointer"),
    ("struct A { int n; int (*g)(int); }; int f(struct A *p) { return p->n; }", None),
    ("struct A { int n; union { int a; char b; } u; }; int f(struct A *p) { return p->u.a; }", "an unnamed struct, union or enum"),
    ("union U { int a; char b; }; int f(union U *u) { return u->a; }", "a union"),
    ("struct A { int n : 3; int m; }; int f(struct A *p) { return p->n; }", "a bit-field"),
    ("struct A { int n; double d; }; double f(struct A *p) { return p->d; }", "floating point"),
    ("struct A { int n; double d; }; int f(struct A *p) { return p->n; }", None),
    ("struct O; int f(struct O *p, struct O *q) { return p == q; }", None),
    ("struct O; struct O *g(void); int f(void) { struct O *p = g(); return p != 0; }", None),
    (T_ + "struct T *f(struct T *p) { if (p && p->next) return p->next; return p; }", None),
    (T_ + "typedef struct T TT; int f(TT *p, const TT *q) { TT c = *q; *p = c; return p->v; }", None),
    (T_ + "struct T f(struct T a, struct T *p) { a.next = p; return a; }", None),
]


def ctypes():
    return {**int_types(), "_Bool": ("bool",)}


def parse_params(text):
    """[("scalar", type, name) | ("array", item type, name, length name or number) | ("struct", struct name, name)
    | ("sptr", struct name, name): a pointer to a struct]."""
    out = []
    for part in [p.strip() for p in text.split(",") if p.strip()]:
        m = re.fullmatch(r"(.+?)\s*\b(\w+)\[\s*(?:static\s+)?(\w+)\s*\]", part)
        if m:
            out.append(("array", m.group(1).strip(), m.group(2), int(m.group(3)) if m.group(3).isdigit() else m.group(3)))
            continue
        m = re.fullmatch(r"(?:const\s+)?struct (\w+)\s*(\*?)\s*(\w+)", part)
        if m:
            out.append(("sptr" if m.group(2) else "struct", m.group(1), m.group(3)))
            continue
        ty, name = part.rsplit(None, 1)
        out.append(("scalar", ty, name))
    return out


def lit(ty, v):
    """v as a C expression of type ty."""
    if ty == "_Bool":
        return "(_Bool)%d" % (1 if v else 0)
    t = ctypes()[ty]
    return "((%s)0x%xULL)" % (ty, v & ((1 << t[1]) - 1))


def fmt(ty):
    """printf format and cast for a value of type ty."""
    t = ctypes().get(ty)
    if t is None or ty == "_Bool" or t[2]:
        return "%lld", "(long long)"
    return "%llu", "(unsigned long long)"


def pointee(t):
    """The struct that a field or result type `struct X *` points to, or None."""
    m = re.fullmatch(r"(?:const\s+)?struct (\w+)\s*\*", t)
    return m.group(1) if m else None


def struct_lit(sname, v):
    """A struct value as the braces of a C initialiser; a pointer is the address of a struct of the pool."""
    parts = []
    for (f, t), x in zip(RECORDS[sname], v, strict=True):
        if pointee(t):
            parts.append("0" if x is None else f"&g{x}")
        elif t.startswith("struct "):
            parts.append(struct_lit(t[7:], x))
        else:
            parts.append(lit(t, x))
    return "{%s}" % ", ".join(parts)


def which(e, sname, pool):
    """C: the number of the pool's struct that the pointer e points to, -1 for NULL, -2 for anything else."""
    text = "-2"
    for j, (other, _) in reversed(list(enumerate(pool))):
        if other == sname:
            text = f"{e} == &g{j} ? {j} : {text}"
    return f"({e} == 0 ? -1 : {text})"


def show_struct(e, sname, pool):
    """C: print every field of the struct e, the fields of a struct inside it in their place."""
    out = []
    for f, t in RECORDS[sname]:
        if pointee(t):
            out.append(f'printf(" %d", {which(f"{e}.{f}", pointee(t), pool)});')
        elif t.startswith("struct "):
            out.append(show_struct(f"{e}.{f}", t[7:], pool))
        else:
            form, cast = fmt(t)
            out.append(f'printf(" {form}", {cast}{e}.{f});')
    return " ".join(out)


def records(pool):
    """The pool as the evaluator's records."""
    recs = [Rec(sname, {}) for sname, _ in pool]
    for r, (sname, v) in zip(recs, pool):
        record(sname, v, recs, r)
    return recs


def record(sname, v, recs, into=None):
    r = into or Rec(sname, {})
    for (f, t), x in zip(RECORDS[sname], v, strict=True):
        r.f[f"{sname}.{f}"] = (None if x is None else recs[x]) if pointee(t) else record(t[7:], x, recs) if t.startswith("struct ") \
            else bool(x) if t == "_Bool" else x
    return r


def number(r, recs):
    return -1 if r is None else next((j for j, x in enumerate(recs) if x is r), -2)


def leaves(r, recs):
    """What show_struct prints for a record."""
    out = []
    for (f, t) in RECORDS[r.type]:
        x = r.f[f"{r.type}.{f}"]
        out += [number(x, recs)] if pointee(t) else leaves(x, recs) if t.startswith("struct ") else [int(x)]
    return out


class Case:
    """One function of a batch: its C text, how to call it, and its inputs."""

    def __init__(self, name, ret, params, body, inputs):
        self.name, self.ret, self.text, self.body, self.inputs = name, ret, params, body, inputs
        self.params = parse_params(params)
        self.keeps = False               # the generator's: may a pointer parameter outlive the call?

    def source(self):
        return f"{self.ret} {self.name}({self.text or 'void'}) {{\n{self.body}\n}}\n"

    def stub(self, k, args):
        """The C stub that makes this call and prints the result, the arrays and the structs of the pool."""
        pool = getattr(args, "pool", ())
        lines, call, shows = [f"struct {sname} g{j};" for j, (sname, _) in enumerate(pool)], [], []
        lines += [f"g{j} = (struct {sname}){struct_lit(sname, v)};" for j, (sname, v) in enumerate(pool)]
        for (kind, ty, name, *rest), a in zip(self.params, args):
            if kind == "scalar":
                call.append(lit(ty, a))
            elif kind == "struct":
                call.append(f"(struct {ty}){struct_lit(ty, a)}")
            elif kind == "sptr":
                call.append(f"(struct {ty} *) 0" if a is None else f"&g{a}")
            else:
                v = f"x{len(lines)}"
                lines.append(f"{ty} *{v} = mk({len(a)}, sizeof({ty}));" + "".join(f" {v}[{i}] = {lit(ty, x)};" for i, x in enumerate(a)))
                call.append(v)
                f, c = fmt(ty)
                shows.append('printf(" ;");' + "".join(f' printf(" {f}", {c}{v}[{i}]);' for i in range(len(a))))
        shows += ['printf(" ;"); ' + show_struct(f"g{j}", sname, pool) for j, (sname, _) in enumerate(pool)]
        f, c = fmt(self.ret)
        got = f"{self.name}({', '.join(call)})"
        if self.ret == "void":
            run = f'{got}; printf("R {k} 0");'
        elif pointee(self.ret):
            run = f'{self.ret}r_ = {got}; printf("R {k} %d", {which("r_", pointee(self.ret), pool)});'
        elif self.ret.startswith("struct "):
            run = f'{self.ret} r_ = {got}; printf("R {k}"); {show_struct("r_", self.ret[7:], pool)}'
        else:
            run = f'printf("R {k} {f}", {c}{got});'
        return f"static void c{k}(void) {{ {' '.join(lines)} {run} {' '.join(shows)} }}\n"

    def flat(self, args, mode="flat", recs=()):
        """The arguments as the evaluator takes them. A struct is its fields, one by one, for a function that was
        lowered the old way (mode flat), and a record otherwise; a pointer is a record of the pool; a _Bool a bool."""
        out = []
        for (kind, ty, *_), a in zip(self.params, args):
            if kind == "struct" and mode == "flat":
                out += list(a)
            elif kind == "struct":
                out.append(record(ty, a, recs))
            elif kind == "sptr":
                out.append(None if a is None else recs[a])
            elif kind == "array":
                out.append(list(a))
            else:
                out.append(bool(a) if ty == "_Bool" else a)
        return out

    def expect(self, got, lists, recs=()):
        """What the driver prints for an evaluator result."""
        v = got[1]
        if pointee(self.ret):
            text = str(number(v, recs))
        elif isinstance(v, Rec):
            text = " ".join(map(str, leaves(v, recs)))
        else:
            text = "0" if v is None else str(int(v))
        return " ".join([text] + [";" + "".join(f" {int(x)}" for x in xs) for xs in lists] + [";" + "".join(f" {x}" for x in leaves(r, recs)) for r in recs])

    def evaluate(self, table, args, watch=None):
        """One run in the reference evaluator: (result, what the driver must print or None, the Run)."""
        f = table[self.name]
        recs = records(getattr(args, "pool", ()))
        vals = self.flat(args, getattr(f, "mode", "flat"), recs)
        ev = Run(f, table, watch=watch)
        got = ev.call(vals)
        return got, (self.expect(got, [a for a in vals if isinstance(a, list)], recs) if got[0] == "ok" else None), ev


DRIVER = r"""
#include <stdio.h>
#include <stdlib.h>
#if defined(__has_feature)
#if __has_feature(address_sanitizer)
#include <sanitizer/asan_interface.h>
#define POISON(p, n) __asan_poison_memory_region((p), (n))
#endif
#endif
#ifndef POISON
#define POISON(p, n) ((void) 0)
#endif
#define GUARD %d
static void *mk(size_t n, size_t size) {
    char *base = malloc(2 * GUARD + n * size + 16);
    if (!base) abort();
    POISON(base, GUARD);
    POISON(base + GUARD + n * size, GUARD + 16);
    return base + GUARD;
}
#include "%s"
"""

MAIN = r"""
int main(void) {
    int k;
    while (scanf("%%d", &k) == 1) {
        if (k < 0 || k >= %d) return 3;
        printf("B %%d\n", k); fflush(stdout);
        stubs[k]();
        printf("\n"); fflush(stdout);
    }
    return 0;
}
"""


def build(work, cases):
    """Write funcs.c and driver.c, compile san and plain. Returns the stubs: [(case, input number)]."""
    work.mkdir(parents=True, exist_ok=True)
    (work / "funcs.c").write_text(PRELUDE + "".join(c.source() for c in cases))
    stubs, parts = [], []
    for c in cases:
        for i, args in enumerate(c.inputs):
            parts.append(c.stub(len(stubs), args))
            stubs.append((c, i))
    table = "static void (*stubs[])(void) = {%s};\n" % ", ".join(f"c{k}" for k in range(len(stubs)))
    (work / "driver.c").write_text(DRIVER % (GUARD, "funcs.c") + "".join(parts) + table + MAIN % len(stubs))
    for name, flags in (("san", ["-O0", "-fsanitize=undefined,address", "-fno-sanitize-recover=all"]), ("plain", ["-O2"])):
        r = subprocess.run(["/usr/sbin/taskpolicy", "-b", CLANG, "-w", "-g0", *flags, "-o", str(work / name), str(work / "driver.c")],
                           capture_output=True, text=True, env=clang_env(), cwd=work)
        if r.returncode != 0:
            raise RuntimeError(f"clang refuses the batch ({name}): {r.stderr[:1500]}")
    return stubs


def run_binary(path, ids, timeout=60):
    """{stub number: ("ok", text) | ("trap", kind, report line) | ("timeout",)}. A trap ends the process; it is
    started again after the stub that trapped."""
    out, todo, starts = {}, list(ids), 0
    while todo:
        starts += 1
        try:
            p = subprocess.run([str(path)], input="\n".join(map(str, todo)) + "\n", capture_output=True, text=True,
                               env=clang_env(), timeout=timeout, errors="replace")
            text, err, dead = p.stdout, p.stderr, p.returncode != 0
        except subprocess.TimeoutExpired as e:
            text = (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            err, dead = "TIMEOUT", True
        cur, done = None, 0
        for line in text.splitlines():
            if line.startswith("B "):
                cur = int(line[2:])
            elif line.startswith("R ") and cur is not None:
                parts = line.split(None, 2)
                out[cur] = ("ok", parts[2] if len(parts) > 2 else "")
                cur, done = None, done + 1
        if not dead:
            break
        if cur is None:                          # it died outside a stub: nothing more can be said of the rest
            for k in todo[done:]:
                out[k] = ("trap", "other", "the driver died outside a stub: " + err[-300:])
            break
        if err == "TIMEOUT":
            out[cur] = ("timeout",)
        else:
            kind, line = "other", next((x for x in err.splitlines() if "runtime error" in x or "ERROR: AddressSanitizer" in x), err[-300:])
            for rx, k in KINDS:
                if rx.search(err):
                    kind = k
                    break
            out[cur] = ("trap", kind, line.strip()[:200])
        todo = todo[todo.index(cur) + 1:]
    return out, starts


def check(work, cases):
    """Lower, evaluate, compile and run one batch. Returns {"stats", "disagreements", "refused", "obligations"}."""
    stats, bad, obligations, failed = collections.Counter(), [], collections.Counter(), collections.Counter()
    stubs = build(work, cases)
    unit = Unit(work / "funcs.c", out=work / "funcs.json")
    table, refused = {}, {}
    for name, _, f, why in functions(unit):
        if f is None:
            refused[name] = why
        else:
            table[name] = f
    expect = {}
    for k, (c, i) in enumerate(stubs):
        if c.name not in table:
            continue
        got, text, ev = c.evaluate(table, c.inputs[i])
        for kind, at, held, _ in ev.watch:
            obligations[kind] += 1
            if not held:
                failed[kind] += 1
        expect[k] = (got, text, ev.last, ev.claims)
        stats["runs with a struct"] += bool(getattr(c.inputs[i], "pool", ()) or any(p[0] == "struct" for p in c.params))
        stats["runs that exercised aliasing (a field read through another reference than it was written through)"] += bool(ev.alias["same call"])
        stats["runs where a field written in one call was read in another"] += bool(ev.alias["across calls"])
    san, starts = run_binary(work / "san", sorted(expect))
    plain, _ = run_binary(work / "plain", sorted(k for k, e in expect.items() if e[0][0] == "ok"))
    stats["processes started (san)"] = starts
    for k, (got, text, last, claims) in sorted(expect.items()):
        c, i = stubs[k]
        stats["runs"] += 1
        s = san.get(k, ("missing",))
        where = {"function": c.name, "input": repr(c.inputs[i])[:200], "evaluator": got, "san": s}
        if claims:
            stats["a claim of the lowering is false"] += 1
            bad.append({**where, "claims": claims})
            continue
        if got[0] == "stuck":
            stats["evaluator stuck"] += 1
            bad.append(where)
        elif got[0] == "ok":
            p = plain.get(k, ("missing",))
            if s == ("ok", text) and p == ("ok", text):
                stats["agree: value"] += 1
            else:
                stats["disagree"] += 1
                bad.append({**where, "expected": text, "plain": p})
        else:
            if s[0] == "trap" and s[1] == got[1]:
                stats["agree: trap"] += 1
                stats[f"agree: trap, {got[1]}"] += 1
            elif got[1] == "index" and last is not None and abs(last) > GUARD // 8:
                # the access lands beyond the poisoned guard, in memory that ASan does not watch: the binary reads
                # or writes something there and goes on, so whatever it reports after that says nothing
                stats["not comparable: an index beyond the guard that no sanitizer saw"] += 1
            else:
                stats["disagree"] += 1
                bad.append(where)
    stats["functions"] = len(cases)
    stats["functions lowered"] = len(table)
    return {"stats": stats, "disagreements": bad, "refused": {n: w for n, w in refused.items() if any(c.name == n for c in cases)},
            "obligations": obligations, "failed": failed}


# ---- random programs
class Gen:
    SCALARS = ["int"] * 7 + ["unsigned int"] * 2 + ["long"] * 2 + ["unsigned long", "short", "unsigned short", "signed char",
                                                                 "unsigned char", "char", "long long", "unsigned long long", "_Bool"]
    ITEMS = ["int"] * 5 + ["unsigned char", "long", "short", "unsigned int", "signed char", "char", "unsigned long"]
    LITS = ["0", "1", "2", "3", "7", "8", "15", "31", "32", "33", "63", "64", "100", "255", "256", "32767", "65535", "65536",
            "2147483647", "(-2147483647-1)", "4294967295U", "2147483648U", "9223372036854775807L", "(-9223372036854775807L-1)",
            "18446744073709551615UL", "1U", "1L", "1UL", "'a'", "(-1)", "(-2)", "LIMIT", "MID", "(1L << 40)"]
    BIN = ["+"] * 5 + ["-"] * 4 + ["*"] * 3 + ["/"] * 2 + ["%"] * 2 + ["&", "|", "^", "<<", ">>", "<", ">", "<=", ">=", "==", "!=", "&&", "||"]

    # the fields of the prelude's structs that hold a number, as the text after `s.` or `p->`
    FIELDS = {"S": [("x", "int"), ("y", "unsigned char"), ("z", "long")],
              "N": [("v", "int"), ("tag", "unsigned char"), ("w", "long"), ("on", "_Bool")],
              "P": [("a", "short"), ("in.x", "int"), ("in.y", "unsigned char"), ("in.z", "long"), ("u", "unsigned int")]}

    def __init__(self, r):
        self.r, self.callable, self.nomem = r, [], False

    def reset(self):
        """A new file: a call reaches only functions of its own file."""
        self.callable = []

    def program(self, k):
        r = self.r
        self.vars, self.ro, self.arrays, self.structs, self.n, self.calls, self.bounds = {}, {}, {}, [], 0, False, {}
        # records: ptrs: pointer variable -> struct; clean: those that never hold the address of a local; live: those
        # that the program takes as not NULL (their fields are in mems); recs: struct variable -> struct; mems: the
        # fields that can be read and written, as C text -> type; addr: struct variables whose address may be taken
        self.rec = r.random() < 0.55
        self.ptrs, self.clean, self.live, self.recs, self.mems, self.addr = {}, set(), set(), {}, {}, set()
        self.level, self.keeps = 0, False
        params = []
        for i in range(r.randint(1, 3)):
            t = r.choice(self.SCALARS)
            params.append(f"{t} p{i}")
            self.vars[f"p{i}"] = t
        for i in range(r.choice([0, 1, 1, 1, 2])):
            item = r.choice(self.ITEMS)
            if r.random() < 0.8:
                params += [f"int n{i}", f"{item} a{i}[{'static ' if r.random() < 0.7 else ''}n{i}]"]
                self.ro[f"n{i}"] = "int"
                self.arrays[f"a{i}"] = (item, f"n{i}", None, True)
            else:
                c = r.randint(1, 5)
                params.append(f"{item} a{i}[static {c}]")
                self.arrays[f"a{i}"] = (item, str(c), c, True)
        ret, body = r.choice(self.SCALARS), []
        if self.rec:
            for i in range(r.choice([1, 2, 2, 2, 3])):
                sn = "N" if r.random() < 0.8 else "P"
                params.append(f"struct {sn} *r{i}")
                self.pointer(f"r{i}", sn, r.random() < 0.85, True)
            if r.random() < 0.3:
                sn = r.choice(["N", "N", "P", "S"])
                params.append(f"struct {sn} v0")
                self.record("v0", sn)
                self.addr.add("v0")
            x = r.random()
            ret = "struct N" if x < 0.1 else "struct S" if x < 0.15 else "struct N *" if x < 0.28 else ret
        elif r.random() < 0.15:
            params.append("struct S q")
            self.struct("q")
        self.ret = ret
        for p in [p for p in sorted(self.live) if r.random() < 0.35]:
            live, mems = set(self.live), dict(self.mems)            # inside the guard p is NULL: nothing reads through it
            self.live.discard(p)
            self.mems = {m: t for m, t in mems.items() if not m.startswith(p + "->")}
            body += [f"if ({p} == NULL) {{"] + self.result() + ["}"]
            self.live, self.mems = live, mems
        if self.rec and r.random() < 0.5:                           # early, before another statement ends the run
            self.level = 1
            body += self.record_stmt("probe", 0, False, False) or []
            self.level = 0
        body += self.block(3, r.randint(2, 6), False, False) + self.result()
        case = Case(f"f{k}", ret, ", ".join(params), "\n".join("    " + x for x in body), [])
        case.keeps = self.keeps
        if not self.calls and (self.rec or not any(p[0] == "struct" for p in case.params)):
            self.callable.append(case)
        return case

    def struct(self, name):
        if self.rec:
            return self.record(name, "S")
        self.structs.append(name)
        for f, t in STRUCT_S:
            self.vars[f"{name}.{f}"] = t

    # ---- records
    def pointer(self, name, sn, live, clean):
        self.ptrs[name] = sn
        if clean:
            self.clean.add(name)
        if live:
            self.open(name)

    def open(self, name):
        self.live.add(name)
        for f, t in self.FIELDS[self.ptrs[name]]:
            self.mems[f"{name}->{f}"] = t

    def record(self, name, sn):
        self.recs[name] = sn
        for f, t in self.FIELDS[sn]:
            self.mems[f"{name}.{f}"] = t
        if self.level <= 1:                          # a local of the outermost block lives for the whole call
            self.addr.add(name)

    def psrc(self, sn, clean, plain=False):
        """A pointer to a struct sn. clean: never the address of a local. plain: a name, NULL or an address only."""
        r, opts = self.r, ["NULL"]
        opts += [p for p, t in self.ptrs.items() if t == sn and (not clean or p in self.clean)] * 3
        if sn == "N" and not plain:
            opts += [f"{p}->{'next' if self.ptrs[p] == 'N' else 'link'}" for p in sorted(self.live)] * 2
            opts += [f"{s}.{'next' if t == 'N' else 'link'}" for s, t in self.recs.items() if t != "S"]
        if not clean:
            opts += [f"&{s}" for s in sorted(self.addr) if self.recs.get(s) == sn] * 3
        return r.choice(opts)

    def is_live(self, src):
        return src.startswith("&") or src in self.live

    def places(self, sn):
        """C texts of the structs of type sn that can be read: `s`, `*p`, and the S inside a P."""
        out = [s for s, t in self.recs.items() if t == sn] + [f"*{p}" for p in sorted(self.live) if self.ptrs[p] == sn]
        if sn == "S":
            out += [f"{s}.in" for s, t in self.recs.items() if t == "P"] + [f"{p}->in" for p in sorted(self.live) if self.ptrs[p] == "P"]
        return out

    def braces(self, sn):
        """An initialiser list for a struct sn."""
        e = lambda: self.expr(1)
        if sn == "S":
            return f"{{{e()}, {e()}, {e()}}}"
        ptr = self.psrc("N", True)
        self.keeps = self.keeps or ptr in self.ptrs
        if sn == "N":
            return f"{{{e()}, {e()}, {e()}, {e()}, {ptr}}}"
        inner = self.r.choice(self.places("S")) if self.places("S") and self.r.random() < 0.4 else self.braces("S")
        return f"{{{e()}, {inner}, {ptr}, {e()}}}"

    def makers(self, ret):
        return [c for c in self.callable if c.ret == ret]

    def svalue(self, sn):
        """A struct value of type sn, or None: a variable, `*p`, or a call."""
        opts = self.places(sn) * 2 + [c for c in self.makers(f"struct {sn}")]
        got = self.r.choice(opts) if opts else None
        if isinstance(got, Case):
            got = self.call(got)
            self.calls = self.calls or got is not None
        return got

    def result(self):
        """The statements that return a value of the function's type."""
        if pointee(self.ret):
            src = self.psrc(pointee(self.ret), True)
            self.keeps = self.keeps or src in self.ptrs
            return [f"return {src};"]
        if self.ret.startswith("struct "):
            src = self.r.choice(self.places(self.ret[7:]) or [None])
            if src is None:
                z = self.fresh("z")
                return [f"struct {self.ret[7:]} {z} = {self.braces(self.ret[7:])};", f"return {z};"]
            return [f"return {src};"]
        return [f"return {self.expr(3)};"]

    def record_stmt(self, k, depth, can_break, can_continue):
        """A statement about structs and pointers, or None if this program has nothing for it."""
        r = self.r
        if k == "pdecl" or k == "passign":
            old = [p for p in self.ptrs] if k == "passign" else []
            if old:
                t = r.choice(old)
                sn, clean = self.ptrs[t], t in self.clean
            else:
                t, sn, clean = self.fresh("t"), r.choice(["N"] * 4 + ["P"] * ("P" in self.ptrs.values())), r.random() < 0.6
            picks = self.makers(f"struct {sn} *")
            if t in self.live:                       # it stays a pointer that is not NULL
                srcs = [p for p in self.live if self.ptrs[p] == sn and (not clean or p in self.clean) and p != t]
                srcs += [] if clean else [f"&{s}" for s in sorted(self.addr) if self.recs.get(s) == sn]
                if not srcs:
                    return None
                src = r.choice(srcs)
            elif picks and r.random() < 0.3:
                src = self.call(r.choice(picks))
                self.calls = self.calls or src is not None
                src = src or "NULL"
            else:
                src = self.psrc(sn, clean)
            if old:
                return [f"{t} = {src};"]
            self.pointer(t, sn, self.is_live(src), clean)
            return [f"struct {sn} *{t} = {src};"]
        if k == "ifptr" and depth > 0:
            maybe = [p for p in self.ptrs if p not in self.live]
            if not maybe:
                return None
            t = r.choice(maybe)
            return [f"if ({t}{r.choice([' != NULL', '', ' != 0'])}) {{"] + self.block(depth - 1, r.randint(1, 3), can_break, can_continue, t) + ["}"]
        if k == "walk" and depth > 0:
            maybe = [p for p in self.ptrs if p not in self.live and self.ptrs[p] == "N"]
            if not maybe:
                return None
            t, w = r.choice(maybe), self.fresh("w")
            saved = dict(self.ro)
            self.ro[w] = "int"
            out = [f"int {w} = 0;", f"while ({w} < 3 && {t} != NULL) {{", f"{w}++;"] + self.block(depth - 1, r.randint(1, 2), True, True, t) \
                + [f"{t} = {t}->next;", "}"]
            self.ro = saved
            self.ro[w] = "int"
            return out
        if k == "pstore":
            to = [f"{p}->{'next' if self.ptrs[p] == 'N' else 'link'}" for p in sorted(self.live)] \
                + [f"{s}.{'next' if t == 'N' else 'link'}" for s, t in self.recs.items() if t != "S"]
            if not to:
                return None
            src = self.psrc("N", True)
            self.keeps = self.keeps or src in self.ptrs
            return [f"{r.choice(to)} = {src};"]
        if k == "sdecl":
            sn, s = r.choice(["N"] * 4 + ["S"] * 2 + ["P"] * 2), self.fresh("s")
            x = r.random()
            if x < 0.35:
                out = [f"struct {sn} {s} = {self.braces(sn)};"]
            elif x < 0.5:
                out = [f"struct {sn} {s};"] + [f"{s}.{f} = {self.expr(1)};" for f, _ in self.FIELDS[sn]]
                if sn != "S":
                    ptr = self.psrc("N", True)
                    self.keeps = self.keeps or ptr in self.ptrs
                    out.append(f"{s}.{'next' if sn == 'N' else 'link'} = {ptr};")
                tail = out[1:]
                r.shuffle(tail)
                out = out[:1] + tail
            else:
                src = self.svalue(sn)
                out = [f"struct {sn} {s} = {src};"] if src else [f"struct {sn} {s} = {self.braces(sn)};"]
            self.record(s, sn)
            return out
        if k == "sassign":
            sn = r.choice(["N"] * 4 + ["S"] * 2 + ["P"] * 2)
            if not self.places(sn):
                return None
            dst = r.choice(self.places(sn))
            src = self.svalue(sn)
            return [f"{dst} = {src};"] if src else None
        if k == "probe":
            sn = r.choice(["N"] * 5 + ["P", "S"])
            at = [f"{s}." for s, t in self.recs.items() if t == sn] + [f"{p}->" for p in sorted(self.live) if self.ptrs[p] == sn]
            ints = [v for v, t in self.vars.items() if t != "_Bool"]
            if len(at) < 2 or not ints:
                return None
            a, b = r.sample(at, 2)
            t = r.choice(ints)
            if sn == "N" and a.endswith("->") and r.random() < 0.25:      # a fact about a pointer, and a store that may undo it
                return [f"if ({a}next != NULL) {{", f"{b}next = NULL;", f"{t} = {a}next->v;", "}"]
            fa = r.choice(self.FIELDS[sn])[0]
            fb = fa if r.random() < 0.7 else r.choice(self.FIELDS[sn])[0]
            mid = [f"{b}{fb} = 0;"]
            if self.arrays and r.random() < 0.15:
                arr = r.choice(list(self.arrays))
                mid = [f"{arr}[{self.index(arr)}] = 0;"]
            return [f"{a}{fa} = {r.choice(['1', '2', '7'])};"] + mid + [f"{t} = {r.choice(['10', '100', '(-7)'])} / {a}{fa};"]
        return None

    def fresh(self, prefix):
        self.n += 1
        return f"{prefix}{self.n}"

    def block(self, depth, count, can_break, can_continue, opened=None):
        """opened: a pointer that is not NULL inside this block."""
        saved = dict(self.vars), dict(self.ro), dict(self.arrays), list(self.structs)
        mine = dict(self.ptrs), set(self.live), dict(self.recs), dict(self.mems)
        self.level += 1
        if opened:
            self.open(opened)
        out = []
        for _ in range(count):
            out += self.stmt(depth, can_break, can_continue)
        self.vars, self.ro, self.arrays, self.structs = saved
        self.ptrs, self.live, self.recs, self.mems = mine
        self.level -= 1
        return out

    def stmt(self, depth, can_break, can_continue):
        r = self.r
        kinds = ["decl"] * 3 + ["assign"] * 5 + ["compound"] * 4 + ["incdec"] * 2 + ["late"]
        if self.arrays:
            kinds += ["store"] * 4
        if depth > 0:
            kinds += ["if"] * 4 + ["for"] * 3 + ["while", "do", "switch", "forgen", "array", "struct", "return"]
        if self.callable:
            kinds += ["call"] * 2
        if can_break:
            kinds += ["break"]
        if can_continue:
            kinds += ["continue"]
        if self.rec:
            kinds += ["pdecl"] * 2 + ["passign"] * 2 + ["ifptr"] * 3 + ["pstore"] * 3 + ["sdecl"] * 3 + ["sassign"] * 3 + ["probe"] * 5 + ["walk"]
        k = r.choice(kinds)
        if k == "struct" and self.rec:
            k = "sdecl"
        if k in ("pdecl", "passign", "ifptr", "pstore", "sdecl", "sassign", "probe", "walk"):
            got = self.record_stmt(k, depth, can_break, can_continue)
            if got is not None:
                return got
        targets = [v for v, t in self.vars.items()] + list(self.mems)
        numeric = [v for v, t in self.vars.items() if t != "_Bool"] + [v for v, t in self.mems.items() if t != "_Bool"]
        if not targets:                              # nothing to assign to yet
            t, v = r.choice(self.SCALARS), self.fresh("v")
            line = f"{t} {v} = {self.expr(2)};"
            self.vars[v] = t
            return [line]
        if k == "decl":
            t, v = r.choice(self.SCALARS), self.fresh("v")
            line = f"{t} {v} = {self.expr(2)};"
            self.vars[v] = t
            return [line]
        if k == "late":
            t, v = r.choice(self.SCALARS), self.fresh("v")
            line = [f"{t} {v};", f"if ({self.expr(1)}) {{ {v} = {self.expr(2)}; }} else {{ {v} = {self.expr(1)}; }}"]
            self.vars[v] = t
            return line
        if k == "assign":
            return [f"{r.choice(targets)} = {self.expr(3)};"]
        if k == "compound" and numeric:
            op = r.choice(["+=", "-=", "*=", "+=", "-=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>="])
            e = self.count() if op in ("<<=", ">>=") else self.expr(2)
            return [f"{r.choice(numeric)} {op} {e};"]
        if k == "incdec" and numeric:
            v = r.choice(numeric)
            return [r.choice([f"{v}++;", f"{v}--;", f"++{v};", f"--{v};"])]
        if k == "store":
            a = r.choice(list(self.arrays))
            i = self.index(a)
            form = r.random()
            if form < 0.6:
                return [f"{a}[{i}] = {self.expr(2)};"]
            if form < 0.85:
                op = r.choice(["+=", "-=", "*=", "^=", "/=", ">>=", "|="])
                return [f"{a}[{i}] {op} {self.count() if op == '>>=' else self.expr(2)};"]
            return [f"{a}[{i}]{r.choice(['++', '--'])};"]
        if k == "if":
            out = [f"if ({self.cond()}) {{"] + self.block(depth - 1, r.randint(1, 3), can_break, can_continue)
            if r.random() < 0.5:
                out += ["} else {"] + self.block(depth - 1, r.randint(1, 2), can_break, can_continue)
            return out + ["}"]
        if k == "for":
            i = self.fresh("i")
            names = [a for a, (_, n, c, _) in self.arrays.items() if c is None]
            if names and r.random() < 0.6:
                bound = self.arrays[r.choice(names)][1]
            else:
                bound = str(r.randint(0, 5))
            down = r.random() < 0.25
            head = f"for (int {i} = {bound} - 1; {i} > -1; {i}--) {{" if down else f"for (int {i} = 0; {i} < {bound}; {i}++) {{"
            saved = dict(self.ro)
            self.ro[i] = "int"
            self.bounds[i] = bound
            out = [head] + self.block(depth - 1, r.randint(1, 3), True, True) + ["}"]
            self.ro = saved
            return out
        if k == "forgen":
            i = self.fresh("i")
            step = r.choice([f"{i} += 2", f"{i} += 3", f"{i}++, p0 = p0"])
            saved = dict(self.ro)
            self.ro[i] = "long"
            out = [f"long {i};", f"for ({i} = {r.randint(-2, 3)}; {i} < {r.randint(2, 9)}; {step}) {{"] + self.block(depth - 1, r.randint(1, 3), True, True) + ["}"]
            self.ro = saved
            self.ro[i] = "long"
            return out
        if k == "while":
            w = self.fresh("w")
            saved = dict(self.ro)
            self.ro[w] = "int"
            out = [f"int {w} = 0;", f"while ({w} < {r.randint(1, 5)}{' && ' + self.cond() if r.random() < 0.4 else ''}) {{", f"{w}++;"] \
                + self.block(depth - 1, r.randint(1, 3), True, True) + ["}"]
            self.ro = saved
            self.ro[w] = "int"
            return out
        if k == "do":
            w = self.fresh("w")
            saved = dict(self.ro)
            self.ro[w] = "int"
            out = [f"int {w} = 0;", "do {", f"{w}++;"] + self.block(depth - 1, r.randint(1, 3), True, True) \
                + [f"}} while ({w} < {r.randint(1, 4)}{' && ' + self.cond() if r.random() < 0.4 else ''});"]
            self.ro = saved
            self.ro[w] = "int"
            return out
        if k == "switch":
            labels = r.sample([-1, 0, 1, 2, 3, 5, 7, 31, 255], r.randint(2, 4))
            out = [f"switch ({self.expr(2)}) {{"]
            for j, v in enumerate(labels):
                out.append(f"case {v}:" + (f" case {v + 100}:" if r.random() < 0.3 else "") + " {")
                out += self.block(depth - 1, r.randint(1, 2), False, can_continue) + ["} break;"]
                if j == 0 and r.random() < 0.6:
                    out += ["default: {"] + self.block(depth - 1, 1, False, can_continue) + ["} break;"]
            return out + ["}"]
        if k == "array":
            b, t, c = self.fresh("b"), r.choice(self.ITEMS), r.randint(1, 5)
            line = f"{t} {b}[{c}] = {{{', '.join(self.expr(1) for _ in range(r.randint(1, c)))}}};"
            self.arrays[b] = (t, str(c), c, False)
            return [line]
        if k == "struct":
            if self.structs and r.random() < 0.4:
                s = self.fresh("s")
                line = f"struct S {s}; {s} = {r.choice(self.structs)};"
            else:
                s = self.fresh("s")
                line = f"struct S {s} = {{{self.expr(1)}, {self.expr(1)}, {self.expr(1)}}};"
            self.struct(s)
            return [line]
        if k == "return":
            return [f"if ({self.cond()}) {{"] + self.result() + ["}"]
        if k == "break":
            return [f"if ({self.cond()}) {{ break; }}"]
        if k == "continue":
            return [f"if ({self.cond()}) {{ continue; }}"]
        if k == "call":
            scalar = [c for c in self.callable if not c.ret.startswith("struct ") and (self.rec or not any(p[0] in ("struct", "sptr") for p in c.params))]
            got = self.call(r.choice(scalar), True) if scalar else None
            if got:
                self.calls = True
                # the target is found after the call: nothing in it may be read from memory (clower.order)
                return [f"{r.choice([t for t in targets if t.count('.') + t.count('->') < 2])} = {got};"]
        return [f"{r.choice(targets)} = {self.expr(2)};"]

    def call(self, c, wrap=False):
        """A call of an earlier function with arguments that keep its claims true, or None."""
        r = self.r
        args = {}
        star = False
        for kind, ty, name, *rest in c.params:
            if kind == "sptr":                      # the address of a local only where the callee keeps no pointer
                args[name] = self.psrc(ty, c.keeps, plain=True)
                self.keeps = self.keeps or c.keeps and args[name] in self.ptrs
            elif kind == "struct":
                fit = self.places(ty)
                if star:                             # only one struct argument is read through a pointer (clower.call)
                    fit = [x for x in fit if x in self.recs]
                if not fit:
                    return None
                args[name] = r.choice(fit)
                star = star or args[name] not in self.recs
            if kind != "array":
                continue
            fit = [a for a, (item, n, const, param) in self.arrays.items()
                   if param and item == ty and ((const is None) if isinstance(rest[0], str) else (const is not None and const >= rest[0]))]
            if not fit:
                return None
            a = r.choice(fit)
            args[name] = a
            if isinstance(rest[0], str):
                args[rest[0]] = self.arrays[a][1]
        self.nomem = True                           # beside a call, no memory read: C leaves their order open
        plain = [v for v in list(self.vars) + list(self.ro)] + ["3"]    # after `*p` as an argument, nothing that can fail
        text = f"{c.name}({', '.join(args.get(p[2]) or (r.choice(plain) if star else self.expr(1)) for p in c.params)})"
        text = text if not wrap or r.random() < 0.6 else f"({text} {r.choice(['+', '-', '^', '<'])} {self.expr(1)})"
        self.nomem = False
        return text

    def cond(self):
        r = self.r
        if self.ptrs and r.random() < 0.2:
            p = r.choice(list(self.ptrs))
            q = r.choice([x for x, t in self.ptrs.items() if t == self.ptrs[p]])
            return r.choice([f"{p} != NULL", f"{p} == NULL", f"!{p}", p, f"{p} == {q}", f"{p} != {q}"])
        if r.random() < 0.6:
            return f"{self.expr(1)} {r.choice(['<', '>', '<=', '>=', '==', '!='])} {self.expr(1)}"
        return self.expr(2)

    def count(self):
        """A shift count: mostly in range."""
        x = self.r.random()
        if x < 0.5:
            return str(self.r.choice([0, 1, 2, 3, 7, 8, 15, 31]))
        if x < 0.8:
            return f"({self.expr(1)} & {self.r.choice([7, 31, 63])})"
        return self.expr(1)

    def index(self, a):
        """An index into array a: mostly inside it, often one off its ends, rarely far away (where only a guard of
        64 KiB stands between a miss and memory that no sanitizer watches)."""
        r = self.r
        item, n, const, _ = self.arrays[a]
        x = r.random()
        mine = [v for v, b in self.bounds.items() if b == n and v in self.ro]
        if mine and x < 0.45:
            return r.choice(mine)
        if x < 0.5 and self.bounds:
            return r.choice([v for v in self.bounds if v in self.ro] or ["0"])
        if x < 0.62:
            return str(r.randint(0, const - 1)) if const else "0"
        if x < 0.72:
            return f"{n} - 1"
        if x < 0.86:
            return f"(unsigned char) ({self.expr(1)}) % {n}"
        if x < 0.91:
            return f"({self.expr(1)} & {r.choice([1, 3, 7])})"
        if x < 0.95:
            return r.choice(["(-1)", n, f"{n} - 2"])
        if x < 0.98:
            return f"(signed char) ({self.expr(1)})"
        return self.expr(1)

    def expr(self, depth, mem=True):
        r = self.r
        mem = mem and not self.nomem
        if depth <= 0 or r.random() < 0.25:
            x = r.random()
            names = list(self.vars) + list(self.ro)
            if mem and self.mems and r.random() < 0.3:
                return r.choice(list(self.mems))
            if names and x < 0.55:
                return r.choice(names)
            if mem and self.arrays and x < 0.7:
                a = r.choice(list(self.arrays))
                return f"{a}[{self.index(a)}]"
            if x < 0.9:
                return "(%d)" % r.randint(-3, 12) if r.random() < 0.6 else r.choice(self.LITS)
            return r.choice(["sizeof(int)", "(int) sizeof(long)", "HIGH", "'0'"])
        x = r.random()
        if x < 0.68:
            op = r.choice(self.BIN)
            right = self.count() if op in ("<<", ">>") and r.random() < 0.8 else self.expr(depth - 1, mem)
            return f"({self.expr(depth - 1, mem)} {op} {right})"
        if x < 0.78:
            return f"({r.choice(['-', '~', '!'])}({self.expr(depth - 1, mem)}))"
        if x < 0.9:
            return f"(({r.choice(self.SCALARS)}) {self.expr(depth - 1, mem)})"
        return f"({self.cond()} ? {self.expr(depth - 1, mem)} : {self.expr(depth - 1, mem)})"

    def args(self, case):
        """One input for a case: small values mostly, the ends of each type often, arrays as long as they claim."""
        r, out, lengths = self.r, [], {}
        T = ctypes()

        def value(ty):
            if ty == "_Bool":
                return r.randint(0, 1)
            lo, hi = limits(T[ty])
            if r.random() < 0.7:
                return max(lo, min(hi, r.randint(-8, 8)))
            return r.choice([lo, hi, 0, 1, max(lo, -1), hi - 1, lo + 1, hi // 2])
        for kind, ty, name, *rest in case.params:
            if kind == "array" and isinstance(rest[0], str):
                x = r.random()
                lengths[rest[0]] = r.randint(1, 5) if x < 0.93 else 0 if x < 0.97 else -1
        pool, given = [], {}
        if any(kind in ("sptr", "struct") and ty != "S" for kind, ty, *_ in case.params):
            ns = range(r.randint(1, 4))
            pool = [("N", (value("int"), value("unsigned char"), value("long"), r.randint(0, 1), r.choice(ns) if r.random() < 0.55 else None)) for _ in ns]
            if any(ty == "P" for kind, ty, *_ in case.params if kind in ("sptr", "struct")):
                pool += [("P", self.value("P", value, pool)) for _ in range(r.randint(1, 2))]
        for kind, ty, name, *rest in case.params:
            if kind == "scalar":
                out.append(lengths[name] if name in lengths else value(ty))
            elif kind == "struct":
                out.append(self.value(ty, value, pool))
            elif kind == "sptr":                     # NULL now and then; often the struct that another parameter has
                if r.random() < 0.08:
                    out.append(None)
                elif ty in given and r.random() < 0.5:
                    out.append(given[ty])
                else:
                    out.append(r.choice([j for j, (sn, _) in enumerate(pool) if sn == ty]))
                    given[ty] = out[-1]
            else:
                n = rest[0] if isinstance(rest[0], int) else max(lengths[rest[0]], 0)
                out.append([value(ty) for _ in range(n)])
        return W(pool, *out)

    def value(self, sn, value, pool):
        """A value of a struct of the prelude; a pointer in it is NULL or a struct of the pool."""
        out = []
        for f, t in RECORDS[sn]:
            if pointee(t):
                fit = [j for j, (other, _) in enumerate(pool) if other == pointee(t)]
                out.append(self.r.choice(fit) if fit and self.r.random() < 0.7 else None)
            else:
                out.append(self.value(t[7:], value, pool) if t.startswith("struct ") else value(t))
        return tuple(out)


def edge_cases():
    """The edge cases, each named e_<name> (div, switch and others are taken in C)."""
    return [Case("e_" + name, ret, params, re.sub(r"\b(%s)\(" % "|".join(CALLEES), r"e_\1(", body), inputs)
            for name, ret, params, body, inputs in EDGE]


def refusals(work):
    """Each snippet of REFUSALS, lowered: the reason must be the one stated (None: it must be lowered)."""
    work.mkdir(parents=True, exist_ok=True)
    problems = []
    for k, (src, want) in enumerate(REFUSALS):
        path = work / f"r{k}.c"
        path.write_text(src + "\n")
        got = [x for x in functions(Unit(path, out=work / "r.json")) if x[0] == "f"]
        why = got[0][3][0] if got and got[0][3] else None
        if not got or why != want:
            problems.append({"source": src, "expected": want, "got": got[0][3] if got else "no function f"})
    return problems


def run(n_programs, runs, seed, batch=100, edges=True, work=None):
    work = work or SCRATCH / "harness"
    r = random.Random(seed)
    g = Gen(r)
    total, bad, refused = collections.Counter(), [], {}
    obligations, failed = collections.Counter(), collections.Counter()
    batches = []
    if edges:
        batches.append(edge_cases())
    programs = []
    for k in range(n_programs):
        c = g.program(k)
        c.inputs = [g.args(c) for _ in range(runs)]
        programs.append(c)
        if len(programs) == batch or k == n_programs - 1:
            batches.append(programs)
            programs = []
            g.reset()
    for i, cases in enumerate(batches):
        got = check(work / f"b{i}", cases)
        total.update(got["stats"])
        bad += got["disagreements"]
        refused.update(got["refused"])
        obligations.update(got["obligations"])
        failed.update(got["failed"])
    return {"stats": dict(sorted(total.items())), "obligations met": dict(obligations), "obligations failed": dict(failed),
            "refused": refused, "disagreements": bad[:12], "disagreement count": len(bad)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--programs", type=int, default=300)
    ap.add_argument("--runs", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--batch", type=int, default=100)
    ap.add_argument("--fault", action="append", default=[])
    a = ap.parse_args()
    ACTIVE.update(a.fault)
    t = time.time()
    p = platform()
    out = {"clang": p["version"], "target": p["target"], "model": p["model"], "faults planted": sorted(ACTIVE)}
    out["refusals"] = {"snippets": len(REFUSALS), "problems": refusals(SCRATCH / "harness" / "refusals")}
    out.update(run(a.programs, a.runs, a.seed, a.batch))
    out["seconds"] = round(time.time() - t, 1)
    json.dump(out, sys.stdout, indent=1, default=str)
    print()
    sys.exit(1 if out["disagreement count"] or out["refusals"]["problems"] or out["refused"] else 0)


if __name__ == "__main__":
    main()

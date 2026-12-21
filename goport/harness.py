"""The lowering and Go's rules against real Go binaries (DESIGN.md section 13, acceptance 2 and 3).

Go functions are written to one file: fixed edge cases, each aimed at one rule, and random programs in the subset.
Go's own type checker (through gosrc/dump.go) says which of the random programs are legal Go; the others are dropped
and counted, since Go checks constant expressions, constant indices and constant divisors at compile time. The file
is compiled once with a driver (gosrc/driver.go.txt) into one binary. The same file is lowered to the checking tree
(golower.py) and run by the reference evaluator (evaluate.py), with every obligation watched. For every input the two
must agree on the results or on the kind of panic, and on what the arguments hold afterwards.

Every lowered function also goes through the shared checker (with both patches in), and each obligation gets the
helper's opinion (shared/prove.py). No obligation that it calls proved may fail in a run, and no obligation may fail
that the checker has no site for. A second file holds Go that is outside the subset: each function of it must be
refused, for the reason that is written beside it.

A run is not compared where Go itself leaves the answer open (how much room append allocates) and where the reference
evaluator ran out of fuel; both are counted. A random program that the lowering refuses because Go leaves the order
of evaluation open is counted and dropped; any other refusal is a failure.

    python3 -I goport/run.py harness [--programs N] [--runs M] [--seed S] [--fault NAME]
"""
import argparse
import collections
import json
import random
import re
import subprocess
import sys
import time

from . import godump
from .evaluate import Map, Run, Slice, encode, new_slice
from .golower import functions
from .planted import ACTIVE
from .proposed import PATCHED
from .rules import language

I8, I16, I32, I64 = 2**7, 2**15, 2**31, 2**63
INTS = {"int": (64, True), "int8": (8, True), "int16": (16, True), "int32": (32, True), "int64": (64, True),
        "uint": (64, False), "uint8": (8, False), "uint16": (16, False), "uint32": (32, False), "uint64": (64, False)}


class Cap(list):
    """A slice argument with room for `extra` more items."""

    def __init__(self, items, extra):
        super().__init__(items)
        self.extra = extra


HELPERS = """
func setfirst(a [4]int32) [4]int32 { a[0] = 5; return a }
func bump(xs []int64) { xs[0]++ }
func sq(x int64) int64 { return x * x }
func isneg(a int32) bool { return a < 0 }
func divmod(a int64, b int64) (int64, int64) { return a / b, a % b }
func two(a int64, b int64) int64 { return a + b }
"""
HELPER_NAMES = set(re.findall(r"^func (\w+)", HELPERS, re.M))
A3, A5 = [1, 2, 3], [10, 20, 30, 40, 50]
SHIFTS = [(1, 0), (1, 31), (1, 32), (1, 33), (1, 63), (1, 64), (1, 65), (-1, 31), (-8, 1), (-8, 63), (-8, 64), (-8, 1000), (3, -1), (5, -64)]
# ---- edge cases: (name, parameters, results, body, inputs)
EDGE = [
    ("div32", "a int32, b int32", ["int32"], "return a / b", [(-I32, -1), (7, -2), (-7, 2), (-7, -2), (7, 0), (0, -1), (I32 - 1, -1)]),
    ("rem32", "a int32, b int32", ["int32"], "return a % b", [(-I32, -1), (7, -2), (-7, 2), (-7, -2), (5, 0), (-1, I32 - 1)]),
    ("div64", "a int64, b int64", ["int64"], "return a / b", [(-I64, -1), (7, -2), (-7, 2), (I64 - 1, -1), (3, 0)]),
    ("rem64", "a int64, b int64", ["int64"], "return a % b", [(-I64, -1), (-7, 2), (7, -2), (3, 0)]),
    ("div8", "a int8, b int8", ["int8"], "return a / b", [(-128, -1), (-7, 2), (127, -1), (1, 0)]),
    ("divint", "a int, b int", ["int"], "return a / b", [(-I64, -1), (-I32, -1), (-7, 2), (1, 0)]),
    ("udiv", "a uint32, b uint32", ["uint32", "uint32"], "return a / b, a % b", [(2 * I32 - 1, 2), (7, 0), (2 * I32 - 1, 2 * I32 - 1)]),
    ("udiv64", "a uint64, b uint64", ["uint64", "uint64"], "return a / b, a % b", [(2 * I64 - 1, 3), (2 * I64 - 1, I64), (I64, 0)]),
    ("add8", "a int8, b int8", ["int8", "int8", "int8"], "return a + b, a - b, a * b", [(127, 1), (-128, -1), (-128, 1), (100, 100), (16, 8)]),
    ("uadd8", "a uint8, b uint8", ["uint8", "uint8", "uint8"], "return a + b, a - b, a * b", [(255, 1), (0, 1), (16, 16), (200, 100)]),
    ("add32", "a int32, b int32", ["int32", "int32"], "return a + b, a * b", [(I32 - 1, 1), (-I32, -1), (65536, 65536), (46341, 46341)]),
    ("add64", "a int64, b int64", ["int64", "int64"], "return a + b, a * b", [(I64 - 1, 1), (-I64, -1), (2**32, 2**32), (I64 - 1, 2)]),
    ("addint", "a int, b int", ["int", "int"], "return a + b, a * b", [(I32 - 1, 1), (65536, 65536), (I64 - 1, 1), (-I64, -1)]),
    ("adduint", "a uint, b uint", ["uint", "uint", "uint"], "return a + b, a - b, a * b", [(2 * I32 - 1, 1), (0, 1), (2 * I64 - 1, 2), (2**32, 2**32)]),
    ("umul64", "a uint64, b uint64", ["uint64", "uint64"], "return a * b, a - b", [(2 * I64 - 1, 2), (2**32, 2**32), (0, 1)]),
    ("neg", "a int32", ["int32", "int32"], "return -a, ^a", [(-I32,), (I32 - 1,), (0,)]),
    ("uneg", "a uint16", ["uint16", "uint16"], "return -a, ^a", [(0,), (1,), (65535,)]),
    ("uneg64", "a uint64", ["uint64", "uint64"], "return -a, ^a", [(0,), (1,), (2 * I64 - 1,)]),
    ("andnot", "a int32, b int32", ["int32", "int32", "int32", "int32"], "return a &^ b, a & b, a | b, a ^ b", [(-1, 255), (0x7fffffff, -I32), (12, 10)]),
    ("shl32", "a int32, n int", ["int32"], "return a << n", SHIFTS),
    ("shr32", "a int32, n int", ["int32"], "return a >> n", SHIFTS + [(-I32, 31), (-I32, 32), (I32 - 1, 30)]),
    ("shl64", "a int64, n int", ["int64"], "return a << n", SHIFTS),
    ("shr64", "a int64, n int", ["int64"], "return a >> n", SHIFTS + [(-I64, 63), (-I64, 64)]),
    ("shl8", "a int8, n int8", ["int8"], "return a << n", [(1, 6), (1, 7), (1, 8), (1, 9), (-1, 7), (1, -1), (3, 127)]),
    ("shlint", "a int, n int", ["int"], "return a << n", [(1, 31), (1, 32), (1, 40), (1, 63), (1, 64)]),
    ("ushr32", "a uint32, n uint", ["uint32", "uint32"], "return a >> n, a << n", [(2 * I32 - 1, 0), (2 * I32 - 1, 31), (2 * I32 - 1, 32), (2 * I32 - 1, 33), (1, I64), (1, 2 * I64 - 1)]),
    ("ushr64", "a uint64, n uint8", ["uint64", "uint64"], "return a >> n, a << n", [(2 * I64 - 1, 63), (2 * I64 - 1, 64), (2 * I64 - 1, 255), (1, 0)]),
    ("shlbig", "a int32, n uint64", ["int32", "int32"], "return a << n, a >> n", [(-1, 2 * I64 - 1), (-1, 32), (5, 1)]),
    ("shraug", "a int16, n int16", ["int16"], "a <<= n; a >>= 1; return a", [(1, 14), (1, 15), (1, 16), (1, -1), (-3, 2)]),
    ("conv8", "a int32", ["int8", "uint8", "int16"], "return int8(a), uint8(a), int16(a)", [(128,), (255,), (-129,), (127,), (65536 + 300,), (-I32,)]),
    ("convu", "a int32", ["uint32", "uint64", "uint"], "return uint32(a), uint64(a), uint(a)", [(-1,), (-I32,), (5,)]),
    ("convs", "a uint64", ["int64", "int32", "int"], "return int64(a), int32(a), int(a)", [(I64,), (2 * I64 - 1,), (2**32 + 5,), (7,)]),
    ("convw", "a int8", ["uint64", "uint16", "int64"], "return uint64(a), uint16(a), int64(a)", [(-1,), (-128,), (127,)]),
    ("convint", "a int64", ["int", "int32"], "return int(a), int32(a)", [(2**40,), (-2**40 - 1,), (I64 - 1,)]),
    ("convmix", "a uint8, b int8", ["int"], "return int(a) + int(b)", [(255, -128), (255, 127)]),
    ("ucmp", "a uint64, b uint64", ["bool", "bool"], "return a > b, a-b > 1", [(2 * I64 - 1, 1), (I64, I64 - 1), (0, 1)]),
    ("index", "xs []int64, i int", ["int64"], "return xs[i]", [(A3, 0), (A3, 2), (A3, 3), (A3, -1), ([], 0), (Cap(A3, 2), 3)]),
    ("uindex", "xs []int32, i uint8", ["int32"], "return xs[i]", [(A3, 0), (A3, 2), (A3, 3), (A3, 255)]),
    ("index8", "xs []int32, i int8", ["int32"], "return xs[i+1]", [(A3, 0), (A3, 127), (A3, -1), (A3, -2)]),
    ("strindex", "s string, i int", ["uint8"], "return s[i]", [(b"ab\xff\x80", 0), (b"ab\xff\x80", 2), (b"ab\xff\x80", 4), (b"ab", -1), (b"", 0)]),
    ("strconst", "i int", ["uint8", "int"], 'return "h\\u00e9llo"[i], len("h\\u00e9llo")', [(0,), (1,), (5,), (6,)]),
    ("arrindex", "arr [4]int32, i int", ["int32"], "return arr[i]", [([1, 2, 3, 4], 3), ([1, 2, 3, 4], 4), ([1, 2, 3, 4], -1)]),
    ("store", "xs []int64, i int", ["int64"], "xs[i] = 9; return xs[0]", [([1, 2], 1), ([1, 2], 0), ([1, 2], 2), ([1, 2], -1)]),
    ("slice2", "xs []int64, i int, j int", ["int", "int"], "t := xs[i:j]; return len(t), cap(t)",
     [(A5, 1, 3), (A5, 0, 5), (A5, 5, 5), (A5, 3, 2), (A5, -1, 2), (A5, 2, 6), (Cap(A3, 2), 1, 5), (Cap(A3, 2), 1, 6), (Cap(A3, 2), 4, 5), ([], 0, 0)]),
    ("slice3", "xs []int64, i int, j int, k int", ["int", "int"], "t := xs[i:j:k]; return len(t), cap(t)",
     [(A5, 1, 3, 4), (A5, 1, 3, 5), (A5, 1, 3, 6), (A5, 1, 3, 2), (A5, 2, 1, 4), (Cap(A3, 2), 0, 4, 5), (Cap(A3, 2), 0, 4, 6), (A5, -1, 3, 4)]),
    ("slicelo", "xs []int64, i int", ["int", "int"], "t := xs[i:]; return len(t), cap(t)", [(A5, 0), (A5, 5), (A5, 6), (Cap(A3, 2), 3), (Cap(A3, 2), 4), (A5, -1)]),
    ("slicehi", "xs []int64, j int", ["int", "int64"], "t := xs[:j]; return len(t), t[len(t)-1]", [(A5, 5), (A5, 6), (Cap([1, 2], 3), 4), (Cap([1, 2], 3), 6), (A5, 0)]),
    ("strslice", "s string, i int, j int", ["string"], "return s[i:j]", [(b"hello", 1, 3), (b"hello", 0, 5), (b"hello", 0, 6), (b"hello", 3, 2), (b"hello", -1, 2)]),
    ("arrslice", "arr [4]int32, i int, j int", ["int32", "int", "int"], "t := arr[i:j]; if len(t) > 0 { t[0] = 99 }; return arr[1], len(t), cap(t)",
     [([1, 2, 3, 4], 1, 3), ([1, 2, 3, 4], 0, 4), ([1, 2, 3, 4], 2, 5), ([1, 2, 3, 4], 3, 1)]),
    ("alias", "xs []int64", ["int64", "int64"], "t := xs[1:3]; t[0] = 7; xs[2] = 8; return xs[1], t[1]", [(A5,), ([1, 2],)]),
    ("appendin", "xs []int64", ["int64", "int64", "int"], "ys := append(xs[:1], 42); return xs[1], ys[1], len(ys)", [(A3,), ([5, 6],), ([5],)]),
    ("appendgrow", "xs []int64", ["int64", "int64"], "ys := append(xs, 1); ys[0] = 77; return xs[0], ys[len(ys)-1]", [(A3,), (Cap(A3, 1),), (Cap(A3, 4),)]),
    ("appendtwo", "xs []int64", ["int64", "int64"], "ys := append(xs, 1); zs := append(xs, 2); return ys[len(xs)], zs[len(xs)]", [(Cap(A3, 2),), (Cap([], 1),)]),
    ("appendmany", "xs []int64, ys []int64", ["int", "int64"], "zs := append(xs, ys...); zs = append(zs, 7, 8); return len(zs), zs[len(xs)]", [(A3, A5), ([], [4]), (A3, [])]),
    ("appendnil", "a int64, b int64", ["int64", "int"], "var xs []int64; xs = append(xs, a); xs = append(xs, b); return xs[0] - xs[1], len(xs)", [(5, 3)]),
    ("appendstr", "s string", ["int", "uint8"], 'b := append([]byte("ab"), s...); return len(b), b[len(b)-1]', [(b"xyz",), (b"",), (b"\xff",)]),
    ("bytes", "s string", ["int", "string", "uint8"], "b := []byte(s); b[0] = 'x'; return len(b), s, b[0]", [(b"abc",), (b"",)]),
    ("nilmap", "m map[int64]int64, k int64", ["int"], "m[k] = 1; return len(m)", [(None, 1), ({}, 1), ({1: 5}, 1), ({1: 5}, 2)]),
    ("mapread", "m map[int64]int64, k int64", ["int64", "int"], "return m[k], len(m)", [(None, 1), ({}, 1), ({1: 5}, 1), ({1: 5}, 2)]),
    ("mapok", "m map[int64]int64, k int64", ["int64", "bool"], "v, ok := m[k]; return v, ok", [(None, 1), ({1: 0}, 1), ({1: 5}, 2)]),
    ("mapdel", "m map[int64]int64, k int64", ["int"], "delete(m, k); delete(m, k); return len(m)", [(None, 1), ({1: 5, 2: 6}, 1), ({1: 5}, 2)]),
    ("mapaug", "m map[int64]int32, k int64", ["int32"], "m[k] += 5; m[k]++; return m[k]", [({}, 1), ({1: I32 - 3}, 1), (None, 1)]),
    ("mapstr", "m map[string]int32, s string", ["int32", "int"], 'm[s]++; m["a"] += 2; return m[s], len(m)', [({}, b"a"), ({}, b"\xff"), ({b"a": 1}, b"b")]),
    ("mapbool", "m map[bool]int8, a int8", ["int8", "int8"], "m[a > 0] = a; return m[true], m[false]", [({}, 3), ({}, -3), ({True: 1, False: 2}, 0)]),
    ("varmap", "k int", ["int", "int"], "var m map[int]int; return len(m), m[k]", [(3,)]),
    ("varmapw", "k int", ["int"], "var m map[int]int; m[k] = 2; return len(m)", [(3,)]),
    ("makemap", "k int", ["int", "int"], "m := make(map[int]int); m[k] = 2; m[k+1] = 3; return len(m), m[k]", [(3,), (I64 - 1,)]),
    ("maplit", "k int8", ["int", "int"], "m := map[int8]int{1: 10, 2: 20}; return m[k], len(m)", [(1,), (2,), (3,)]),
    ("arrcopy", "arr [4]int32", ["int32", "int32", "bool"], "b := arr; b[0] = 9; return arr[0], b[0], arr == b", [([1, 2, 3, 4],), ([9, 2, 3, 4],)]),
    ("arrcall", "arr [4]int32", ["int32", "int32"], "b := setfirst(arr); return arr[0], b[0]", [([1, 2, 3, 4],)]),
    ("arrzero", "a int16", ["[3]int16"], "var arr [3]int16; arr[1] = a; return arr", [(7,)]),
    ("arrlit", "a int8", ["[4]int8", "int"], "arr := [4]int8{1, a}; return arr, len(arr)", [(7,)]),
    ("arrinslice", "arr [4]int32", ["int32", "int32"], "xs := [][4]int32{arr}; xs[0][1] = 50; b := xs[0]; b[2] = 60; return xs[0][1] + xs[0][2], arr[1]", [([1, 2, 3, 4],)]),
    ("slicecall", "xs []int64", ["int64"], "bump(xs); return xs[0]", [(A3,), ([],)]),
    ("rangecopy", "arr [4]int32", ["int32"], "var s int32; for i, v := range arr { arr[3] = 100; s += v + int32(i) }; return s", [([1, 2, 3, 4],)]),
    ("rangelive", "xs []int64", ["int64"], "var s int64; for i, v := range xs { if i+1 < len(xs) { xs[i+1] = 100 }; s += v }; return s", [(A3,), ([],)]),
    ("rangegrow", "xs []int64", ["int", "int64"], "var s int64; for _, v := range xs { xs = append(xs, v); s += v }; return len(xs), s", [(A3,), ([],)]),
    ("rangecut", "xs []int64", ["int"], "n := 0; for i := range xs { xs = xs[:1]; n += i }; return n", [(A3,)]),
    ("rangeint", "n int", ["int"], "s := 0; for i := range n { s += i }; return s", [(5,), (0,), (-3,)]),
    ("rangeset", "xs []int64", ["int", "int64"], "var i int; var v int64; for i, v = range xs { }; return i, v", [(A3,), ([],)]),
    ("counting", "xs []int64", ["int64"], "var s int64; for i := 0; i < len(xs); i++ { s += xs[i] }; return s", [([I64 - 1, 1],), (A3,), ([],)]),
    ("down", "xs []int64", ["int64"], "var s int64; for i := len(xs) - 1; i >= 0; i-- { s = s*3 + xs[i] }; return s", [(A5,), ([7],), ([],)]),
    ("closed", "a int8", ["int"], "s := 0; for i := a; i <= 100; i++ { s += int(i) }; return s", [(0,), (98,), (101,), (-128,)]),
    ("udown", "a uint8", ["int"], "s := 0; for i := a; i > 0; i-- { s += int(i) }; return s", [(0,), (4,), (255,)]),
    ("wide", "a uint8", ["int"], "s := 0; for i := a; i <= 255; i++ { s++; if s > 300 { break } }; return s", [(250,)]),
    ("contin", "n int", ["int"], "s := 0; for i := 0; i < n; i += 1 { if i%2 == 0 { continue }; s += i }; return s", [(6,), (0,)]),
    ("contin2", "n int", ["int"], "s := 0; for i := 0; i < n; i += 3 { if i == 3 { continue }; s += i }; return s", [(10,), (0,)]),
    ("after", "n int", ["int"], "i := 0; for i = 0; i < n; i++ { }; return i", [(4,), (-2,)]),
    ("assigned", "n int", ["int"], "s := 0; for i := 0; i < n; i++ { if i == 1 { i = 3 }; s += i }; return s", [(6,)]),
    ("bound", "xs []int64", ["int"], "n := 0; for i := 0; i < len(xs); i++ { xs = xs[:len(xs)-1]; n++ }; return n", [(A5,)]),
    ("switch1", "a int32", ["int32"], "var r int32; switch a { case 1, 2: r = 10; case 3: r = 20; default: r = 30 }; return r", [(1,), (2,), (3,), (4,)]),
    ("switch2", "a int32", ["int32"], "var r int32; switch { default: r = 30; case a > 5: r = 10; case a > 2: r = 20 }; return r", [(9,), (3,), (0,)]),
    ("switch3", "a int32", ["int32"], "r := a; for i := 0; i < 3; i++ { switch x := a + int32(i); x { case 2: if a > 0 { break }; r += 100; case 3: r += 1000 }; r++ }; return r",
     [(1,), (2,), (0,), (-5,)]),
    ("switch4", "s string", ["int"], 'switch s { case "a", "bc": return 1; case "": return 2 }; return 3', [(b"a",), (b"bc",), (b"",), (b"zz",)]),
    ("swap", "a int32, b int32", ["int32", "int32"], "a, b = b, a; return a, b", [(1, 2)]),
    ("swapidx", "xs []int64, i int", ["int64", "int64", "int"], "i, xs[i] = 1, 50; return xs[0], xs[1], i", [(A3, 0), (A3, 5)]),
    ("rotate", "xs []int64", ["int64", "int64", "int64"], "xs[0], xs[1], xs[2] = xs[1], xs[2], xs[0]; return xs[0], xs[1], xs[2]", [(A3,), ([1, 2],)]),
    ("multi", "a int64, b int64", ["int64", "int64", "bool"], "return a / b, a % b, a > b", [(7, 2), (-7, 2), (1, 0)]),
    ("named", "a int64, b int64", ["q int64", "r int64"], "q = a / b; if q > 100 { return }; r = a % b; return", [(7, 2), (1000, 3), (1, 0)]),
    ("named2", "a int64", ["q int64", "ok bool"], "if a > 0 { return a, true }; return", [(7,), (-1,)]),
    ("shadow", "a int32", ["int32"], "x := a; if a > 0 { x := x * 2; _ = x }; { x := int64(7); _ = x }; return x", [(5,), (-5,)]),
    ("shadow2", "n int", ["int"], "s := 0; for i := 0; i < n; i++ { s := s + i; _ = s }; return s", [(4,)]),
    ("shadow3", "a int32", ["int32"], "if a := a + 1; a > 3 { return a }; return a", [(5,), (1,)]),
    ("constbig", "a int64", ["int64"], "const big = 1 << 100; return int64(big>>98) + a", [(1,)]),
    ("constexact", "a int64", ["int64", "int64"], "return a + (1<<62)*4/8, a + 7/2*2", [(1,)]),
    ("constneg", "a int8", ["int8", "int"], "const k = -7; return a + k/2, k%4", [(1,)]),
    ("orderbin", "xs []int64, a int64, b int64", ["int64"], "return a/b + xs[5]", [(A3, 1, 0), (A3, 1, 1)]),
    ("orderbin2", "xs []int64, a int64, b int64", ["int64"], "return xs[5] + a/b", [(A3, 1, 0), (A3, 1, 1)]),
    ("orderstore", "xs []int64, a int64, b int64", ["int64"], "xs[5] = a / b; return 0", [(A3, 1, 0), (A3, 1, 1)]),
    ("orderaug", "xs []int64, a int64, b int64", ["int64"], "xs[5] += a / b; return 0", [(A3, 1, 0), (A3, 1, 1)]),
    ("orderargs", "xs []int64, a int64, b int64", ["int64"], "r := two(a/b, xs[5]); return r", [(A3, 1, 0), (A3, 1, 1)]),
    ("ordershift", "a int64, n int, b int64", ["int64"], "return a<<n + a/b", [(1, -1, 0), (1, 1, 0), (1, -1, 1)]),
    ("orderslice", "xs []int64, a int, b int", ["int"], "return len(xs[a/b:9])", [(A3, 1, 0), (A3, 1, 1)]),
    ("ordertuple6", "xs []int64", ["int64"], "xs[0], xs[9] = 5, 6; return 0", [(A3,)]),
    ("orderaug2", "xs []int64, a int64, b int64", ["int64"], "xs[a/b] += xs[9]; return 0", [(A3, 1, 0), (A3, 1, 1)]),
    ("ordermap", "m map[int64]int64, a int64, b int64", ["int64"], "m[1] = a / b; return 0", [(None, 1, 0), (None, 1, 1)]),
    ("ordermap2", "m map[int64]int64, xs []int64", ["int64"], "m[xs[9]] = 1; return 0", [(None, A3)]),
    ("constexact2", "a int8, b uint8", ["int8", "uint8", "int64"], "return a + (1<<40)>>38, b + (300 - 290), int64(a) + 1<<70>>68 - (1<<62)/(1<<61)", [(1, 1), (-128, 250)]),
    ("strcmp", "s string, t string", ["bool", "bool", "bool"], "return s < t, s == t, s >= t", [(b"a", b"b"), (b"ab", b"a"), (b"\xff", b"a"), (b"", b"")]),
    ("strcat", "s string, t string", ["int", "string"], 'u := s + t; u += "!"; return len(u), u', [(b"ab", b"cd"), (b"", b"")]),
    ("minmax", "a int8, b int8, c int8", ["int8", "int8"], "return min(a, b, c), max(a, b)", [(1, -2, 3), (-128, 127, 0)]),
    ("make1", "n int", ["int", "int"], "xs := make([]int64, n); return len(xs), cap(xs)", [(3,), (0,), (-1,)]),
    ("make2", "n int, c int", ["int", "int"], "xs := make([]int32, n, c); return len(xs), cap(xs)", [(2, 5), (5, 2), (-1, 3), (0, 0), (3, -1)]),
    ("make3", "n int8", ["int", "bool"], "xs := make([]bool, n); return len(xs), len(xs) > 0 && xs[0]", [(3,), (-1,)]),
    ("lit", "a int64, b int64", ["int64", "int", "int"], "xs := []int64{a, b, 3}; return xs[1], len(xs), cap(xs)", [(1, 2)]),
    ("nested", "xs []int64", ["int64", "int"], "g := [][]int64{xs, xs[:1]}; g[1][0] = 5; return g[0][0], len(g[1])", [(A3,)]),
    ("panics", "a int32", ["int32"], 'if a < 0 { panic("negative") }; return a', [(1,), (-1,)]),
    ("calltame", "a int64, b int64", ["int64"], "r := a + sq(b); return r / sq(a)", [(2, 3), (0, 3)]),
    ("callcond", "a int32", ["int32"], "if isneg(a) { return 1 }; for !isneg(a) { a -= 7 }; return a", [(5,), (-5,)]),
    ("callmulti", "a int64, b int64", ["int64"], "q, r := divmod(a, b); return q*10 + r", [(7, 2), (-7, 2), (1, 0)]),
    ("callret", "a int64, b int64", ["int64", "int64"], "return divmod(a, b)", [(7, 2), (1, 0)]),
    ("shortcut", "a int64, b int64", ["bool"], "return a != 0 && b/a > 1 || b == 0", [(0, 5), (2, 5), (2, 0), (5, 2)]),
    ("boolvar", "a int32", ["bool", "bool"], "p := a > 0; q := !p; if p == q { return false, false }; return p, q || p", [(1,), (-1,)]),
    ("byterune", "s string, i int", ["int32", "uint8"], "return rune(s[i]) + 1, s[i] + 1", [(b"a\xff", 0), (b"a\xff", 1)]),
    ("incdec", "a int8, xs []int8", ["int8", "int8"], "a++; xs[0]--; a++; return a, xs[0]", [(126, [-128]), (0, [5])]),
]


# Go that the lowering must refuse, each with its reason by name: (the function, a part of the reason)
REFUSED = """package main

import (
	"strconv"
	"unsafe"
)

var counter int64

type D int64
type P struct{ x int64 }

func sq2(x int64) int64 { return x * x }
func bump2(xs []int64) { xs[0]++ }
func (d D) Twice() D { return d * 2 }
func (d *D) Set() { *d = 1 }
func r_order1(xs []int64, a int64, b int64) int64 { xs[a/b] = xs[a+5]; return 0 }
func r_order2(xs []int64, a int64, b int64) int64 { xs[5], a = 1, a/b; return a }
func r_order3(m map[int64]int64, a int64, b int64) int64 { m[1], a = 1, a/b; return a }
func r_order4(xs []int64, m map[int64]int64) int64 { xs[0], m[1] = 5, 6; return 0 }
func r_order5(xs []int64, a int, b int64) int64 { g := [][]int64{xs}; g[a][0] = 5 / b; return 0 }
func r_order6(xs []int64, ys []int64, a int64, b int64) int64 { xs[ys[9]] = a / b; return 0 }
func r_order7(xs []int64, a int64, b int64) int64 { xs[5], xs[a/b] = 1, 2; return 0 }
func r_call1(a int64, xs []int64) int64 { return sq2(a) + xs[0] }
func r_call2(a int64) int64 { return sq2(sq2(a)) }
func r_call3(a int64, xs []int64) int64 { xs[a] += sq2(a); return 0 }
func r_go(xs []int64) int64 { go bump2(xs); return 0 }
func r_defer(xs []int64) int64 { defer bump2(xs); return 0 }
func r_chan(a int64) int64 { c := make(chan int64, 1); c <- a; return <-c }
func r_closure(a int64) int64 { f := func() int64 { return a }; return f() }
func r_iface(a int64) int64 { var e interface{} = a; _ = e; return a }
func r_err(a int64) error { return nil }
func r_ptr(a int64) int64 { p := &a; return *p }
func r_struct(a int64) int64 { p := P{a}; return p.x }
func r_float(a int64) int64 { return int64(float64(a) * 1.5) }
func r_strrange(s string) int { n := 0; for range s { n++ }; return n }
func r_maprange(m map[int]int) int { n := 0; for k := range m { n += k }; return n }
func r_nil(xs []int64) bool { return xs == nil }
func r_string(xs []byte) string { return string(xs) }
func r_copy(xs []int64, ys []int64) int { return copy(xs, ys) }
func r_label(a int64) int64 { L: for { break L }; return a }
func r_fall(a int64) int64 { switch a { case 1: fallthrough; case 2: return 5 }; return a }
func r_typeswitch(a int64) int64 { var e interface{} = a; switch e.(type) { case int64: return 1 }; return 0 }
func r_unsafe(a int64) int64 { return int64(uintptr(unsafe.Pointer(&a))) }
func r_pkg(a int64) int64 { return int64(len(strconv.Itoa(int(a)))) }
func r_global(a int64) int64 { counter += a; return counter }
func r_method(a int64) int64 { return int64(D(a).Twice()) }
func r_variadic(xs ...int64) int { return len(xs) }
func r_gen[T int64 | int32](a T) T { return a + 1 }
func r_gencall(a int64) int64 { return r_gen(a) }
func r_make(n int) int { return len(make([]int64, n)) }
func r_arr2(a [2][2]int8) int8 { return a[0][0] }
func r_mapkey(m map[[2]int8]int8) int { return len(m) }
func r_select(a int64) int64 { select { default: }; return a }
func r_recover(a int64) (r int64) { defer func() { recover() }(); return a }
"""
MUST_REFUSE = {"Set": "pointer receiver", "r_order": "more than one way", "r_call": "a call inside a larger expression", "r_go": "goroutines",
               "r_defer": "defer", "r_chan": "channel", "r_closure": "function literal", "r_iface": "interface", "r_err": "error value",
               "r_ptr": "pointer", "r_struct": "struct", "r_float": "floating point", "r_strrange": "range over a string",
               "r_maprange": "range over a map", "r_nil": "nil", "r_string": "conversion to a string", "r_copy": "builtin copy",
               "r_label": "labels and goto", "r_fall": "fallthrough", "r_typeswitch": "type switch", "r_unsafe": "unsafe.Pointer",
               "r_pkg": "call into another package", "r_global": "package-level variable", "r_method": "call of a method",
               "r_variadic": "variadic", "r_gen": "generics", "r_gencall": "generics", "r_make": "make inside a larger expression",
               "r_arr2": "array of arrays", "r_mapkey": "map with a key", "r_select": "select", "r_recover": "defer"}
MUST_LOWER = ("sq2", "bump2", "D.Twice")


def check_refusals(work):
    """Problems with the list above: a function that was lowered after all, or refused for another reason."""
    src = work / "refused" / "R.go"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text(REFUSED)
    dump = godump.dump_files([src])
    if dump["errors"]:
        raise RuntimeError(f"Go refuses the list of refusals: {dump['errors'][:3]}")
    problems, n = [], 0
    for name, fn, f, why in functions(dump):
        short = name.removeprefix("main.")
        want = MUST_REFUSE.get(short) or MUST_REFUSE.get(short.rstrip("0123456789"))
        if short in MUST_LOWER:
            if f is None:
                problems.append((short, "refused, and it is in the subset", why))
        elif f is not None:
            problems.append((short, "lowered, and it is outside the subset"))
        elif want is None or not any(want in reason for reason in why):
            problems.append((short, f"refused, but not for: {want}", why))
        else:
            n += 1
    return n, problems


def split_type(t):
    """("slice", T) / ("array", n, T) / ("map", K, V) / (name,) of a Go type in text."""
    if t.startswith("[]"):
        return ("slice", t[2:])
    if t.startswith("map["):
        depth = 0
        for i, c in enumerate(t):
            depth += c == "["
            depth -= c == "]"
            if depth == 0 and c == "]":
                return ("map", t[4:i], t[i + 1:])
    if t.startswith("["):
        n, rest = t[1:].split("]", 1)
        return ("array", int(n), rest)
    return (t,)


def decode(t, e):
    """Go source that turns the driver's JSON value e into a value of type t."""
    k = split_type(t)
    fn = lambda u: {"bool": "boolean", "string": "str"}.get(u) or (f"num[{u}]" if u in INTS else f"func(v any) {u} {{ return {decode(u, 'v')} }}")
    if k[0] == "slice":
        return f"slice({e}, {fn(k[1])})"
    if k[0] == "array":
        return f"{t}(slice({e}, {fn(k[2])}))"
    if k[0] == "map":
        return f"mapping({e}, {fn(k[1])}, {fn(k[2])})"
    return f"{fn(t)}({e})"


def to_json(v, t):
    k = split_type(t)
    if k[0] in ("slice", "array"):
        items = [to_json(x, k[-1]) for x in v]
        return {"s": items, "c": v.extra} if isinstance(v, Cap) else items
    if k[0] == "map":
        return None if v is None else [[to_json(a, k[1]), to_json(b, k[2])] for a, b in v.items()]
    return list(v) if t == "string" else v


def to_model(v, t):
    k = split_type(t)
    if k[0] in ("slice", "array"):
        s = new_slice(to_model(x, k[-1]) for x in v)
        s.cap += getattr(v, "extra", 0)
        s.buf.items += [0] * getattr(v, "extra", 0)        # the room beyond the length holds zeros, as make leaves it
        return s
    if k[0] == "map":
        m = Map() if v is None else Map((to_model(a, k[1]), to_model(b, k[2])) for a, b in v.items())
        m.nil = v is None
        return m
    return bytes(v) if t == "string" else v


# ---- random programs
class Gen:
    OPS = ["+", "-", "*", "/", "%", "&", "|", "^", "&^"]

    def __init__(self, r):
        self.r = r

    def edges(self, t):
        bits, signed = INTS[t]
        lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
        return [v for v in dict.fromkeys((0, 1, -1, 2, 7, lo, hi, lo + 1, hi - 1, bits - 1, bits, bits + 1, 31, 32, 33, 63, 64, 65)) if lo <= v <= hi]

    def value(self, t):
        """A value of an integer type, for a literal or an input."""
        r = self.r
        bits, signed = INTS[t]
        if r.random() < 0.55:
            return r.choice(self.edges(t))
        return r.randint(-20 if signed else 0, 20)

    def lit(self, t):
        v = self.value(t)
        return f"{t}({v})", v

    def var(self, t, names):
        pool = [n for n, nt in names.items() if nt == t]
        return self.r.choice(pool) if pool else None

    def loose(self, t, names):
        """An expression of integer type t that is no constant: a variable, or one converted."""
        got = self.var(t, names)
        if got:
            return got
        other = self.r.choice([n for n, nt in names.items() if nt in INTS])
        return f"{t}({other})"

    def safe(self, t, names):
        """An expression of integer type t that cannot fail: no division, shift or index in it."""
        r = self.r
        a = self.loose(t, names)
        c = r.random()
        return a if c < 0.5 else f"({a} {r.choice('+-*^')} {self.lit(t)[0]})" if c < 0.8 else f"({a} {r.choice('+-&|')} {self.loose(t, names)})"

    def key(self, t, names, safe=False):
        """A key of a map: of an integer type, or a string."""
        if t in INTS:
            return self.safe(t, names) if safe else self.expr(t, 1, names)[0]
        pool = [n for n, nt in names.items() if nt == "string"]
        return self.r.choice(pool) if pool and self.r.random() < 0.6 else '"%s"' % self.r.choice(["", "a", "ab"])

    def index(self, n, names, d=1):
        """An index into n: mostly one that a loop gave or a small number, so that most runs go on."""
        r = self.r
        kind = split_type(names[n])[0]
        loops = [k for k, t in names.items() if t == "int" and k.startswith("i")]
        c = r.random()
        if c < 0.45 and loops:
            return r.choice(loops)
        if c < 0.75:
            return str(r.randint(0, 3 if kind == "array" else 2))
        it = r.choice(list(INTS))
        i, iv = self.expr(it, d, names)
        return self.loose(it, names) if iv is not None else i

    def expr(self, t, d, names):
        """(Go source, v) of an expression of integer type t. v: its value if it is a literal, "c" if it is another
        constant expression, None if it is no constant. Go works constants out when it compiles, and refuses one that
        overflows, divides by zero or is a negative index: so no expression here is made of constants alone."""
        r = self.r
        if d <= 0 or r.random() < 0.22:
            got = self.var(t, names)
            return (got, None) if got and r.random() < 0.7 else self.lit(t)
        c = r.random()
        if c < 0.40:
            op = r.choice(self.OPS)
            (a, av), (b, bv) = self.expr(t, d - 1, names), self.expr(t, d - 1, names)
            if av is not None and bv is not None or op in "/%" and bv == 0:
                if op in "/%" and bv == 0:
                    b = self.loose(t, names)
                else:
                    a = self.loose(t, names)
            return f"({a} {op} {b})", None
        if c < 0.52:
            op = r.choice(["<<", ">>"])
            ct = r.choice(list(INTS) if r.random() < 0.4 else [x for x in INTS if x.startswith("u")])
            (a, av), (b, bv) = self.expr(t, d - 1, names), self.expr(ct, d - 1, names)
            if isinstance(bv, int) and bv < 0 or av is not None and bv is not None:
                b = self.loose(ct, names)
            return f"({a} {op} {b})", None
        if c < 0.58:
            a, av = self.expr(t, d - 1, names)
            return f"({r.choice('-^')}{self.loose(t, names) if av is not None else '(' + a + ')'})", None
        if c < 0.68:
            other = r.choice([x for x in INTS if x != t])
            a, av = self.expr(other, d - 1, names)
            return f"{t}({self.loose(other, names) if av is not None else a})", None
        if c < 0.80:
            pool = [n for n, nt in names.items() if split_type(nt)[0] in ("slice", "array") and split_type(nt)[-1] == t]
            pool += [n for n, nt in names.items() if nt == "string" and t == "uint8"]
            if pool:
                n = r.choice(pool)
                return f"{n}[{self.index(n, names, d - 1)}]", None
        if c < 0.86 and t == "int":
            pool = [n for n, nt in names.items() if split_type(nt)[0] in ("slice", "array", "map") or nt == "string"]
            if pool:
                n = r.choice(pool)
                if split_type(names[n])[0] == "array":
                    return f"len({n})", "c"
                return (f"cap({n})" if split_type(names[n])[0] == "slice" and r.random() < 0.3 else f"len({n})"), None
        if c < 0.92:
            pool = [n for n, nt in names.items() if split_type(nt)[0] == "map" and split_type(nt)[2] == t]
            if pool:
                n = r.choice(pool)
                return f"{n}[{self.key(split_type(names[n])[1], names)}]", None
        if c < 0.96:
            return f"{r.choice(['min', 'max'])}({self.expr(t, d - 1, names)[0]}, {self.loose(t, names)})", None
        return self.lit(t)

    def cond(self, names, d=2):
        r = self.r
        c = r.random()
        if c < 0.12 and d > 0:
            return f"({self.cond(names, d - 1)} {r.choice(['&&', '||'])} {self.cond(names, d - 1)})"
        if c < 0.18 and d > 0:
            return f"!({self.cond(names, d - 1)})"
        if c < 0.26:
            got = self.var("bool", names)
            if got:
                return got
        if c < 0.32 and "s" in names:
            return f's {r.choice(["<", "==", "!=", ">="])} "{r.choice(["", "a", "ab", "b"])}"'
        t = r.choice(list(INTS))
        return f"{self.loose(t, names)} {r.choice(['<', '<=', '>', '>=', '==', '!='])} {self.expr(t, 2, names)[0]}"

    def fresh(self, names, prefix="v"):
        self.count += 1
        return f"{prefix}{self.count}"

    def slices(self, names, frozen=()):
        return [n for n, nt in names.items() if split_type(nt)[0] == "slice" and n not in frozen]

    def small(self, names):
        """A small length: mostly 0 .. 5, now and then negative."""
        r = self.r
        if r.random() < 0.15:
            return f"int({self.loose('int8', names)})"
        return f"int({self.loose('uint8', names)} % {r.randint(1, 6)})"

    def slice_expr(self, t, names):
        """An expression of slice type t."""
        r, elem = self.r, split_type(t)[1]
        pool = [n for n, nt in names.items() if nt == t]
        arrays = [n for n, nt in names.items() if split_type(nt)[0] == "array" and split_type(nt)[2] == elem]
        c = r.random()
        if c < 0.12 or not pool:
            return "[]%s{%s}" % (elem, ", ".join(self.expr(elem, 1, names)[0] for _ in range(r.randint(0, 3))))
        n = r.choice(pool)
        def bound():
            c = r.random()
            if c < 0.45:
                return f"len({n}) - {r.randint(0, 2)}"
            if c < 0.7:
                return f"{self.loose('int', names)} % 3" if r.random() < 0.5 else self.loose(r.choice(["int", "uint8"]), names)
            b, bv = self.expr("int", 1, names)
            return self.loose("int", names) if bv is not None else b
        if c < 0.38:
            return f"append({n}, {', '.join(self.expr(elem, 2, names)[0] for _ in range(r.randint(1, 2)))})"
        if c < 0.46:
            return f"append({n}, {r.choice(pool)}...)"
        if c < 0.70:
            lo, hi = (bound() if r.random() < 0.7 else ""), (bound() if r.random() < 0.7 else "")
            return f"{n}[{lo}:{hi}]"
        if c < 0.82:
            return f"{n}[{bound() if r.random() < 0.6 else ''}:{bound()}:{bound() if r.random() < 0.5 else 'cap(' + n + ')'}]"
        if c < 0.90 and arrays:
            return f"{r.choice(arrays)}[{r.choice(['', '1'])}:]"
        return n

    def stmts(self, names, d, n, frozen, loop, results, top=False):
        """n statements. names: what is in scope (a copy per block). frozen: names that must not be assigned, since a
        loop's end hangs on them. loop: inside a loop (break and continue are allowed). Returns lines."""
        r, out = self.r, []
        own = set(names) if top else set()       # declared in this very block: := of such a name is no declaration
        for _ in range(n):
            c = r.random()
            ints = [k for k, t in names.items() if t in INTS and k not in frozen]
            if c < 0.16:
                t = r.choice(list(INTS))
                name = self.fresh(names) if r.random() < 0.85 or not ints else r.choice(ints)      # now and then a shadow
                init = self.expr(t, 3, names)[0]
                if name in own:
                    out.append(f"{name} = {self.expr(names[name], 3, names)[0]}")                # the same block: an assignment
                    continue
                out += [f"var {name} {t}" if r.random() < 0.08 else f"{name} := {init}", f"_ = {name}"]
                names[name] = t
                own.add(name)
            elif c < 0.30 and ints:
                name = r.choice(ints)
                t = names[name]
                op = r.choice(["+", "-", "*", "/", "%", "^", "&", "|", "&^", "<<", ">>", ""])
                if op in ("<<", ">>"):
                    ct = r.choice(list(INTS))
                    b, bv = self.expr(ct, 2, names)
                    out.append(f"{name} {op}= {self.loose(ct, names) if isinstance(bv, int) and bv < 0 else b}")
                elif op == "":
                    out.append(f"{name}{r.choice(['++', '--'])}" if r.random() < 0.4 else f"{name} = {self.expr(t, 3, names)[0]}")
                else:
                    b, bv = self.expr(t, 2, names)
                    out.append(f"{name} {op}= {self.loose(t, names) if op in '/%' and bv == 0 else b}")
            elif c < 0.40:
                pool = [k for k, t in names.items() if split_type(t)[0] in ("slice", "array", "map")]
                if not pool:
                    continue
                name = r.choice(pool)
                k = split_type(names[name])
                if k[0] == "map":
                    key = self.key(k[1], names, safe=True)
                    out.append(f"delete({name}, {key})" if r.random() < 0.2 else f"{name}[{key}] {r.choice(['', '+', '*'])}= {self.expr(k[2], 2, names)[0]}")
                else:
                    i = self.index(name, names, 2)
                    op = r.choice(['', '', '+', '-', '^'])
                    if op == "" and not (i.isdigit() or i in names):      # a plain store: one side must be unable to fail (see golower)
                        if r.random() < 0.7:
                            i = self.safe(r.choice(list(INTS)), names)
                        else:
                            out.append(f"{name}[{i}] = {self.safe(k[-1], names)}")
                            continue
                    out.append(f"{name}[{i}] {op}= {self.expr(k[-1], 2, names)[0]}")
            elif c < 0.50 and d > 0:
                out.append(f"if {self.cond(names)} {{")
                out += self.stmts(dict(names), d - 1, r.randint(1, 3), frozen, loop, results)
                if r.random() < 0.6:
                    out.append("} else {")
                    out += self.stmts(dict(names), d - 1, r.randint(1, 2), frozen, loop, results)
                out.append("}")
            elif c < 0.62 and d > 0:
                out += self.loop(names, d, frozen, results)
            elif c < 0.68 and d > 0 and ints:
                t = r.choice(list(INTS))
                cases = r.sample(self.edges(t), k=min(4, len(self.edges(t))))
                out.append(f"switch {self.loose(t, names)} {{")
                for group in (cases[:2], cases[2:3]):
                    if group:
                        out.append("case " + ", ".join(f"{t}({v})" for v in group) + ":")
                        body = self.stmts(dict(names), d - 1, r.randint(1, 2), frozen, False, results)
                        out += body + (["if " + self.cond(names) + " { break }"] if r.random() < 0.3 else []) + self.stmts(dict(names), d - 1, 1, frozen, False, results)
                if r.random() < 0.6:
                    out.append("default:")
                    out += self.stmts(dict(names), d - 1, 1, frozen, False, results)
                out.append("}")
            elif c < 0.74:
                sl = self.slices(names, frozen)
                t = names[r.choice(sl)] if sl and r.random() < 0.7 else "[]" + r.choice(list(INTS))
                name = self.fresh(names, "s") if r.random() < 0.5 or not [x for x in sl if names[x] == t] else r.choice([x for x in sl if names[x] == t])
                c2 = r.random()
                if c2 < 0.2:
                    e = f"make({t}, {self.small(names)})"
                elif c2 < 0.3:
                    n1 = self.small(names)
                    e = f"make({t}, {n1}, {n1} + {r.randint(0, 3)})" if r.random() < 0.8 else f"make({t}, {n1}, {self.small(names)})"
                else:
                    e = self.slice_expr(t, names)
                if name in names:
                    out.append(f"{name} = {e}")
                else:
                    out += [f"{name} := {e}", f"_ = {name}"]
                    names[name] = t
            elif c < 0.79 and len(ints) >= 2:
                a = r.choice(ints)
                same = [k for k in ints if names[k] == names[a] and k != a]
                sl = [k for k in self.slices(names) if split_type(names[k])[1] == names[a]]
                if same and r.random() < 0.5:
                    out.append(f"{a}, {same[0]} = {same[0]}, {self.safe(names[a], names)}")
                elif sl:
                    s = r.choice(sl)
                    i, j = self.index(s, names, 0), self.index(s, names, 0)
                    out.append(f"{a}, {s}[{i}] = {s}[{j}], {a}" if r.random() < 0.5 else f"{s}[{i}], {s}[{j}] = {s}[{j}], {s}[{i}]")
            elif c < 0.83:
                maps = [k for k, t in names.items() if split_type(t)[0] == "map"]
                if maps:
                    m = r.choice(maps)
                    v, ok = self.fresh(names), self.fresh(names, "ok")
                    out += [f"{v}, {ok} := {m}[{self.key(split_type(names[m])[1], names)}]", f"_, _ = {v}, {ok}"]
                    names[v], names[ok] = split_type(names[m])[2], "bool"
            elif c < 0.87 and "s" in names:
                name = self.fresh(names, "t")
                c2 = r.random()
                if c2 < 0.5:
                    e = f"s[{self.expr('int', 1, names)[0] if r.random() < 0.5 else ''}:{'len(s) - ' + str(r.randint(0, 2)) if r.random() < 0.6 else ''}]"
                else:
                    e = f's + "{r.choice(["", "x", "yz"])}"'
                if c2 > 0.85:
                    out += [f"{name} := []byte(s)", f"_ = {name}"]
                    names[name] = "[]uint8"
                else:
                    out += [f"{name} := {e}", f"_ = {name}"]
                    names[name] = "string"
            elif c < 0.90:
                arrays = [k for k, t in names.items() if split_type(t)[0] == "array"]
                if arrays:
                    a, name = r.choice(arrays), self.fresh(names, "arr")
                    out += [f"{name} := {a}", f"_ = {name}"]
                    names[name] = names[a]
                    b = self.fresh(names, "b")
                    out += [f"{a}[{r.randint(0, 3)}] = {self.expr(split_type(names[a])[2], 1, names)[0]}", f"{b} := {a} == {name}", f"_ = {b}"]
                    names[b] = "bool"
            elif c < 0.93 and self.callees and not loop:
                name, params, res = r.choice(self.callees)
                args = [self.arg(t, names) for _, t in params]
                if all(a is not None for a in args):
                    got = [self.fresh(names) for _ in res]
                    out += [f"{', '.join(got)} := {name}({', '.join(args)})", f"{', '.join('_' for _ in got)} = {', '.join(got)}"]
                    for g, t in zip(got, res):
                        names[g] = t
                    self.called.add(name)
            elif c < 0.95:
                out.append(f"if {self.cond(names)} {{ return {', '.join(self.result(t, names) for t in results)} }}")
            elif c < 0.96:
                out.append(f'if {self.cond(names)} {{ panic("boom") }}')
            elif c < 0.98 and loop:
                out.append(f"if {self.cond(names)} {{ {r.choice(['break', 'continue'])} }}")
            else:
                name = self.fresh(names, "ok")
                out += [f"{name} := {self.cond(names)}", f"_ = {name}"]
                names[name] = "bool"
        return out

    def arg(self, t, names):
        k = split_type(t)
        if t in INTS:
            return self.expr(t, 2, names)[0]
        if t == "bool":
            return self.cond(names, 1)
        pool = [n for n, nt in names.items() if nt == t]
        if pool:
            return self.r.choice(pool)
        if k[0] == "slice" and k[1] in INTS:
            return self.slice_expr(t, names)
        return '"q"' if t == "string" else None

    def result(self, t, names):
        if t in INTS:                            # with named results a return is a parallel assignment: it must not fail in two ways
            return self.safe(t, names) if self.named else self.expr(t, 3, names)[0]
        if t == "bool":
            return self.cond(names)
        pool = [n for n, nt in names.items() if nt == t]
        if pool:
            return self.r.choice(pool)
        return {"string": '"none"'}.get(t) or f"{t}{{}}"

    def loop(self, names, d, frozen, results):
        r, out = self.r, []
        inner = dict(names)
        sl = [k for k, t in names.items() if split_type(t)[0] in ("slice", "array")]
        c = r.random()
        i = self.fresh(names, "i")
        if c < 0.30 and sl:
            s = r.choice(sl)
            v = self.fresh(names, "e")
            form = r.choice(["both", "both", "key", "value"])
            out.append({"both": f"for {i}, {v} := range {s} {{", "key": f"for {i} := range {s} {{", "value": f"for _, {v} := range {s} {{"}[form])
            if form != "value":
                inner[i] = "int"
                out.append(f"_ = {i}")
            if form != "key":
                inner[v] = split_type(names[s])[-1]
                out.append(f"_ = {v}")
            hold = frozen | {i, v}
        elif c < 0.50 and sl:
            s = r.choice(sl)
            out.append(f"for {i} := 0; {i} < len({s}); {i}++ {{" if r.random() < 0.6 else f"for {i} := len({s}) - 1; {i} >= 0; {i}-- {{")
            inner[i] = "int"
            hold = frozen | {i, s}
        elif c < 0.65:
            out.append(f"for {i} := range {r.randint(0, 4)} {{" if r.random() < 0.6 else f"for {i} := range {self.small(names)} {{")
            out.append(f"_ = {i}")
            inner[i] = "int"
            hold = frozen | {i}
        else:
            t = r.choice(list(INTS))
            lo, hi, step = r.randint(0, 3), r.randint(2, 9), r.randint(1, 3)
            out.append(f"for {i} := {t}({lo}); {i} < {hi}; {i} += {step} {{")
            inner[i] = t
            hold = frozen | {i}
        out += self.stmts(inner, d - 1, r.randint(1, 3), hold, True, results)
        out.append("}")
        return out

    def program(self, name, callees):
        """(source lines, parameters, results) of one random function."""
        r = self.r
        self.count, self.callees, self.called = 0, callees, set()
        params = [("a", r.choice(list(INTS))), ("b", r.choice(list(INTS))), ("c", r.choice(list(INTS)))]
        elem = r.choice(list(INTS))
        params += [("xs", "[]" + elem), ("ys", "[]" + r.choice([elem, r.choice(list(INTS))]))]
        if r.random() < 0.6:
            params.append(("s", "string"))
        if r.random() < 0.5:
            params.append(("m", f"map[{r.choice(['int64', 'int8', 'uint16', 'string', 'int'])}]{r.choice(list(INTS))}"))
        if r.random() < 0.5:
            params.append(("arr", f"[4]{r.choice(list(INTS))}"))
        if r.random() < 0.3:
            params.append(("ok", "bool"))
        results = [r.choice(list(INTS)) for _ in range(r.randint(1, 3))]
        if r.random() < 0.3:
            results.append(r.choice(["bool", "[]" + elem, "string"]))
        names = dict(params)
        named = self.named = r.random() < 0.2
        if named:
            for k, t in enumerate(results):
                names[f"r{k}"] = t
        body = self.stmts(names, 2, r.randint(3, 8), frozenset(), False, results, top=True)
        body.append("return" if named and r.random() < 0.5 else "return " + ", ".join(self.result(t, names) for t in results))
        sig = ", ".join(f"r{k} {t}" for k, t in enumerate(results)) if named else ", ".join(results)
        head = f"func {name}({', '.join(f'{n} {t}' for n, t in params)}) ({sig}) {{"
        return [head, *("\t" + l for l in body), "}"], params, results

    def input(self, t):
        r = self.r
        k = split_type(t)
        if t in INTS:
            return self.value(t)
        if t == "bool":
            return r.random() < 0.5
        if t == "string":
            return bytes(r.choice([97, 98, 0, 255, 120]) for _ in range(r.randint(0, 4)))
        if k[0] == "slice":
            items = [self.input(k[1]) for _ in range(r.randint(0, 6) if r.random() < 0.25 else r.randint(3, 6))]
            return Cap(items, r.randint(1, 3)) if r.random() < 0.3 else items
        if k[0] == "array":
            return [self.input(k[2]) for _ in range(k[1])]
        if r.random() < 0.2:
            return None
        return {self.input(k[1]): self.input(k[2]) for _ in range(r.randint(0, 3))}


# ---- building and running
def sources(programs):
    """(text of G.go, {function name: (first line, last line)})."""
    lines, where = ["package main", ""], {}
    for name, params, results, body, _ in EDGE:
        res = f" ({', '.join(results)})" if results else ""
        lines.append(f"func {name}({params}){res} {{ {body} }}")
        where[name] = (len(lines), len(lines))
    lines += HELPERS.strip().splitlines()
    for name, text in programs:
        where[name] = (len(lines) + 1, len(lines) + len(text))
        lines += text
    return "\n".join(lines) + "\n", where


def driver(sigs):
    """The driver's text for these functions: {name: ([parameter types], [result types])}."""
    text = (godump.HERE / "gosrc" / "driver.go.txt").read_text()
    out = [text, ""]
    for name, (params, results) in sigs.items():
        out.append(f"func call_{name}(a []any) (res result) {{")
        for i, t in enumerate(params):
            out.append(f"\tx{i} := {decode(t, f'a[{i}]')}")
        out.append("\tdefer func() {")
        out.append(f"\t\tres.A = []any{{{', '.join(f'o(x{i})' for i in range(len(params)))}}}")
        out.append("\t\tif e := recover(); e != nil {\n\t\t\tres.P, res.R = classify(e), nil\n\t\t}\n\t}()")
        call = f"{name}({', '.join(f'x{i}' for i in range(len(params)))})"
        if results:
            out.append(f"\t{', '.join(f'r{i}' for i in range(len(results)))} := {call}")
        else:
            out.append(f"\t{call}")
        out.append(f"\tres.R = []any{{{', '.join(f'o(r{i})' for i in range(len(results)))}}}")
        out.append("\treturn\n}")
    out.append("var table = map[string]func([]any) result{")
    out += [f'\t"{name}": call_{name},' for name in sigs]
    out.append("}")
    return "\n".join(out) + "\n"


def edge_sigs():
    sigs = {}
    for name, params, results, _, _ in EDGE:
        sigs[name] = ([p.split(" ", 1)[1] for p in params.split(", ")] if params else [], [x.split(" ")[-1] for x in results])
    return sigs


def generate(n_programs, runs, seed):
    """(programs, signatures, inputs) of n random functions, before Go has said which are legal."""
    r = random.Random(seed)
    g = Gen(r)
    programs, sigs, inputs, leaves = [], {}, {}, []
    for i in range(n_programs):
        name = f"p{i}"
        text, params, results = g.program(name, leaves if i % 4 == 3 else [])
        programs.append((name, text, set(g.called)))
        sigs[name] = ([t for _, t in params], results)
        inputs[name] = [tuple(g.input(t) for _, t in params) for _ in range(runs)]
        if not g.called and len(leaves) < 40 and i % 4 != 3:
            leaves.append((name, params, results))
    return programs, sigs, inputs


def legal(programs, work):
    """The programs that Go's type checker accepts, and how many it refused, by its first words. A program that
    calls a refused one goes too."""
    text, where = sources([(n, t) for n, t, _ in programs])
    src = work / "all" / "G.go"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text(text)
    errors = godump.dump_files([src])["errors"] or []
    bad, why = set(), collections.Counter()
    for e in errors:
        m = re.match(r".*?:(\d+):\d+: (.*)", e)
        line = int(m.group(1)) if m else 0
        owner = next((n for n, (a, b) in where.items() if a <= line <= b), None)
        if owner is None or not owner.startswith("p") or not owner[1:].isdigit():
            raise RuntimeError(f"Go refuses a fixed case: {e}")
        if owner not in bad:
            why[re.sub(r"[0-9]+|\(.*", "N", m.group(2))[:60]] += 1
        bad.add(owner)
    while True:
        more = {n for n, _, called in programs if n not in bad and called & bad}
        if not more:
            break
        bad |= more
        why["calls a program that Go refuses"] += len(more)
    return [p for p in programs if p[0] not in bad], why


def same(model, got, post, sig):
    if model[0] == "err":
        return got["p"] == model[1] and got["a"] == post
    if got["p"]:
        return False
    v = model[1]
    res = [] if v is None and not sig[1] else [encode(x) for x in v] if isinstance(v, tuple) else [encode(v)]
    return got["r"] == res and got["a"] == post


def plans(f, lang):
    """The shared checker's obligations for a lowered function, each with the helper's opinion (shared/prove.py).
    None if the function is too large for the checker: it then says nothing at all."""
    from shared import check as K, prove as P
    run = K.check(f, lang)
    if getattr(run, "too_large", False):
        return None
    planner = P.Planner(run)
    return {key: planner.plan(site) for key, site in run.sites.items()}


OPEN_ORDER = ("Go leaves the order of evaluation open",)


def check(programs, sigs, inputs, tag="harness", timeout=600, checker=True):
    """Lower, build, run everything; returns counts and the first disagreements. With `checker`, every lowered
    function also goes through the shared checker, and no obligation that it calls proved may fail in a run."""
    work = godump.SCRATCH / tag
    stats, bad, watched = collections.Counter(), [], collections.Counter()
    t0 = time.time()
    programs, refused = legal(programs, work)
    stats["random programs that Go's type checker refused (dropped)"] = sum(refused.values())
    stats["random programs"] = len(programs)
    text, _ = sources([(n, t) for n, t, _ in programs])
    src = work / "G.go"
    src.write_text(text)
    all_sigs = {**edge_sigs(), **{n: sigs[n] for n, _, _ in programs}}
    main = work / "main.go"
    main.write_text(driver(all_sigs))
    binary = godump.build([src, main], work / "bin" / "g")
    dump = godump.dump_files([src])
    if dump["errors"]:
        raise RuntimeError(f"Go refuses the final file: {dump['errors'][:3]}")
    lowered = functions(dump)
    trees = {name: f for name, _, f, _ in lowered if f is not None}
    edge_names = {c[0] for c in EDGE}
    for name, _, f, why in lowered:
        if f is None:
            short = name.removeprefix("main.")
            if short not in edge_names and short not in HELPER_NAMES and all(r.endswith(OPEN_ORDER) for r in why):
                stats["random programs that the lowering refused: Go leaves the order of evaluation open"] += 1
            else:
                stats["functions that the lowering refused, and should not"] += 1
                bad.append((name, "refused", why))
    opinions, results = {}, collections.Counter()
    if checker:
        if not PATCHED:
            raise RuntimeError("the shared part has no Wrap and Reslice: python3 -I goport/run.py setup")
        lang = language(dump["header"])
        for name, f in trees.items():
            try:
                opinions[name] = plans(f, lang)
            except Exception as e:
                stats["the checker crashed"] += 1
                bad.append((name, "the checker crashed", f"{type(e).__name__}: {e}"[:300]))
                continue
            if opinions[name] is None:
                stats["functions too large for the checker (it says nothing)"] += 1
                continue
            stats["functions checked"] += 1
            for x in opinions[name].values():
                results[x.status] += 1
    n, problems = check_refusals(work)
    stats["refused by name, as they must be"] = n
    bad += problems
    calls = [(name, args) for name, _, _, _, ins in EDGE for args in ins]
    calls += [(n, args) for n, _, _ in programs for args in inputs[n]]
    todo, lines = [], []
    for name, args in calls:
        f = trees.get(f"main.{name}")
        if f is None:
            continue
        types = all_sigs[name][0]
        model_args = [to_model(a, t) for a, t in zip(args, types)]
        run = Run(f, trees)
        model = run.call(model_args)
        stats["runs"] += 1
        stats["edge runs" if name in edge_names else "random runs"] += 1
        mine = opinions.get(f"main.{name}")
        for kind, at, held in run.watch:
            watched[kind, held] += 1
            if held or mine is None:
                continue
            x = mine.get((kind, at))
            if x is None:
                stats["failed obligations without a site"] += 1
                bad.append((name, args, "a failed obligation without a site", kind, at))
            elif x.status == "proved":
                stats["PROVED, and it failed"] += 1
                bad.append((name, args, "PROVED, and it failed", kind, at, x.assumptions))
            else:
                stats[f"failed in a run, and the checker said: {x.status}"] += 1
        if model[0] == "open":
            stats["not compared: Go leaves the answer open (the room that append allocates)"] += 1
            continue
        if model[0] == "stuck":
            if model[1] == "no fuel" or "4 million" in model[1] or "which was not lowered" in model[1]:
                stats["not compared: " + ("the model ran out of fuel" if model[1] == "no fuel" else "a make of more than 4 million items"
                                          if "4 million" in model[1] else "it calls a program that the lowering refused")] += 1
            else:
                stats["model stuck"] += 1
                bad.append((name, args, model, None))
            continue
        post = [encode(to_model(a, t)) if split_type(t)[0] == "array" else encode(m) for a, t, m in zip(args, types, model_args)]
        todo.append((name, args, model, post))
        lines.append(f"{name}\t{json.dumps([to_json(a, t) for a, t in zip(args, types)])}\n")
    p = subprocess.run([*godump.LOW, str(binary)], input="".join(lines), capture_output=True, text=True, env=godump.env(), timeout=timeout)
    got = [json.loads(l) for l in p.stdout.splitlines()]
    if p.returncode != 0 or len(got) != len(todo):
        raise RuntimeError(f"the Go binary stopped after {len(got)} of {len(todo)} calls (exit {p.returncode}): {p.stderr[-1500:]}; next call: {todo[len(got)][:2] if len(got) < len(todo) else None}")
    for (name, args, model, post), g in zip(todo, got):
        stats["compared"] += 1
        if g["p"]:
            stats[f"Go panicked: {g['p']}"] += 1
        if same(model, g, post, all_sigs[name]):
            stats["agree"] += 1
        else:
            stats["disagree"] += 1
            bad.append((name, args, (model[0], encode(model[1])), post, g))
    stats["obligations watched"] = sum(watched.values())
    stats["obligations that failed in a run"] = sum(v for (k, held), v in watched.items() if not held)
    return {"stats": dict(stats), "checker": dict(results), "watched": {f"{k} {'held' if h else 'failed'}": v for (k, h), v in sorted(watched.items())},
            "refused by Go's type checker": [f"{n}: {w}" for w, n in refused.most_common(8)],
            "disagreements": [repr(x)[:700] for x in bad[:12]], "seconds": round(time.time() - t0, 1)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--programs", type=int, default=400)
    ap.add_argument("--runs", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--fault", action="append", default=[])
    a = ap.parse_args(argv)
    ACTIVE.update(a.fault)
    out = check(*generate(a.programs, a.runs, a.seed))
    out["planted"] = sorted(ACTIVE)
    json.dump(out, sys.stdout, indent=1, default=repr)
    print()
    return out


if __name__ == "__main__":
    main()

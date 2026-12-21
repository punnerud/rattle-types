"""The rules against the JVM (DESIGN.md section 13, acceptance 2 and 3).

Snippets are written in Java and in Kotlin, compiled once per batch, and run in one long-lived JVM (jvm/Runner.java).
The same source is parsed (TreeDump / KtDump), lowered to the checking tree (jlower / klower), and run by the reference
evaluator (evaluate.py) under the JVM rules, with every obligation watched. The two must agree on every input: the same
value, or an error of the same kind.

  edge     fixed cases aimed at one rule each: MIN_VALUE / -1, % with negative operands, overflow, shifts by 31, 32, 33,
           63, 64 and negative counts, Long, floorDiv / floorMod (Kotlin mod), char arithmetic, index -1 and n
  random   random programs over int, long and an int array, as in tests/looser.py: assignments, compound assignments,
           if, loops, array reads and stores, all operators

    python3 -m javaport.harness [--programs N] [--runs M] [--seed S] [--fault NAME]
"""
import argparse
import collections
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

from .evaluate import Run
from .jvm_run import CLASSES, FLAGS, HERE, SCRATCH, TMP, compile_java, dump_java, env, jdk21

KOTLIN = Path("/Volumes/StorSSD/tools/kotlin/2.5.0/libexec")
KLIB = KOTLIN / "lib"
KHOME = SCRATCH / "kt" / "home"
I32, I64 = 2**31, 2**63
EXC = {"java.lang.ArithmeticException": "divisor", "java.lang.ArrayIndexOutOfBoundsException": "index",
       "java.lang.IndexOutOfBoundsException": "index", "java.lang.StringIndexOutOfBoundsException": "index",
       "java.lang.NullPointerException": "null", "java.lang.NegativeArraySizeException": "size",
       "java.lang.IllegalArgumentException": "step"}

# ---- edge cases: (name, Java body, Kotlin body, parameter types, inputs). Types: i int, l long, a int[], c char
EDGE = [
    ("div", "return a / b;", "return a / b", "ii", [(-I32, -1), (7, -2), (-7, 2), (-7, -2), (7, 0), (0, -1), (I32 - 1, -1)]),
    ("rem", "return a % b;", "return a % b", "ii", [(-I32, -1), (7, -2), (-7, 2), (-7, -2), (5, 0), (-1, I32 - 1)]),
    ("ldiv", "return a / b;", "return a / b", "ll", [(-I64, -1), (7, -2), (-7, 2), (I64 - 1, -1), (3, 0)]),
    ("lrem", "return a % b;", "return a % b", "ll", [(-I64, -1), (-7, 2), (7, -2), (3, 0)]),
    ("fdiv", "return Math.floorDiv(a, b);", "return a.floorDiv(b)", "ii", [(-I32, -1), (7, -2), (-7, 2), (-7, -2), (1, 0)]),
    ("fmod", "return Math.floorMod(a, b);", "return a.mod(b)", "ii", [(-I32, -1), (7, -2), (-7, 2), (-7, -2), (1, 0)]),
    ("lfdiv", "return Math.floorDiv(a, b);", "return a.floorDiv(b)", "ll", [(-I64, -1), (-7, 2), (7, -2), (1, 0)]),
    ("lfmod", "return Math.floorMod(a, b);", "return a.mod(b)", "ll", [(-I64, -1), (-7, 2), (7, -2), (1, 0)]),
    ("add", "return a + b;", "return a + b", "ii", [(I32 - 1, 1), (-I32, -1), (I32 - 1, I32 - 1)]),
    ("mul", "return a * b;", "return a * b", "ii", [(65536, 65536), (-I32, -1), (46341, 46341), (I32 - 1, 2)]),
    ("lmul", "return a * b;", "return a * b", "ll", [(I64 - 1, 2), (-I64, -1), (2**32, 2**32)]),
    ("neg", "return -a;", "return -a", "i", [(-I32,), (I32 - 1,), (0,)]),
    ("abs", "return Math.abs(a);", "return kotlin.math.abs(a)", "i", [(-I32,), (-5,), (5,)]),
    ("shl", "return a << b;", "return a shl b", "ii", [(1, 31), (1, 32), (1, 33), (1, 63), (1, 64), (1, -1), (3, -31), (-1, 31)]),
    ("shr", "return a >> b;", "return a shr b", "ii", [(-I32, 31), (-I32, 32), (-8, 33), (-8, -1), (I32 - 1, 30)]),
    ("ushr", "return a >>> b;", "return a ushr b", "ii", [(-1, 0), (-1, 1), (-1, 31), (-1, 32), (-1, 33), (-8, -1), (-I32, 63)]),
    ("lshl", "return a << b;", "return a shl b", "li", [(1, 63), (1, 64), (1, 65), (1, 31), (1, 32), (1, -1)]),
    ("lshr", "return a >> b;", "return a shr b", "li", [(-I64, 63), (-I64, 64), (-8, 65), (-1, -1)]),
    ("lushr", "return a >>> b;", "return a ushr b", "li", [(-1, 0), (-1, 1), (-1, 63), (-1, 64), (-1, 65)]),
    ("toint", "return (int) a;", "return a.toInt()", "l", [(2**31,), (2**32 + 5,), (-2**31 - 1,), (I64 - 1,)]),
    ("tochar", "return (char) a;", "return a.toChar().code", "i", [(-1,), (65536,), (65,), (-I32,)]),
    ("tobyte", "return (byte) a;", "return a.toByte().toInt()", "i", [(128,), (255,), (-129,), (127,)]),
    ("charsub", "return c - 'a';", "return c - 'a'", "c", [(ord("a"),), (ord("z"),), (0,), (65535,)]),
    ("charinc", "char d = c; d += 1; return d;", "var d = c; d += 1; return d.code", "c", [(65535,), (ord("a"),)]),
    ("charplus", "return (char) (c + 1);", "return (c + 1).code", "c", [(65535,), (0,)]),
    ("index", "return xs[a];", "return xs[a]", "ai", [([1, 2, 3], 0), ([1, 2, 3], 2), ([1, 2, 3], 3), ([1, 2, 3], -1), ([], 0)]),
    ("store", "xs[a] = 9; return xs[0];", "xs[a] = 9; return xs[0]", "ai", [([1, 2], 1), ([1, 2], 2), ([1, 2], -1)]),
    ("len", "return xs.length;", "return xs.size", "a", [([],), ([1, 2, 3],)]),
    ("order", "xs[a / b] = xs[a + 5]; return 0;", "xs[a / b] = xs[a + 5]; return 0", "aii", [([1, 2], 1, 0), ([1, 2], 1, 1)]),
    ("inc", "int x = a; x++; return x;", "var x = a; x++; return x", "i", [(I32 - 1,), (-1,)]),
    ("compound", "int x = a; x *= b; x += 1; return x;", "var x = a; x *= b; x += 1; return x", "ii", [(65536, 65536), (I32 - 1, 1)]),
    ("bcompound", "byte x = (byte) a; x += 100; return x;", "var x = a.toByte(); x = (x + 100).toByte(); return x.toInt()", "i",
     [(100,), (27,), (-128,)]),
    ("sum", "int s = 0; for (int i = 0; i < xs.length; i++) s += xs[i]; return s;",
     "var s = 0; for (i in 0 until xs.size) s += xs[i]; return s", "a", [([I32 - 1, 1],), ([1, 2, 3],), ([],)]),
    ("down", "int s = 0; for (int i = xs.length - 1; i >= 0; i -= 2) s = s * 3 + xs[i]; return s;",
     "var s = 0; for (i in xs.size - 1 downTo 0 step 2) s = s * 3 + xs[i]; return s", "a", [([1, 2, 3, 4, 5],), ([7],), ([],)]),
    ("closed", "int s = 0; for (int i = 0; i <= a; i++) s += i; return s;",
     "var s = 0; for (i in 0..a) s += i; return s", "i", [(0,), (10,), (-1,)]),
    ("each", "int s = 0; for (int x : xs) s ^= x; return s;", "var s = 0; for (x in xs) s = s xor x; return s", "a",
     [([1, 2, 3],), ([],)]),
    ("mixed", "long t = a; return t * a;", "val t = a.toLong(); return t * a", "i", [(I32 - 1,), (-I32,)]),
    ("cond", "return a < 0 ? -a : a;", "return if (a < 0) -a else a", "i", [(-I32,), (-3,), (4,)]),
    ("newarr", "int[] ys = new int[a]; return ys.length;", "val ys = IntArray(a); return ys.size", "i", [(3,), (0,), (-1,)]),
    ("contin", "int s = 0; for (int i = 0; i < 6; i += 1) { if (i % 2 == 0) continue; s += i; } return s;",
     "var s = 0; for (i in 0 until 6) { if (i % 2 == 0) continue; s += i }; return s", "", [()]),
    ("dowhile", "int i = a; do { i -= 3; } while (i > 0); return i;", "var i = a; do { i -= 3 } while (i > 0); return i", "i",
     [(10,), (0,), (-5,)]),
]
JTYPE = {"i": "int", "l": "long", "a": "int[]", "c": "char"}
KTYPE = {"i": "Int", "l": "Long", "a": "IntArray", "c": "Char"}
RET = {"i": ("int", "Int"), "l": ("long", "Long")}


def edge_return(name, types):
    """The result type of an edge case: long when it computes on longs, else int."""
    if name in ("ldiv", "lrem", "lfdiv", "lfmod", "lmul", "lshl", "lshr", "lushr", "mixed"):
        return "l"
    return "i"


# ---- random programs, as an abstract tree printed in both languages
class Gen:
    OPS = ["+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>", ">>>"]
    KOPS = {"&": "and", "|": "or", "^": "xor", "<<": "shl", ">>": "shr", ">>>": "ushr"}
    EDGES32 = [0, 1, -1, 2, 7, 31, 32, 33, -I32, I32 - 1, 65536, -65537]
    EDGES64 = [0, 1, -1, 63, 64, -I64, I64 - 1, 2**32, -(2**40)]

    def __init__(self, r):
        self.r = r

    def lit(self, t):
        v = self.r.choice(self.EDGES32 if t == "i" else self.EDGES64) if self.r.random() < 0.6 else self.r.randint(-20, 20)
        return ("lit", t, v)

    def expr(self, t, d, names):
        r = self.r
        if d <= 0 or r.random() < 0.25:
            pool = [n for n, nt in names.items() if nt == t]
            if pool and r.random() < 0.7:
                return ("var", t, r.choice(pool))
            return self.lit(t)
        c = r.random()
        if c < 0.55:
            op = r.choice(self.OPS)
            right = "i" if op in ("<<", ">>", ">>>") else t
            return ("bin", t, op, self.expr(t, d - 1, names), self.expr(right, d - 1, names))
        if c < 0.65:
            return ("un", t, r.choice(["-", "~"]), self.expr(t, d - 1, names))
        if c < 0.75:
            return ("call", t, r.choice(["floorDiv", "floorMod"]), self.expr(t, d - 1, names), self.expr(t, d - 1, names))
        if c < 0.85 and t == "i":
            return ("index", "i", self.expr("i", d - 1, names))
        if c < 0.92:
            other = "l" if t == "i" else "i"
            return ("conv", t, self.expr(other, d - 1, names))
        return ("len", "i") if t == "i" else self.lit(t)

    def cond(self, names):
        t = self.r.choice("il")
        return ("cmp", self.r.choice(["<", "<=", ">", ">=", "==", "!="]), self.expr(t, 2, names), self.expr(t, 2, names))

    def stmts(self, names, d, n):
        out = []
        for _ in range(n):
            c = self.r.random()
            if c < 0.35:
                t = self.r.choice("il")
                name = f"v{len(names)}"
                out.append(("decl", t, name, self.expr(t, 3, names)))
                names[name] = t
            elif c < 0.55 and any(k.startswith("v") for k in names):
                name = self.r.choice([k for k in names if k.startswith("v")])
                out.append(("aug", names[name], name, self.r.choice(["+", "-", "*", "/", "%", "^", "<<"]), self.expr(names[name] if True else "i", 2, names)))
            elif c < 0.68 and d > 0:
                out.append(("if", self.cond(names), self.stmts(dict(names), d - 1, 2), self.stmts(dict(names), d - 1, 1)))
            elif c < 0.78 and d > 0:
                loop = dict(names)
                loop[f"i{d}"] = "i"
                out.append(("for", f"i{d}", self.stmts(loop, d - 1, 2)))
            elif c < 0.88:
                out.append(("store", self.expr("i", 2, names), self.expr("i", 2, names)))
            else:
                out.append(("ret", self.expr("l", 3, names)))
        return out

    def program(self):
        names = {"a": "i", "b": "i", "c": "l"}
        body = self.stmts(names, 2, self.r.randint(2, 6))
        return body + [("final", self.expr("l", 3, names))]

    def args(self):
        r = self.r
        pick = lambda pool, lo, hi: r.choice(pool) if r.random() < 0.5 else r.randint(lo, hi)
        xs = [pick(self.EDGES32, -50, 50) for _ in range(r.randint(0, 5))]
        return (pick(self.EDGES32, -10, 10), pick(self.EDGES32, -10, 10), pick(self.EDGES64, -10, 10), xs)


def java_expr(e):
    k = e[0]
    if k == "lit":
        v = e[2]
        if e[1] == "l":
            return f"({v}L)" if v != -I64 else "(Long.MIN_VALUE)"
        return f"({v})" if v != -I32 else "(Integer.MIN_VALUE)"
    if k == "var":
        return e[2]
    if k == "bin":
        return f"({java_expr(e[3])} {e[2]} {java_expr(e[4])})"
    if k == "un":
        return f"({e[2]}{java_expr(e[3])})"
    if k == "call":
        return f"Math.{e[2]}({java_expr(e[3])}, {java_expr(e[4])})"
    if k == "index":
        return f"xs[{java_expr(e[2])}]"
    if k == "conv":
        return f"((int) {java_expr(e[2])})" if e[1] == "i" else f"((long) {java_expr(e[2])})"
    if k == "len":
        return "xs.length"
    if k == "cmp":
        return f"{java_expr(e[2])} {e[1]} {java_expr(e[3])}"
    raise ValueError(k)


def kotlin_expr(e):
    k = e[0]
    if k == "lit":
        v = e[2]
        if e[1] == "l":
            return f"({v}L)" if v != -I64 else "(Long.MIN_VALUE)"
        return f"({v})" if v != -I32 else "(Int.MIN_VALUE)"
    if k == "var":
        return e[2]
    if k == "bin":
        op = Gen.KOPS.get(e[2], e[2])
        return f"({kotlin_expr(e[3])} {op} {kotlin_expr(e[4])})"
    if k == "un":
        return f"(-{kotlin_expr(e[3])})" if e[2] == "-" else f"({kotlin_expr(e[3])}).inv()"
    if k == "call":
        return f"({kotlin_expr(e[3])}).{'floorDiv' if e[2] == 'floorDiv' else 'mod'}({kotlin_expr(e[4])})"
    if k == "index":
        return f"xs[{kotlin_expr(e[2])}]"
    if k == "conv":
        return f"({kotlin_expr(e[2])}).toInt()" if e[1] == "i" else f"({kotlin_expr(e[2])}).toLong()"
    if k == "len":
        return "xs.size"
    if k == "cmp":
        return f"{kotlin_expr(e[2])} {e[1]} {kotlin_expr(e[3])}"
    raise ValueError(k)


def java_stmts(body, ind="        "):
    out = []
    for s in body:
        k = s[0]
        if k == "decl":
            out.append(f"{ind}{'int' if s[1] == 'i' else 'long'} {s[2]} = {java_expr(s[3])};")
        elif k == "aug":
            out.append(f"{ind}{s[2]} {s[3]}= {java_expr(s[4])};")
        elif k == "if":
            out.append(f"{ind}if ({java_expr(s[1])}) {{")
            out += java_stmts(s[2], ind + "    ")
            out.append(f"{ind}}} else {{")
            out += java_stmts(s[3], ind + "    ")
            out.append(f"{ind}}}")
        elif k == "for":
            out.append(f"{ind}for (int {s[1]} = 0; {s[1]} < xs.length; {s[1]}++) {{")
            out += java_stmts(s[2], ind + "    ")
            out.append(f"{ind}}}")
        elif k == "store":
            out.append(f"{ind}xs[{java_expr(s[1])}] = {java_expr(s[2])};")
        elif k == "ret":
            out.append(f"{ind}if (xs.length >= 0) return {java_expr(s[1])};")
        elif k == "final":
            out.append(f"{ind}return {java_expr(s[1])};")
    return out


def kotlin_stmts(body, ind="    "):
    out = []
    for s in body:
        k = s[0]
        if k == "decl":
            out.append(f"{ind}var {s[2]}: {'Int' if s[1] == 'i' else 'Long'} = {kotlin_expr(s[3])}")
        elif k == "aug":
            if s[3] in ("^", "<<"):
                op = Gen.KOPS[s[3]]
                out.append(f"{ind}{s[2]} = {s[2]} {op} {kotlin_expr(s[4])}")
            else:
                out.append(f"{ind}{s[2]} {s[3]}= {kotlin_expr(s[4])}")
        elif k == "if":
            out.append(f"{ind}if ({kotlin_expr(s[1])}) {{")
            out += kotlin_stmts(s[2], ind + "    ")
            out.append(f"{ind}}} else {{")
            out += kotlin_stmts(s[3], ind + "    ")
            out.append(f"{ind}}}")
        elif k == "for":
            out.append(f"{ind}for ({s[1]} in 0 until xs.size) {{")
            out += kotlin_stmts(s[2], ind + "    ")
            out.append(f"{ind}}}")
        elif k == "store":
            out.append(f"{ind}xs[{kotlin_expr(s[1])}] = {kotlin_expr(s[2])}")
        elif k == "ret":
            out.append(f"{ind}if (xs.size >= 0) return {kotlin_expr(s[1])}")
        elif k == "final":
            out.append(f"{ind}return {kotlin_expr(s[1])}")
    return out


def fix_aug(body):
    """`x <<= e` and `x ^= e` need an int count / the same type: keep the generated tree well typed in both languages."""
    out = []
    for s in body:
        if s[0] == "aug" and s[3] == "<<" and s[4][1] != "i":
            s = ("aug", s[1], s[2], s[3], ("conv", "i", s[4]))
        if s[0] == "aug" and s[4][1] != s[1] and s[3] != "<<":
            s = ("aug", s[1], s[2], s[3], ("conv", s[1], s[4]))
        if s[0] == "if":
            s = ("if", s[1], fix_aug(s[2]), fix_aug(s[3]))
        if s[0] == "for":
            s = ("for", s[1], fix_aug(s[2]))
        out.append(s)
    return out


# ---- building and running
def java_sources(cases, programs):
    lines = ["class G {"]
    for name, jbody, _, types, _ in cases:
        ps = params(types, JTYPE, java=True)
        ret = RET[edge_return(name, types)][0]
        lines.append(f"    static {ret} {name}({ps}) {{ {jbody} }}")
    for i, p in enumerate(programs):
        lines.append(f"    static long p{i}(int a, int b, long c, int[] xs) {{")
        lines += java_stmts(p)
        lines.append("    }")
    lines.append("}")
    return "\n".join(lines) + "\n"


def params(types, table, java):
    names, out = iter("ab"), []
    for t in types:
        n = "xs" if t == "a" else "c" if t == "c" else next(names)
        out.append(f"{table[t]} {n}" if java else f"{n}: {table[t]}")
    return ", ".join(out)


def kotlin_sources(cases, programs):
    lines = []
    for name, _, kbody, types, _ in cases:
        ret = RET[edge_return(name, types)][1]
        lines.append(f"fun {name}({params(types, KTYPE, java=False)}): {ret} {{ {kbody} }}")
    for i, p in enumerate(programs):
        lines.append(f"fun p{i}(a: Int, b: Int, c: Long, xs: IntArray): Long {{")
        lines += kotlin_stmts(p)
        lines.append("}")
    return "\n".join(lines) + "\n"


def compile_kotlin(src, out):
    out.mkdir(parents=True, exist_ok=True)
    KHOME.mkdir(parents=True, exist_ok=True)
    home = jdk21()
    cp = os.pathsep.join(str(KLIB / j) for j in ("kotlin-compiler.jar", "kotlin-stdlib.jar", "kotlin-reflect.jar",
                                                 "kotlinx-coroutines-core-jvm.jar", "annotations-13.0.jar", "trove4j.jar"))
    cmd = ["taskpolicy", "-b", f"{home}/bin/java", "-Xmx2g", "-XX:ActiveProcessorCount=2", f"-Djava.io.tmpdir={TMP}",
           f"-Duser.home={KHOME}", f"-Didea.home.path={KHOME}", "-Djava.awt.headless=true", "-cp", cp,
           "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-reflect", "-no-stdlib", "-classpath", str(KLIB / "kotlin-stdlib.jar"),
           "-jvm-target", "21", "-nowarn", "-d", str(out), str(src)]
    p = subprocess.run(cmd, capture_output=True, text=True, env=env(home), cwd=str(KHOME))
    if p.returncode != 0:
        raise RuntimeError("kotlinc: " + p.stdout[-3000:] + p.stderr[-3000:])


class JVM:
    """The long-lived JVM of jvm/Runner.java."""

    def __init__(self, classpath):
        runner = compile_java([HERE / "jvm" / "Runner.java"], CLASSES / "runner")
        home = jdk21()
        cp = os.pathsep.join([str(runner), *map(str, classpath)])
        self.p = subprocess.Popen(["taskpolicy", "-b", f"{home}/bin/java", *FLAGS, "-cp", cp, "Runner"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True, encoding="utf-8", env=env(home))

    def call(self, cls, method, args):
        self.p.stdin.write(f"{cls}\t{method}\t{json.dumps(list(args))}\n")
        self.p.stdin.flush()
        tag, _, v = self.p.stdout.readline().rstrip("\n").partition("\t")
        if tag == "ok":
            return ("ok", json.loads(v))
        if tag == "err":
            return ("err", EXC.get(v, v))
        raise RuntimeError(f"runner: {v}")

    def close(self):
        self.p.stdin.close()
        self.p.wait()


def same(model, jvm):
    if model[0] == "ok" and jvm[0] == "ok":
        return model[1] == jvm[1]
    return model == jvm


def lowered(lang, src_path):
    """{method name: checking tree} of one source file."""
    if lang == "java":
        from .jlower import functions
        _, recs = dump_java([src_path])
        r = next(iter(recs))
        assert r["ok"], r["errors"]
        return {name.split(".")[-1]: f for name, _, f, _ in functions(r["tree"])}
    from .klower import kotlin_functions
    from .ktdump import dump
    _, recs = dump([src_path])
    return {name.split(".")[-1]: f for name, f, _ in kotlin_functions(recs[0]["tree"])}


def check(lang, cases, programs, inputs, faults=()):
    """Run everything in one language; returns counts and the first disagreements."""
    work = SCRATCH / "harness" / lang
    work.mkdir(parents=True, exist_ok=True)
    stats, bad = collections.Counter(), []
    watched = collections.Counter()
    text = java_sources(cases, programs) if lang == "java" else kotlin_sources(cases, programs)
    src = work / ("G.java" if lang == "java" else "G.kt")
    out = CLASSES / ("h-java" if lang == "java" else "h-kt")
    stamp = out / ".source"
    fresh = not (stamp.exists() and stamp.read_text() == text)     # the same source was compiled before: keep it
    src.write_text(text)
    if fresh:
        if lang == "java":
            subprocess.run(["taskpolicy", "-b", f"{jdk21()}/bin/javac", f"-J-Djava.io.tmpdir={TMP}", "-J-XX:ActiveProcessorCount=2",
                            "-d", str(out), str(src)], check=True, env=env(jdk21()))
        else:
            compile_kotlin(src, out)
        stamp.write_text(text)
    cls = "G" if lang == "java" else "GKt"
    trees = lowered(lang, src)
    jvm = JVM([out, KLIB / "kotlin-stdlib.jar"])
    try:
        calls = [(name, args) for name, _, _, _, ins in cases for args in ins]
        edge_names = {c[0] for c in cases}
        calls += [(f"p{i}", args) for i, ins in enumerate(inputs) for args in ins]
        for name, args in calls:
            f = trees[name]
            run = Run(f)
            model = run.call([list(a) if isinstance(a, list) else a for a in args])
            got = jvm.call(cls, name, [list(a) if isinstance(a, list) else a for a in args])
            stats["runs"] += 1
            stats["edge runs" if name in edge_names else "random runs"] += 1
            for kind, at, held in run.watch:
                watched[kind, held] += 1
            if model[0] == "stuck":
                stats["model stuck"] += 1
                bad.append((name, args, model, got))
                continue
            if got[0] == "err":
                stats[f"JVM threw: {got[1]}"] += 1
            if same(model, got):
                stats["agree"] += 1
            else:
                stats["disagree"] += 1
                bad.append((name, args, model, got))
    finally:
        jvm.close()
    stats["obligations watched"] = sum(watched.values())
    stats["obligations that failed in a run"] = sum(v for (k, held), v in watched.items() if not held)
    return {"stats": dict(stats), "watched": {f"{k} {'held' if h else 'failed'}": v for (k, h), v in sorted(watched.items())},
            "disagreements": bad[:15]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--programs", type=int, default=300)
    ap.add_argument("--runs", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--lang", default="java,kotlin")
    ap.add_argument("--fault", action="append", default=[])
    a = ap.parse_args(argv)
    r = random.Random(a.seed)
    g = Gen(r)
    programs = [fix_aug(g.program()) for _ in range(a.programs)]
    inputs = [[g.args() for _ in range(a.runs)] for _ in programs]
    out = {}
    for lang in a.lang.split(","):
        t = time.time()
        out[lang] = check(lang, EDGE, programs, inputs, tuple(a.fault))
        out[lang]["seconds"] = round(time.time() - t, 1)
    json.dump(out, sys.stdout, indent=1, default=str)
    print()
    return out


if __name__ == "__main__":
    main()

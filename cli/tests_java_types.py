"""Rattle types in Java, through the built tool:  python3 -I cli/tests_java_types.py [PYZ]

  check    languages/java: the ready types compile and pass; every line marked `want` in tests/holes is reported, and no
           other line; tests/fine passes; small cases where the check must stop (a comment, a file that javac refuses, a
           library that is not there, a trust without a reason) or must not
  random   random methods over types with conditions: those that the check accepts are run on thousands of arguments,
           and none may throw or make a value that its type forbids (in the run, every record tests its condition in
           its constructor). The rejected ones are run too, to see that the test can find such a fault

Needs a JDK 21 or later (RTCHECK_JAVA_HOME, or the system's); without it the file says so and ends with status 0.
The parts run side by side.
"""
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
PYZ = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "scratch" / "cli" / "dist" / "rtcheck.pyz").resolve()
JAVA = ROOT / "languages" / "java"
bad = []


def ok(cond, what):
    print(("ok    " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        bad.append(what)


def jdk():
    places = [os.environ.get("RTCHECK_JAVA_HOME"), os.environ.get("JAVA_HOME")]
    if os.path.exists("/usr/libexec/java_home"):
        p = subprocess.run(["/usr/libexec/java_home", "-v", "21+"], capture_output=True, text=True)
        places.append(p.stdout.strip() if p.returncode == 0 else None)
    if shutil.which("javac"):
        places.append(str(Path(os.path.realpath(shutil.which("javac"))).parent.parent))
    for p in filter(None, places):
        try:
            out = subprocess.run([os.path.join(p, "bin", "javac"), "-version"], capture_output=True, text=True)
        except OSError:
            continue
        m = re.search(r"javac (\d+)", out.stdout + out.stderr)
        if m and int(m[1]) >= 21:
            return Path(p)


def run(cmd, cwd, env=None):
    p = subprocess.run([str(c) for c in cmd], cwd=cwd, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(env or {})},
                       capture_output=True, text=True, timeout=900)
    return p.returncode, p.stdout + p.stderr


def tool(cwd, *paths, env=None):
    return run([sys.executable, "-I", PYZ, "types", *paths], cwd, env)


def reported(out):
    """{(file name, line)} of the problems."""
    return {(os.path.basename(m[1]), int(m[2])) for m in re.finditer(r"(?m)^(\S+\.java):(\d+):\d+: ", out)}


def marked(folder):
    return {(f.name, i) for f in folder.glob("*.java") for i, line in enumerate(f.read_text().splitlines(), 1) if "// want" in line}


# ---------------------------------------------------------------- check

SMALL = """package p;
//rattle:type self != 0
record NonZero(int v) {}
"""
# name: (the files beside SMALL, the exit status, a text that has to be there)
CASES = {
    "none": ({"A.java": "package p; class A { int f(int x) { return 1 / x; } }"}, 0, "ok"),
    "used": ({"A.java": "package p; class A { static int f(int x, NonZero n) { return x / n.v(); } }"}, 0, "1 of 1 functions have to be covered"),
    "typo": ({"A.java": "package p; class A {\n//rattle:sfae\nstatic void f() {} }"}, 1, "is not understood"),
    "reason": ({"A.java": "package p; class A {\n//rattle:trust\nstatic void f() {} }"}, 1, "needs a reason"),
    "nowhere": ({"A.java": "package p; class A {\nstatic void f() {\n//rattle:safe\n} }"}, 1, "stands above nothing"),
    "trailing": ({"A.java": "package p; class A { int x; //rattle:safe\nstatic void f() {} }"}, 1, "on a line of its own"),
    "escape": ({"A.java": "package p; class A {\n// \\u000a static int f(NonZero n) { return 1; }\n}"}, 1, "unicode escape"),
    "broken": ({"A.java": "package p; class A { static void f() { g(); } }"}, 1, "nothing was checked"),
    "syntax": ({"A.java": "package p; class A {", }, 1, "nothing was checked"),
    "missing": ({"A.java": "package p; import lib.Lib; class A { static int f(NonZero n) { return Lib.one() / n.v(); } }"}, 1, "RTCHECK_CLASSPATH"),
    "trusted": ({"A.java": "package p; class A {\n//rattle:trust the caller has checked it\nstatic NonZero f(int x) { return new NonZero(x); } }"}, 0, "trusted, not checked"),
    "elsewhere": ({"L.java": "package p; class L { static final int TOP = 9; }",
                   "S.java": "package p;\n//rattle:type 1 <= self && self <= L.TOP\nrecord Seat(int v) {}\nclass S { static Seat s() { return new Seat(9); } }"}, 0, "ok"),
    "constant": ({"C.java": "package p; class C { static final int TOP = 40;\n//rattle:type 1 <= self && self <= TOP\nrecord Seat(int v) {}\n"
                            "static Seat s(int x) { return x >= 1 && x <= 40 ? new Seat(x) : null; }\nstatic Seat t(int x) { return x >= 1 && x <= 41 ? new Seat(x) : null; } }"},
                 1, "C.java:5:"),
}


def check(tmp):
    code, out = tool(JAVA, "num")
    ok(code == 0, f"the ready types pass {out[:600]}")
    home = jdk()
    code, out = run([home / "bin" / "javac", "-d", tmp / "classes", *sorted(JAVA.glob("num/*.java")), *sorted(JAVA.glob("tests/*/*.java"))], JAVA)
    ok(code == 0, f"plain javac compiles the same code {out[:600]}")
    code, out = tool(JAVA, "num", "tests/fine")
    ok(code == 0, f"ordinary code passes {out[:900]}")
    code, out = tool(JAVA, "num", "tests/holes")
    want, got = marked(JAVA / "tests" / "holes"), reported(out)
    ok(code == 1 and len(want) > 100 and got == want, f"{len(want)} ways to break the promise: missed {sorted(want - got)}, false {sorted(got - want)}")
    for name, (files, status, word) in CASES.items():
        d = tmp / name
        d.mkdir()
        (d / "NonZero.java").write_text(SMALL)
        for f, text in files.items():
            (d / f).write_text(text + "\n")
        code, out = tool(d, ".")
        ok(code == status and word in out, f"{name}: status {status}, `{word}`" + ("" if code == status and word in out else f"\nstatus {code}\n{out[-700:]}"))
    lib = tmp / "lib"
    (lib / "src" / "lib").mkdir(parents=True)
    (lib / "src" / "lib" / "Lib.java").write_text("package lib; public class Lib { public static int one() { return 1; } }\n")
    code, out = run([home / "bin" / "javac", "-d", lib / "classes", lib / "src" / "lib" / "Lib.java"], lib)
    code, out = tool(tmp / "missing", ".", env={"RTCHECK_CLASSPATH": str(lib / "classes")})
    ok(code == 1 and "calls lib.Lib.one(), which is not covered" in out, f"a call into a library leaves what is covered {out[-500:] if 'not covered' not in out else ''}")


# ---------------------------------------------------------------- random programs

TYPES = {"Percent": "r >= 0 && r <= 100", "NonZero": "r != 0", "Natural": "r >= 0", "Small": "r >= -5 && r <= 7"}
CONSTANTS = ["0", "1", "2", "3", "5", "7", "8", "31", "32", "100", "101", "-1", "-5", "Integer.MAX_VALUE", "Integer.MIN_VALUE", "65536"]
PARAMS = "Percent p, NonZero n, Natural m, Small s, int x, int y, int[] xs, String t, Integer boxed"


def atom(r):
    return r.choice(["p.v()", "n.v()", "m.v()", "s.v()", "x", "y", "x", "y", r.choice(CONSTANTS), "z"])


def index(r):
    return r.choice(["0", "1", "xs.length - 1", "m.v() % 8", "p.v() / 13", "x", "y", "x & 3", "(x >>> 29)", "Math.abs(x % 5)", "Math.floorMod(x, 4)", "z"])


def expression(r, depth):
    if depth == 0 or r.random() < 0.25:
        return atom(r)
    a, b = expression(r, depth - 1), expression(r, depth - 1)
    k = r.random()
    if k < 0.38:
        return f"({a} {r.choice('+-')} {b})"
    if k < 0.46:
        return f"({a} {r.choice('/%')} {r.choice(['n.v()', 'n.v()', b, str(r.choice([2, 3, 7, -1]))])})"
    if k < 0.50:
        return f"({a} * {r.choice([2, 3, -1, 65536])})"
    if k < 0.56:
        return f"xs[{index(r)}]" if r.random() < 0.7 else f"t.charAt({index(r)})"
    if k < 0.59:
        return r.choice(["xs.length", "t.length()", "boxed", "xs[0]"])
    if k < 0.66:
        return f"(({r.choice(['byte', 'short', 'char'])}) {a})"
    if k < 0.70:
        return f"(int) ((long) {a} {r.choice(['+', '*', '/'])} {r.choice([b, '3', 'n.v()'])})"
    if k < 0.76:
        return f"({a} {r.choice(['<<', '>>', '>>>', '&', '|', '^'])} {r.choice(['1', '31', '33', b])})"
    if k < 0.88:
        return f"Math.{r.choice(['min', 'max', 'min', 'max', 'floorMod', 'floorDiv'])}({a}, {b})"
    if k < 0.91:
        return f"Math.abs({a})"
    return f"({condition(r)} ? {a} : {b})"


def condition(r):
    a = r.choice(["x", "y", "z", "x", "p.v()", "m.v()", "s.v()"])
    one = f"{a} {r.choice(['<', '<=', '>', '>=', '==', '!='])} {r.choice(CONSTANTS + ['y', 'xs.length'])}"
    k = r.random()
    if k < 0.12:
        return f"xs != null && xs.length > {r.choice([0, 1, 3])}"
    if k < 0.17:
        return "t != null && t.length() > 1"
    if k < 0.20:
        return "xs != null || y > 0"
    if k < 0.35:
        return f"{one} && {a} {r.choice(['<', '>'])} {r.choice(CONSTANTS)}"
    if k < 0.40:
        return f"{one} || {condition(r)}"
    return one


def guard(r, kind):
    """A test that would let `new kind(z)` through, and sometimes nearly so."""
    test = TYPES[kind].replace("r ", "z ")
    if r.random() < 0.25:
        test = test.replace("<= 100", "<= 101").replace(">= 0", ">= -1").replace("!= 0", "!= 1").replace("<= 7", "< 9").replace(">= -5", "> -7")
    return test


def statements(r, i, earlier, depth):
    k = r.random()
    e = lambda d=1: expression(r, d)
    if k < 0.14:
        return [f"z = {e(2)};"]
    if k < 0.22:
        return [r.choice(["z++;", "z--;", "++z;", f"z += {e()};", f"z -= {e()};", f"z *= {r.choice([2, 3])};", f"z /= {e()};", f"z %= {e()};",
                          f"z <<= {r.choice([1, 31])};", "z += boxed;", "x++;", f"z = z++ + {e()};"])]
    if k < 0.34 and depth:
        out = [f"if ({condition(r)}) {{", *["    " + s for s in statements(r, i, earlier, depth - 1)]]
        if r.random() < 0.4:
            out += ["} else {", *["    " + s for s in statements(r, i, earlier, depth - 1)]]
        return out + ["}"]
    if k < 0.44:
        body = r.choice([f"z += xs[i];", f"z += xs[i] / {e()};", "z = Math.max(z, xs[i]);", f"xs[i] = {e()};", "z += xs[i - 1];", "z += xs[i + 1];",
                         "if (i > 0) { z += xs[i - 1]; }", "if (i + 1 < xs.length) { z += xs[i + 1]; }", "if (xs[i] == 0) { continue; } z++;"])
        head = r.choice(["for (int i = 0; i < xs.length; i++)", "for (int i = xs.length - 1; i >= 0; i--)", "for (int i = 0; i <= xs.length; i++)",
                         "for (int i = 1; i < xs.length; i++)", "for (int i = 0; i < xs.length; i += 2)", "for (int i = 0; i < 5; i++)"])
        loop = f"{head} {{ {body} }}"
        return [f"if (xs != null) {{ {loop} }}"] if r.random() < 0.85 else [loop]
    if k < 0.50:
        step = r.choice(["j++;", "j += 1;", "j += 2;", "++j;", "j = j + 1;"])
        test = r.choice(["j < xs.length", "j < xs.length", "j <= xs.length", "j < xs.length && xs[j] != 0"])
        inner = r.choice(["z += xs[j];", "z = xs[j];", f"z += {e()};"])
        if r.random() < 0.3:
            return [f"if (xs != null && xs.length > 0) {{ int j = 0; do {{ {inner} {step} }} while ({test}); }}"]
        return [f"if (xs != null) {{ int j = 0; while ({test}) {{ {inner} {step} }} }}"]
    if k < 0.57:
        sel = r.choice(["x & 3", "s.v()", "m.v() % 4", "y"])
        return [f"switch ({sel}) {{", "    case 0 -> " + f"z = {e()};", "    case 1, 2 -> { " + f"z += {e()};" + " }", "    default -> " + f"z = {e()};", "}"]
    if k < 0.62:
        sel = r.choice(["x & 3", "m.v() % 4"])
        return [f"z = switch ({sel}) {{ case 0 -> {e()}; case 1 -> {e()}; case 2, 3 -> {e()}; default -> {e()}; }};"]
    if k < 0.68:
        size = r.choice(["3", "m.v() % 5", "p.v()", "x", "x & 7", "Math.max(0, Math.min(y, 6))", "xs == null ? 1 : xs.length"])
        use = r.choice(["z += a[0];", "z += a.length;", "if (a.length > 0) { a[a.length - 1] = z; }", f"a[{index(r).replace('xs', 'a')}] = 1;", "a[0] += z;"])
        return [f"{{ int[] a = new int[{size}]; {use} }}"]
    if k < 0.80 and earlier:
        j, kind = r.choice(earlier)
        args = [r.choice(["p", "p", "new Percent(z)" if r.random() < 0.2 else "p", "Percent.of(z)" if r.random() < 0.15 else "p"]),
                r.choice(["n", "n", "n", "NonZero.of(z)" if r.random() < 0.2 else "n", "null" if r.random() < 0.1 else "n"]),
                "m", "s", r.choice(["x", "z", e()]), r.choice(["y", "z"]), r.choice(["xs", "xs", "null"]), r.choice(["t", "null"]), r.choice(["boxed", "z"])]
        call = f"f{j}({', '.join(args)})"
        if r.random() < 0.25:
            return [f"z += {call}.v();"]
        return [f"{{ {kind} got = {call}; if (got != null) {{ z += got.v(); }} }}"]
    if k < 0.84:
        kind = r.choice(list(TYPES))
        maybe = f"{{ {kind} q = {kind}.of({e()}); " + r.choice(["if (q != null) { z += q.v(); } }", "z += q.v(); }"] )
        return [maybe]
    if k < 0.88:
        return ["try {", *["    " + s for s in statements(r, i, earlier, 0)], "} finally {", f"    z = {e()};", "}"]
    if k < 0.92:
        return [f"if ({condition(r)}) {{ return null; }}"]
    if k < 0.96:
        kind = r.choice(list(TYPES))
        return [f"if ({guard(r, kind)}) {{ {kind} q = new {kind}(z); z = q.v() / 2; }}"]
    return [f"z = {e()} / (n.v() {r.choice(['*', '+', '-'])} {r.choice(['2', '1', 'x', '65536'])});"]


def function(r, i, earlier):
    """(lines, the type it gives, the methods that it calls)."""
    kind = r.choice(list(TYPES))
    small = [x for x in earlier if r.random() < 0.02][:3]
    body = [f"int z = {r.choice(['x', 'y', 'p.v()', 'm.v()', '0', 'x'])};"]
    for _ in range(r.choice([0, 1, 1, 1, 2, 2, 3])):
        body += statements(r, i, small, 1)
    k = r.random()
    if k < 0.55:
        body += [f"if ({guard(r, kind)}) {{", f"    return new {kind}({r.choice(['z', 'z', 'z', 'z', 'z + 1', 'z / 2'])});", "}", "return null;"]
    elif k < 0.75:
        fit = {"Percent": "Math.max(0, Math.min({}, 100))", "NonZero": "Math.max(1, {})", "Natural": "Math.max({}, 0)", "Small": "Math.floorMod({}, 8)"}[kind]
        body += [f"return new {kind}({fit.format(r.choice(['z', e_(r)]))});"]
    elif k < 0.90:
        body += [f"return new {kind}({r.choice(['z', 'z % 8', 'Math.abs(z % 101)', 'z & 127', 'z >>> 25', expression(r, 1)])});"]
    else:
        body += [f"return z > 0 ? new {kind}({r.choice(['z', 'z % 7 + 1', '100 / z'])}) : null;"]
    calls = {int(m) for line in body for m in re.findall(r"\bf(\d+)\(", line)}
    return [f"    static {kind} f{i}({PARAMS}) {{", *["        " + b for b in body], "    }"], kind, calls


def e_(r):
    return expression(r, 1)


RECORDS = {k: (v.replace("r ", "self ").replace("&&", "&&"), v.replace("r ", "v ")) for k, v in TYPES.items()}


def records(d, checked):
    """The four records, each in a file: with the condition for the check, or testing it itself for the run."""
    for name, (cond, test) in RECORDS.items():
        text = "package rnd;\n\n"
        head = f"//rattle:type {cond}\nrecord {name}(int v) {{\n"
        if not checked:
            head = f"record {name}(int v) {{\n    {name} {{\n        if (!({test})) {{ throw new Broke(\"{name}\"); }}\n    }}\n\n"
        text += head + f"    static {name} of(int v) {{\n        return {test} ? new {name}(v) : null;\n    }}\n}}\n"
        (d / f"{name}.java").write_text(text)


HARNESS = """package rnd;

import java.util.Random;

class Broke extends RuntimeException {
    Broke(String s) {
        super(s);
    }
}

public class Main {
    static final int[] EDGES = {0, 1, -1, 2, -2, 3, 5, 7, 8, 31, 32, 99, 100, 101, -5, -6, 127, 128, 32767, 32768, 65535, 65536,
                                Integer.MAX_VALUE, Integer.MIN_VALUE, Integer.MAX_VALUE - 1, Integer.MIN_VALUE + 1};

    static int any(Random r) {
        return r.nextInt(2) == 0 ? EDGES[r.nextInt(EDGES.length)] : r.nextInt(300) - 150;
    }

    interface Call {
        void run(Percent p, NonZero n, Natural m, Small s, int x, int y, int[] xs, String t, Integer boxed);
    }

    static void tryIt(int i, Call f) {
        Random r = new Random(i);
        for (int k = 0; k < %d; k++) {
            int nz = any(r), nat = any(r);
            int[] xs = r.nextInt(8) == 0 ? null : new int[r.nextInt(7)];
            for (int j = 0; xs != null && j < xs.length; j++) {
                xs[j] = any(r);
            }
            String t = r.nextInt(8) == 0 ? null : "abcdefg".substring(0, r.nextInt(7));
            Integer boxed = r.nextInt(8) == 0 ? null : any(r);
            try {
                f.run(new Percent(r.nextInt(4) == 0 ? 100 * r.nextInt(2) : r.nextInt(101)), new NonZero(nz == 0 ? -1 : nz),
                      new Natural(nat < 0 ? nat & Integer.MAX_VALUE : nat), new Small(r.nextInt(13) - 5), any(r), any(r), xs, t, boxed);
            } catch (Throwable e) {
                System.out.println(i + " " + e);
                return;
            }
        }
    }

    public static void main(String[] args) {
%s
    }
}
"""


def rand(tmp, count=420, calls=4000, seed=20261225):
    r, home = random.Random(seed), jdk()
    funcs, earlier = {}, []
    for i in range(count):
        lines, kind, used = function(r, i, earlier)
        funcs[i] = lines, kind, used
        earlier.append((i, kind))
    check, runs = tmp / "random" / "check", tmp / "random" / "run"
    text, at = "package rnd;\n\nclass Rnd {\n", {}
    for i, (lines, _, _) in funcs.items():
        first = text.count("\n") + 1
        text += "\n".join(lines) + "\n\n"
        at.update({n: i for n in range(first, text.count("\n") + 1)})
    text += "}\n"
    for d, checked in ((check, True), (runs, False)):
        d.mkdir(parents=True)
        records(d, checked)
        (d / "Rnd.java").write_text(text)
    (runs / "Main.java").write_text(HARNESS % (calls, "\n".join(f"        tryIt({i}, Rnd::f{i});".replace(f"Rnd::f{i}", f"Rnd::f{i}") for i in funcs)))
    code, out = tool(check, ".")
    found = [(f, n) for f, n in reported(out)]
    if code not in (0, 1) or any(f != "Rnd.java" or n not in at for f, n in found) or "the checker failed" in out:
        return ok(False, "random: the check did not run as it should\n" + out[-3000:])
    own = {at[n] for _, n in found}
    rejected = set(own)
    for i, (_, _, used) in funcs.items():        # a method is accepted if what it calls is, too
        if used & rejected:
            rejected.add(i)
    ok(len(rejected) < count, f"random: {count - len(rejected)} of {count} methods are accepted")
    code, out = run([home / "bin" / "javac", "-d", tmp / "random" / "classes", *sorted(runs.glob("*.java"))], runs)
    if code:
        return ok(False, "random: javac refuses the programs\n" + out[-3000:])
    code, out = run([home / "bin" / "java", "-XX:ActiveProcessorCount=2", "-Xss16m", "-cp", tmp / "random" / "classes", "rnd.Main"], runs)
    if code:
        return ok(False, "random: the programs do not run\n" + out[-3000:])
    threw = {int(line.split()[0]): line.split(" ", 1)[1] for line in out.splitlines() if re.match(r"\d+ ", line)}
    wrong = sorted(i for i in threw if i not in rejected)
    ok(not wrong, "random: no accepted method threw or made a value that breaks its condition"
       + "".join(f"\n{threw[i]}\n" + "\n".join(funcs[i][0]) for i in wrong[:4]))
    seen = len(set(threw) & rejected)
    ok(count - len(rejected) >= count // 8 and seen >= count // 4,
       f"random: {seen} of {len(rejected)} rejected methods do fail, so the test can see it; {len(rejected) - seen} were refused and never did")
    kinds = sorted({v.split(":")[0].split(".")[-1] for v in threw.values()})
    ok(len(kinds) >= 5, f"random: the faults seen are {', '.join(kinds)}")


def main():
    if jdk() is None:
        print("SKIPPED: no JDK 21 or later (set RTCHECK_JAVA_HOME)")
        return 0
    if not PYZ.exists():
        raise SystemExit(f"{PYZ} is missing: python3 cli/build.py makes it")
    with tempfile.TemporaryDirectory(prefix="rtcheck-java-") as t:
        tmp = Path(os.path.realpath(t))
        code, out = tool(JAVA, "num")                       # compile the reader once, before the parts start
        ok(code == 0, f"the reader is compiled {'' if code == 0 else out[-600:]}")
        with ThreadPoolExecutor(2) as pool:
            for f in [pool.submit(check, tmp), pool.submit(rand, tmp)]:
                f.result()
    print(f"{len(bad)} failure(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

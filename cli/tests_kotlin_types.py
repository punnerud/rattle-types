"""Rattle types in Kotlin, through the built tool:  python3 -I cli/tests_kotlin_types.py [PYZ]

  files    languages/kotlin: the ready types and tests/fine pass; in tests/holes every line marked `want` is reported, and no
           other line; small programs that a wrong comment or a missing value must stop
  random   random functions over types with conditions, compiled by kotlinc with an `init` in every such type that throws on
           a value that breaks the condition. Those that `rtcheck types` accepts are run on thousands of values and none may
           throw. The rejected ones are run too, to see that the test can see it

Needs Python 3.12 or later, a JDK 21 and Kotlin 2.5 (RTCHECK_KOTLIN_HOME, or `kotlinc` on the path); without them the file
says so and ends with status 0. The two parts run side by side.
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
KOTLIN = ROOT / "languages" / "kotlin"
NUM = KOTLIN / "num" / "Num.kt"
HOME = os.environ.get("RTCHECK_KOTLIN_HOME") or (str(Path(os.path.realpath(shutil.which("kotlinc"))).parent.parent) if shutil.which("kotlinc") else "")
LIB = next((d for d in (Path(HOME) / "lib", Path(HOME) / "libexec" / "lib") if (d / "kotlin-compiler.jar").exists()), None) if HOME else None
bad = []


def ok(cond, what):
    print(("ok    " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        bad.append(what)


def run(cmd, cwd, env=None, timeout=900):
    p = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout + p.stderr


def types(cwd, *paths):
    return run([sys.executable, "-I", PYZ, "types", *paths], cwd)


def reported(out, file):
    return {int(m[1]) for m in re.finditer(rf"(?m)^(?!trusted, )(?:.*[/\\])?{re.escape(file)}:(\d+):", out)}


# ---------------------------------------------------------------- files

HEAD = "import rattle.num.*\n\n"
# (name, the file, a word of the report or None if it must pass)
SMALL = (
    ("typo", "//rattle:typ self > 0\n@JvmInline value class A(val v: Int)\n", "is not understood"),
    ("words", "//rattle:type self is big\n@JvmInline value class A(val v: Int)\n\nfun f() = A(1)\n", "is not understood"),
    ("other-constant", "val N = 3\n//rattle:type self > N\n@JvmInline value class A(val v: Int)\n", "no integer constant"),
    ("text", '//rattle:type self > 0\n@JvmInline value class A(val v: String)\n', "one `val` of type Int"),
    ("two", '//rattle:type self > 0\ndata class A(val v: Int, val w: Int)\n', "value class at the top level"),
    ("default", '//rattle:type self > 0\n@JvmInline value class A(val v: Int = 0)\n\nfun f() = A()\n', "no default"),
    ("second", '//rattle:type self > 0\n@JvmInline value class A(val v: Int) { constructor(a: Int, b: Int) : this(a - b) }\n', "no second constructor"),
    ("invoke", '//rattle:type self > 0\n@JvmInline value class A private constructor(val v: Int) { companion object { operator fun invoke(x: Int) = 1 } }\n', "no `invoke`"),
    ("no-reason", HEAD + "//rattle:trust\nfun f(x: Int): NonZero = NonZero(x)\n", "needs a reason"),
    ("blank", HEAD + "//rattle:trust fine\n\nfun f(x: Int): NonZero = NonZero(x)\n", "is not understood"),
    ("trailing", HEAD + "fun g() = 1 //rattle:safe\nfun f() = 2\n", "is not understood"),
    ("block", HEAD + "/* rattle:trust fine */\nfun f(x: Int): NonZero = NonZero(x)\n", "is not understood"),
    ("on-a-val", HEAD + "//rattle:safe\nval a = 1\n", "stands above a function"),
    ("broken", "fun f( = 1\n", "not parsed as Kotlin"),
    ("same-name", HEAD + "fun NonZero(x: Int) = x\n", "has the name of a type"),
    ("star", "import rattle.num.*\nimport com.example.*\n\nfun f(n: NonZero, xs: List<Int>) = xs.first() / n.v\n", "value of unknown type"),
    ("shadowed-library", HEAD + "fun require(x: Boolean) {}\nfun f(n: NonZero, x: Int): Int { require(x != 0)\n    return n.v / x }\n", "divisor may be 0"),
    ("infix", HEAD + "infix fun Int.until(o: Int) = 0..o\nfun f(xs: IntArray, n: NonZero): Int { var s = n.v\n    for (i in 0 until xs.size) s += xs[i]\n    return s }\n", "`for` over"),
    ("first-value", "package p\n" + HEAD + "object O { val a = look()\n    val n: NonZero = NonZero(1) }\nfun look() = 1\n", "before it has its value"),
    ("trusted", HEAD + "//rattle:trust the database has CHECK (n <> 0)\nfun f(x: Int): NonZero = NonZero(x)\n", None),
    ("plain", "fun f(x: Int, xs: List<Int>) = xs[x] / x\n", None),
    ("made-in-print", HEAD + 'fun main() { println("${NonZero(1).v}") }\n', None),
)


def files(tmp):
    code, out = types(KOTLIN, "num", "tests/fine")
    ok(code == 0, f"the ready types and ordinary code pass {out[:900]}")
    code, out = types(KOTLIN, "num", "tests/holes")
    for name in ("Holes.kt", "Top.kt"):
        marked = enumerate((KOTLIN / "tests" / "holes" / name).read_text().splitlines(), 1)
        want = {i - ("// want above" in line) for i, line in marked if "// want" in line}
        got = reported(out, name)
        ok(code == 1 and got == want, f"{name}: {len(want)} ways to break the promise: missed {sorted(want - got)}, false {sorted(got - want)}")
    wrong = []

    def one(case):
        name, text, word = case
        d = tmp / name
        d.mkdir()
        (d / "x.kt").write_text(text)
        code, out = types(d, "x.kt", NUM)
        if code != (0 if word is None else 1) or word is not None and word not in out:
            wrong.append(f"{name}: status {code}: {out[:400]}")
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(one, SMALL))
    ok(not wrong, f"{len(SMALL)} small programs give the status and the words that are expected" + "".join("\n" + w for w in wrong))


# ---------------------------------------------------------------- random programs

# name -> (condition on r, a number that fits)
TYPES = {"Percent": ("r >= 0 && r <= 100", 1), "NonZero": ("r != 0", 1), "Natural": ("r >= 0", 0), "Positive": ("r > 0", 1),
         "Small": ("r >= -5 && r <= 7", 0), "Int": ("true", 0)}
PARAMS = "p: Percent, q: Percent, n: NonZero, m: Natural, s: Small, x: Int, y: Int, xs: IntArray"
SMALL_TYPE = "//rattle:type -5 <= self && self <= 7\n@JvmInline value class Small(val v: Int)\n"


def atom(r, names):
    return r.choice([*names, *names, str(r.choice([0, 1, 2, 3, 5, 7, 8, 50, 100, -1, -5, 2147483647])), "xs.size"])


def expression(r, depth, names):
    if depth == 0 or r.random() < 0.25:
        return atom(r, names)
    a, b = expression(r, depth - 1, names), expression(r, depth - 1, names)
    k = r.random()
    if k < 0.40:
        return f"({a} {r.choice('+-')} {b})"
    if k < 0.45:
        return f"({a} {r.choice('/%')} {r.choice(['n.v', 'n.v', b])})"
    if k < 0.50:
        return f"xs[{r.choice(['0', 'xs.lastIndex', 'm.v % 8', 'p.v / 13', a])}]"
    if k < 0.55:
        return f"({a} * {r.choice([2, 3, -1])})"
    if k < 0.66:
        return f"({a} {r.choice('/%')} {r.choice([2, 3, 7, 101, -1])})"
    if k < 0.72:
        return f"{r.choice(['minOf', 'maxOf'])}({a}, {b})"
    if k < 0.76:
        return f"(if ({test(r, names)}) {a} else {b})"
    if k < 0.80:
        lo, hi = r.choice([(0, 100), (-5, 7), (1, 9), (0, 0), (9, 1)] if r.random() < 0.15 else [(0, 100), (-5, 7), (1, 9), (0, 50)])
        return f"({a}).coerceIn({lo}, {hi})"
    if k < 0.83:
        return f"({a}).{r.choice(['coerceAtLeast', 'coerceAtMost'])}({r.choice([0, 1, 7, 100])})"
    if k < 0.86:
        return f"kotlin.math.abs({a})"
    if k < 0.89:
        return f"({a} {r.choice(['and', 'or', 'xor', 'shl', 'shr', 'ushr'])} {r.choice(['1', '7', '31', 'm.v', b])})"
    if k < 0.92:
        return f"({a}).{r.choice(['toByte', 'toShort', 'toLong'])}().toInt()"
    if k < 0.95:
        return f"({a}).{r.choice(['mod', 'floorDiv', 'rem'])}({r.choice(['n.v', '3', '-7', b])})"
    return f"(xs.getOrNull({a}) ?: {b})"


def test(r, names, depth=1):
    k = r.random()
    if depth and k < 0.2:
        return f"{test(r, names, 0)} {r.choice(['&&', '||'])} {test(r, names, 0)}"
    if k < 0.3:
        return f"{r.choice(names)} {r.choice(['in', '!in'])} {r.choice(['0..100', '1..7', '0 until xs.size', 'xs.indices', '-5..7'])}"
    return f"{r.choice(names)} {r.choice(['<', '<=', '>', '>=', '==', '!='])} {r.choice([0, 0, 1, 7, 100, -1, -5, 'xs.size'])}"


def fitting(t, z):
    """The test that z fits type t."""
    return TYPES[t][0].replace("r ", f"{z} ")


def make(t, e):
    return e if t == "Int" else f"{t}({e})"


def function(r, i, earlier):
    t = r.choice(list(TYPES))
    names = ["p.v", "q.v", "n.v", "m.v", "s.v", "x", "y"]
    out = [f"fun f{i}({PARAMS}): {t} {{"]
    other = str(TYPES[t][1])
    k = r.random()
    z = expression(r, 2, names)
    local = names + ["z"]
    if k < 0.28:
        cond = fitting(t, "z") if t != "Int" else test(r, ["z"])
        if r.random() < 0.3:                                  # nearly the right test
            cond = cond.replace("<= 100", "<= 101").replace(">= 0", ">= -1").replace("!= 0", "!= 1").replace("<= 7", "< 9").replace("> 0", "> -1")
        out += [f"    val z = {z}", f"    if ({cond}) return {make(t, r.choice(['z', 'z', 'z', 'z', 'z + 1', 'z / 2', '-z']))}", f"    return {make(t, other)}"]
    elif k < 0.36:
        out += [f"    var z = {z}", f"    if ({test(r, local)}) z = {expression(r, 1, local)}", f"    if ({test(r, ['z'])}) return {make(t, other)}",
                f"    return {make(t, r.choice(['z', expression(r, 1, local)]))}"]
    elif k < 0.46:
        head = r.choice(["for (i in xs.indices)", "for (i in 0 until xs.size)", "for (i in 0..xs.lastIndex step 2)", "for (i in xs.size - 1 downTo 0)",
                         "for (i in 0..xs.size)", "for (i in 0..<xs.size)", "for (i in 1..3)", "for (i in xs.size downTo 0)"])
        out += [f"    var z = {r.choice(['0', '1', z])}", f"    {head} {{", f"        z {r.choice(['=', '+=', '='])} {r.choice(['xs[i]', 'i', 'z + 1', 'xs[i] % 101', 'xs[i / 2]', 'maxOf(z, xs[i])', 'xs[(i + 1) % xs.size]'])}", "    }",
                f"    return {make(t, r.choice(['z', 'z % 101', 'z.coerceIn(0, 100)', 'maxOf(z, 1)', 'xs.size']))}"]
    elif k < 0.54:
        out += [f"    var z = {r.choice(['0', 'm.v % 5', 'p.v'])}", "    var k = 0", f"    {r.choice(['while (k < 3)', 'while (k < xs.size)'])} {{",
                f"        {r.choice(['z += 1', 'z -= 1', 'z = xs[k]', 'z += p.v', 'if (z > 50) break'])}", "        k++", "    }", f"    return {make(t, r.choice(['z', 'k', 'z - k', 'k - 1']))}"]
    elif k < 0.62:
        kind = r.choice(["Percent", "NonZero", "Natural", "Positive"])
        out += [f"    val z = to{kind}({z}) ?: return {make(t, other)}", f"    return {make(t, r.choice(['z.v', 'z.v', 'z.v - 1', 'z.v + 1', '100 - z.v', '100 / z.v']))}"]
    elif k < 0.69:
        out += [f"    val z = {z}", "    return when {", f"        {test(r, local)} -> {make(t, other)}", f"        {fitting(t, 'z') if t != 'Int' else 'z > 0'} -> {make(t, 'z')}",
                f"        else -> {make(t, r.choice([str(other), str(other), 'z']))}", "    }"]
    elif k < 0.76 and earlier:
        j, jt = r.choice(earlier)
        args = [r.choice(["p", "q", make("Percent", expression(r, 1, names)), "Percent(x.coerceIn(0, 100))"]), "q",
                r.choice(["n", "n", make("NonZero", expression(r, 1, names))]), r.choice(["m", "Natural(xs.size)"]), "s",
                expression(r, 1, names), "y", r.choice(["xs", "xs", "intArrayOf(x, y)"])]
        got = f"f{j}({', '.join(args)})"
        out += [f"    val z = {got}{'' if jt == 'Int' else '.v'}", f"    return {make(t, r.choice(['z', str(other), 'z % 101']))}"]
    elif k < 0.84:
        size = r.choice(["p.v + 1", "m.v % 16", "xs.size", "x", "p.v", "maxOf(y, 1) % 9 + 1"])
        out += [f"    val size = {size}", f"    {'if (size < 0 || size > 1000) return ' + make(t, other) if r.random() < 0.8 else 'val spare = 0'}", "    val a = IntArray(size % 1001)",
                f"    {r.choice(['if (a.size > 0) a[0] = x', 'a[0] = x', 'if (a.size > x && x >= 0) a[x] = 1', 'if (x in a.indices) a[x] += y'])}",
                f"    return {make(t, r.choice(['a.size', 'a.size - 1', 'a.getOrNull(y) ?: 1', str(other)]))}"]
    elif k < 0.92:
        out += [f"    val z = {z}", f"    {r.choice(['require', 'check'])}({test(r, local)})" if r.random() < 0.4 else f"    if ({test(r, local)}) {r.choice(['throw IllegalStateException()', 'error(' + chr(34) + 'no' + chr(34) + ')', 'return ' + make(t, other)])}",
                f"    return {make(t, r.choice(['z', str(other)]))}"]
    else:
        out += [f"    return {make(t, r.choice([expression(r, 2, names), expression(r, 3, names), 'x.coerceIn(0, 100)', 'maxOf(x, 1)', 'p.v / 2', 's.v']))}"]
    return "\n".join(out + ["}"]), t


RUNNER = '''import rattle.num.*
import java.util.Random

val edges = intArrayOf(0, 1, -1, 2, -2, 3, 5, 7, 8, 12, 50, 99, 100, 101, 1000, 1001, 65536, Int.MAX_VALUE, Int.MIN_VALUE, Int.MAX_VALUE - 1, Int.MIN_VALUE + 1)

fun any(r: Random) = when (r.nextInt(4)) {
    0 -> edges[r.nextInt(edges.size)]
    1 -> r.nextInt()
    else -> r.nextInt(300) - 150
}

fun percent(r: Random) = Percent(if (r.nextInt(3) == 0) intArrayOf(0, 1, 99, 100)[r.nextInt(4)] else r.nextInt(101))

fun attempt(i: Int, f: (Percent, Percent, NonZero, Natural, Small, Int, Int, IntArray) -> Unit) {
    val r = Random(1)
    var bad = 0
    repeat(6000) {
        var n = any(r)
        if (n == 0) n = 3
        var m = any(r)
        if (m < 0) m = m and Int.MAX_VALUE
        val xs = IntArray(r.nextInt(10)) { any(r) }
        try {
            f(percent(r), percent(r), NonZero(n), Natural(m), Small(r.nextInt(13) - 5), any(r), any(r), xs)
        } catch (e: Throwable) {
            bad++
        }
    }
    println("$i $bad")
}
'''


def rand(tmp, count=400, seed=20261225):
    r, d = random.Random(seed), tmp / "random"
    d.mkdir()
    funcs, earlier = {}, []
    for i in range(count):
        funcs[i] = function(r, i, earlier[-30:])
        earlier.append((i, funcs[i][1]))
    head = "import rattle.num.*\n\n" + SMALL_TYPE
    text, at = head, {}
    for i, (body, _) in funcs.items():
        first = text.count("\n") + 1
        text += body + "\n"
        at.update({n: i for n in range(first, text.count("\n") + 1)})
    (d / "Gen.kt").write_text(text)
    code, out = types(d, "Gen.kt", NUM)
    said = {at[n] for n in reported(out, "Gen.kt") if n in at}
    ok(code == 1 and said and not reported(out, "Num.kt"), f"random: {len(said)} of {count} functions are reported {out[:600] if not said else ''}")
    rejected = set(said)                                      # and whoever calls a rejected one
    for i, (body, _) in funcs.items():
        if any(int(j) in rejected for j in re.findall(r"\bf(\d+)\(", body.split("\n", 1)[1])):
            rejected.add(i)
    # the same program with types that test what is made, as it runs
    checked = re.sub(r"(?s)//rattle:type ([^\n]*)\n@JvmInline\s+value class (\w+)\(val v: Int\)",
                     lambda m: f"@JvmInline\nvalue class {m[2]}(val v: Int) {{\n    init {{ require({kotlin_of(m[1])}) }}\n}}", NUM.read_text())
    assert checked.count("require(") == 9
    (d / "Num.kt").write_text(checked)
    (d / "Run.kt").write_text(text.replace(SMALL_TYPE, "@JvmInline value class Small(val v: Int) {\n    init { require(v >= -5 && v <= 7) }\n}\n"))
    calls = [f"    attempt({i}) {{ p, q, n, m, s, x, y, xs -> f{i}(p, q, n, m, s, x, y, xs) }}" for i in funcs]
    main = [f"fun part{k}() {{\n" + "\n".join(calls[k:k + 50]) + "\n}" for k in range(0, len(calls), 50)]
    (d / "Main.kt").write_text(RUNNER + "\n".join(main) + "\nfun main() {\n" + "".join(f"    part{k}()\n" for k in range(0, len(calls), 50)) + "}\n")
    java = run_java_home()
    env = {**os.environ, "JAVA_HOME": java}
    kotlinc = LIB.parent / "bin" / "kotlinc"
    code, out = run([kotlinc, "-J-Xmx2g", "-nowarn", "-d", "out", "Num.kt", "Run.kt", "Main.kt"], d, env)
    if code != 0:
        raise SystemExit("the random program does not compile:\n" + out[-3000:])
    code, out = run([Path(java) / "bin" / "java", "-Xss4m", "-cp", os.pathsep.join(["out", str(LIB / "kotlin-stdlib.jar")]), "MainKt"], d)
    ran = {int(a): int(b) for a, b in (line.split() for line in out.splitlines() if re.fullmatch(r"\d+ \d+", line))}
    ok(code == 0 and len(ran) == count, f"random: the compiled program ran all {len(ran)} functions, 6000 calls each {out[-600:] if len(ran) != count else ''}")
    wrong = [i for i in funcs if i not in rejected and ran.get(i)]
    ok(not wrong, "random: no accepted function threw or made a forbidden value" + "".join(f"\n({ran[i]} bad calls)\n" + funcs[i][0] for i in wrong[:4]))
    found = sum(1 for i in rejected if ran.get(i))
    accepted = count - len(rejected)
    ok(accepted >= count // 6 and found >= count // 6,
       f"random: {accepted} accepted; {found} of {len(rejected)} rejected do throw on some input, so the test can see it; {len(rejected) - found} were refused and never did")


def kotlin_of(cond):
    """A condition of Num.kt as a Kotlin test of v."""
    cond = cond.strip().replace("self", "v")
    return cond


def run_java_home():
    for p in (os.environ.get("RTCHECK_JAVA_HOME"), os.environ.get("JAVA_HOME")):
        if p:
            return p
    if os.path.exists("/usr/libexec/java_home"):
        return subprocess.run(["/usr/libexec/java_home", "-v", "21"], capture_output=True, text=True, check=True).stdout.strip()
    return str(Path(os.path.realpath(shutil.which("javac"))).parent.parent)


def main():
    if LIB is None:
        print("SKIPPED: no Kotlin compiler (set RTCHECK_KOTLIN_HOME)")
        return 0
    if not PYZ.exists():
        raise SystemExit(f"{PYZ} is missing: python3 cli/build.py makes it")
    with tempfile.TemporaryDirectory(prefix="rtcheck-kt-") as t:
        tmp = Path(os.path.realpath(t))
        code, out = types(KOTLIN, "num")                      # compile the reader once, before the parts start
        ok(code == 0, f"the ready types pass {out[:900]}")
        with ThreadPoolExecutor(2) as pool:
            for f in [pool.submit(files, tmp), pool.submit(rand, tmp)]:
                f.result()
    print(f"{len(bad)} failure(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

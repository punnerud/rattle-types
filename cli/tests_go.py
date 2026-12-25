"""Rattle types in Go, through the built tool:  python3 -I cli/tests_go.py [PYZ]

  build    languages/go: the ready types build; every line marked `want` in tests/holes is an error, and no other line;
           tests/fine builds; a //rattle: comment that nobody understands stops the build; plain Go builds all of it
  random   random functions over types with conditions: those that the check accepts are run on thousands of values, and none
           may give a value that its type forbids. The rejected ones are run too, to see that the test can find such a value
  merge    pairs of branches with a known answer, and the rule against its own definition on random tables

Needs Go (RTCHECK_GOROOT, or `go` on the path); without it the file says so and ends with status 0. The parts run side by side.
"""
import os
import random
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "cli")]
PYZ = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "scratch" / "cli" / "dist" / "rtcheck.pyz").resolve()
GOROOT = os.environ.get("RTCHECK_GOROOT")
GO = os.path.join(GOROOT, "bin", "go") if GOROOT else "go"
ENV = {**os.environ, "GOFLAGS": "", "GOTOOLCHAIN": "local", "GOPROXY": "off", "GOWORK": "off", "PYTHONDONTWRITEBYTECODE": "1"}
NUM = "github.com/punnerud/rattle-types/languages/go"
bad = []


def ok(cond, what):
    print(("ok    " if cond else "FAIL  ") + what, flush=True)
    if not cond:
        bad.append(what)


def run(cmd, cwd):
    p = subprocess.run([str(c) for c in cmd], cwd=cwd, env=ENV, capture_output=True, text=True, timeout=900)
    return p.returncode, p.stdout + p.stderr


def tool(cwd, *args):
    return run([sys.executable, "-I", PYZ, *args], cwd)


def lines(out, file):
    return {int(m[1]) for m in re.finditer(rf"(?m)^(?:\S*/)?{re.escape(file)}:(\d+):", out)}


# ---------------------------------------------------------------- build

def build(tmp):
    go = ROOT / "languages" / "go"
    code, out = tool(go, "go", "build", "./num", "./tests/fine")
    ok(code == 0, f"the ready types and ordinary code build {out[:600]}")
    code, out = tool(go, "go", "build", "-tags", "rattle_holes", "./tests/holes")
    want = {i for i, line in enumerate((go / "tests" / "holes" / "h.go").read_text().splitlines(), 1) if "// want" in line}
    got = lines(out, "h.go")
    ok(code != 0 and len(want) > 20 and got == want, f"{len(want)} ways to make a forbidden value: missed {sorted(want - got)}, false {sorted(got - want)}")
    code, out = tool(go, "go", "build", "-tags", "rattle_holes", "-gcflags=-e", "./tests/more")
    starts, want = [], set()
    text = (go / "tests" / "more" / "m.go").read_text().splitlines()
    for i, line in enumerate(text, 1):
        if line.startswith("func "):
            starts.append(i)
            if text[i - 2] == "// want":
                want.add(i)
    got = {max((s for s in starts if s <= n), default=0) for n in lines(out, "m.go")}
    ok(code != 0 and len(want) > 35 and got == want, f"{len(want)} functions that can panic or are not read: missed {sorted(want - got)}, false {sorted(got - want)}")
    code, out = tool(go, "go", "build", "-tags", "rattle_holes", "./tests/cover")
    want = {i for i, line in enumerate((go / "tests" / "cover" / "c.go").read_text().splitlines(), 1) if "// want" in line}
    got = lines(out, "c.go")
    ok(code != 0 and len(want) > 14 and got == want, f"{len(want)} ways out of a covered function: missed {sorted(want - got)}, false {sorted(got - want)}")
    code, out = run([GO, "build", "-tags", "rattle_holes", "./..."], go)
    ok(code == 0, f"plain Go builds the same code {out[:300]}")
    for name, text, word in (("typo", "//rattle:typ self > 0\ntype T int\n", "not understood"), ("words", "//rattle:type self is big\ntype T int\n\nvar X T = 1\n", "not understood"),
                             ("text", "//rattle:type self > 0\ntype T string\n\nvar X T\n", "no integer type"),
                             ("lone", "//rattle:safe\nfunc F(a, b int) int { return a / b }\n", "is marked //rattle:safe")):      # no type anywhere in the package
        d = tmp / name
        d.mkdir()
        (d / "go.mod").write_text("module example.com/x\n\ngo 1.24\n")
        (d / "x.go").write_text("package x\n\n" + text)
        code, out = tool(d, "go", "build", "./...")
        ok(code != 0 and word in out, f"{name}: {'a function marked safe is covered with no type near it' if name == 'lone' else 'a comment that cannot be meant stops the build'} {'' if word in out else out[:300]}")


    d = tmp / "path"                                           # a package whose path ends in .go, as github.com/nats-io/nats.go
    (d / "nats.go").mkdir(parents=True)
    (d / "go.mod").write_text("module example.com/x\n\ngo 1.24\n")
    (d / "nats.go" / "n.go").write_text("package nats\n\n//rattle:safe\nfunc F(a int) int { return a + 1 }\n")
    (d / "x.go").write_text('package x\n\nimport nats "example.com/x/nats.go"\n\nvar X = nats.F(1)\n')
    code, out = tool(d, "go", "build", "./...")
    ok(code == 0, f"a package path that ends in .go is no file {out[:300]}")


# ---------------------------------------------------------------- random programs

TYPES = {"num.Percent": "r >= 0 && r <= 100", "num.NonZero": "r != 0", "num.Natural": "r >= 0", "Small": "r >= -5 && r <= 7"}


def expression(r, depth):
    if depth == 0 or r.random() < 0.25:
        return r.choice(["int(p)", "int(q)", "int(n)", "int(m)", "int(s)", "x", "y", str(r.choice([0, 1, 2, 3, 5, 7, 50, 100, -1, -5]))])
    a, b = expression(r, depth - 1), expression(r, depth - 1)
    k = r.random()
    if k < 0.55:
        return f"({a} {r.choice('+-')} {b})"
    if k < 0.58:
        return f"({a} {r.choice('/%')} {r.choice(['int(n)', 'int(n)', b])})"
    if k < 0.61:
        return f"xs[{r.choice(['0', 'len(xs)-1', 'int(m)%8', 'int(p)%8', 'int(p)/13', a])}]"
    if k < 0.65:
        return f"({a} * {r.choice([2, 3, -1])})"
    if k < 0.85:
        return f"({a} {r.choice('/%')} {r.choice([2, 3, 7, 101])})"
    return f"{r.choice(['min', 'max'])}({a}, {b})"


def function(r, i):
    t = r.choice(list(TYPES))
    first = {"num.Percent": 1, "num.NonZero": 1, "num.Natural": 0, "Small": 0}[t]
    out = [f"func f{i}(p, q num.Percent, n num.NonZero, m num.Natural, s Small, x, y int, xs []int) {t} {{", f"\tz := {expression(r, 2)}"]
    k = r.random()
    if k < 0.5:
        test = TYPES[t].replace("r ", "z ")
        if r.random() < 0.3:                                  # nearly the right test
            test = test.replace("<= 100", "<= 101").replace(">= 0", ">= -1").replace("!= 0", "!= 1").replace("<= 7", "< 9")
        if r.random() < 0.4:
            out[1] = f"\tz := {r.choice(['x', 'y'])}\n\tif len(xs) > {r.choice([0, 1, 3])} {{\n\t\tz = xs[{r.choice([0, 1, 1, 3])}]\n\t}}"
        out += [f"\tif {test} {{", f"\t\treturn {t}({r.choice(['z', 'z', 'z', 'z + 1', 'z / 2'])})", "\t}", f"\treturn {first}"]
    elif k < 0.7:
        out += ["\tfor i := 0; i < 3; i++ {", f"\t\tz = {expression(r, 1)}", "\t}", f"\treturn {t}({expression(r, 1)} + z%2)"]
    elif k < 0.85 and t in ("num.Percent", "Small"):
        v = {"num.Percent": "p", "Small": "s"}[t]
        out += ["\t_ = z", f"\tif {v} {r.choice(['<', '<=', '>', '!='])} {r.choice([0, 5, 6, 99, 100]) % (101 if v == 'p' else 7)} {{", f"\t\t{v}{r.choice(['++', '--', ' += 1', ' /= 2', ' -= 2'])}", "\t}", f"\treturn {v}"]
    else:
        out += [f"\treturn {t}({expression(r, 2)} + z - z)"]
    return out + ["}"], t


HEAD = f"package main\n\nimport \"{NUM}/num\"\n\n//rattle:type -5 <= self && self <= 7\ntype Small int\n\n"


def run_all(d, funcs):
    """How many calls of each function gave a forbidden value."""
    calls = "".join(f"\ttry({i}, func(p, q num.Percent, n num.NonZero, m num.Natural, s Small, x, y int, xs []int) bool {{ r := f{i}(p, q, n, m, s, x, y, xs); return {TYPES[t]} }})\n" for i, (_, t) in funcs.items())
    (d / "main.go").write_text(HEAD.replace("import \"", "import (\n\t\"fmt\"\n\t\"math/rand\"\n\t\"") .replace("/num\"\n", "/num\"\n)\n", 1)
                               + "\n".join("\n".join(b) for b, _ in funcs.values()) + '''
var edges = []int{0, 1, -1, 2, -2, 5, 7, 50, 99, 100, 101, 9223372036854775807, -9223372036854775808, 9223372036854775806}

func any(r *rand.Rand) int {
	if r.Intn(2) == 0 {
		return edges[r.Intn(len(edges))]
	}
	return r.Intn(300) - 150
}

func one(f func() bool) (fine bool) {
	defer func() {
		if recover() != nil {
			fine = false
		}
	}()
	return f()
}

func try(i int, f func(p, q num.Percent, n num.NonZero, m num.Natural, s Small, x, y int, xs []int) bool) {
	r, bad := rand.New(rand.NewSource(1)), 0
	for k := 0; k < 20000; k++ {
		n, m := any(r), any(r)
		if n == 0 {
			n = 3
		}
		if m < 0 {
			m = 4
		}
		p, q, s, x, y, xs := r.Intn(101), r.Intn(101), r.Intn(13)-5, any(r), any(r), make([]int, r.Intn(10))
		for j := range xs {
			xs[j] = any(r)
		}
		if !one(func() bool { return f(num.Percent(p), num.Percent(q), num.NonZero(n), num.Natural(m), Small(s), x, y, xs) }) {
			bad++
		}
	}
	fmt.Println(i, bad)
}

func main() {
''' + calls + "}\n")
    code, out = run([GO, "run", "."], d)
    if code != 0:
        raise SystemExit("the random program does not run:\n" + out[-2000:])
    return {int(a): int(b) for a, b in (line.split() for line in out.splitlines())}


def rand(tmp, count=300, seed=20261225):
    r, d = random.Random(seed), tmp / "random"
    funcs = {i: function(r, i) for i in range(count)}
    for name in ("check", "run"):
        (d / name).mkdir(parents=True)
        (d / name / "go.mod").write_text(f"module example.com/random\n\ngo 1.24\n\nrequire {NUM} v0.0.0\n\nreplace {NUM} => {ROOT}/languages/go\n")
    text, at = HEAD, {}
    for i, (body, _) in funcs.items():
        first = text.count("\n") + 1
        text += "\n".join(body) + "\n"
        at.update({n: i for n in range(first, text.count("\n") + 1)})
    (d / "check" / "main.go").write_text(text + "\nfunc main() {}\n")
    code, out = tool(d / "check", "go", "build", "-gcflags=-e", "-o", os.devnull, ".")
    rejected = {at[n] for n in lines(out, "main.go") if n in at}
    ok(code != 0 and rejected and "internal error" not in out, f"random: {count - len(rejected)} of {count} functions are accepted {out[:300] if not rejected else ''}")
    ran = run_all(d / "run", funcs)
    wrong = [i for i in funcs if i not in rejected and ran[i]]
    ok(not wrong, "random: no accepted function gave a forbidden value or ended in a panic" + "".join("\n" + "\n".join(funcs[i][0]) for i in wrong[:3]))
    found = sum(1 for i in rejected if ran[i])
    ok(count - len(rejected) >= count // 6 and found >= count // 6, f"random: {found} of {len(rejected)} rejected functions do give one, so the test can see it; {len(rejected) - found} were refused and never did")


# ---------------------------------------------------------------- merge

FILES = {"go.mod": "module example.com/shop\n\ngo 1.24\n", "num/num.go": """package num

//rattle:type self != 0
type NonZero int

const Full = 100

//rattle:type 0 <= self && self <= Full
type Percent int
""", "shop/a.go": """package shop

import "example.com/shop/num"

const Limit = 10

func Share(total int, n num.NonZero) int {
	return total / int(n)
}

func Cut(p num.Percent) num.Percent {
	return p / 2
}

func Plain(x int) int {
	return x + 1
}
"""}
IMPORT = 'package shop\n\nimport "example.com/shop/num"\n\n'
CHANGES = {
    "narrow": ("num/num.go", "Full = 100", "Full = 50"), "weaken": ("num/num.go", "self != 0", "self >= 0"),
    "arg": ("shop/a.go", "total int, n", "total, extra int, n"), "body": ("shop/a.go", "return total /", "return (total + 1) /"),
    "limit": ("shop/a.go", "Limit = 10", "Limit = 20"), "quarter": ("shop/a.go", "p / 2", "p / 4"), "third": ("shop/a.go", "p / 2", "p / 3"),
    "layout": ("shop/a.go", "func Plain", "// Plain adds one.\nfunc Plain"),
    "uses80": ("shop/c.go", None, IMPORT + "func High() num.Percent { return 80 }\n"),
    "divides": ("shop/c.go", None, IMPORT + "func Each(t int, n num.NonZero) int { return t / int(n) }\n"),
    "calls": ("shop/c.go", None, "package shop\n\nfunc Ten() int { return Share(10, 5) }\n"),
    "stops": ("shop/a.go", "return x + 1", "return 100 / x"),
    "covers": ("shop/c.go", None, IMPORT + "func Over(n num.NonZero) int { return Plain(int(n)) }\n"),
    "reads": ("shop/c.go", None, "package shop\n\nfunc Top(x int) bool { return x > Limit }\n"),
}
# (one change, the other, conflicts?, a word of the report)
PAIRS = (("stops", "covers", True, "the divisor may be 0"), ("body", "covers", False, "no conflict"),
         ("narrow", "uses80", True, "this value breaks its type"), ("weaken", "divides", True, "was shown on b, and is not in the merge"),
         ("arg", "calls", True, "BREAKS the build"), ("quarter", "third", True, "both changed"), ("body", "calls", False, "no conflict"),
         ("limit", "reads", False, "no type says what it needs"), ("quarter", "body", False, "no conflict"), ("narrow", "quarter", False, "its types hold"),
         ("layout", "uses80", False, "new to both and checked again: 0"), ("uses80", "narrow", True, "this value breaks its type"))


def merge(tmp):
    d = tmp / "repo"
    git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=d, check=True, capture_output=True)

    def put(files):
        for p, text in files.items():
            (d / p).parent.mkdir(parents=True, exist_ok=True)
            (d / p).write_text(text)
        git("add", ".")
        git("commit", "-qm", "x")
    d.mkdir()
    git("init", "-q", "-b", "main", ".")
    put(FILES)
    for name, (path, old, new) in CHANGES.items():
        git("checkout", "-q", "-b", name, "main")
        assert old is None or FILES[path].count(old) == 1, name
        put({path: new if old is None else FILES[path].replace(old, new)})
    git("checkout", "-q", "main")

    def one(pair):
        a, b, conflict, word = pair
        return pair, tool(d, "merge-check", "main", a, b, "--fail-on", "conflict")
    with ThreadPoolExecutor(3) as pool:
        for (a, b, conflict, word), (code, out) in pool.map(one, PAIRS):
            ok(code == int(conflict) and word in out, f"merge: {a} and {b}: {'a conflict' if conflict else 'no conflict'}" + ("" if word in out and code == int(conflict) else f"\nstatus {code}\n{out[-900:]}"))


def rule():
    """gomerge.verdicts against the sentence that it stands for, on random small tables."""
    from app import gomerge
    r, seen, some = random.Random(3), set(), []
    for _ in range(20000):
        n = r.randint(1, 4)
        t = {k: [r.randint(0, 2) for _ in range(n)] for k in ("own_a", "own_b", "own_m", "face_a", "face_b", "face_m")}
        for s in "ab":
            e = [(r.randrange(n), r.randrange(n)) for _ in range(r.randint(0, 4))]
            t[f"{s}_reader"], t[f"{s}_read"] = [x for x, _ in e], [y for _, y in e]
        holds = lambda s, i: t["own_m"][i] == t[f"own_{s}"][i] and all(t["face_m"][y] == t[f"face_{s}"][y] for x, y in zip(t[f"{s}_reader"], t[f"{s}_read"]) if x == i)
        want = [1 if t["own_m"][i] == 0 else 2 if holds("a", i) else 3 if holds("b", i) else 0 for i in range(n)]
        if gomerge.verdicts(t) != want:
            return ok(False, f"rule: {t} gives {gomerge.verdicts(t)}, and should give {want}")
        seen.update(want)
        if len(some) < 400:
            some.append((t, want))
    ok(seen == {0, 1, 2, 3}, "rule: 20000 random tables as the definition says, all four answers seen")
    kernel(gomerge, some)


def kernel(gomerge, some):
    """The rule's program in Rattle (mergekernel/) decides if it is given; one that fails or says something else is an error."""
    before = os.environ.pop(gomerge.KERNEL, None)
    try:
        ok(gomerge.decide(some[0][0]) == (some[0][1], "the Python form of the rule"), "kernel: none is needed")
        if before:
            os.environ[gomerge.KERNEL] = before
            wrong = [t for t, want in some if gomerge.decide(t) != (want, "the Rattle kernel, and the Python form agrees")]
            empty = {k: [] for k in some[0][0]}
            ok(not wrong and gomerge.decide(empty)[0] == [], f"kernel: {before} gives the same answers on {len(some)} random tables and on an empty one {wrong[:1]}")
        else:
            print(f"SKIPPED: the Rattle kernel ({gomerge.KERNEL} is not set)")
        with tempfile.TemporaryDirectory(prefix="rtcheck-kernel-") as d:
            fakes = {"is missing": None}
            if os.name == "posix":
                fakes |= {"says something else": "echo 9; echo settled", "says nothing": "true", "fails": "echo no >&2; exit 2"}
            for name, body in fakes.items():
                p = Path(d) / name.replace(" ", "-")
                if body:
                    p.write_text(f"#!/bin/sh\ncat > /dev/null\n{body}\n")
                    p.chmod(0o755)
                os.environ[gomerge.KERNEL] = str(p)
                try:
                    got = gomerge.decide(some[0][0])
                except gomerge.KernelFailed:
                    got = None
                ok(got is None, f"kernel: one that {name} is an error, not replaced in silence")
    finally:
        os.environ.pop(gomerge.KERNEL, None)
        if before:
            os.environ[gomerge.KERNEL] = before


def main():
    try:
        subprocess.run([GO, "version"], check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        print("SKIPPED: no Go toolchain (set RTCHECK_GOROOT)")
        return 0
    if not PYZ.exists():
        raise SystemExit(f"{PYZ} is missing: python3 cli/build.py makes it")
    with tempfile.TemporaryDirectory(prefix="rtcheck-go-") as t:
        tmp = Path(os.path.realpath(t))
        code, out = tool(ROOT / "languages" / "go", "go", "setup")              # compile the reader once, before the parts start
        ok(code == 0 and "toolexec" in out, f"go setup {'' if code == 0 else out[:500]}")
        with ThreadPoolExecutor(4) as pool:
            for f in [pool.submit(build, tmp), pool.submit(rand, tmp), pool.submit(merge, tmp), pool.submit(rule)]:
                f.result()
    print(f"{len(bad)} failure(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

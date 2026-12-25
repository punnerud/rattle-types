"""Rattle types in Python (cli/app/pytypes.py, pyport/strict.py), from the outside: the built tool on real files.

    python3 -I cli/tests_python_types.py [rtcheck.pyz] [--seed N]        about half a minute

  - lang/python/tests/holes.py: every line marked `want` must be an error, and no other line may be;
  - fine.py and the ready types: no error, and Python itself can load and run them;
  - random functions, each of which is then RUN by Python on many arguments: no accepted one may raise or give a value that its
    type forbids. Many rejected ones must do so, or the test could not see it.
"""
import multiprocessing
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARGS = [a for a in sys.argv[1:] if not a.startswith("--") and not a.isdigit()]
PYZ = Path(ARGS[0]).resolve() if ARGS else ROOT / "scratch" / "cli" / "dist" / "rtcheck.pyz"
SEED = int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else 1
HERE = ROOT.parent / "lang" / "python"
bad = []


def ok(good, what):
    print(f"{'ok   ' if good else 'FAIL '} {what}", flush=True)
    if not good:
        bad.append(what)


def types(*paths):
    p = subprocess.run([sys.executable, "-I", str(PYZ), "types", *map(str, paths)], capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def lines(out, file):
    return {int(m[1]) for m in re.finditer(rf"(?m)^(?!trusted, )(?:.*[/\\])?{re.escape(file)}:(\d+):", out)}


HEAD = '''from typing import Annotated, Optional

NonZero = Annotated[int, "self != 0"]
Percent = Annotated[int, "0 <= self <= 100"]
Natural = Annotated[int, "self >= 0"]
Small = Annotated[int, "-5 <= self <= 7"]


def helper(x: int, n: NonZero) -> int:
    return x // n


def cut(xs: list[int]) -> None:
    if len(xs) > 2:
        xs.clear()


def tested(x: int) -> Optional[NonZero]:
    return x if x != 0 else None

'''
SIG = "p: Percent, n: NonZero, m: Natural, s: Small, x: int, y: int, xs: list[int], d: dict[int, int], w: str"
HOLDS = {"Percent": lambda v: 0 <= v <= 100, "NonZero": lambda v: v != 0, "Natural": lambda v: v >= 0, "Small": lambda v: -5 <= v <= 7, "int": lambda v: True}


def expr(r, depth, names):
    if depth == 0 or r.random() < 0.2:
        return r.choice([*names, str(r.choice([0, 1, 2, 3, 7, 100, -1]))])
    a, b = expr(r, depth - 1, names), expr(r, depth - 1, names)
    k = r.random()
    if k < 0.30:
        return f"({a} {r.choice('+-*')} {b})"
    if k < 0.45:
        return f"({a} {r.choice(['//', '%'])} {r.choice(['n', 'n', '3', b])})"
    if k < 0.57:
        return f"xs[{r.choice(['0', '-1', 'len(xs) - 1', 'm % 4', 'p % 3', a])}]"
    if k < 0.63:
        return f"d.get({a}, {b})"
    if k < 0.66:
        return f"d[{a}]"
    if k < 0.74:
        return f"{r.choice(['min', 'max'])}({a}, {b})"
    if k < 0.79:
        return f"abs({a})"
    if k < 0.84:
        return f"({a} if {cond(r, names)} else {b})"
    if k < 0.89:
        return f"helper({a}, {r.choice(['n', '1', b])})"
    if k < 0.92:
        return f"({a} {r.choice(['<<', '>>'])} {r.choice(['2', 'p % 5', b if b.isdigit() else 's'])})"
    if k < 0.96:
        return f"sum({r.choice(['v', 'v // n', 'n // v', 'v * 2'])} for v in xs)"
    return f"len({r.choice(['xs', 'w', 'd', 'w.strip()', 'xs[1:]', 'w.split()'])})"


def cond(r, names):
    a, b = r.choice(names), r.choice([*names, "0", "1", "5", "100", "len(xs)"])
    return r.choice([f"{a} {r.choice(['<', '<=', '>', '>=', '==', '!='])} {b}", f"0 <= {a} < len(xs)", "xs", "len(xs) > 1", f"{a} in d", f"{a} != 0 and {b} > 0",
                     f"not {a} == {b}", "len(xs) == len(w)", f"{a} > 0 or {b} != 0"])


def block(r, depth, names, pad):
    out = []
    for _ in range(r.randint(1, 3)):
        k = r.random()
        if k < 0.30:
            z = f"z{r.randint(0, 2)}"
            out.append(f"{pad}{z} = {expr(r, 2, names)}")
            names = [*names, z]
        elif k < 0.50 and depth:
            out.append(f"{pad}if {cond(r, names)}:")
            out += block(r, depth - 1, names, pad + "    ")
            if r.random() < 0.4:
                out += [f"{pad}else:", *block(r, depth - 1, names, pad + "    ")]
        elif k < 0.60 and depth:
            i = f"i{depth}"
            out.append(f"{pad}for {i} in {r.choice(['range(len(xs))', 'range(m % 6)', 'range(1, 4)', 'xs', 'range(len(xs) + 1)', 'd'])}:")
            out += block(r, depth - 1, [*names, i], pad + "    ")
        elif k < 0.66:
            out.append(f"{pad}{r.choice(['cut(xs)', 'xs.append(' + r.choice(names) + ')', 'xs.clear()', 'xs.reverse()', 'xs.sort()'])}")
        elif k < 0.74:
            out.append(f"{pad}xs[{r.choice(['0', 'len(xs) - 1', r.choice(names)])}] {r.choice(['=', '+=', '//='])} {expr(r, 1, names)}")
        elif k < 0.79:
            out.append(f"{pad}d[{r.choice(names)}] = {r.choice(names)}")
        elif k < 0.84:
            out.append(f"{pad}{r.choice(['x', 'y', 'm', 's'])} {r.choice(['=', '+=', '-='])} {expr(r, 1, names)}")
        elif k < 0.89:
            out += [f"{pad}if {cond(r, names)}:", f"{pad}    raise ValueError()"]
        elif k < 0.93:
            out += [f"{pad}q = tested({r.choice(names)})", f"{pad}if q is {r.choice(['not ', 'not ', ''])}None:", f"{pad}    x = {r.choice(['y', 'x', '100'])} // q"]
        else:
            out.append(f"{pad}assert {cond(r, names)}")
    return out


class Endless(BaseException):
    pass


def calls(f, args, steps=3000):
    """f(*args), stopped after so many lines, or when a number is huge: a loop without end is not covered, and it must
    neither hang the test nor fill the memory (`for v in xs: xs.append(v)` does, `x = x * x` too)."""
    left = steps

    def step(frame, event, arg):
        nonlocal left
        left -= 1
        if left < 0 or any(type(v) is int and v.bit_length() > 100_000 for v in frame.f_locals.values()):
            raise Endless
        return step

    sys.settrace(step)
    try:
        return f(*args)
    finally:
        sys.settrace(None)


def outcome(f, want, r, runs):
    """None, or how one of the runs broke the promise."""
    until = time.monotonic() + 1.5
    any_ = lambda: r.choice([0, 0, 1, -1, 2, 3, 5, -5, 7, 100, 101, -100, 10**20, r.randint(-9, 9)])
    for _ in range(runs):
        xs = [any_() for _ in range(r.choice([0, 0, 1, 2, 3, 5]))]
        args = r.choice([0, 100, r.randint(0, 100)]), any_() or 1, abs(any_()), r.randint(-5, 7), any_(), any_(), xs, {any_(): any_() for _ in range(r.randint(0, 3))}, r.choice(["", "a", " a b ", "xyz"])
        given = repr(args)
        if time.monotonic() > until:
            break
        try:
            v = calls(f, args)
        except (MemoryError, OverflowError, Endless):
            continue                                           # not covered, and said so
        except Exception as e:                                 # noqa: BLE001 - any other exception is what must not be
            return f"{type(e).__name__}: {e} on {given}"
        if type(v) is not int or not HOLDS[want](v):
            return f"gave {v!r} on {given}"
    return None


def with_parent():
    """A worker ends when the test does, also when the test is killed."""
    parent = multiprocessing.parent_process()
    threading.Thread(target=lambda: (parent.join(), os._exit(1)), daemon=True).start()


def part(seed):
    """Some random functions of one seed: (how many, accepted, broken promises, rejected that fail, rejected)."""
    r, found = random.Random(seed), []
    text, spans, line = HEAD, [], HEAD.count("\n") + 1
    for i in range(90):
        want = r.choice(["Percent", "NonZero", "Natural", "Small", "int", "int", "int"])
        body = [f"def f{i}({SIG}) -> {want}:", *block(r, 2, ["p", "n", "m", "s", "x", "y"], "    ")]
        last = expr(r, 1, ["p", "n", "m", "s", "x", "y"])
        if want != "int" and r.random() < 0.6:
            low = {"Percent": f"0 <= t <= {r.choice([100, 100, 101])}", "NonZero": "t != 0", "Natural": f"t >= {r.choice([0, 0, -1])}", "Small": "-5 <= t and t <= 7"}[want]
            body += [f"    t = {last}", f"    if {low}:", "        return t", f"    return {r.choice(['1', '1', '0', 't'])}"]
        else:
            body.append(f"    return {last}")
        text += "\n".join(body) + "\n\n"
        spans.append((line, line + len(body), want))
        line += len(body) + 1
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "gen.py"
        p.write_text(text)
        code, out = types(p)
    got = lines(out, "gen.py")
    if "internal error" in out or code != bool(got):           # exit 1 and no line that this test finds: it would take all for accepted
        return seed, 0, [out[-500:]], 0, 0
    space = {}
    exec(compile(text, "gen.py", "exec"), space)               # noqa: S102 - our own random arithmetic
    accepted, broken, fails = 0, [], 0
    for i, (a, b, want) in enumerate(spans):
        good = not any(a <= n < b for n in got)
        how = outcome(space[f"f{i}"], want, r, 2000 if good else 200)
        accepted += good
        if good and how:
            broken.append(f"seed {seed}: f{i} {how}\n" + "\n".join(text.splitlines()[a - 1:b - 1]))
        fails += not good and how is not None
    return seed, accepted, broken, fails, len(spans) - accepted


def weak_part(seed):
    """Weak functions that are run: (lines that raised, those of them that had neither an error nor a warning)."""
    r = random.Random(seed)
    text, names = HEAD + "def note(x):\n    pass\n\n", ["p", "n", "m", "s", "x", "y"]
    for i in range(90):
        text += "\n".join(["# rattle:weak", f"def f{i}({SIG}) -> int:", *(["    note(x)"] if i % 3 else []), *block(r, 2, names, "    "), f"    return {expr(r, 1, names)}"]) + "\n\n"
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "gen.py"
        p.write_text(text)
        out = types(p)[1]
    if "internal error" in out:
        return 0, [out[-500:]]
    said, raised, space = lines(out, "gen.py"), {}, {}
    exec(compile(text, "gen.py", "exec"), space)               # noqa: S102 - our own random arithmetic
    any_ = lambda: r.choice([0, 0, 1, -1, 2, 3, 5, -5, 7, 100, 10**20, r.randint(-9, 9)])
    for i in range(90):
        until = time.monotonic() + 0.3
        while time.monotonic() < until:
            args = r.randint(0, 100), any_() or 1, abs(any_()), r.randint(-5, 7), any_(), any_(), [any_() for _ in range(r.choice([0, 1, 2, 4]))], {any_(): any_() for _ in range(r.randint(0, 3))}, r.choice(["", "a", " a b "])
            try:
                calls(space[f"f{i}"], args)
            except (MemoryError, OverflowError, Endless, TypeError):      # a wrong type is mypy's work, and the README says so
                continue
            except Exception as e:                             # noqa: BLE001 - every other one must have been announced
                at = next(x.tb_lineno for x in tracebacks(e) if x.tb_frame.f_code.co_name == f"f{i}")
                raised.setdefault(at, f"seed {seed}, line {at}: {type(e).__name__}: {e}: {text.splitlines()[at - 1].strip()}")
    return len(raised), [v for k, v in raised.items() if k not in said]


CRASH = """
import json, sys, tempfile, traceback
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from ferry import desk, fares
from bakery import orders, recipes
db = desk.open_shop()
d = tempfile.mkdtemp()
Path(d, "a.json").write_text('{"what": "buns", "portions": 24, "ready": 7}')
Path(d, "b.json").write_text("{")
o = orders.load(d)
q = json.dumps({"crossing": 1, "off": 25})
assert desk.quote(db, q, 2)["each"] == 9000 and desk.quote_right(db, q, 2)["each"] == 9000 and desk.quote_right(db, q, 0) == {"status": 400}
assert desk.board(db, 1) == "25 % full" and desk.Desk(db).best_offer([900, 700]) == "7 kr" and desk.Desk(db).best_offer([]) == "none"
assert orders.shopping_right(o[0]) == {"flour": 1000, "milk": 600, "butter": 150} and orders.shopping_right({"what": "loaf", "portions": 1}) is None
assert orders.oven(o, 12, 2) == 1 and orders.oven_right(o, 0, 0) is None and orders.alarm(o[0]) == 3 and orders.average(o) == 24 and recipes.plan([80, 90], 20) == 5
for f in (lambda: desk.quote(db, q, 0), lambda: desk.timetable(db), lambda: desk.Desk(db).share_tip(5, 0), lambda: desk.Desk(db).next(),
          lambda: desk.quote(db, "{", 1), lambda: desk.quote(db, "{}", 1), lambda: desk.board(db, 9), lambda: orders.shopping({"what": "loaf", "portions": 1}), lambda: orders.shopping({}),
          lambda: orders.oven(o, 12, 0), lambda: orders.oven(o, 0, 1), lambda: orders.alarm({"ready": "x"}), lambda: orders.average([]), lambda: recipes.middle([])):
    try:
        f()
    except Exception as e:
        for x in traceback.extract_tb(e.__traceback__):
            if "examples" in x.filename:
                print("CRASH", Path(x.filename).name, x.lineno)
    else:
        raise SystemExit("one call did not crash")
"""


def examples():
    """The two made-up applications: the mistakes that were put in, and what happens when they run."""
    folder = HERE / "examples"
    code, out = types(folder)
    calm = "\n".join(x for x in out.splitlines() if ": warning: " not in x)
    want = {(p.name, i) for p in folder.glob("*/*.py") for i, x in enumerate(p.read_text().splitlines(), 1) if x.endswith("# want")}
    got = {(p.name, i) for p in folder.glob("*/*.py") for i in lines(calm, p.name)}
    ok(code == 1 and len(want) == 8 and got == want, f"examples: {len(want)} mistakes, missed {sorted(want - got)}, false {sorted(got - want)}")
    p = subprocess.run([sys.executable, "-I", "-c", CRASH, str(folder)], capture_output=True, text=True)
    crashed = {(x.split()[1], int(x.split()[2])) for x in p.stdout.splitlines() if x.startswith("CRASH")}
    said = {(p.name, i) for p in folder.glob("*/*.py") for i in lines(out, p.name)}
    # `alarm` and `board` give a wrong number a type and do not crash; a mistake inside a covered function is reported where the value is given to it
    inner = {(n, i) for n, i in crashed if n in ("fares.py", "recipes.py")}
    ok(p.returncode == 0 and len(crashed) > 12 and crashed - inner <= said and len(want - crashed) == 2,
       f"examples run: {len(crashed)} lines crash, not announced {sorted(crashed - inner - said)}, planted and calm {sorted(want - crashed)} {p.stderr[-300:]}")


def tracebacks(e):
    t = e.__traceback__
    while t:
        yield t
        t = t.tb_next


def main():
    if not PYZ.exists():
        raise SystemExit(f"{PYZ} is missing: python3 cli/build.py makes it")
    code, out = types(HERE / "tests" / "holes.py")
    want = {i for i, x in enumerate((HERE / "tests" / "holes.py").read_text().splitlines(), 1) if x.endswith("# want")}
    got = lines(out, "holes.py")
    ok(code == 1 and len(want) > 95 and got == want, f"{len(want)} ways out: missed {sorted(want - got)}, false {sorted(got - want)}")
    text = (HERE / "tests" / "unknown.py").read_text().splitlines()
    starts = [i for i, x in enumerate(text, 1) if x.startswith("def ")]
    of = lambda n: max((s for s in starts if s <= n), default=0)
    code, out = types(HERE / "tests" / "unknown.py")
    want, got = {of(i) for i, x in enumerate(text, 1) if x.endswith("# want")}, set(map(of, lines(out, "unknown.py")))
    ok(code == 1 and len(want) > 30 and got == want, f"{len(want)} ways to misuse a value of unknown type: missed {sorted(want - got)}, false {sorted(got - want)}")
    code, out = types(HERE / "tests" / "fine.py", HERE / "tests" / "other.py", HERE / "rattle_num.py")
    ok(code == 0, f"ordinary code and the ready types {'' if code == 0 else out[:600]}")
    text = (HERE / "tests" / "weak.py").read_text().splitlines()
    code, out = types(HERE / "tests" / "weak.py")
    warned = "\n".join(x for x in out.splitlines() if ": warning: " in x)
    for mark, got in ("want", lines("\n".join(x for x in out.splitlines() if ": warning: " not in x), "weak.py")), ("warn", lines(warned, "weak.py")):
        want = {i for i, x in enumerate(text, 1) if re.search(rf"# (\w+ )?{mark}( \w+)?$", x)}
        ok(code == 1 and len(want) > 7 and got == want, f"weak cover, {mark}: {len(want)} places, missed {sorted(want - got)}, false {sorted(got - want)}")
    examples()
    p = subprocess.run([sys.executable, "-c", "import sys; sys.path[:0] = sys.argv[1:]; import python.tests.other as o; sys.modules['other'] = o; import python.tests.fine as f; "
                        "assert f.rating(3, 4) == 75 and f.words(' A bc ', 1) == 'a, b (2 of 1)' and f.count(['a', 'a', 'b'], 1) == {'a': 4}", str(HERE.parent)], capture_output=True, text=True)
    ok(p.returncode == 0, f"Python runs that code {p.stderr[-300:]}")
    with ProcessPoolExecutor(3, initializer=with_parent) as pool:
        weak = pool.map(weak_part, range(SEED * 100, SEED * 100 + 3))
        got = list(pool.map(part, range(SEED * 100, SEED * 100 + 4)))
        weak = list(weak)
    silent = [x for g in weak for x in g[1]]
    ok(not silent and sum(g[0] for g in weak) > 60, f"random, weak: {sum(g[0] for g in weak)} lines raised, and each had an error or a warning" + "".join("\n" + x for x in silent[:6]))
    accepted, broken, fails, rejected = sum(g[1] for g in got), [b for g in got for b in g[2]], sum(g[3] for g in got), sum(g[4] for g in got)
    ok(not broken, "random: no accepted function raised or gave a forbidden value" + "".join("\n" + b for b in broken[:4]))
    ok(accepted > 20, f"random: {accepted} of {accepted + rejected} functions are accepted")
    ok(fails > rejected / 2, f"random: {fails} of {rejected} rejected functions do fail, so the test can see it")
    print(f"{len(bad)} failure(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

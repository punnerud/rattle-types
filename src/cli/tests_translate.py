"""rattle-types translate, against each language's own compiler: what is written must give the same answers as what it was written from.

Random functions in four languages are translated into all the others and back again. A translation that is refused is fine; one that
is written and answers differently is not. A language whose tool is not found is said to be NOT RUN (LANG_TOOLS, as for real.py).
"""
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SRC), str(SRC / "cli")]
from anyport import check, cli, real, translate                                # noqa: E402

FAILED = []
SOURCES = ("python", "javascript", "java", "c", "go")
RANGES = [(0, 100), (1, 9), (-50, 50), (0, 10000), (-9, -1), (-1000, 1000)]


def expression(rnd, names, depth, lang):
    if depth <= 0 or rnd.random() < 0.3:
        return rnd.choice([*names, *names, str(rnd.choice([0, 1, 2, 3, 7, 10, 100]))])
    x = lambda: expression(rnd, names, depth - 1, lang)
    kind = rnd.choice(("add", "add", "mul", "div", "div", "rest", "paren", "neg", "minmax"))
    if kind == "add":
        return f"{x()} {rnd.choice('+-')} {x()}"
    if kind == "mul":
        return f"{x()} * {x()}"
    if kind in ("div", "rest"):
        by = rnd.choice([str(rnd.choice([1, 2, 3, 7])), *names])
        a = f"({x()})"
        if lang == "python":
            return f"{a} {'//' if kind == 'div' else '%'} {by}"
        if lang == "javascript":
            return f"Math.trunc({a} / {by})" if kind == "div" else f"{a} % {by}"
        return f"{a} {'/' if kind == 'div' else '%'} {by}"
    if kind == "paren":
        return f"({x()})"
    if kind == "neg":
        return f"-({x()})"
    word = rnd.choice(("min", "max"))
    if lang in ("python", "go"):
        return f"{word}({x()}, {x()})"
    if lang in ("java", "javascript"):
        return f"Math.{word}({x()}, {x()})"
    return f"{x()} + {x()}"


def function(rnd, i, lang):
    ranges = [rnd.choice(RANGES) for _ in range(rnd.randint(1, 3))]
    names = ["a", "b", "c"][:len(ranges)]
    cond = lambda: f"{expression(rnd, names, 1, lang)} {rnd.choice(['<', '<=', '>', '>=', '==', '!='])} {expression(rnd, names, 1, lang)}"
    e = lambda: expression(rnd, names, 3, lang)
    line = ", ".join(f"{n}: {lo} <= self <= {hi}" for n, (lo, hi) in zip(names, ranges))
    mark = "#" if lang == "python" else "//"
    head = f"{mark} rattle: ({line}) -> int\n"
    k, up = rnd.randint(1, 6), rnd.choice(names)
    if lang == "python":
        body = [f"s = {e()}", f"if {cond()}:", f"    s = {e()}", f"for i in range({k}):", f"    if s < 1000:", f"        s = s + min(max({up}, 0), 9) + i", "return s"]
        return head + f"def f{i}({', '.join(names)}):\n" + "".join(f"    {x}\n" for x in body), names, ranges
    if lang == "javascript":
        body = [f"let s = {e()};", f"if ({cond()}) {{", f"    s = {e()};", "}", f"for (let i = 0; i < {k}; i++) {{", f"    if (s < 1000) {{", f"        s = s + Math.min(Math.max({up}, 0), 9) + i;", "    }", "}", "return s;"]
        return head + f"function f{i}({', '.join(names)}) {{\n" + "".join(f"    {x}\n" for x in body) + "}\n", names, ranges
    if lang == "java":
        body = [f"int s = {e()};", f"if ({cond()}) {{", f"    s = {e()};", "}", f"for (int i = 0; i < {k}; i++) {{", f"    if (s < 1000) {{", f"        s = s + Math.min(Math.max({up}, 0), 9) + i;", "    }", "}", "return s;"]
        return "    " + head + f"    static int f{i}({', '.join('int ' + n for n in names)}) {{\n" + "".join(f"        {x}\n" for x in body) + "    }\n", names, ranges
    if lang == "c":
        body = [f"int s = {e()};", f"if ({cond()}) {{", f"    s = {e()};", "}", f"for (int i = 0; i < {k}; i++) {{", f"    if (s < 1000) {{", f"        s = s + ({up} > 0 ? ({up} < 9 ? {up} : 9) : 0) + i;", "    }", "}", "return s;"]
        return head + f"int f{i}({', '.join('int ' + n for n in names)}) {{\n" + "".join(f"    {x}\n" for x in body) + "}\n", names, ranges
    body = [f"s := {e()}", f"if {cond()} {{", f"    s = {e()}", "}", f"for i := 0; i < {k}; i++ {{", f"    if s < 1000 {{", f"        s = s + min(max({up}, 0), 9) + i", "    }", "}", "return s"]
    return head + f"func f{i}({', '.join(n + ' int' for n in names)}) int {{\n" + "".join(f"    {x}\n" for x in body) + "}\n", names, ranges


def whole_file(lang, parts):
    text = "\n".join(parts)
    return "class Probe {\n" + text + "}\n" if lang == "java" else "package probe\n\n" + text if lang == "go" else text


def answers(lang, text, calls, folder):
    p = check.language_of("Probe" + translate.END[lang], text.encode())
    Path(folder).mkdir(parents=True, exist_ok=True)
    r = subprocess.run(real.program(p, "Probe", text, calls, Path(folder)), capture_output=True, text=True, timeout=600)
    got = r.stdout.split()
    if r.returncode or len(got) != len(calls):
        raise RuntimeError(f"{lang}: status {r.returncode}, {len(got)} of {len(calls)} answers: {(r.stderr or r.stdout)[-500:]}")
    return ["0" if g == "-0" else g for g in got]


SHAPES = """# rattle: (a: -100 <= self <= 100, b: -100 <= self <= 100) -> int
def f0(a, b):
    if a < b:
        t = a
    else:
        t = b
    return max(t, a) + t

# rattle: (a: -100 <= self <= 100, b: 1 <= self <= 9) -> int
def f1(a, b):
    if a > 0:
        return a // b
    else:
        return b

# rattle: (xs: [0 <= self <= 100; n], n: 0 <= self <= 50) -> int
def f2(xs, n):
    s = 0
    for i in range(len(xs)):
        if s < 100000:
            s += xs[i]
    return s
"""


def shorter():
    """The shorter ways of writing: they must give the same answers too."""
    rnd = random.Random(7)
    calls = [(f, [rnd.randint(-100, 100), rnd.randint(-100, 100)]) for f in ("f0",) for _ in range(20)]
    calls += [("f1", [rnd.randint(-100, 100), rnd.randint(1, 9)]) for _ in range(20)]
    lists = [[rnd.randint(0, 100) for _ in range(rnd.randint(0, 6))] for _ in range(10)]
    calls += [("f2", [xs, len(xs)]) for xs in lists]
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "Probe.py")
        Path(path).write_text(SHAPES)
        want = answers("python", SHAPES, calls, os.path.join(d, "a"))
        for to in translate.TARGETS[1:]:
            new, refused, done = translate.translate(path, to, cli.Judge({}))
            some = [(f, xs) for f, xs in calls if f in done]
            try:
                got = answers(to, new, some, os.path.join(d, to)) if some else []
            except FileNotFoundError as e:
                print(f"NOT RUN {to} (no {e})")
                continue
            except RuntimeError as e:
                FAILED.append(f"shapes -> {to}: {e}")
                continue
            FAILED.extend(f"shapes -> {to}: {f}({xs}) is {g}, and was {want[calls.index((f, xs))]}" for (f, xs), g in zip(some, got) if g != want[calls.index((f, xs))])
            print(f"     shapes -> {to}: {len(done)} of 3, {translate.cost(new, ("lines",))[0]} lines of code" + "".join(f"; not {r[1]}: {r[2][:80]}" for r in refused))


def sql(seed, many):
    """SQL as the source: the database's own answers against those of the translations."""
    import shlex
    import sqlite3

    import tests_sql
    for dialect in ("sqlite", "mysql"):
        client = os.environ.get("LANG_MYSQL")
        if dialect == "mysql" and not client:
            print("NOT RUN mysql: set LANG_MYSQL")
            continue
        rnd = random.Random(f"{seed}-{dialect}")
        made = [tests_sql.make(rnd, i, dialect == "mysql") for i in range(many * 4)]
        text = "\n".join(m[0] for m in made)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "Probe.sql")
            Path(path).write_text(text)
            said = {}
            for to in translate.TARGETS:
                new, _, done = translate.translate(path, to, cli.Judge({}))
                calls = []
                for name in done:
                    _, _, ranges, _ = made[int(name[1:])]
                    calls += [(name, [rnd.choice((lo, hi, 0 if lo <= 0 <= hi else lo, rnd.randint(lo, hi))) for lo, hi in ranges]) for _ in range(8)]
                if not calls:
                    continue
                if dialect == "sqlite":
                    con = sqlite3.connect(":memory:")
                    want = [str(con.execute(f"select {made[int(f[1:])][3]}", dict(zip(made[int(f[1:])][1], xs))).fetchone()[0]) for f, xs in calls]
                else:
                    script = ["drop database if exists rattle_tr;", "create database rattle_tr;", "use rattle_tr;"]
                    script += [made[int(f[1:])][0].split("\n", 1)[1] for f in done]
                    script += [f"select {f}({', '.join(map(str, xs))});" for f, xs in calls] + ["drop database rattle_tr;"]
                    r = subprocess.run([*shlex.split(client), "-N", "-B"], input="\n".join(script), capture_output=True, text=True, timeout=600)
                    want = r.stdout.split()
                    if r.returncode or len(want) != len(calls):
                        FAILED.append(f"mysql: {r.stderr[-400:]}")
                        continue
                try:
                    got = answers(to, new, calls, os.path.join(d, to))
                except FileNotFoundError as e:
                    print(f"NOT RUN {dialect} -> {to} (no {e})")
                    continue
                except RuntimeError as e:
                    FAILED.append(f"{dialect} -> {to}: {e}")
                    continue
                FAILED.extend([f"{dialect} -> {to}: {made[int(f[1:])][3]} with {xs} is {g}, and the database says {w}" for (f, xs), w, g in zip(calls, want, got) if w != g][:3])
                said[to] = len(done)
        bad = any(x.startswith(dialect) for x in FAILED) or not said
        if not said:
            FAILED.append(f"{dialect}: nothing was translated")
        print(f"{'FAIL' if bad else 'ok  '} {dialect}: of {many * 4}, written " + ", ".join(f"{k} {v}" for k, v in said.items()), flush=True)


def main():
    seed, many = int(os.environ.get("SEED", "1")), int(os.environ.get("MANY", "60"))
    for source in os.environ.get("SOURCES", " ".join(SOURCES)).split():
        rnd = random.Random(f"{seed}-{source}")
        made = [function(rnd, i, source) for i in range(many)]
        text = whole_file(source, [m[0] for m in made])
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "Probe" + translate.END[source])
            Path(path).write_text(text)
            done_by, not_run = {}, []
            for to in translate.TARGETS:
                if to == source:
                    continue
                new, _, done = translate.translate(path, to, cli.Judge({}))
                calls = []
                for name in done:
                    _, names, ranges = made[int(name[1:])]
                    for _ in range(12):
                        calls.append((name, [rnd.choice((lo, hi, 0 if lo <= 0 <= hi else lo, rnd.randint(lo, hi))) for lo, hi in ranges]))
                if not calls:
                    continue
                p_source, p_to = check.language_of(path, text.encode()), check.language_of("x" + translate.END[to], new.encode())
                typed = lambda p: [(f, [x for x in xs]) for f, xs in calls]
                try:
                    want = answers(source, text, typed(p_source), os.path.join(d, "a-" + to))
                    got = answers(to, new, typed(p_to), os.path.join(d, "b-" + to))
                    # and back again, from what was written
                    there = os.path.join(d, "back-" + to)
                    os.makedirs(there)
                    Path(there, "Probe" + translate.END[to]).write_text(new)
                    back, _, again = translate.translate(os.path.join(there, "Probe" + translate.END[to]), source, cli.Judge({}))
                    round_calls = [(f, xs) for f, xs in calls if f in again]
                    third = answers(source, back, round_calls, os.path.join(d, "c-" + to)) if round_calls else []
                except FileNotFoundError as e:
                    not_run.append(f"{to} (no {e})")
                    continue
                except RuntimeError as e:
                    FAILED.append(f"{source} -> {to}: {e}")
                    continue
                wrong = [f"{source} -> {to}: {f}({xs}) is {g}, and was {w}" for (f, xs), w, g in zip(calls, want, got) if w != g]
                wrong += [f"{source} -> {to} -> {source}: {f}({xs}) is {g}, and was {want[calls.index((f, xs))]}" for (f, xs), g in zip(round_calls, third) if g != want[calls.index((f, xs))]]
                FAILED.extend(wrong[:3])
                done_by[to] = f"{len(done)}/{len(again)}"
            print(f"{'FAIL' if any(x.startswith(source + ' ') for x in FAILED) else 'ok  '} {source}: of {many}, written/back again " + ", ".join(f"{k} {v}" for k, v in done_by.items())
                  + (f"; NOT RUN {', '.join(not_run)}" if not_run else ""), flush=True)
    shorter()
    sql(seed, many)
    for f in FAILED[:10]:
        print("FAIL", f[:700])
    print(f"{len(FAILED)} failure(s)")
    return bool(FAILED)


if __name__ == "__main__":
    sys.exit(main())

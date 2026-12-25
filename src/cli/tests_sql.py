"""MySQL and SQLite against the real databases: a function that the tool accepts must never give an error, NULL or a number that is not
whole. Random functions, without all their parentheses, so that a wrong order of the operators is found too.

SQLite is Python's own. MySQL or MariaDB runs where LANG_MYSQL is the command of a client that may create a database, such as
`mysql -uroot --socket=/tmp/my.sock`; else that half is skipped, and said so.
"""
import json
import os
import random
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
failed = []
RANGES = [(0, 100), (1, 9), (-5, 5), (0, 1000000), (-2 ** 31, 2 ** 31 - 1), (1, 2 ** 31 - 1), (-3, -1), (0, 0)]


def expression(rnd, names, d, mysql):
    if d <= 0 or rnd.random() < 0.25:
        return rnd.choice([*names, str(rnd.choice([0, 1, 2, 7, -1, 100, 1000000]))])
    x = lambda: expression(rnd, names, d - 1, mysql)
    cond = lambda: f"{x()} {rnd.choice(['=', '<>', '<', '<=', '>', '>='])} {x()}"
    both = lambda: cond() if rnd.random() < 0.6 else f"{rnd.choice(['', 'not '])}{cond()} {rnd.choice(['and', 'or'])} {cond()}"
    kind = rnd.choice(["op"] * 6 + ["paren", "abs", "least", "if", "case", "neg"])
    if kind == "op":
        return f"{x()} {rnd.choice(['+', '-', '*', 'div' if mysql else '/', '%'] + (['mod'] if mysql else []))} {x()}"
    if kind == "paren":
        return f"({x()})"
    if kind == "neg":
        return f"- ({x()})"
    if kind == "abs":
        return f"abs({x()})"
    if kind == "least":
        return f"{rnd.choice(['least', 'greatest'] if mysql else ['min', 'max'])}({x()}, {x()})"
    if kind == "if":
        return f"{'if' if mysql else 'iif'}({both()}, {x()}, {x()})"
    return f"case when {both()} then {x()} else {x()} end"


def make(rnd, i, mysql):
    big = rnd.random() < 0.15
    ranges = [rnd.choice([(-2 ** 63, 2 ** 63 - 1), (0, 2 ** 62), (-2 ** 63, 0)]) if big else rnd.choice(RANGES) for _ in range(rnd.randint(1, 3))]
    names = ["a", "b", "c"][:len(ranges)]
    line = ", ".join(f"{n}: {lo} <= self <= {hi}" for n, (lo, hi) in zip(names, ranges))
    e = expression(rnd, names if mysql else [":" + n for n in names], 3, mysql)
    if mysql:
        kind = "bigint" if big else "int"
        code = f"create function f{i}({', '.join(f'{n} {kind}' for n in names)}) returns bigint deterministic return {e};"
    else:
        code = f"-- name: f{i}\nselect {e};"
    return f"-- rattle: ({line}) -> int\n{code}\n", names, ranges, e


def accepted(text, functions):
    """The numbers of those that the tool has nothing against."""
    with tempfile.TemporaryDirectory() as d:
        Path(d, "f.sql").write_text(text)
        env = {**os.environ, "PYTHONPATH": str(SRC)}
        p = subprocess.run([sys.executable, "-m", "rattle_types", "check", d, "--no-cache", "--json"], env=env, capture_output=True, text=True, timeout=500)
        if not p.stdout:
            raise SystemExit("the tool gave no answer: " + p.stderr[-2000:])
        doc = json.loads(p.stdout)
    lines, at = [], 1
    for i, (code, *_) in enumerate(functions):
        lines.append((at, at + code.count("\n") - 1, i))
        at += code.count("\n") + 1
    bad = {i for x in doc["problems"] for a, b, i in lines if a <= x["line"] <= b}
    assert len(doc["problems"]) == 0 or bad, doc["problems"][:3]
    return [i for i in range(len(functions)) if i not in bad]


def inputs(rnd, ranges):
    ends = lambda lo, hi: [v for v in (lo, hi, lo + 1, hi - 1, 0, 1, -1) if lo <= v <= hi]
    out = [[rnd.choice(ends(*r)) for r in ranges] for _ in range(12)]
    return out + [[rnd.randint(*r) for r in ranges] for _ in range(8)]


def run_sqlite(functions, ok_ones, rnd):
    con, ran = sqlite3.connect(":memory:"), 0
    for i in ok_ones:
        _, names, ranges, e = functions[i]
        for xs in inputs(rnd, ranges):
            try:
                got = con.execute(f"select {e}", dict(zip(names, xs))).fetchone()[0]
            except sqlite3.Error as err:
                got = str(err)
            ran += 1
            if type(got) is not int:
                failed.append(f"sqlite: {e} with {xs} gives {got!r}")
                break
    return ran


def run_mysql(client, functions, ok_ones, rnd):
    script = ["drop database if exists rattle_t;", "create database rattle_t;", "use rattle_t;", "set session sql_mode = 'STRICT_ALL_TABLES';"]
    asked = []
    for i in ok_ones:
        code, names, ranges, e = functions[i]
        script.append(code.split("\n", 1)[1])
        for xs in inputs(rnd, ranges):
            asked.append((i, xs))
            script.append(f"select f{i}({', '.join(map(str, xs))});")
    script.append("drop database rattle_t;")
    p = subprocess.run([*shlex.split(client), "-N", "-B"], input="\n".join(script), capture_output=True, text=True, timeout=900)
    got = p.stdout.split()
    if p.returncode or len(got) != len(asked):
        i, xs = asked[min(len(got), len(asked) - 1)] if asked else (0, [])
        failed.append(f"mysql: stops after {len(got)} of {len(asked)}, at `{functions[i][3]}` with {xs}: {p.stderr[-400:]}")
    failed.extend(f"mysql: {functions[i][3]} with {xs} gives NULL" for (i, xs), v in list(zip(asked, got)) if v == "NULL")
    return len(got)


def main():
    seed, many = int(os.environ.get("SEED", "1")), int(os.environ.get("MANY", "1500"))
    for mysql in (True, False):
        name = "mysql" if mysql else "sqlite"
        rnd = random.Random(seed + mysql)
        client = os.environ.get("LANG_MYSQL")
        if mysql and not client:
            print("SKIPPED: mysql: set LANG_MYSQL")
            continue
        functions = [make(rnd, i, mysql) for i in range(many)]
        ok_ones = accepted("\n".join(c for c, *_ in functions), functions)
        ran = run_mysql(client, functions, ok_ones, rnd) if mysql else run_sqlite(functions, ok_ones, rnd)
        good = ran > 0 and len(ok_ones) > many // 20 and not any(f.startswith(name) for f in failed)
        print("ok  " if good else "FAIL", f"{name}: {len(ok_ones)} of {many} random functions accepted, {ran} calls, none with an error, NULL or a fraction" if good else f"{name}: {len(ok_ones)} accepted, {ran} calls")
        if not good and not any(f.startswith(name) for f in failed):
            failed.append(f"{name}: too few were accepted or run")
    for f in failed[:8]:
        print("FAIL", f[:600])
    print(f"{len(failed)} failure(s)")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())

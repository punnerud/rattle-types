"""MySQL and SQLite against the real databases: a function that the tool accepts must never give an error, NULL or a number that is not
whole. Random functions, without all their parentheses, so that a wrong order of the operators is found too.

SQLite is Python's own. MySQL or MariaDB runs where LANG_MYSQL is the command of a client that may create a database, such as
`mysql -uroot --socket=/tmp/my.sock`; else that half is skipped, and said so. PL/pgSQL runs where LANG_PSQL is such a client of PostgreSQL:
there the functions are also translated to Python, and both have to give the same numbers.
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
    if mysql is None and kind == "if":                         # PostgreSQL has no if() among its functions
        kind = "case"
    if kind == "op":
        return f"{x()} {rnd.choice(['+', '-', '*', 'div' if mysql else '/', '%'] + (['mod'] if mysql else []))} {x()}"
    if kind == "paren":
        return f"({x()})"
    if kind == "neg":
        return f"- ({x()})"
    if kind == "abs":
        return f"abs({x()})"
    if kind == "least":
        return f"{rnd.choice(['least', 'greatest'] if mysql is not False else ['min', 'max'])}({x()}, {x()})"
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
        p = subprocess.run([sys.executable, "-m", "rattle_types", "check", d, "--no-cache", "--json"], env=env, capture_output=True, text=True, timeout=2400)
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


def statements(rnd, names, own, depth, loops):
    """Some statements that set the variables in `own`."""
    e = lambda d=2: expression(rnd, [*names, *own], d, None)
    # in parentheses: PostgreSQL ends the condition of an IF at the first THEN, also at that of a CASE
    cond = lambda: f"({e(1)}) {rnd.choice(['=', '<>', '<', '<=', '>', '>='])} ({e(1)})"
    out, pad = [], "  " * (4 - depth)
    for _ in range(rnd.randint(1, 3)):
        kind = rnd.choice(["set"] * 4 + ["if"] * 3 + ["for", "while"] * (depth > 1)) if depth > 0 else "set"
        inner = lambda more=(): "".join(statements(rnd, [*names, *more], own, depth - 1, loops))
        if kind == "set":
            out.append(f"{pad}{rnd.choice(own)} {rnd.choice([':=', '='])} {rnd.choice([e(), f'least(greatest({e()}, -100), 100)'])};\n")
        elif kind == "if":
            out.append(f"{pad}IF {cond()} THEN\n{inner()}" + (f"{pad}ELSIF {cond()} THEN\n{inner()}" if rnd.random() < 0.5 else "") + (f"{pad}ELSE\n{inner()}" if rnd.random() < 0.5 else "") + f"{pad}END IF;\n")
        elif kind == "for":
            loops.append(1)
            i = f"i{len(loops)}"
            stop = f"{pad}  EXIT WHEN {cond()};\n" if rnd.random() < 0.4 else f"{pad}  CONTINUE WHEN {cond()};\n" if rnd.random() < 0.3 else ""
            out.append(f"{pad}FOR {i} IN {rnd.randint(-2, 3)}..{rnd.randint(0, 6)} LOOP\n{stop}{inner((i,))}{pad}END LOOP;\n")
        else:
            loops.append(1)
            k = f"k{len(loops)}"
            out.append(f"{pad}{k} := 0;\n{pad}WHILE {k} < {rnd.randint(0, 5)} LOOP\n{pad}  {k} := {k} + 1;\n{inner((k,))}{pad}END LOOP;\n")
    return out


def pg_make(rnd, i):
    ranges = [rnd.choice(RANGES) for _ in range(rnd.randint(1, 3))]
    names = ["a", "b", "c"][:len(ranges)]
    loops, own = [], ["x", "y"]
    inside = "".join(statements(rnd, names, own, 2, loops))
    line = ", ".join(f"{n}: {lo} <= self <= {hi}" for n, (lo, hi) in zip(names, ranges))
    local = "".join(f"  {n} {rnd.choice(['integer', 'int', 'bigint'])} {rnd.choice([':=', 'default'])} {rnd.choice(['0', '1', rnd.choice(names)])};\n" for n in own)
    local += "".join(f"  k{n + 1} int := 0;\n" for n in range(len(loops)) if f"k{n + 1} :=" in inside)
    code = f"CREATE FUNCTION f{i}({', '.join(f'{n} integer' for n in names)}) RETURNS bigint AS $$\nDECLARE\n{local}BEGIN\n{inside}  RETURN {expression(rnd, [*names, *own], 2, None)};\nEND;\n$$ LANGUAGE plpgsql;"
    return f"-- rattle: ({line}) -> int\n{code}\n", names, ranges, code


def run_postgres(client, functions, ok_ones, rnd):
    """Every accepted function in the database, against its own translation to Python."""
    sys.path[:0] = [str(SRC), str(SRC / "cli")]
    from anyport import cli, translate
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "f.sql")
        Path(path).write_text("\n".join(functions[i][0] for i in ok_ones))
        new, _, done = translate.translate(path, "python", cli.Judge({}))
    here = {}
    exec(new, here)
    script, asked = ["\\set ON_ERROR_STOP on", "begin;", "create schema rattle_t;", "set search_path = rattle_t;"], []
    for i in ok_ones:
        script.append(functions[i][3])
        for xs in inputs(rnd, functions[i][2]):
            asked.append((i, xs))
            script.append(f"select f{i}({', '.join(map(str, xs))});")
    p = subprocess.run([*shlex.split(client), "-q", "-A", "-t", "-X"], input="\n".join([*script, "rollback;"]), capture_output=True, text=True, timeout=900)
    got = p.stdout.split("\n")[:-1]
    if p.returncode or len(got) != len(asked):
        i, xs = asked[min(len(got), len(asked) - 1)] if asked else (0, [])
        failed.append(f"postgresql: stops after {len(got)} of {len(asked)}, at `{functions[i][3]}` with {xs}: {p.stderr[-400:]}")
    for (i, xs), v in zip(asked, got):
        if not v or f"f{i}" in done and here[f"f{i}"](*xs) != int(v):
            failed.append(f"postgresql: {functions[i][3]} with {xs} gives {v or 'NULL'}" + (f", and in Python {here[f'f{i}'](*xs)}" if f"f{i}" in done else ""))
    print(f"      {len(done)} of them translated to Python, with the same numbers")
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
    if client := os.environ.get("LANG_PSQL"):
        rnd = random.Random(seed + 7)
        functions = [pg_make(rnd, i) for i in range(many // 2)]
        ok_ones = accepted("\n".join(c for c, *_ in functions), functions)
        ran = run_postgres(client, functions, ok_ones, rnd)
        if len(ok_ones) < many // 40:
            failed.append(f"postgresql: only {len(ok_ones)} were accepted")
        print("FAIL" if any(f.startswith("postgresql") for f in failed) else "ok  ", f"postgresql: {len(ok_ones)} of {many // 2} random PL/pgSQL functions accepted, {ran} calls")
    else:
        print("SKIPPED: postgresql: set LANG_PSQL")
    for f in failed[:8]:
        print("FAIL", f[:600])
    print(f"{len(failed)} failure(s)")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())

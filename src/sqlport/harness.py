"""The harness: the evaluator against SQLite, which is the reference.

    python3 -m sqlport.harness [--cases N] [--seed S] [--cli]

  random    random schemas, data with NULLs and duplicates, random queries. Each query is lowered and evaluated; SQLite
            runs the query text and also the SQL that tosql.py prints for the tree. Both answers must be ones that
            the tree allows (evaluate.admits): the same bag of rows, in the tree's order where a Sort fixes it, and
            for a LIMIT with ties any of the allowed cuts
  spelling  the same query written twice (case, white space, alias names, optional keywords, doubled parentheses)
            has one hash; another query has another
  corners   integer edges (overflow, division, remainder), precedence without parentheses, ORDER BY names, the
            NULL rules of keys, and every refusal by its name
  --cli     also runs each printed query through /usr/bin/sqlite3 (another SQLite version than Python's)

SQLite here is Python's `sqlite3` module, in memory.
"""
import json
import random
import sqlite3
import subprocess
import sys
import time
from collections import Counter

from .algebra import MAX, MIN, Column, Index, Refused, key, schema, table, tree_hash
from .evaluate import Overflow, admits, explain, run
from .gen import BIG, Gen
from .parse import REFUSALS, lower
from .tosql import ddl, lit, sql as to_sql

CLI = "/usr/bin/sqlite3"


def connect(sch, db):
    conn = sqlite3.connect(":memory:")
    for s in ddl(sch):
        conn.execute(s)
    for t in sch.tables:
        conn.executemany(f'INSERT INTO "{t.name}" VALUES ({", ".join("?" * len(t.columns))})', db[t.name])
        back = conn.execute(f'SELECT * FROM "{t.name}"').fetchall()
        if Counter(back) != Counter(db[t.name]) or any(type(v) not in (int, str, type(None)) for r in back for v in r):
            raise AssertionError(f"SQLite stored other rows than given in {t.name}: {db[t.name]} -> {back}")
    return conn


def sqlite_rows(conn, text):
    """The rows, or ("error", message). A REAL anywhere is reported as an error: it is outside the subset."""
    try:
        rows = conn.execute(text).fetchall()
    except sqlite3.Error as e:
        return ("error", str(e))
    if any(type(v) is float for r in rows for v in r):
        return ("error", "a REAL in the answer")
    return rows


def cli_rows(sch, db, queries):
    """The answers of the sqlite3 command-line program to queries whose columns are named c0, c1, .."""
    script = [".mode json"] + [s + ";" for s in ddl(sch)]
    for t in sch.tables:
        script += [f'INSERT INTO "{t.name}" VALUES ({", ".join(lit(v) for v in row)});' for row in db[t.name]]
    for q in queries:
        script += [".print @@", q + ";"]
    out = subprocess.run([CLI, ":memory:"], input="\n".join(script) + "\n", capture_output=True, text=True, timeout=120)
    answers = []
    for chunk in out.stdout.split("@@\n")[1:]:
        rows = json.loads(chunk) if chunk.strip() else []
        answers.append([tuple(r[f"c{i}"] for i in range(len(r))) for r in rows])
    if len(answers) != len(queries):
        return None, out.stderr[:300]
    return answers, out.stderr[:300]


def check_query(text, sch, db, conn, stats, bad, cli=None):
    """One query on one database. Returns the tree, or None if it was refused."""
    try:
        tree, _ = lower(text, sch)
    except Refused as e:
        stats["refused: " + e.what] += 1
        return None
    stats["queries"] += 1
    printed = to_sql(tree, sch)
    try:
        res = run(tree, db, sch)
    except Overflow:
        stats["overflow, not compared"] += 1
        return tree
    for what, q in (("text", text), ("printed", printed)):
        got = sqlite_rows(conn, q)
        if isinstance(got, tuple) or not admits(res, got):
            stats["mismatch"] += 1
            bad.append(f"[{what}] {text}\n    printed: {printed}\n    " + (str(got) if isinstance(got, tuple) else explain(res, got)))
            return tree
    stats["compared"] += 1
    stats["rows compared"] += len(res.rows)
    if res.keys is not None:
        stats["compared with an order"] += 1
    if res.pre is not None:
        stats["compared with a limit"] += 1
    if cli is not None:
        cli.append((printed, res, text))
    return tree


def random_part(cases, seed, use_cli=False, queries=8, out=None):
    stats, bad = Counter(), []
    for case in range(cases):
        r = random.Random(f"{seed}/{case}")
        g = Gen(r)
        sch = g.schema()
        for _ in range(2):
            db = g.data(sch)
            conn = connect(sch, db)
            cli = [] if use_cli else None
            for _ in range(queries):
                check_query(g.query(sch), sch, db, conn, stats, bad, cli)
            conn.close()
            if cli:
                answers, err = cli_rows(sch, db, [c[0] for c in cli])
                if answers is None:
                    stats["cli failed"] += 1
                    bad.append(f"[cli] {err}")
                    continue
                for (printed, res, text), got in zip(cli, answers):
                    stats["cli compared"] += 1
                    if not admits(res, got):
                        stats["mismatch"] += 1
                        bad.append(f"[cli] {text}\n    printed: {printed}\n    {explain(res, got)}")
    return stats, bad


def spelling_part(cases, seed):
    """Same query, two spellings: one hash. Two different queries: two hashes (unless their trees are equal)."""
    stats, bad = Counter(), []
    for case in range(cases):
        g0 = Gen(random.Random(f"{seed}/s{case}"))
        sch = g0.schema()
        trees = {}
        for k in range(6):
            texts = [Gen(random.Random(f"{seed}/s{case}/{k}"), spelling=random.Random(f"{seed}/sp{case}/{k}/{v}")).query(sch)
                     for v in range(3)]
            try:
                hs = [tree_hash(lower(t, sch)[0]) for t in texts]
            except Refused:
                stats["refused"] += 1
                continue
            stats["queries"] += 1
            stats["spellings that differ as text"] += len(set(texts)) - 1
            if len(set(hs)) != 1:
                stats["mismatch"] += 1
                bad.append("two hashes for one query:\n    " + "\n    ".join(texts))
            tree = lower(texts[0], sch)[0]
            if hs[0] in trees and trees[hs[0]] != tree:
                stats["mismatch"] += 1
                bad.append("one hash for two trees: " + texts[0])
            trees[hs[0]] = tree
        stats["distinct trees"] += len(trees)
    return stats, bad


ONE = schema([table("one", [Column("z", "int", False), Column("s", "text", False)]),
              table("k", [Column("a", "text", False), Column("b", "int", False), Column("c", "int", False)], pk=("a",),
                    indexes=[Index("k_b", ("b",), True)]),
              table("r", [Column("id", "int", False), Column("v", "int", False)], pk=("id",))])
ONE_DB = {"one": [(1, "s")], "k": [(None, 1, 2), (None, 2, 1), ("x", 3, 1), ("w", None, 3), ("v", None, 3)],
          "r": [(1, 5), (2, None), (7, 5)]}

REFUSED = [  # (query, the name it must be refused by)
    ("SELECT z FROM (SELECT z FROM one)", "subquery"), ("SELECT (SELECT 1) FROM one", "subquery"),
    ("SELECT z FROM one WHERE z IN (SELECT z FROM one)", "subquery"), ("SELECT z FROM one WHERE EXISTS (SELECT 1)", "operator"),
    ("SELECT z FROM one UNION SELECT z FROM one", "compound select"), ("VALUES (1)", "compound select"),
    ("WITH w AS (SELECT 1) SELECT z FROM one", "CTE"), ("SELECT COUNT(*) OVER () FROM one", "window function"),
    ("SELECT SUM(z) FILTER (WHERE z > 0) FROM one", "window function"),
    ("SELECT z FROM one ORDER BY s COLLATE NOCASE", "collation"), ("SELECT 1.5 FROM one", "float"),
    ("SELECT 1e3 FROM one", "float"), ("SELECT .5 FROM one", "float"), ("SELECT 0x10 FROM one", "literal"),
    ("SELECT 9223372036854775808 FROM one", "literal"), ("SELECT x'00' FROM one", "literal"), ("SELECT ? FROM one", "literal"),
    ("SELECT abs(z) FROM one", "function"), ("SELECT min(z, 2) FROM one", "function"),
    ("SELECT count(DISTINCT z) FROM one", "function"), ("SELECT s || s FROM one", "operator"),
    ("SELECT z & 1 FROM one", "operator"), ("SELECT z FROM one WHERE s LIKE 'a'", "operator"),
    ("SELECT CASE WHEN z THEN 1 END FROM one", "operator"), ("SELECT CAST(z AS TEXT) FROM one", "operator"),
    ("SELECT z FROM one WHERE z IS 1", "operator"), ("SELECT z FROM one WHERE z NOTNULL", "operator"),
    ("SELECT z FROM one WHERE z NOT NULL", "operator"), ("SELECT z FROM one NATURAL JOIN r", "join"),
    ("SELECT z FROM one JOIN r USING (id)", "join"), ("SELECT z FROM one RIGHT JOIN r ON 1", "join"),
    ("SELECT z FROM one FULL JOIN r ON 1", "join"), ("SELECT z FROM one GROUP BY z HAVING z > 1", "HAVING"),
    ("SELECT z FROM one LIMIT 1 OFFSET 1", "OFFSET"), ("SELECT z FROM one LIMIT 1, 2", "OFFSET"),
    ("SELECT z FROM one LIMIT -1", "OFFSET"), ("SELECT z FROM one LIMIT 1 + 1", "OFFSET"),
    ("SELECT z FROM one ORDER BY z NULLS LAST", "ordering"), ("SELECT z FROM one ORDER BY 1", "ordering"),
    ("SELECT z FROM one GROUP BY 1", "ordering"), ("SELECT DISTINCT z FROM one ORDER BY s", "ordering"),
    ("SELECT z AS n, s AS n FROM one ORDER BY n", "ordering"), ("SELECT z, COUNT(*) FROM one", "bare column"),
    ("SELECT s FROM one GROUP BY z", "bare column"), ("SELECT SUM(COUNT(*)) FROM one", "aggregate"),
    ("SELECT z FROM one WHERE COUNT(*) > 0", "aggregate"), ("SELECT z FROM one WHERE z = s", "affinity"),
    ("SELECT z FROM one WHERE s = 1", "affinity"), ("SELECT z FROM one WHERE z IN (1, 'a')", "affinity"),
    ("SELECT s + 1 FROM one", "text as a number"), ("SELECT z FROM one WHERE s", "text as a number"),
    ("SELECT SUM(s) FROM one", "text as a number"), ("SELECT z FROM one WHERE NOT s", "text as a number"),
    ("SELECT z FROM one WHERE z IN ()", "empty IN"), ("SELECT q FROM one", "unknown column"),
    ("SELECT z AS n FROM one WHERE n > 0", "unknown column"), ("SELECT one.z FROM one AS o", "unknown column"),
    ("SELECT id FROM r AS a, r AS b", "ambiguous column"), ("SELECT z FROM nope", "unknown table"),
    ("SELECT a.id FROM r AS a JOIN r AS a ON 1", "unknown table"), ("SELECT `z` FROM one", "identifier"),
    ("SELECT [z] FROM one", "identifier"), ("SELECT rowid FROM one", "identifier"), ("SELECT z FROM one WHERE", "syntax"),
    ("SELECT FROM one", "syntax"), ("SELECT z one", "syntax"), ("SELECT z FROM one WHERE z BETWEEN 1 OR 1 AND 2", "syntax"),
    ("SELECT z FROM one WHERE z IS NULL < 1", "operator"),
    ("SELECT a.v FROM r AS a JOIN r AS b ON c.id = 1 JOIN r AS c ON 1", "unknown column"),
    ("SELECT z FROM one AS a JOIN r ON r.id = b.z JOIN one AS b ON 1", "unknown column"),
]

NAMES = [  # ORDER BY and its names: an explicit alias wins over a column of the same name
    "SELECT b AS a, a AS q FROM k ORDER BY a, q", "SELECT a AS b, b AS q FROM k ORDER BY b DESC, q",
    "SELECT b, a AS q FROM k ORDER BY b, q", "SELECT b + 0 AS c, c AS q FROM k ORDER BY c, b",
    "SELECT a, b FROM k ORDER BY c DESC, b", "SELECT DISTINCT c AS b FROM k ORDER BY b",
    "SELECT c AS b, COUNT(*) FROM k GROUP BY c ORDER BY b DESC", "SELECT c, COUNT(b) AS c FROM k GROUP BY c ORDER BY c, 0 + c",
    "SELECT DISTINCT a FROM k", "SELECT a, COUNT(*) FROM k GROUP BY a", "SELECT COUNT(*), COUNT(a), MIN(a), MAX(b), SUM(b) FROM k",
    "SELECT COUNT(*), SUM(v), MIN(v) FROM r WHERE id > 100", "SELECT COUNT(*) FROM r WHERE id > 100 GROUP BY v",
    "SELECT b FROM k ORDER BY b", "SELECT b FROM k ORDER BY b DESC", "SELECT \"Z\" FROM \"ONE\"", "select Z from ONE as O where o.z = 1",
    "SELECT TRUE, FALSE, NULL, NOT NULL, - - 2, + 3, -9223372036854775808, 9223372036854775807 FROM one",
    "SELECT 2 AND 3, 2 OR 0, NOT 5, 'a' < 'B', 'a' < 'ab', '' < ' ', '10' < '9', 'é' > 'z' FROM one",
    "SELECT z FROM one -- a comment\n WHERE /* another */ z = 1;",
]


SAME = "SELECT k.a, b + 1 AS n FROM k WHERE b >= 1 AND b <= 3 AND a IS NOT NULL ORDER BY n DESC"
SPELLINGS = [  # (a query, True if its tree is that of SAME; False if the normalisation is NOT done)
    ("select K.A, B + 1 as N from K where B >= 1 and B <= 3 and A is not null order by N desc", True),      # case
    ("SELECT k.a,b+1 AS n\n  FROM k -- c\n WHERE b>=1 AND b<=3 AND a IS NOT NULL ORDER BY n DESC;", True),       # space
    ("SELECT zz.a, zz.b + 1 other FROM k AS zz WHERE zz.b >= 1 AND zz.b <= 3 AND zz.a IS NOT NULL ORDER BY other DESC", True),
    ("SELECT (k.a), ((b) + (1)) AS n FROM k WHERE ((b >= 1) AND (b <= 3)) AND (a IS NOT NULL) ORDER BY (n) DESC", True),
    ("SELECT ALL \"a\", \"B\" + +1 FROM k WHERE b BETWEEN 1 AND 3 AND NOT a IS NULL ORDER BY b + 1 DESC", True),
    ("SELECT a, 1 + b AS n FROM k WHERE b >= 1 AND b <= 3 AND a IS NOT NULL ORDER BY n DESC", False),      # + commuted
    ("SELECT a, b + 1 AS n FROM k WHERE 1 <= b AND b <= 3 AND a IS NOT NULL ORDER BY n DESC", False),      # >= turned
    ("SELECT a, b + 1 AS n FROM k WHERE b >= 1 AND (b <= 3 AND a IS NOT NULL) ORDER BY n DESC", False),    # AND regrouped
    ("SELECT a, b + 1 AS n FROM k WHERE b <= 3 AND b >= 1 AND a IS NOT NULL ORDER BY n DESC", False),      # AND reordered
    ("SELECT a, b + 1 AS n FROM k WHERE b >= 1 AND b <= 3 AND a IS NOT NULL ORDER BY n DESC, a", False),   # another query
    ("SELECT a, b + 1 AS n FROM k WHERE b >= 1 AND b <= 2 + 1 AND a IS NOT NULL ORDER BY n DESC", False),  # constants
]
PAIRS = [  # two spellings, one tree
    ("SELECT * FROM r", "SELECT id, v FROM r"), ("SELECT * FROM r", "SELECT r.* FROM r AS r"),
    ("SELECT a.v FROM r a, r b", "SELECT a.v FROM r AS a CROSS JOIN r AS b"),
    ("SELECT a.v FROM r a, r b", "SELECT a.v FROM r a INNER JOIN r b ON TRUE"),
    ("SELECT a.v FROM r a LEFT JOIN r b ON a.id = b.id", "SELECT x.v FROM r x LEFT OUTER JOIN r y ON x.id == y.id"),
    ("SELECT v FROM r WHERE v <> -5", "SELECT v FROM r WHERE v != -(5)"),
    ("SELECT v FROM r WHERE v NOT IN (1, 2)", "SELECT v FROM r WHERE NOT (v IN (1, 2))"),
    ("SELECT v FROM r WHERE v NOT BETWEEN 1 AND 2", "SELECT v FROM r WHERE NOT (v >= 1 AND v <= 2)"),
    ("SELECT COUNT(*) AS n FROM r GROUP BY v ORDER BY n", "SELECT count(*) FROM r GROUP BY r.v ORDER BY COUNT(*) ASC"),
]


def corners(seed):
    stats, bad = Counter(), []
    conn = connect(ONE, ONE_DB)
    r = random.Random(f"{seed}/corners")
    edge = BIG + [MAX - 1, MIN + 1, -1, 0, 1, 2, -2, 3, 7, -7, 2 ** 32, 2 ** 31, -2 ** 31]

    def one(text, kind):
        try:
            tree, _ = lower(text, ONE)
        except Refused as e:
            stats[f"{kind}: refused ({e.what})"] += 1
            if kind == "precedence" and not isinstance(sqlite_rows(conn, text), tuple):
                stats["precedence: refused, though SQLite reads it"] += 1
            return
        got = sqlite_rows(conn, text)
        try:
            res = run(tree, ONE_DB, ONE)
        except Overflow:
            ok = got == ("error", "a REAL in the answer") or got == ("error", "integer overflow")
            stats[f"{kind}: overflow, and SQLite gives a REAL or an error"] += ok
        else:
            ok = not isinstance(got, tuple) and admits(res, got)
            stats[f"{kind}: equal"] += ok
        if not ok:
            stats["mismatch"] += 1
            bad.append(f"[{kind}] {text}: SQLite {got}")

    for a in edge:                                         # integer edges
        one(f"SELECT - {lit(a)}, - z * {lit(a)} FROM one", "integers")
        for b in edge:
            for op in "+-*/%":
                one(f"SELECT {lit(a)} {op} {lit(b)} FROM one", "integers")
            one(f"SELECT {lit(a)} < {lit(b)}, {lit(a)} = {lit(b)}, {lit(a)} >= {lit(b)} FROM one", "integers")
    one(f"SELECT SUM(v + {MAX - 5}) FROM r", "integers")
    one(f"SELECT SUM(v * {2 ** 61}) FROM r", "integers")
    atoms = ["0", "1", "2", "3", "NULL", "z", "5", "- 1"]
    for _ in range(6000):                                  # precedence: no parentheses at all
        parts = []
        for i in range(r.randint(2, 5)):
            if i:
                parts.append(r.choice(["+", "-", "*", "/", "%", "<", "<=", ">", ">=", "=", "==", "<>", "!=", "AND", "OR",
                                       "AND", "OR", "=", "<"]))
            if r.random() < 0.15:
                parts.append("NOT")
            if r.random() < 0.1:
                parts.append("-")
            parts.append(r.choice(atoms))
            c = r.random()
            if c < 0.08:
                parts.append(r.choice(["IS NULL", "IS NOT NULL"]))
            elif c < 0.16:
                parts.append(f"{r.choice(['', 'NOT '])}IN ({r.choice(atoms)}, {r.choice(atoms)})")
            elif c < 0.26:
                parts.append(f"{r.choice(['', 'NOT '])}BETWEEN {r.choice(atoms)} {r.choice(['', '', '+ 1', '< 2', '* 2', '= 1', 'IS NULL', 'OR 1'])} AND {r.choice(atoms)}")
        one(f"SELECT {' '.join(parts)} FROM one", "precedence")
    for text in NAMES:
        one(text, "names")
    for text, name in REFUSED:
        try:
            lower(text, ONE)
            got = "accepted"
        except Refused as e:
            got = e.what
        stats["refusals: by the expected name"] += got == name
        if got != name:
            stats["mismatch"] += 1
            bad.append(f"[refusal] {text}: {got}, expected {name}")
    same = tree_hash(lower(SAME, ONE)[0])
    for text, want in SPELLINGS:
        got = tree_hash(lower(text, ONE)[0]) == same
        stats["spellings: as stated"] += got == want
        if got != want:
            stats["mismatch"] += 1
            bad.append(f"[spelling] {text}: {'the same' if got else 'another'} hash")
    for a, b in PAIRS:
        got = tree_hash(lower(a, ONE)[0]) == tree_hash(lower(b, ONE)[0]) and key(ONE, lower(a, ONE)[0]) == key(ONE, lower(b, ONE)[0])
        stats["spellings: as stated"] += got
        if not got:
            stats["mismatch"] += 1
            bad.append(f"[spelling] two hashes: {a} | {b}")
    for text in [SAME] + [t for t, _ in SPELLINGS] + [t for p in PAIRS for t in p]:
        one(text, "names")
    missing = set(REFUSALS) - {n for _, n in REFUSED}
    if missing:
        stats["mismatch"] += 1
        bad.append(f"[refusal] no example for {sorted(missing)}")
    # the AnTT model's definitions (antt/src/Rules.antt) against the evaluator: and3, or3, holds, and IN as the OR of =
    from .algebra import And, Cmp, In, Lit, Or
    from .evaluate import ev
    v3 = lambda v: "null3" if v is None else "yes3" if v else "no3"
    and3 = lambda a, b: "no3" if "no3" in (a, b) else "null3" if "null3" in (a, b) else "yes3"
    or3 = lambda a, b: "yes3" if "yes3" in (a, b) else "null3" if "null3" in (a, b) else "no3"
    vals = [None, 0, 1, 2, -1]
    good = all(v3(ev(And(Lit(a), Lit(b)), ())) == and3(v3(a), v3(b)) and v3(ev(Or(Lit(a), Lit(b)), ())) == or3(v3(a), v3(b))
               for a in vals for b in vals)
    for _ in range(2000):
        a, items = r.choice(vals), [r.choice(vals) for _ in range(r.randint(1, 4))]
        folded = "no3"
        for i in reversed(items):
            folded = or3(v3(ev(Cmp("eq", Lit(a), Lit(i)), ())), folded)
        good = good and v3(ev(In(Lit(a), tuple(Lit(i) for i in items)), ())) == folded
    stats["model: AND, OR and IN as in Rules.antt"] += good
    if not good:
        stats["mismatch"] += 1
        bad.append("[model] the evaluator's AND, OR or IN is not the model's")
    # keys: what SQLite itself enforces, which algebra.Table.keys relies on
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE p (a TEXT, b INTEGER, PRIMARY KEY (a))")
    c.execute("CREATE TABLE q (a INTEGER, b INTEGER, PRIMARY KEY (a))")
    c.execute("CREATE UNIQUE INDEX qb ON q (b)")
    c.execute("INSERT INTO p VALUES (NULL, 1), (NULL, 2)")
    c.execute("INSERT INTO q VALUES (NULL, NULL), (NULL, NULL)")
    facts = [c.execute("SELECT COUNT(*) FROM p WHERE a IS NULL").fetchall() == [(2,)],      # a text key holds NULLs
             c.execute("SELECT COUNT(*) FROM q WHERE a IS NULL").fetchall() == [(0,)],      # the rowid never does
             c.execute("SELECT COUNT(*) FROM q WHERE b IS NULL").fetchall() == [(2,)]]      # a unique index holds NULLs
    stats["keys: SQLite's rules as assumed"] += sum(facts)
    if not all(facts):
        stats["mismatch"] += 1
        bad.append(f"[keys] {facts}")
    return stats, bad


def report(name, stats, bad, t0):
    print(f"{name}: {'ok' if not stats['mismatch'] else 'FAILED'} ({time.time() - t0:.1f} s)")
    for k in sorted(stats):
        print(f"    {k}: {stats[k]}")
    for b in bad[:5]:
        print("  ! " + b)
    return not stats["mismatch"]


def main(argv):
    opt = {"--cases": 300, "--seed": 1}
    for i, a in enumerate(argv):
        if a in opt:
            opt[a] = int(argv[i + 1])
    print(f"SQLite {sqlite3.sqlite_version} (Python's module)")
    ok = True
    t0 = time.time()
    ok &= report("corners", *corners(opt["--seed"]), t0)
    t0 = time.time()
    ok &= report("spelling", *spelling_part(max(1, opt["--cases"] // 3), opt["--seed"]), t0)
    t0 = time.time()
    ok &= report("random", *random_part(opt["--cases"], opt["--seed"], "--cli" in argv), t0)
    print("harness: " + ("all checks pass" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

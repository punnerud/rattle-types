"""The test of the rewrite rules: each rule is applied wherever it matches on random queries, and the rows before
and after are compared on random data, in the evaluator and in SQLite.

    python3 -m sqlport.ruletest [--cases N] [--seed S]

For every query tree T (lowered from random SQL; its only LIMIT is at the top, so `evaluate.admits` knows all its
answers) and every tree T' reached from it:
  * T' is well typed and has as many columns
  * the evaluator's answer for T' is an answer of T; for an exact rule, T's answer is also an answer of T'
  * SQLite's answer for the SQL printed from T' is an answer of T
T' is reached by one application of one rule (each rule at each place where it matches), and by random chains of up
to 6 applications, where the last rule applied is the one counted.
"""
import random
import sys
import time
from collections import Counter

from .algebra import Refused, cols, fits, tree_hash
from .evaluate import Overflow, admits, explain, run
from .gen import Gen
from .harness import connect, sqlite_rows
from .parse import lower
from .rules import RULES, applications
from .tosql import sql as to_sql


def check(original, base, after, name, exact, sch, db, conn, stats, bad, text):
    """One rewritten tree against the query's own tree. base: the Result of the original."""
    stats[name, "applications"] += 1
    try:
        a, b = cols(after, sch), cols(original, sch)        # a folded NULL is typed null where the original said int
        if len(a) != len(b) or any(not fits(x, y) for x, y in zip(a, b)):
            raise Refused("types", "other column types after the rewrite")
        res = run(after, db, sch)
    except Overflow:
        stats[name, "overflow, not compared"] += 1
        return True
    except Refused as e:
        res = None
        why = f"ill-typed: {e}"
    if res is not None:
        why = None
        if not admits(base, res.rows):
            why = "evaluator: " + explain(base, res.rows)
        elif exact and not admits(res, base.rows):
            why = "evaluator, backwards: " + explain(res, base.rows)
        else:
            got = sqlite_rows(conn, to_sql(after, sch))
            if isinstance(got, tuple):
                why = f"SQLite: {got[1]}"
            elif not admits(base, got):
                why = "SQLite: " + explain(base, got)
    if why is None:
        stats[name, "compared"] += 1
        return True
    stats[name, "failed"] += 1
    if len(bad) < 40:
        bad.append(f"[{name}] {text}\n    {why}\n    rewritten: {to_sql(after, sch) if res is not None else after}")
    return False


def run_cases(cases, seed, queries=6, walks=2, rules=None, stop_on_failure=False):
    stats, bad = Counter(), []
    rules = list((rules or RULES).values())
    exact = {r.name: r.exact for r in rules}
    for case in range(cases):
        r = random.Random(f"{seed}/r{case}")
        g = Gen(r, big=0.002)
        sch = g.schema()
        dbs = [g.data(sch) for _ in range(2)]
        conns = [connect(sch, db) for db in dbs]
        for _ in range(queries):
            text = g.query(sch)
            try:
                tree, _ = lower(text, sch)
            except Refused:
                continue
            stats["queries"] += 1
            bases = []
            for db in dbs:
                try:
                    bases.append(run(tree, db, sch))
                except Overflow:
                    bases.append(None)
            todo = [(name, new, exact[name]) for name, _, _, new in applications(tree, sch, rules)]
            for _ in range(walks):                             # random chains
                cur, ex, seen = tree, True, {tree_hash(tree)}
                for _ in range(6):
                    steps = [a for a in applications(cur, sch, rules) if tree_hash(a[3]) not in seen]
                    if not steps:
                        break
                    name, _, _, cur = r.choice(steps)
                    seen.add(tree_hash(cur))
                    ex = ex and exact[name]
                    todo.append((name, cur, ex))
            for name, new, ex in todo:
                for db, conn, base in zip(dbs, conns, bases):
                    if base is None:
                        stats[name, "overflow, not compared"] += 1
                    elif not check(tree, base, new, name, ex, sch, db, conn, stats, bad, text) and stop_on_failure:
                        return stats, bad
        for c in conns:
            c.close()
    return stats, bad


def table(stats, rules=None):
    """{rule: (applications, compared, failed)}"""
    return {name: (stats[name, "applications"], stats[name, "compared"], stats[name, "failed"]) for name in (rules or RULES)}


def main(argv):
    opt = {"--cases": 300, "--seed": 1}
    for i, a in enumerate(argv):
        if a in opt:
            opt[a] = int(argv[i + 1])
    t0 = time.time()
    stats, bad = run_cases(opt["--cases"], opt["--seed"])
    print(f"{stats['queries']} queries, each on 2 databases ({time.time() - t0:.1f} s)")
    print(f"{'rule':24}{'applications':>13}{'compared':>10}{'overflow':>10}{'failed':>8}  status")
    ok = True
    for name, (apps, compared, failed) in table(stats).items():
        print(f"{name:24}{apps:>13}{compared:>10}{stats[name, 'overflow, not compared']:>10}{failed:>8}  {RULES[name].status}")
        ok = ok and failed == 0 and compared > 0
    for b in bad[:6]:
        print("  ! " + b)
    print("ruletest: " + ("every rule was applied and no application changed the rows" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

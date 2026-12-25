"""Planted faults: each one goes into the evaluator, the parser, a side condition or a rewrite rule (through
planted.ACTIVE), and the check named beside it must then fail. First every check runs with nothing planted, at the
same size and seed, and must pass: a check that fails anyway would seem to catch everything.

    python3 -m sqlport.faults

Checks:  corners, random   harness.py (the evaluator and the parser against SQLite)
         rules             ruletest.py (rows before and after each rule, in the evaluator and in SQLite)
The wrong rules are the classic ones: each is right in two-valued logic, or for inner joins, or for sets.
"""
import sys
import time

from . import planted

FAULTS = [  # (name, check, what it does)
    ("not null is true", "random", "evaluator: NOT NULL gives 1"),
    ("and is two-valued", "random", "evaluator: NULL AND 1 gives 0 (seen only under NOT)"),
    ("in ignores null", "random", "evaluator: x IN (.., NULL) gives 0 when nothing matches (seen only under NOT)"),
    ("floor division", "corners", "evaluator: / rounds down, as Python's //"),
    ("mod sign of divisor", "corners", "evaluator: % has the divisor's sign, as Python's %"),
    ("sum of nothing is 0", "random", "evaluator: SUM over no rows gives 0, not NULL"),
    ("no row for no input", "random", "evaluator: an aggregate without GROUP BY gives no row for no input"),
    ("nulls sort last", "random", "evaluator: NULL sorts after every value"),
    ("distinct nulls differ", "random", "evaluator: DISTINCT keeps every row that has a NULL"),
    ("left join drops", "random", "evaluator: a LEFT JOIN drops left rows without a match"),
    ("equality binds like comparison", "corners", "parser: = on the level of <, the usual precedence"),
    ("order by prefers the column", "corners", "parser: ORDER BY a means the column a even when an output is named a"),
    ("push right filter through left join", "rules", "rule: Filter(p on R, L left join R) -> L left join Filter(p, R)"),
    ("push left ON through left join", "rules", "rule: an ON conjunct on L's columns of a LEFT join filters L"),
    ("associate across a left join", "rules", "rule: (A left join B) join C -> A left join (B join C)"),
    ("a = a is true", "rules", "rule: constant folding takes a = a for 1 (it is NULL for a NULL)"),
    ("drop NULL from an IN list", "rules", "rule: x IN (a, NULL) -> x IN (a), also under NOT"),
    ("DISTINCT removed without a key", "rules", "rule: Distinct(X) -> X whatever X is"),
    ("a key that may be NULL counts as a key", "rules", "side condition: a PRIMARY KEY or UNIQUE index with nullable columns counts as a key"),
    ("COUNT(col) as COUNT(*)", "rules", "rule: COUNT(c) -> COUNT(*) for a nullable c"),
    ("LIMIT pushed below a filter", "rules", "rule: Limit(n, Filter(p, X)) -> Filter(p, Limit(n, X))"),
    ("index range includes its bound", "rules", "rule: c < 5 served by an index range that includes 5"),
]
SIZE = {"corners": None, "random": 300, "rules": 400}
SEED = 7


def run_check(which, stop=True):
    """The number of mismatches of one check."""
    if which == "corners":
        from .harness import corners
        return corners(SEED)[0]["mismatch"]
    if which == "random":
        from .harness import random_part
        return random_part(SIZE[which], SEED)[0]["mismatch"]
    from .ruletest import run_cases
    stats, _ = run_cases(SIZE[which], SEED, stop_on_failure=stop)
    return sum(v for k, v in stats.items() if isinstance(k, tuple) and k[1] == "failed")


def main():
    ok = True
    for which in SIZE:
        t0 = time.time()
        n = run_check(which, stop=False)
        print(f"nothing planted, {which}: {'passes' if n == 0 else f'FAILS with {n} mismatches'} ({time.time() - t0:.1f} s)")
        ok = ok and n == 0
    caught = 0
    for name, which, what in FAULTS:
        planted.ACTIVE = name
        try:
            n = run_check(which)
        except Exception as e:                       # a fault may also crash a check: that is caught too, and said
            n = f"crash: {type(e).__name__}: {e}"
        finally:
            planted.ACTIVE = None
        hit = bool(n)
        caught += hit
        print(f"{'caught' if hit else 'MISSED'}  {name:42} by {which:8} {what}" + (f"  [{n}]" if isinstance(n, str) else ""))
        ok = ok and hit
    print(f"faults: {caught} of {len(FAULTS)} caught" + ("" if ok else " -- FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

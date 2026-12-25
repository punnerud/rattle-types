"""Planted faults: each fault goes into one rule of the lowering or of the reference evaluator, and some check must
then fail. The run first checks that every check passes with nothing planted, at the same size; a check that fails
anyway would seem to catch every fault.

Checks:
  harness   edge cases and random programs: the lowered tree in the reference evaluator against the Go binary, and
            the list of Go that must be refused by name (harness.py). With nothing planted, and for the faults that
            only the shared checker can show (CHECKED), also the checker's part: no obligation that it calls proved
            fails in a run, and none fails that it has no site for
  rules     the stated rules: the Language fields, the width of int that the dumper reports, the kind and the type
            that each parameter gets

    python3 -I goport/run.py faults [--programs N] [--runs N] [--seed N]
"""
import argparse
import json
import sys
import time

from . import godump
from .planted import ACTIVE

FAULTS = [  # (name, where it goes, what it breaks)
    ("shift masked", "golower", "the shift count masked by the width, as Java does: x << 64 is x, not 0"),
    ("floor for trunc", "golower", "/ and % lowered as floordiv and floormod"),
    ("int is 32 bits", "golower", "int and uint taken as 32 bits wide"),
    ("unsigned as signed", "golower", "every unsigned type wrapped as a signed one"),
    ("slice bound against len", "evaluate", "s[i:j] checked against len(s), not cap(s)"),
    ("conversion without wrap", "golower", "a conversion to a narrower integer type without the wrap"),
    ("unbounded", "golower", "no wrap at all: integers as in Python"),
    ("constants not exact", "golower", "a constant expression worked out again at run time, with wrapping"),
    ("negative index", "evaluate", "a negative index counted from the end, as in Python"),
    ("nil map write ok", "evaluate", "a store into a nil map taken as a store into an empty one"),
    ("map read fails", "golower", "m[k] lowered as Python's m[k], which fails on a missing key"),
    ("shadow merged", "golower", "a name declared again in an inner block taken as the outer variable"),
    ("array shared", "golower", "an array assigned, passed or returned without the copy"),
    ("range array live", "golower", "for range over an array without the copy that Go makes first"),
    ("tuple assign in sequence", "golower", "a, b = b, a lowered as a = b; b = a"),
    ("append always copies", "evaluate", "append never writes into the spare room of its first argument"),
    ("evaluation order ignored", "golower", "a statement that can fail in two ways lowered left to right, where gc does otherwise"),
    ("string as text", "golower", "a string parameter given the kind text (code points), not bytes"),
    ("alias facts kept", "shared checker", "a store through a pointer loses nothing that is known of the other places it may be"),
    ("struct shared", "golower", "a struct assigned, passed or returned without the copy: two names for one record"),
    ("pointer receiver by value", "golower", "x.M() with a pointer receiver given a copy of x: what the method writes is lost"),
    ("nil dereference unchecked", "golower", "p.f and *p lowered with no obligation that p is not nil"),
    ("method of another type", "golower", "x.M() resolved to the method M of another type than x's"),
]
CHECKED = {None, "alias facts kept", "nil dereference unchecked"}      # None: nothing planted

SNIPPET = """package main

type T struct{ x int }

func f(a int, b uint8, c bool, xs []int32, s string, m map[string]int64, arr [3]int16, u uint, p *T, t T, e error, ip *int) int { return a }
"""
EXPECT_KINDS = {"a": "int", "b": "int", "c": "bool", "xs": "list", "s": "bytes", "m": "map", "arr": "list", "u": "int",
                "p": "ref", "t": "ref", "e": "ref", "ip": "ref"}


def check_rules():
    from .golower import functions
    from .rules import language
    work = godump.SCRATCH / "faults"
    work.mkdir(parents=True, exist_ok=True)
    (work / "R.go").write_text(SNIPPET)
    dump = godump.dump_files([work / "R.go"])
    problems = []
    if dump["errors"]:
        return [f"Go refuses the snippet: {dump['errors'][:2]}"]
    f = functions(dump)[0][2]
    got = {p[0]: p[1] for p in f.params}
    if got != EXPECT_KINDS:
        problems.append(f"parameter kinds {got}")
    L = language(dump["header"])
    fields = (L.ints, L.index, L.bool_is_int, L.text_mod, getattr(L, "division", "trunc"))
    if fields != ("wrap", "from_start", False, "error", "trunc"):
        problems.append(f"Language fields {fields}")
    if not all(L.errors.get(k) for k in ("divisor", "index", "shift", "nil")):
        problems.append(f"a kind of obligation that Go is said not to panic on: {L.errors}")
    if f"int{dump['header']['int_bits']}" not in L.version:
        problems.append(f"the width of int is not in the version: {L.version}")
    return problems


# A listed disagreement that is one of these is a side effect of a fault more often than its direct evidence, so
# the direct kind (a run that differs, a proved obligation that failed) is shown first where there is one.
WHAT = ("'refused'", "lowered, and it is outside the subset", "the checker crashed", "('stuck'", "a failed obligation without a site",
        "PROVED, and it failed")


def check_harness(programs, runs, seed):
    from .harness import check, generate
    got = check(*generate(programs, runs, seed), tag="faults", checker=next(iter(ACTIVE), None) in CHECKED)
    st = got["stats"]
    n = len(got["disagreements"])
    kinds = {}
    for d in got["disagreements"]:          # what the listed ones are, so that a fault is not counted as caught by a side effect only
        k = next((w for w in WHAT if w in d), "the evaluator and Go differ")
        kinds[k] = kinds.get(k, 0) + 1
    first = sorted(got["disagreements"], key=lambda d: next((len(WHAT) - i for i, w in enumerate(WHAT) if w in d), -1))[:1]
    return [f"{st.get('disagree', 0)} of {st.get('compared', 0)} runs disagree, {st.get('model stuck', 0)} stuck, "
            f"{st.get('PROVED, and it failed', 0)} proved and failed, {st.get('failed obligations without a site', 0)} failed without a site; "
            f"the {n} listed: {sorted(kinds.items())}; first: {first}"[:900]] if n else []


def run_checks(a):
    out = {}
    for name, fn in (("rules", check_rules), ("harness", lambda: check_harness(a.programs, a.runs, a.seed))):
        try:
            out[name] = fn()
        except Exception as e:              # a fault may break the lowering or the build outright: that is caught too
            out[name] = [f"{type(e).__name__}: {e}"[:400]]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--programs", type=int, default=120)
    ap.add_argument("--runs", type=int, default=8)
    ap.add_argument("--seed", type=int, default=2)
    ap.add_argument("--only", action="append", default=[])
    a = ap.parse_args(argv)
    t0 = time.time()
    ACTIVE.clear()
    clean = run_checks(a)
    out = {"nothing planted": {k: v for k, v in clean.items()}, "faults": {}, "not caught": []}
    if any(clean.values()):
        out["verdict"] = "the checks fail with nothing planted: nothing below means anything"
        json.dump(out, sys.stdout, indent=1, default=repr)
        print()
        return 1
    for name, where, what in FAULTS:
        if a.only and name not in a.only:
            continue
        ACTIVE.clear()
        ACTIVE.add(name)
        try:
            got = run_checks(a)
        finally:
            ACTIVE.clear()
        by = [k for k, v in got.items() if v]
        out["faults"][name] = {"where": where, "what": what, "caught by": by, "first": next((v[0][:900] for v in got.values() if v), None)}
        if not by:
            out["not caught"].append(name)
    out["caught"] = f"{sum(1 for v in out['faults'].values() if v['caught by'])} of {len(out['faults'])}"
    out["seconds"] = round(time.time() - t0, 1)
    json.dump(out, sys.stdout, indent=1, default=repr)
    print()
    return 1 if out["not caught"] else 0


if __name__ == "__main__":
    sys.exit(main())

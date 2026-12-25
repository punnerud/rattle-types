"""Planted faults (DESIGN.md section 13, acceptance 4): each fault goes into one rule of the lowering (or, for the
order of a store, the evaluator), and some check must then fail. The run first checks that every check passes with
nothing planted, at the same reduced size; a check that fails anyway would seem to catch every fault.

Checks:
  harness     the edge cases and random programs: the lowered tree in the reference evaluator against compiled C,
              under the sanitizers and as a plain -O2 build (harness.py), and the claims of the lowering against the
              true lengths of the arrays that the harness hands over
  refusals    the snippets that must be refused, each under its stated name, and those that must be lowered
  checker     every lowered function through shared/check.py and the planner (patchtest.py): no obligation that is
              called proved may fail in a run, and every failed obligation must be a site. This is the check that sees
              a fault of the aliasing rule ("proved, and it failed") and a dereference without its obligation ("a
              failed obligation without a site"). The fault "alias kept" is planted in the shared checker itself, for
              the run only: State.written, which drops what is known of the places that a store may change, does nothing

    python3 -m cport.faults [--programs N] [--runs M]
"""
import argparse
import json
import sys
import time

from .planted import ACTIVE

FAULTS = [  # (name, where it goes, what it breaks)
    ("overflow as wrap", "clower.result_of", "signed overflow in + - *, unary minus, ++ and -- taken as a wrap: a Wrap, no obligation"),
    ("no promotion", "clower.binop", "char + char (and short, and the unsigned ones) computed at the narrow type, not as int"),
    ("unsigned compare", "clower.compare", "a comparison whose operands clang converts to unsigned taken on the signed values"),
    ("shift bound", "clower.binary", "the bound of a shift count off by one: a count equal to the width is let through"),
    ("least over -1", "clower.divide", "the least value / -1 and % -1 forgotten: no overflow obligation on a division"),
    ("wrong length", "clower.length", "the claimed length of an array parameter taken from another parameter"),
    ("floor mod", "clower.divide", "% taken as floor: the remainder with the sign of the divisor, as in Python"),
    ("no narrowing", "clower.conv", "a conversion to a narrower signed type keeps the value (no reduction modulo 2^N)"),
    ("bool as int", "clower.cond", "a conversion to _Bool keeps the value, without `!= 0`"),
    ("uninitialised read", "clower.reads", "a local that may be read before it is assigned is let through"),
    ("index before value", "evaluate.stmt", "a[i] = e checks the index before e is evaluated"),
    ("alias kept", "shared.check.State.written", "a fact about a field is kept across a store through another pointer that may be the same struct"),
    ("shared copy", "clower.local", "struct S c = s shares the record: C copies it"),
    ("no nil", "clower.member", "p->f and *p without the obligation that p is not NULL (no NonNil)"),
    ("by reference", "clower.call", "a struct passed by value is the caller's own record in the callee"),
]


def all_checks(programs, runs, fault=None):
    """{check: problems} with this fault planted (None: nothing)."""
    from shared import check as K
    from . import patchtest
    from .harness import refusals, run
    from .rules import SCRATCH
    ACTIVE.clear()
    if fault:
        ACTIVE.add(fault)
    written = K.State.written
    if fault == "alias kept":
        K.State.written = lambda self, cls=None, obj=None: None
    try:
        work = SCRATCH / "faults"
        got = run(programs, runs, 2, work=work)
        st = got["stats"]
        bad = got["disagreement count"]
        out = {"harness": [f"{bad} of {st['runs']} runs disagree; first: {got['disagreements'][:1]}"] if bad else [],
               "refusals": [str(x) for x in refusals(work / "refusals")] + [f"refused in the harness: {got['refused']}"] * bool(got["refused"])}
        try:
            checked = patchtest.programs(programs, runs, 2)
            out["checker"] = [f"{checked['problem count']} problems; first: {checked['problems'][:1]}"] if checked["problem count"] else []
        except Exception as e:                    # a planted fault may give a tree that the checker cannot read
            out["checker"] = [f"the checker step crashed: {type(e).__name__}: {e}"[:300]]
    finally:
        K.State.written = written
        ACTIVE.clear()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--programs", type=int, default=40)
    ap.add_argument("--runs", type=int, default=6)
    a = ap.parse_args()
    t = time.time()
    clean = all_checks(a.programs, a.runs)
    report = {"nothing planted": clean, "faults": []}
    if any(clean.values()):
        report["stopped"] = "a check fails with nothing planted"
    else:
        for name, where, what in FAULTS:
            got = all_checks(a.programs, a.runs, name)
            caught = [k for k, v in got.items() if v]
            report["faults"].append({"fault": name, "where": where, "what": what, "caught by": caught,
                                     "first problem": next((v[0][:400] for v in got.values() if v), None)})
    report["caught"] = sum(1 for f in report["faults"] if f["caught by"])
    report["planted"] = len(report["faults"])
    report["seconds"] = round(time.time() - t, 1)
    json.dump(report, sys.stdout, indent=1, default=str)
    print()
    sys.exit(0 if not report.get("stopped") and report["caught"] == report["planted"] else 1)


if __name__ == "__main__":
    main()

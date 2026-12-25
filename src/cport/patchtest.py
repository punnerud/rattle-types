"""The C lowering through the shared checker (DESIGN.md section 13, acceptance 2): the harness's edge cases and
random programs, each run in the reference evaluator (which harness.py holds against compiled C) with every
obligation watched. No obligation that the checker would prove may fail in a run, and every failed obligation must
be a site that the checker found.

This is what tests the aliasing rule of the record model (shared/check.py State.written): the programs write a field
through one pointer and read it through another, in runs where the two are one struct and in runs where they are
not, so a fact that the checker wrongly keeps across the write shows as "PROVED, and it failed". A dereference that
the lowering left without its obligation shows as "a failed obligation without a site".

"Proved" here is the helper's opinion (shared/prove.py Planner), as in tests/looser.py and javaport/patchtest.py:
more than AnTT accepts, so this is harder on the checker than the results need. AnTT is not run.

It also checks the patch's own border: a `Fits` node in a language where that kind never fails is refused, a
`given` fact enters a proof only with its assumption, and a false claim proves nothing true.

    python3 -B -m cport.patchtest [--programs N] [--runs M] [--seed S] [--antt N]
"""
import argparse
import collections
import dataclasses
import json
import random
import sys
import time

from shared import assume, check as K, prove as P, tree as T

if not hasattr(T, "Fits"):
    sys.exit("shared has no Fits node: run this against the patched copy (see the module docstring)")

from .cdump import Unit
from .clower import functions
from .evaluate import Run
from .harness import Gen, build, edge_cases
from .rules import ROOT, SCRATCH, language


def plans(f, lang):
    run = K.check(f, lang)
    p = P.Planner(run)
    return {key: p.plan(s) for key, s in run.sites.items()}, run


def programs(n_programs, runs, seed, batch=100):
    r = random.Random(seed)
    g = Gen(r)
    batches, cur = [edge_cases()], []
    for k in range(n_programs):
        c = g.program(k)
        c.inputs = [g.args(c) for _ in range(runs)]
        cur.append(c)
        if len(cur) == batch or k == n_programs - 1:
            batches.append(cur)
            cur = []
            g.reset()
    L = language()
    L.check()
    seen, status, grades, kinds, problems, times, why = (collections.Counter(), collections.Counter(), collections.Counter(),
                                                        collections.Counter(), [], [], collections.Counter())
    classes = collections.Counter()
    for i, cases in enumerate(batches):
        work = SCRATCH / "patchtest" / f"b{i}"
        work.mkdir(parents=True, exist_ok=True)
        (work / "funcs.c").write_text(__import__("cport.harness", fromlist=["PRELUDE"]).PRELUDE + "".join(c.source() for c in cases))
        unit = Unit(work / "funcs.c", out=work / "funcs.json")
        table = {name: f for name, _, f, _ in functions(unit) if f is not None}
        done = {}                                     # the plans of the functions before this one: a callee is among them
        for c in cases:
            f = table.get(c.name)
            if f is None:
                seen["refused"] += 1
                continue
            t = time.time()
            try:
                rs, run = plans(f, L)
            except Exception as e:
                seen["checker crashes"] += 1
                problems.append(("the checker crashed", c.name, f"{type(e).__name__}: {e}"[:200]))
                continue
            times.append(time.time() - t)
            done[c.name] = (rs, bool(getattr(run, "too_large", False)))
            seen["functions"] += 1
            seen["too large"] += bool(getattr(run, "too_large", False))
            seen["sites"] += len(rs)
            for (kind, _), x in rs.items():
                status[x.status] += 1
                kinds[f"{kind}: {x.status}"] += 1
                if x.status == "proved":
                    grades[assume.grade(x.assumptions)] += 1
                    seen["proved, trivial"] += bool(x.trivial)
                    for cls in {a[0] for a in x.assumptions}:
                        classes[cls] += 1
                elif x.status == "unknown":
                    why[x.reason[:70]] += 1
            for args in c.inputs:
                _, _, ev = c.evaluate(table, args)
                seen["runs"] += 1
                seen["runs that exercised aliasing"] += bool(ev.alias["same call"])
                for kind, at, held, fn in ev.watch:
                    if held:
                        continue
                    if fn != f.name:                  # inside a callee, on arguments its own inputs may never give it
                        other = done.get(fn)
                        seen["failed obligations inside a callee"] += 1
                        if other is not None and not other[1] and other[0].get((kind, at)) is not None and other[0][kind, at].status == "proved":
                            problems.append(("PROVED, and it failed in a call from " + c.name, fn, kind, at, repr(args)[:120]))
                        continue
                    seen["failed obligations"] += 1
                    x = rs.get((kind, at))
                    if getattr(run, "too_large", False):
                        continue
                    if x is None:
                        problems.append(("a failed obligation without a site", c.name, kind, at, repr(args)[:120]))
                    elif x.status == "proved":
                        problems.append(("PROVED, and it failed", c.name, kind, at, repr(args)[:120], x.assumptions))
                    elif x.status == "moved":
                        seen["moved, and it failed (the caller broke the precondition)"] += 1
                    else:
                        seen["unknown, and it failed"] += 1
    times.sort()
    return {"counts": dict(seen), "results": dict(status), "by kind": dict(sorted(kinds.items())),
            "proved, by grade": dict(grades), "proved, resting on an assumption of class": dict(classes), "unknown, why": why.most_common(8), "problems": problems[:10],
            "problem count": len(problems), "median s": round(times[len(times) // 2], 4) if times else None,
            "p95 s": round(times[int(len(times) * .95)], 4) if times else None}


BORDER = r"""
int total(int n, int xs[static n]) { int s = 0; for (int i = 0; i < n; i++) s ^= xs[i]; return s; }
int first(int n, int xs[static n]) { return xs[0]; }
int last(int n, int xs[static n]) { return xs[n - 1]; }
int plain(int n, int *xs) { return xs[0]; }
int half(int a) { return a / 2 + 1; }
int twice(int a) { return a + a; }
int small(signed char a) { return a + a; }
int guarded(int a) { if (a < 1000 && a > -1000) return a * 1000; return 0; }
int quotient(int a, int b) { if (b > 0) return a / b; return 0; }
int shifted(int a, int b) { if (b >= 0 && b < 31 && a >= 0 && a < 2) return a << b; return 0; }
"""
EXPECT = {  # function -> {kind: the statuses allowed for its sites of that kind}
    "total": {"index": {"proved"}},
    "first": {"index": {"proved"}},
    "last": {"index": {"proved"}, "overflow": {"proved"}},                 # n - 1 cannot overflow: n >= 1 at entry
    "plain": {"index": {"unknown", "moved"}},                              # no claim about the length: never proved
    "half": {"overflow": {"unknown"}, "divisor": {"proved"}},              # a / 2 has no lemma yet, so + 1 is unknown
    "twice": {"overflow": {"unknown", "moved"}},
    "small": {},                                                           # char + char cannot leave int: no site
    "guarded": {"overflow": {"proved"}},
    "quotient": {"divisor": {"proved"}, "overflow": {"unknown", "moved"}},  # the branch b == -1 is dead; not seen as such
    "shifted": {"shift": {"proved", "unknown"}},                           # counts proved; a << b has no term
}


def border():
    """What the patch must and must not do, on functions small enough to read."""
    work = SCRATCH / "patchtest" / "border"
    work.mkdir(parents=True, exist_ok=True)
    (work / "b.c").write_text(BORDER)
    unit = Unit(work / "b.c", out=work / "b.json")
    L = language()
    out, problems = {}, []
    trees = {name: f for name, _, f, _ in functions(unit)}
    for name, f in trees.items():
        rs, run = plans(f, L)
        out[name] = sorted((kind, x.status, assume.grade(x.assumptions) if x.status == "proved" else "") for (kind, _), x in rs.items())
        for (kind, _), x in rs.items():
            if kind == "index" and isinstance(next((n for n in T.walk(f.body) if n.at == x.at), None), T.Fits):
                continue                              # the bound of the declared array: moved to the caller
            if x.status not in EXPECT[name].get(kind, {x.status} if kind == "shift" else set()):
                problems.append(f"{name}: a site of kind {kind} is {x.status}, expected one of {sorted(EXPECT[name].get(kind, ()))}")
            if x.status == "proved" and name in ("total", "first", "last") and kind == "index" \
                    and not any("at least" in str(a) for a in x.assumptions):
                problems.append(f"{name}: an index proved without the declared length among its assumptions: {x.assumptions}")
            if x.status == "proved" and not x.trivial and assume.grade(x.assumptions) == "none" and name not in ("small",):
                problems.append(f"{name}: a proof that rests on a parameter's width lists no assumption")
    # a false claim: the same function with the length taken from nowhere must not prove the index
    f = trees["total"]
    g = dataclasses.replace(f, given=tuple(x for x in f.given if not isinstance(x[1], T.Prim)))
    rs, _ = plans(g, L)
    if any(x.status == "proved" for (kind, _), x in rs.items() if kind == "index"):
        problems.append("total: the index is proved without the claim about the length")
    # a Fits node in a language where the kind never fails is refused
    from pyport import lang as pylang
    try:
        K.check(trees["twice"], pylang.PYTHON)
        problems.append("Python's checker took a tree with a Fits node")
    except T.Unsupported:
        pass
    # a given fact that is no comparison of numbers is refused
    bad = dataclasses.replace(f, given=(("ge", T.Name("xs", "local"), T.Const(0), ("declared", "nonsense")),))
    try:
        K.check(bad, L)
        problems.append("a given fact about a list itself was taken")
    except T.Unsupported:
        pass
    return {"results": out, "problems": problems}


def through_antt(n_programs, seed):
    """AnTT as the judge: the border functions and the first random programs, each obligation's theorems checked by
    AnTT's kernel (shared/prove.results). A result that the helper expected and AnTT does not accept is `unknown`."""
    import os
    antt = P.Antt(str(SCRATCH / "patchtest" / "antt"), str(ROOT), low=["/usr/sbin/taskpolicy", "-b"])
    antt.env["ANTT_CACHE_DIR"] = str(SCRATCH / "antt-cache")
    if not os.path.exists(antt.antt):
        return {"skipped": "no AnTT at " + antt.antt}
    L = language()
    work = SCRATCH / "patchtest" / "antt-src"
    work.mkdir(parents=True, exist_ok=True)
    g = Gen(random.Random(seed))
    cases = [g.program(k) for k in range(n_programs)]
    (work / "b.c").write_text(BORDER)
    (work / "p.c").write_text(__import__("cport.harness", fromlist=["PRELUDE"]).PRELUDE + "".join(c.source() for c in cases))
    status, helper, n, refused, times = collections.Counter(), collections.Counter(), 0, collections.Counter(), []
    for file in ("b.c", "p.c"):
        unit = Unit(work / file, out=work / "x.json")
        for name, _, f, _ in functions(unit):
            if f is None:
                continue
            before, _ = plans(f, L)
            t = time.time()
            rs, run, planner, yes = P.results(f, L, antt, "CPort")
            times.append(time.time() - t)
            n += 1
            for key, x in rs.items():
                status[x.status] += 1
                helper[before[key].status] += 1
                if x.status != before[key].status:
                    refused[f"{before[key].status} -> {x.status}: {x.reason[:60]}"] += 1
    times.sort()
    return {"functions": n, "the helper's opinion": dict(helper), "with AnTT as the judge": dict(status),
            "changed by AnTT": dict(refused), "kernel": getattr(antt, "build", None),
            "median s": round(times[len(times) // 2], 3) if times else None, "max s": round(times[-1], 2) if times else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--programs", type=int, default=300)
    ap.add_argument("--runs", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--antt", type=int, default=0, help="random programs to send through AnTT too (0: none)")
    a = ap.parse_args()
    t = time.time()
    out = {"border": border(), "programs": programs(a.programs, a.runs, a.seed), "seconds": None}
    if a.antt:
        out["antt"] = through_antt(a.antt, a.seed)
    out["seconds"] = round(time.time() - t, 1)
    json.dump(out, sys.stdout, indent=1, default=str)
    print()
    sys.exit(1 if out["border"]["problems"] or out["programs"]["problem count"] else 0)


if __name__ == "__main__":
    main()

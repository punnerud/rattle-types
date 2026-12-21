"""The JVM lowering through the shared checker WITH javaport/shared-changes.patch applied (DESIGN.md section 13,
acceptance 2): random programs and edge cases, each run in the reference evaluator (which harness.py holds against the
JVM) with every obligation watched. No obligation that the checker would prove may fail in a run.

"Proved" here is the helper's opinion (shared/prove.py Planner), as in tests/looser.py: more than AnTT accepts, so
this is harder on the checker than the results need. AnTT is not run.

Run it against a copy of the repository with the patch in (scratch/javaport/patched), never the shared part in place:
    cd scratch/javaport/patched && PYTHONPATH=.:../../.. python3 -m javaport.patchtest [--programs N] [--corpus N]
"""
import argparse
import collections
import json
import random
import sys
import time

from shared import check as K, prove as P, tree as T

if not hasattr(T, "Wrap"):
    sys.exit("shared has no Wrap node: run this against the patched copy (see the module docstring)")

from .evaluate import Run
from .harness import EDGE, Gen, fix_aug, java_sources, kotlin_sources, lowered
from .jvm_run import SCRATCH
from .rules import language


def plans(f, lang):
    run = K.check(f, lang)
    p = P.Planner(run)
    return {key: p.plan(s) for key, s in run.sites.items()}, run


def programs(n_programs, runs, seed):
    r = random.Random(seed)
    g = Gen(r)
    progs = [fix_aug(g.program()) for _ in range(n_programs)]
    inputs = [[g.args() for _ in range(runs)] for _ in progs]
    edge_inputs = {name: ins for name, _, _, _, ins in EDGE}
    out = {}
    for lang_name in ("java", "kotlin"):
        work = SCRATCH / "patchtest" / lang_name
        work.mkdir(parents=True, exist_ok=True)
        src = work / ("G.java" if lang_name == "java" else "G.kt")
        src.write_text(java_sources(EDGE, progs) if lang_name == "java" else kotlin_sources(EDGE, progs))
        trees = lowered(lang_name, src)
        L = language(lang_name, "21" if lang_name == "java" else "2.5")
        seen = collections.Counter()
        status = collections.Counter()
        problems = []
        for name, f in trees.items():
            ins = edge_inputs.get(name) or inputs[int(name[1:])]
            rs, run = plans(f, L)
            seen["functions"] += 1
            seen["sites"] += len(rs)
            for x in rs.values():
                status[x.status] += 1
            for args in ins:
                ev = Run(f)
                ev.call([list(a) if isinstance(a, list) else a for a in args])
                seen["runs"] += 1
                for kind, at, held in ev.watch:
                    if kind == "shift" or held:
                        continue
                    seen["failed obligations"] += 1
                    x = rs.get((kind, at))
                    if x is None:
                        problems.append(("a failed obligation without a site", name, kind, at, args))
                        continue
                    if x.status == "proved":
                        problems.append(("PROVED, and it failed", name, kind, at, args, x.assumptions))
                    elif x.status == "moved":
                        seen["moved, and it failed (the caller broke the precondition?)"] += 1
        out[lang_name] = {"counts": dict(seen), "results": dict(status), "problems": problems[:10], "problem count": len(problems)}
    return out


def corpus(n_methods):
    """The helper's opinion on the obligations of java.base methods with a site, on a fixed sample."""
    from .jlower import functions
    from .jvm_run import dump_java
    files = sorted((SCRATCH / "corpus" / "jdk21").rglob("*.java"))
    r = random.Random(20261220)
    r.shuffle(files)
    _, recs = dump_java(files[:400])
    L = language("java", "21")
    status, why, n, crashes, t0 = collections.Counter(), collections.Counter(), 0, [], time.time()
    times = []
    for rec in recs:
        if n >= n_methods or not rec["ok"]:
            continue
        for name, m, f, _ in functions(rec["tree"]):
            if n >= n_methods:
                break
            if not any(isinstance(x, (T.Item,)) or isinstance(x, T.Op) and x.op in T.DIVISIONS for x in T.walk(f.body)):
                continue
            n += 1
            t = time.time()
            try:
                rs, _ = plans(f, L)
            except Exception as e:
                crashes.append(f"{name}: {type(e).__name__}: {e}"[:200])
                continue
            times.append(time.time() - t)
            for x in rs.values():
                status[x.status] += 1
                if x.status == "unknown":
                    why[x.reason[:80]] += 1
    times.sort()
    return {"methods with a site": n, "results": dict(status), "unknown, why": why.most_common(12), "crashes": crashes[:5],
            "crash count": len(crashes), "median s": round(times[len(times) // 2], 4) if times else None,
            "p95 s": round(times[int(len(times) * .95)], 4) if times else None, "seconds": round(time.time() - t0, 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--programs", type=int, default=300)
    ap.add_argument("--runs", type=int, default=12)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--corpus", type=int, default=0)
    a = ap.parse_args()
    out = {"programs": programs(a.programs, a.runs, a.seed)}
    if a.corpus:
        out["corpus"] = corpus(a.corpus)
    json.dump(out, sys.stdout, indent=1, default=str)
    print()


if __name__ == "__main__":
    main()

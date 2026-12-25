"""Coverage on real code: the share of the functions of Go's own standard library (GOROOT/src) that the subset
lowers, and why the others are refused. Parse and type-check only: nothing of the library is built or run.

The population is every function and method declaration with a body in the non-test files that go/build selects for
this platform (no cmd/, no testdata, no package main, cgo off; src/vendor is in). A seeded sample of it is type-checked by
go/types (the packages it imports are checked from source) and lowered. A function is counted as lowered only if the
lowering gave a tree and no reason. Each refused function counts once for every different reason it has.

The lowered functions then go through the shared checker, which is the patch (Wrap, Reslice, cap, append) on code
that nobody wrote for it: counted are the helper's opinions and any crash.

    python3 -I goport/run.py coverage [--sample 3000] [--seed 20261221] [--no-checker]
"""
import argparse
import collections
import json
import random
import sys
import time

from . import godump
from .golower import CRASH, functions
from .proposed import PATCHED
from .rules import language


def population():
    header, packages = godump.dump_list()
    every = []
    for p in packages:
        for file, line, name, recv, body in p["funcs"]:
            if body:
                every.append((p["pkg"], file, line, name, recv))
    every.sort()
    return header, len(packages), every


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=20261221)
    ap.add_argument("--no-checker", action="store_true")
    ap.add_argument("--examples", type=int, default=25)
    a = ap.parse_args(argv)
    t0 = time.time()
    header, n_packages, every = population()
    sample = random.Random(a.seed).sample(every, min(a.sample, len(every)))
    picks = collections.defaultdict(list)
    for pkg, file, line, name, recv in sample:
        picks[pkg].append(f"{file}:{line}")
    t1 = time.time()
    _, records = godump.dump_pick(picks, godump.SCRATCH / "coverage")
    t2 = time.time()
    counts, why, alone, kinds = collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
    status, unknown, crashes, examples, type_errors = collections.Counter(), collections.Counter(), [], [], 0
    lang, low_crashes = language(header), collections.Counter()
    for rec in records:
        rec["header"] = header
        type_errors += bool(rec["errors"])
        for name, fn, f, reasons in functions(rec, crashes=True):
            counts["dumped"] += 1
            crash = [r for r in reasons if r.startswith(CRASH)]
            if crash:
                counts["lowering crashed"] += 1
                low_crashes[crash[0][:160]] += 1
                continue
            method = bool(fn["sig"].get("recv"))
            kinds["methods" if method else "functions"] += 1
            if f is None:
                for r in reasons:
                    why[r] += 1
                if len(reasons) == 1:
                    alone[next(iter(reasons))] += 1
                continue
            counts["lowered"] += 1
            kinds["lowered methods" if method else "lowered functions"] += 1
            if len(examples) < a.examples:
                examples.append(name)
            if a.no_checker or not PATCHED:
                continue
            from .harness import plans
            try:
                got = plans(f, lang)
            except Exception as e:
                crashes.append(f"{name}: {type(e).__name__}: {e}"[:200])
                continue
            if got is None:
                counts["too large for the checker"] += 1
                continue
            counts["checked"] += 1
            for x in got.values():
                status[x.status] += 1
                if x.status == "unknown":
                    unknown[str(x.reason)[:90]] += 1
    n = counts["dumped"]
    out = {
        "go": header, "packages": n_packages, "functions with a body": len(every), "sample": len(sample), "seed": a.seed,
        "sampled functions that the dumper gave back": n, "packages of the sample": len(records),
        "packages with a type error (their functions are still counted)": type_errors,
        "lowered": counts["lowered"], "share lowered": round(counts["lowered"] / n, 4) if n else None,
        "the lowering crashed (a fault of goport, counted as not lowered)": counts["lowering crashed"],
        "lowering crashes": low_crashes.most_common(10),
        "by kind": dict(kinds),
        "refused, by reason (functions that have the reason)": why.most_common(40),
        "refused for one reason only": alone.most_common(15),
        "checker on the lowered functions": {"checked": counts["checked"], "too large": counts["too large for the checker"],
                                             "obligations": dict(status), "unknown, why": unknown.most_common(10),
                                             "crashes": crashes[:5], "crash count": len(crashes)},
        "lowered, examples": examples,
        "seconds": {"list": round(t1 - t0, 1), "type check and dump": round(t2 - t1, 1), "lower and check": round(time.time() - t2, 1)},
    }
    json.dump(out, sys.stdout, indent=1, default=repr)
    print()


if __name__ == "__main__":
    main()

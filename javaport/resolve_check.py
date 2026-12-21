"""Calls through the shared checker: the call programs of javaport/harness.py, each unit checked by shared/check.py
with the interfaces of the units that it calls (shared/project.py, with resolve.Project as its adapter), and run in
the reference evaluator with every obligation watched, in the entry and in every unit below it.

No obligation that the helper would prove may fail in a run, in any unit. "Proved" is the helper's opinion
(shared/prove.py Planner), as in patchtest.py; AnTT is not run. The harness holds the evaluator against the JVM on the
same programs (python3 -m javaport.harness --lang java-calls).

    python3 -m javaport.resolve_check [--programs N] [--runs M] [--seed S]
    python3 -m javaport.resolve_check --trees [folder]

--trees: does javac's attribution leave the tree as the parser made it? Every file of the corpus (default: java.base)
is dumped twice, by TreeDump (parse only) and by AttrDump, and the two trees are compared once the fields that AttrDump
adds, and the members and statements that javac adds (marked "gen"), are taken out.
"""
import argparse
import collections
import json
import sys
import time

from shared import check as K, project as SP, prove as P, tree as T
from . import resolve
from .evaluate import Run
from .harness import call_programs, call_sources
from .jvm_run import SCRATCH
from .rules import language


ADDED = ("ty", "cv", "sym", "call", "cls", "gen")


def plain(x):
    """An attributed tree without what attribution added."""
    if isinstance(x, dict):
        return {k: plain(v) for k, v in x.items() if k not in ADDED and not (k == "varargs" and x.get("k") == "NEW_CLASS")}
    if isinstance(x, list):
        return [plain(v) for v in x if not (isinstance(v, dict) and v.get("gen"))]
    return x


def differences(a, b, out, path=""):
    """Every place where two trees differ, not only the first: (the last two steps of the path, what differs)."""
    if type(a) is not type(b):
        out.append((path, f"{type(a).__name__} / {type(b).__name__}"))
    elif isinstance(a, dict):
        if a.get("k") != b.get("k"):
            out.append((path, f"{a.get('k')} / {b.get('k')}"))
            return
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                differences(a.get(k), b.get(k), out, f"{path}/{a.get('k')}.{k}")
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append((path, f"{len(a)} / {len(b)} items"))
            return
        for x, y in zip(a, b):
            if x != y:
                differences(x, y, out, path)
    elif a != b:
        out.append((path, "value"))


def trees(folder):
    import hashlib
    import re
    from .jvm_run import dump_java
    t0 = time.time()
    digest = lambda x: hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()
    files, patch = resolve.corpus(folder)
    h1, parsed = dump_java(files)
    parsed = {r["file"]: digest(r["tree"]) for r in parsed}    # hashes only: the trees of java.base do not fit in memory
    h2, attributed = resolve.dump_attributed(files, patch)
    seen, differ = collections.Counter(), {}
    for r in attributed:
        seen["files"] += 1
        a = plain(r["tree"])
        if digest(a) == parsed[r["file"]]:
            seen["files with the same tree"] += 1
        else:
            differ[r["file"]] = a
    where, examples = collections.Counter(), {}
    if differ:
        _, again = dump_java(sorted(differ))
        for r in again:
            out = []
            differences(differ[r["file"]], r["tree"], out)
            for path, what in out:
                place = "/".join(path.split("/")[-2:]) + ": " + what
                where[place] += 1
                examples.setdefault(place, r["file"].rpartition("/")[2] + " " + path[-160:])
    json.dump({"parser": h1, "attribution": h2.get("attribution"), "counts": dict(seen),
               "every difference, by place (attributed / parsed)": where.most_common(),
               "an example of each": examples, "seconds": round(time.time() - t0, 1)}, sys.stdout, indent=1)
    print()


def main(argv=None):
    if "--trees" in sys.argv:
        rest = [a for a in sys.argv[1:] if not a.startswith("--")]
        return trees(rest[0] if rest else SCRATCH / "corpus" / "jdk21")
    ap = argparse.ArgumentParser()
    ap.add_argument("--programs", type=int, default=100)
    ap.add_argument("--runs", type=int, default=8)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    t0 = time.time()
    programs, inputs = call_programs(a.programs, a.runs, a.seed + 1000003)
    work = SCRATCH / "resolvecheck"
    work.mkdir(parents=True, exist_ok=True)
    src = work / "GC.java"
    src.write_text(call_sources(programs))
    adapter, recs = resolve.project_of([src])
    assert all(r["ok"] for r in recs), [r["errors"] for r in recs]
    lang = language("java", "21")
    project = SP.Project(adapter, lang)
    seen, status, problems, crashes = collections.Counter(), collections.Counter(), [], []
    plans = {}

    def plan(fn):
        """{site: result} of a unit, checked with the interfaces of what it calls; None if the checker fails on it."""
        if fn not in plans:
            try:
                f = adapter.tree(fn)
                project.interface(fn)
                run = K.check(f, lang, context=project.context(fn))
                planner = P.Planner(run)
                plans[fn] = {key: planner.plan(s) for key, s in run.sites.items()}
                seen["units checked"] += 1
                seen["sites"] += len(plans[fn])
                for x in plans[fn].values():
                    status[x.status] += 1
            except Exception as e:
                plans[fn] = None
                crashes.append(f"{fn}: {type(e).__name__}: {e}"[:300])
        return plans[fn]

    for p, ins in zip(programs, inputs):
        entry = f"GC:q{p['n']}(int,int,long,int[])"
        f = adapter.tree(entry)
        for args in ins:
            ev = Run(f, units=adapter.tree)
            ev.call([list(x) if isinstance(x, list) else x for x in args])
            seen["runs"] += 1
            for fn, kind, at, held in [(entry, *w) for w in ev.watch] + ev.inner:
                if kind == "shift" or held:
                    continue
                seen["failed obligations"] += 1
                rs = plan(fn)
                if rs is None:
                    continue
                x = rs.get((kind, at))
                if x is None:
                    problems.append(("a failed obligation without a site", fn, kind, at, args))
                elif x.status == "proved":
                    problems.append(("PROVED, and it failed", fn, kind, at, args, x.assumptions))
                elif x.status == "moved":
                    seen["moved, and it failed (a caller broke the precondition)"] += 1
        plan(entry)
    faces = collections.Counter()
    for fn, face in project.faces.items():
        what = face.status if not face.known() else f"known: {face.kind}" + (", with bounds" if face.value != (None, None) else "")
        faces[what] += 1
    used = collections.Counter()
    for fn, rs in plans.items():
        if rs is None:
            continue
        for x in T.walk(adapter.tree(fn).body):
            if isinstance(x, T.Call):
                face = project.faces.get(x.fn)
                used["call sites whose callee has a known interface" if face is not None and face.known() else
                     "call sites whose callee's interface says nothing"] += 1
    out = {"counts": dict(seen), "results": dict(status), "interfaces of the units reached": dict(faces), "calls": dict(used),
           "problems": problems[:10], "problem count": len(problems), "checker crashes": crashes[:10], "crash count": len(crashes),
           "attribution": adapter.header.get("attribution"), "seconds": round(time.time() - t0, 1)}
    json.dump(out, sys.stdout, indent=1, default=str)
    print()
    return out


if __name__ == "__main__":
    main()

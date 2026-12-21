"""Java and Kotlin with AnTT as the judge (javaport/anttjudge.py): a site is proved or moved only if AnTT's kernel
admitted every theorem it rests on, as for Python in survey/measure.py. The helper's opinion is counted beside it,
and every site where the helper planned a proof that AnTT refused is listed.

  programs   the harness's edge cases, a few probes aimed at the new nodes, and random programs. Each function is
             judged, then run on its inputs both in the reference evaluator (every obligation watched) and on the
             real JVM. A run counts only if the two agree on its value or its exception. No site that AnTT admitted
             may fail in such a run; the sites that the runs reached are counted
  corpus     methods of java.base (JDK 21's src.zip) or functions of the Kotlin stdlib that have a site, on a seeded
             sample. They are parsed and lowered only, never run. --whole: only those lowered with no Unknown node
  faults     each fault of anttjudge.FAULTS planted in turn, on the probes, the edge cases and a few random programs:
             it must be refused by AnTT (more disagreements than with nothing planted) or caught by a run (a site
             that AnTT admitted fails on the JVM)

    python3 -m javaport.anttcheck programs [--lang java,kotlin] [--programs 300] [--runs 12] [--seed 1] [--batch 300]
    python3 -m javaport.anttcheck corpus   [--lang java,kotlin] [--corpus 300] [--whole] [--batch 300]
    python3 -m javaport.anttcheck faults   [--lang java,kotlin] [--programs 40] [--runs 6] [--seed 2]

--batch 0 gives every function its own runs of AnTT (nothing is gathered ahead). Everything is written under
scratch/anttjvm/. The shared part must have Wrap (javaport/shared-changes.patch, in the repository since 64b167a).
"""
import argparse
import collections
import hashlib
import json
import random
import subprocess
import sys
import time
from pathlib import Path

from shared import tree as T

if not hasattr(T, "Wrap"):
    sys.exit("shared has no Wrap node: javaport/shared-changes.patch is not in")

from . import anttjudge as J
from .evaluate import Run
from .harness import EDGE, KLIB, Gen, JVM, compile_kotlin, fix_aug, java_sources, kotlin_sources, lowered, same
from .jvm_run import HERE, SCRATCH as JSCRATCH, TMP, env, jdk21
from .rules import language

I32 = 2**31
# ---- probes: (name, Java body, Kotlin body, parameter types, inputs), as harness.EDGE. Each is aimed at one new node.
# A long parameter is `a` (or `b`), the array is `xs`.
PROBES = [
    # Wrap: 2^31 does not fit an int; (int) of it is the smallest int, which is no index. (The guards come after the
    # cast and name both numbers: the helper closes a path that cannot be taken only if the goal's numbers reach it.)
    ("q_wrapfit", "int[] t = new int[4]; int x = (int) a; if (x != a) { if (a >= 0 && a <= 2147483648L) return t[x]; } return 0;",
     "val t = IntArray(4); val x = a.toInt(); if (x.toLong() != a) { if (a >= 0 && a <= 2147483648L) return t[x] }; return 0", "l",
     [(I32,), (I32 - 1,), (6,), (-1,), (2**40 + 9,)]),
    # Wrap, where the range is needed to the last number: a byte that is not negative is an index into 128 items
    ("q_wraptop", "int[] t = new int[128]; byte x = (byte) a; if (x >= 0) return t[x]; return 0;",
     "val t = IntArray(128); val x = a.toByte(); if (x >= 0) return t[x.toInt()]; return 0", "i", [(127,), (-128,), (128,), (1000,)]),
    ("q_chartop", "int[] t = new int[65536]; char x = (char) a; return t[x];",
     "val t = IntArray(65536); val x = a.toChar(); return t[x.code]", "i", [(65535,), (-1,), (65536,), (0,)]),
    # index from the start: i < length is not enough
    ("q_indexlow", "if (a < xs.length) return xs[a]; return 0;", "if (a < xs.size) return xs[a]; return 0", "ai",
     [([1, 2, 3], -1), ([1, 2, 3], 2), ([1, 2, 3], 3), ([], -5)]),
    ("q_indexboth", "if (0 <= a && a < xs.length) return xs[a]; return 0;", "if (0 <= a && a < xs.size) return xs[a]; return 0", "ai",
     [([1, 2, 3], -1), ([1, 2, 3], 2), ([1, 2, 3], 3), ([], 0)]),
    # truncating remainder and division: -1 % 4 is -1, and -1 / 2 is 0
    ("q_truncrem", "int r = a % 4; if (xs.length >= 4) return xs[r]; return 0;", "val r = a % 4; if (xs.size >= 4) return xs[r]; return 0", "ai",
     [([1, 2, 3, 4], -1), ([1, 2, 3, 4], 7), ([1, 2, 3, 4], -8), ([1], 2)]),
    ("q_truncdiv", "int s = (short) a; return 7 / (s / 2 * 2 - s - 1);", "val s = a.toShort().toInt(); return 7 / (s / 2 * 2 - s - 1)", "i",
     [(-1,), (-7,), (6,), (7,), (0,)]),
    ("q_floorrem", "int r = Math.floorMod(a, 4); if (xs.length >= 4) return xs[r]; return 0;",
     "val r = a.mod(4); if (xs.size >= 4) return xs[r]; return 0", "ai", [([1, 2, 3, 4], -1), ([1, 2, 3, 4], 7), ([1], 2)]),
]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def code():
    """The files that decide a result, by hash: said with every number."""
    names = ("anttcheck.py", "anttjudge.py", "jlower.py", "klower.py", "evaluate.py", "harness.py", "rules.py")
    out = {n: sha(HERE / n) for n in names}
    shared = Path(T.__file__).resolve().parent               # the shared part that this process runs, which may be a copy
    out.update({f"shared/{n}": sha(shared / n) for n in ("check.py", "prove.py", "demand.py", "linear.py", "tree.py")})
    out["shared is"] = str(shared)
    return out


def build(lang_name, tag, cases, progs):
    """The source of the cases and programs, lowered and compiled: ({name: tree}, class folder, class name)."""
    work = J.SCRATCH / tag / lang_name
    work.mkdir(parents=True, exist_ok=True)
    text = java_sources(cases, progs) if lang_name == "java" else kotlin_sources(cases, progs)
    src = work / ("G.java" if lang_name == "java" else "G.kt")
    out = work / "classes"
    stamp = out / ".source"
    fresh = not (stamp.exists() and stamp.read_text() == text)
    src.write_text(text)
    if fresh:
        if lang_name == "java":
            out.mkdir(parents=True, exist_ok=True)
            subprocess.run(["taskpolicy", "-b", f"{jdk21()}/bin/javac", f"-J-Djava.io.tmpdir={TMP}", "-J-XX:ActiveProcessorCount=2",
                            "-d", str(out), str(src)], check=True, env=env(jdk21()))
        else:
            compile_kotlin(src, out)
        stamp.write_text(text)
    return lowered(lang_name, src), out, "G" if lang_name == "java" else "GKt"


def runs(trees, rows, calls, out, cls):
    """Every call in the evaluator and on the JVM. What the sites that AnTT admitted did in the runs."""
    st, problems = collections.Counter(), []
    reached, proved_checks = set(), 0
    jvm = JVM([out, KLIB / "kotlin-stdlib.jar"])
    try:
        for name, args in calls:
            f, row = trees[name], rows.get(name)
            ev = Run(f)
            mine = [list(a) if isinstance(a, list) else a for a in args]
            model = ev.call([list(a) if isinstance(a, list) else a for a in args])
            got = jvm.call(cls, name, mine)
            st["runs"] += 1
            if model[0] == "stuck" or not same(model, got):
                st["runs where the evaluator and the JVM disagree (not counted)"] += 1
                problems.append(("the evaluator and the JVM disagree", name, args, model, got))
                continue
            st["runs that agree with the JVM"] += 1
            st["runs in which the JVM threw"] += got[0] == "err"
            if row is None or row["large"]:
                continue
            sites = {(s["kind"], s["at"]): s for s in row["sites"]}
            for kind, at, held in ev.watch:
                if kind == "shift":                  # masked on the JVM: no obligation
                    continue
                s = sites.get((kind, at))
                st["obligations met in runs"] += 1
                st["obligations that failed in runs"] += not held
                if s is None:
                    if not held:
                        problems.append(("a failed obligation without a site", name, kind, at, args))
                    continue
                if s["result"] == "proved":
                    reached.add((name, kind, at))
                    proved_checks += 1
                    if not held:
                        st["ADMITTED BY AnTT, AND IT FAILED ON THE JVM"] += 1
                        problems.append(("ADMITTED BY AnTT, and it failed", name, kind, at, args, s["assumes"]))
                elif not held:
                    st[f"failed in a run; the result was {s['result']}"] += 1
    finally:
        jvm.close()
    st["sites admitted by AnTT (proved) that a run reached"] = len(reached)
    st["times such a site was met in a run"] = proved_checks
    return dict(st), problems


def programs(lang_name, a, judge, tag, probes=True):
    r = random.Random(a.seed)
    g = Gen(r)
    progs = [fix_aug(g.program()) for _ in range(a.programs)]
    inputs = [[g.args() for _ in range(a.runs)] for _ in progs]
    cases = EDGE + (PROBES if probes else [])
    t0 = time.time()
    trees, out, cls = build(lang_name, tag, cases, progs)
    lang = language(lang_name, "21" if lang_name == "java" else "2.5")
    rows, crashes = J.judged(judge, trees, lang, a.batch)
    t1 = time.time()
    calls = [(name, args) for name, _, _, _, ins in cases for args in ins]
    calls += [(f"p{i}", args) for i, ins in enumerate(inputs) for args in ins]
    st, problems = runs(trees, rows, calls, out, cls)
    tally = J.Tally()
    for row in rows.values():
        tally.add(row)
    rep = tally.report(judge)
    rep.update({"runs": st, "problems": [repr(p)[:500] for p in problems[:10]], "problem count": len(problems),
                "checker crashes": crashes[:5], "crash count": len(crashes),
                "seconds": {"lower, check and AnTT": round(t1 - t0, 1), "runs": round(time.time() - t1, 1)}})
    return rep, rows


def corpus(lang_name, a, judge):
    """A seeded sample of real functions with a site. Parsed and lowered; never run."""
    t0 = time.time()
    r = random.Random(20261220)
    trees, whole = {}, set()
    if lang_name == "java":
        from .jlower import functions
        from .jvm_run import dump_java
        files = sorted((JSCRATCH / "corpus" / "jdk21").rglob("*.java"))
        r.shuffle(files)
        _, recs = dump_java(files[:a.files])
        items = ((name, f) for rec in recs if rec["ok"] for name, _, f, _ in functions(rec["tree"]))
        lang = language("java", "21")
    else:
        from .klower import kotlin_functions
        from .ktdump import dump
        files = sorted((JSCRATCH / "corpus" / "kt").rglob("*.kt"))
        r.shuffle(files)
        _, recs = dump(files[:a.files])
        items = ((name, f) for rec in recs if rec.get("ok") for name, f, _ in kotlin_functions(rec["tree"]))
        lang = language("kotlin", "2.5")
    seen = collections.Counter()
    for name, f in items:
        nodes = list(T.walk(f.body))
        seen["functions with a body"] += 1
        if not any(isinstance(x, T.Item) or isinstance(x, (T.Op, T.Aug)) and x.op in T.DIVISIONS for x in nodes):
            continue
        seen["with a site"] += 1
        clean = not any(isinstance(x, (T.Unknown, T.UnknownStmt)) for x in nodes)
        seen["with a site, lowered whole (no Unknown node)"] += clean
        if a.whole and not clean or len(trees) >= a.corpus:
            continue
        key = name if name not in trees else f"{name}#{seen['with a site']}"
        trees[key] = f
        if clean:
            whole.add(key)
    t1 = time.time()
    rows, crashes = J.judged(judge, trees, lang, a.batch)
    tally, clean = J.Tally(), J.Tally()
    for name, row in rows.items():
        tally.add(row)
        if name in whole:
            clean.add(row)
    rep = tally.report(judge)
    rep.update({"files read": min(a.files, len(files)), "in those files": dict(seen), "only functions lowered whole": bool(a.whole),
                "checker crashes": crashes[:5], "crash count": len(crashes),
                "seconds": {"parse and lower": round(t1 - t0, 1), "check and AnTT": round(time.time() - t1, 1)}})
    if not a.whole:
        part = clean.report(judge, examples=0)
        rep["of them, the functions lowered whole"] = {k: part[k] for k in ("functions", "sites", "with AnTT as the judge", "the helper's opinion",
                                                                           "disagreements (the helper planned a proof, AnTT refused, the site is unknown)")}
    return rep, rows


def faults(lang_name, a, judge):
    """Each fault planted in turn. Caught by AnTT: more disagreements than with nothing planted. Caught by a run: a
    site that AnTT admitted failed on the JVM."""
    def once(tag):
        rep, rows = programs(lang_name, a, judge, "faults")
        dis = {(name, s["kind"], s["at"]) for name, row in rows.items() for s in row["sites"] if s["reason"] == J.REFUSED}
        return rep, dis, set(judge.refused())
    clean, clean_dis, clean_refused = once("clean")
    out = {"nothing planted": {"disagreements": len(clean_dis), "problems": clean["problem count"], "results": clean["with AnTT as the judge"],
                               "first problems": clean["problems"][:3]}, "faults": {}}
    if clean["problem count"]:
        out["verdict"] = "the runs fail with nothing planted: nothing below means anything"
        return out
    for name, (what, where, _) in J.FAULTS.items():
        if "eslice" in name or "capacity" in name:       # Go's nodes: goport/anttcheck.py
            continue
        prior = set(judge.refused())
        undo = J.plant(name)
        try:
            rep, dis, refused = once(name)
        finally:
            undo()
        new_refused = sorted(refused - prior)
        by = (["AnTT refused"] if dis - clean_dis or new_refused else []) + (["a run on the JVM"] if rep["problem count"] else [])
        out["faults"][name] = {"what": what, "where": where, "caught by": by, "results": rep["with AnTT as the judge"],
                               "sites that AnTT refused and did not before": sorted(f"{n} {k}" for n, k, _ in dis - clean_dis)[:6],
                               "theorems that AnTT refused and did not before": len(new_refused),
                               "first such theorem": judge.texts.get(new_refused[0], "") if new_refused else None,
                               "admitted by AnTT and failed on the JVM": rep["runs"].get("ADMITTED BY AnTT, AND IT FAILED ON THE JVM", 0),
                               "first problems": [p for p in rep["problems"] if "ADMITTED" in p][:2]}
    out["caught"] = f"{sum(1 for v in out['faults'].values() if v['caught by'])} of {len(out['faults'])}"
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("programs", "corpus", "faults"))
    ap.add_argument("--lang", default="java,kotlin")
    ap.add_argument("--programs", type=int, default=None)
    ap.add_argument("--runs", type=int, default=None)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--corpus", type=int, default=300)
    ap.add_argument("--files", type=int, default=400, help="corpus: the files of the shuffled list that are read")
    ap.add_argument("--whole", action="store_true")
    ap.add_argument("--batch", type=int, default=300)
    ap.add_argument("--tag", default=None)
    a = ap.parse_args()
    small = a.what == "faults"
    a.programs = a.programs if a.programs is not None else 40 if small else 300
    a.runs = a.runs if a.runs is not None else 6 if small else 12
    a.seed = a.seed if a.seed is not None else 2 if small else 1
    out = {"what": a.what, "options": vars(a).copy(), "code": code()}
    for lang_name in a.lang.split(","):
        tag = (a.tag or f"{a.what}-LANG" + ("-whole" if a.whole else "") + ("" if a.batch else "-alone")).replace("LANG", lang_name)
        judge = J.Judge(tag, a.batch)
        if not judge.available:
            sys.exit("no AnTT at " + judge.antt.antt)
        t = time.time()
        if a.what == "programs":
            rep, rows = programs(lang_name, a, judge, tag)
        elif a.what == "corpus":
            rep, rows = corpus(lang_name, a, judge)
        else:
            rep, rows = faults(lang_name, a, judge), {}
        rep["AnTT"] = judge.cost()
        if rows:
            rep["AnTT"]["wall seconds per function"] = round(judge.wall / max(1, len(rows)), 4)
            rep["theorems that the flow asked for and AnTT refused"] = len(judge.refused())
            rep["such theorems, the first"] = [t_ for _, t_ in list(judge.refused().values())[:6]]
        rep["seconds, all"] = round(time.time() - t, 1)
        out[lang_name] = rep
        (J.SCRATCH / tag).mkdir(parents=True, exist_ok=True)
        with open(J.SCRATCH / tag / "rows.json", "w", encoding="utf-8") as f:
            json.dump({"rows": list(rows.values()), "refused": judge.refused()}, f, indent=1, default=str)
    json.dump(out, sys.stdout, indent=1, default=str)
    print()
    return 1 if any(isinstance(v, dict) and v.get("problem count") for v in out.values()) else 0


if __name__ == "__main__":
    sys.exit(main())

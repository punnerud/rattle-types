"""Go with AnTT as the judge (javaport/anttjudge.py, which knows no language): a site is proved or moved only if
AnTT's kernel admitted every theorem it rests on, as for Python in survey/measure.py. The helper's opinion is counted
beside it, and every site where the helper planned a proof that AnTT refused is listed.

  programs   the harness's edge cases, a few probes aimed at the new nodes (Wrap, truncating division, Reslice, cap,
             index from the start), and random programs. Each lowered function is judged, then run on its inputs both
             in the reference evaluator (every obligation watched) and in the real Go binary. A run counts only if the
             two agree on results, panic and arguments. No site that AnTT admitted may fail in such a run; the sites
             that the runs reached are counted
  corpus     the functions of a seeded sample of Go's standard library that lower whole (as coverage.py: parsed and
             type-checked only, never built or run), each judged
  faults     each fault of anttjudge.FAULTS planted in turn, on the probes, the edge cases and a few random programs:
             it must be refused by AnTT (more disagreements than with nothing planted) or caught by a run (a site
             that AnTT admitted fails in the Go binary)

    python3 -I goport/run.py anttcheck programs [--programs 400] [--runs 12] [--seed 1] [--batch 300]
    python3 -I goport/run.py anttcheck corpus   [--sample 3000] [--seed 20261221] [--batch 300]
    python3 -I goport/run.py anttcheck faults   [--programs 60] [--runs 6] [--seed 2]

--batch 0 gives every function its own runs of AnTT (nothing is gathered ahead). Everything is written under
scratch/anttjvm/ (Go's own caches as in godump.py).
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
from javaport import anttjudge as J

from . import godump, harness as H
from .evaluate import Run, encode
from .golower import CRASH, functions
from .proposed import PATCHED
from .rules import language

I32 = 2**31
A3 = [1, 2, 3]
# ---- probes: (name, parameters, results, body, inputs), as harness.EDGE. Each is aimed at one new node
PROBES = [
    # Wrap: 2^31 does not fit an int32; int32 of it is the smallest one, which is no index. (The guards come after
    # the conversion and name both numbers: the helper closes a path that cannot be taken only if the goal's numbers
    # reach it.)
    ("q_wrapfit", "a int64", ["int"], "var t [4]int; x := int32(a); if int64(x) != a { if a >= 0 && a <= 2147483648 { return t[x] } }; return 0",
     [(I32,), (I32 - 1,), (6,), (-1,), (2**40 + 9,)]),
    # Wrap, where the range is needed to the last number
    ("q_wraptop", "a int", ["int"], "var t [256]int; return t[uint8(a)]", [(255,), (-1,), (256,), (1000,)]),
    ("q_wraptop8", "a int", ["int"], "var t [128]int; x := int8(a); if x >= 0 { return t[x] }; return 0", [(127,), (-128,), (128,), (1000,)]),
    # index from the start: i < len is not enough
    ("q_indexlow", "xs []int, a int", ["int"], "if a < len(xs) { return xs[a] }; return 0", [(A3, -1), (A3, 2), (A3, 3), ([], -5)]),
    ("q_indexboth", "xs []int, a int", ["int"], "if 0 <= a && a < len(xs) { return xs[a] }; return 0", [(A3, -1), (A3, 2), (A3, 3), ([], 0)]),
    # truncating remainder and division: -1 % 4 is -1, and -1 / 2 is 0
    ("q_truncrem", "xs []int, a int", ["int"], "r := a % 4; if len(xs) >= 4 { return xs[r] }; return 0",
     [([1, 2, 3, 4], -1), ([1, 2, 3, 4], 7), ([1, 2, 3, 4], -8), ([1], 2)]),
    ("q_truncdiv", "a int", ["int"], "s := int(int16(a)); return 7 / (s/2*2 - s - 1)", [(-1,), (-7,), (6,), (7,), (0,)]),
    # Reslice: 0 <= lo <= hi <= cap
    ("q_reslice", "xs []int, a int, b int", ["int"], "if a >= 0 && b <= len(xs) { return len(xs[a:b]) }; return 0",
     [(A3, 2, 1), (A3, 1, 3), (A3, 0, 0), (A3, 3, 3)]),
    ("q_resliceok", "xs []int, a int, b int", ["int"], "if a >= 0 && a <= b && b <= len(xs) { return len(xs[a:b]) }; return 0",
     [(A3, 2, 1), (A3, 1, 3), (A3, 0, 0), (A3, 3, 3), (A3, -1, 2), (A3, 1, 4)]),
    ("q_reslicelen", "xs []int", ["int"], "return len(xs[:len(xs)])", [(A3,), ([],), (H.Cap([1, 2], 3),)]),
    # cap: not below the length, and nothing more
    ("q_capacity", "xs []int", ["int"], "if len(xs) == 3 { return len(xs[:4]) }; return 0", [(A3,), ([],), (H.Cap([1, 2, 3], 2),), ([1, 2, 3, 4, 5],)]),
]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def code():
    """The files that decide a result, by hash: said with every number."""
    out = {n: sha(godump.HERE / n) for n in ("anttcheck.py", "golower.py", "evaluate.py", "harness.py", "rules.py")}
    out["javaport/anttjudge.py"] = sha(J.ROOT / "javaport" / "anttjudge.py")
    shared = Path(T.__file__).resolve().parent               # the shared part that this process runs, which may be a copy
    out.update({f"shared/{n}": sha(shared / n) for n in ("check.py", "prove.py", "demand.py", "linear.py", "tree.py")})
    out["shared is"] = str(shared)
    return out


def build(a, tag):
    """The edge cases, probes and random programs as one Go file: lowered, and built with the driver."""
    programs, sigs, inputs = H.generate(a.programs, a.runs, a.seed)
    work = J.SCRATCH / tag / "go"
    work.mkdir(parents=True, exist_ok=True)
    st = collections.Counter()
    programs, refused = H.legal(programs, work)
    st["random programs that Go's type checker refused (dropped)"] = sum(refused.values())
    st["random programs"] = len(programs)
    text, _ = H.sources([(n, t) for n, t, _ in programs])
    src = work / "G.go"
    src.write_text(text)
    all_sigs = {**H.edge_sigs(), **{n: sigs[n] for n, _, _ in programs}}
    main = work / "main.go"
    main.write_text(H.driver(all_sigs))
    binary = godump.build([src, main], work / "bin" / "g")
    dump = godump.dump_files([src])
    if dump["errors"]:
        raise RuntimeError(f"Go refuses the final file: {dump['errors'][:3]}")
    trees = {}
    for name, _, f, why in functions(dump):
        if f is None:
            st["functions that the lowering refused (random programs: Go leaves the order of evaluation open)"] += 1
        else:
            trees[name] = f
    calls = [(name, args) for name, _, _, _, ins in H.EDGE for args in ins]
    calls += [(n, args) for n, _, _ in programs for args in inputs[n]]
    return trees, language(dump["header"]), binary, all_sigs, calls, st


def runs(trees, rows, binary, all_sigs, calls, timeout=900):
    """Every call in the evaluator and in the Go binary. What the sites that AnTT admitted did in the runs."""
    st, problems, todo, lines = collections.Counter(), [], [], []
    for name, args in calls:
        f = trees.get(f"main.{name}")
        if f is None:
            continue
        types = all_sigs[name][0]
        model_args = [H.to_model(x, t) for x, t in zip(args, types)]
        ev = Run(f, trees)
        model = ev.call(model_args)
        st["runs"] += 1
        if model[0] in ("open", "stuck"):
            st[f"runs not compared: the evaluator says {model[0]}"] += 1
            continue
        post = [encode(H.to_model(x, t)) if H.split_type(t)[0] == "array" else encode(m) for x, t, m in zip(args, types, model_args)]
        todo.append((name, args, model, post, list(ev.watch)))
        lines.append(f"{name}\t{json.dumps([H.to_json(x, t) for x, t in zip(args, types)])}\n")
    p = subprocess.run([*godump.LOW, str(binary)], input="".join(lines), capture_output=True, text=True, env=godump.env(), timeout=timeout)
    got = [json.loads(l) for l in p.stdout.splitlines()]
    if p.returncode != 0 or len(got) != len(todo):
        raise RuntimeError(f"the Go binary stopped after {len(got)} of {len(todo)} calls (exit {p.returncode}): {p.stderr[-1500:]}")
    reached, met = set(), 0
    for (name, args, model, post, watch), g in zip(todo, got):
        if not H.same(model, g, post, all_sigs[name]):
            st["runs where the evaluator and the Go binary disagree (not counted)"] += 1
            problems.append(("the evaluator and the Go binary disagree", name, args, (model[0], encode(model[1])), g))
            continue
        st["runs that agree with the Go binary"] += 1
        st["runs in which Go panicked"] += bool(g["p"])
        row = rows.get(f"main.{name}")
        if row is None or row["large"]:
            continue
        sites = {(s["kind"], s["at"]): s for s in row["sites"]}
        for kind, at, held in watch:
            s = sites.get((kind, at))
            st["obligations met in runs"] += 1
            st["obligations that failed in runs"] += not held
            if s is None:
                if not held:
                    problems.append(("a failed obligation without a site", name, kind, at, args))
                continue
            if s["result"] == "proved":
                reached.add((name, kind, at))
                met += 1
                if not held:
                    st["ADMITTED BY AnTT, AND IT FAILED IN THE GO BINARY"] += 1
                    problems.append(("ADMITTED BY AnTT, and it failed", name, kind, at, args, s["assumes"]))
            elif not held:
                st[f"failed in a run; the result was {s['result']}"] += 1
    st["sites admitted by AnTT (proved) that a run reached"] = len(reached)
    st["times such a site was met in a run"] = met
    return dict(st), problems


def programs(a, judge, tag):
    t0 = time.time()
    trees, lang, binary, all_sigs, calls, built = build(a, tag)
    rows, crashes = J.judged(judge, trees, lang, a.batch)
    t1 = time.time()
    st, problems = runs(trees, rows, binary, all_sigs, calls)
    tally = J.Tally()
    for row in rows.values():
        tally.add(row)
    rep = tally.report(judge)
    rep.update({"built": dict(built), "runs": st, "problems": [repr(p)[:500] for p in problems[:10]], "problem count": len(problems),
                "checker crashes": crashes[:5], "crash count": len(crashes),
                "seconds": {"build, lower, check and AnTT": round(t1 - t0, 1), "runs": round(time.time() - t1, 1)}})
    return rep, rows


def corpus(a, judge, tag):
    """The functions of a sample of the standard library that lower whole. Never built or run."""
    from .coverage import population
    t0 = time.time()
    header, n_packages, every = population()
    sample = random.Random(a.seed).sample(every, min(a.sample, len(every)))
    picks = collections.defaultdict(list)
    for pkg, file, line, name, recv in sample:
        picks[pkg].append(f"{file}:{line}")
    _, records = godump.dump_pick(picks, J.SCRATCH / tag / "coverage")
    trees, seen = {}, collections.Counter()
    for rec in records:
        rec["header"] = header
        for name, fn, f, reasons in functions(rec, crashes=True):
            seen["dumped"] += 1
            if f is None:
                seen["lowering crashed" if any(r.startswith(CRASH) for r in reasons) else "refused by the lowering"] += 1
                continue
            seen["lowered whole"] += 1
            trees[name if name not in trees else f"{name}#{seen['dumped']}"] = f
    t1 = time.time()
    rows, crashes = J.judged(judge, trees, language(header), a.batch)
    tally = J.Tally()
    for row in rows.values():
        tally.add(row)
    rep = tally.report(judge)
    rep.update({"go": header, "packages": n_packages, "functions with a body": len(every), "sample": len(sample), "seed": a.seed,
                "of the sample": dict(seen), "functions with a site": sum(1 for r in rows.values() if r["sites"]),
                "checker crashes": crashes[:5], "crash count": len(crashes),
                "seconds": {"list, type check, dump and lower": round(t1 - t0, 1), "check and AnTT": round(time.time() - t1, 1)}})
    return rep, rows


def faults(a, judge):
    """Each fault planted in turn. Caught by AnTT: more disagreements than with nothing planted. Caught by a run: a
    site that AnTT admitted failed in the Go binary."""
    trees, lang, binary, all_sigs, calls, _ = build(a, "faults")

    def once():
        rows, crashes = J.judged(judge, trees, lang, a.batch)
        st, problems = runs(trees, rows, binary, all_sigs, calls)
        dis = {(name, s["kind"], s["at"]) for name, row in rows.items() for s in row["sites"] if s["reason"] == J.REFUSED}
        c = collections.Counter(s["result"] for row in rows.values() for s in row["sites"])
        return st, [repr(p)[:400] for p in problems], dis, dict(c), crashes
    st, problems, clean_dis, results, crashes = once()
    out = {"nothing planted": {"disagreements": len(clean_dis), "problems": len(problems), "results": results, "first problems": problems[:3],
                               "checker crashes": crashes[:3]}, "faults": {}}
    if problems:
        out["verdict"] = "the runs fail with nothing planted: nothing below means anything"
        return out
    for name, (what, where, _) in J.FAULTS.items():
        prior = set(judge.refused())
        undo = J.plant(name)
        try:
            st, problems, dis, results, crashes = once()
        finally:
            undo()
        new = sorted(set(judge.refused()) - prior)
        by = (["AnTT refused"] if dis - clean_dis or new else []) + (["a run of the Go binary"] if problems else [])
        out["faults"][name] = {"what": what, "where": where, "caught by": by, "results": results,
                               "sites that AnTT refused and did not before": sorted(f"{n} {k}" for n, k, _ in dis - clean_dis)[:6],
                               "theorems that AnTT refused and did not before": len(new),
                               "first such theorem": judge.texts.get(new[0], "") if new else None,
                               "admitted by AnTT and failed in the Go binary": st.get("ADMITTED BY AnTT, AND IT FAILED IN THE GO BINARY", 0),
                               "first problems": [p for p in problems if "ADMITTED" in p][:2], "checker crashes": crashes[:2]}
    out["caught"] = f"{sum(1 for v in out['faults'].values() if v['caught by'])} of {len(out['faults'])}"
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("programs", "corpus", "faults"))
    ap.add_argument("--programs", type=int, default=None)
    ap.add_argument("--runs", type=int, default=None)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--sample", type=int, default=3000)
    ap.add_argument("--batch", type=int, default=300)
    ap.add_argument("--tag", default=None)
    a = ap.parse_args(argv)
    if not PATCHED:
        sys.exit("the shared part has no Wrap and Reslice: python3 -I goport/run.py setup")
    small = a.what == "faults"
    a.programs = a.programs if a.programs is not None else 60 if small else 400
    a.runs = a.runs if a.runs is not None else 6 if small else 12
    a.seed = a.seed if a.seed is not None else 20261221 if a.what == "corpus" else 2 if small else 1
    H.EDGE.extend(p for p in PROBES if p[0] not in {e[0] for e in H.EDGE})      # in this process only
    tag = a.tag or f"{a.what}-go" + ("" if a.batch else "-alone")
    judge = J.Judge(tag, a.batch)
    if not judge.available:
        sys.exit("no AnTT at " + judge.antt.antt)
    t, rows = time.time(), {}
    if a.what == "programs":
        rep, rows = programs(a, judge, tag)
    elif a.what == "corpus":
        rep, rows = corpus(a, judge, tag)
    else:
        rep = faults(a, judge)
    rep["AnTT"] = judge.cost()
    if rows:
        rep["AnTT"]["wall seconds per function"] = round(judge.wall / max(1, len(rows)), 4)
        rep["theorems that the flow asked for and AnTT refused"] = len(judge.refused())
        rep["such theorems, the first"] = [text for _, text in list(judge.refused().values())[:6]]
    rep["seconds, all"] = round(time.time() - t, 1)
    (J.SCRATCH / tag).mkdir(parents=True, exist_ok=True)
    with open(J.SCRATCH / tag / "rows.json", "w", encoding="utf-8") as f:
        json.dump({"rows": list(rows.values()), "refused": judge.refused()}, f, indent=1, default=str)
    json.dump({"what": a.what, "options": vars(a), "code": code(), "go": rep}, sys.stdout, indent=1, default=str)
    print()
    return 1 if rep.get("problem count") else 0


if __name__ == "__main__":
    sys.exit(main())

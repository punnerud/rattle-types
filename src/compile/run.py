"""Emit the cross-language corpus (index/xcorpus.py) to Rattle, build it natively, run it, and compare every call
with the adapter's reference evaluator on the same tree and the same arguments.

    python3 -I compile/run.py corpus [--langs java,go,c,python] [--limit N]
    python3 -I compile/run.py sizes  [--lang java]            # build time and binary size against the number of functions
    python3 -I compile/run.py samples                         # compile/samples/calls.c: functions that call functions

The trees are read from the newest cache of `index/run.py xlang corpus` (scratch/xlang/cache, read only): this script
runs no adapter front end, so it writes nothing outside scratch/compile. Kotlin is left out: its rules are Java's.

Two sets of inputs per function: the corpus's own 36 (inside the domain: no obligation fails), and up to 8 "hostile"
ones (extreme integers, empty and mismatched lists) on which the reference may say ("err", kind). A call that the
reference ends with an error is run in a process of its own, and must die by a trap of the same kind.
The reference: javaport / goport / cport `evaluate.Run` on the same tree; for Python CPython itself (the corpus's own
runner), since pyport has no evaluator of the checking tree.
"""
import argparse
import collections
import dataclasses
import json
import os
import pickle
import random
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True

from compile import emit as E                                   # noqa: E402
from index import xcorpus as G                                  # noqa: E402
from shared import tree as T                                    # noqa: E402

SCRATCH = ROOT / "scratch" / "compile"
RATTLE_ROOT = Path("/Volumes/StorSSD/rattle")
RATTLE = RATTLE_ROOT / "scratch/rel2/rc3/dist/rattle-aarch64-macos"
BUILD = RATTLE_ROOT / "rattle/tools/rattle-mac/build.sh"
LIB_STORE = RATTLE_ROOT / "scratch/rel2/cache/lib-store"
STORE = SCRATCH / "store"                                       # a clone (cp -Rc) of LIB_STORE: nothing is written there


def env():
    tmp = SCRATCH / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    return {**os.environ, "TMPDIR": str(tmp), "RATTLE_BIN": str(RATTLE)}


def store():
    if not STORE.exists():
        subprocess.run(["cp", "-Rc", str(LIB_STORE), str(STORE)], check=True)
    return STORE


def load():
    files = sorted((ROOT / "scratch" / "xlang" / "cache").glob("corpus-*-run.pickle"), key=lambda p: p.stat().st_mtime)
    if not files:
        sys.exit("no corpus cache: run `python3 -I index/run.py xlang corpus` first")
    with open(files[-1], "rb") as f:
        d = pickle.load(f)
    d["file"] = files[-1].name
    return d


def language(d, lang):
    if lang == "python":
        from pyport import lang as pylang
        return pylang.PYTHON
    if lang == "java":
        from javaport.rules import language as jl
        return jl("java", "21")
    if lang == "go":
        from goport.rules import language as gl
        go, plat, bits = d["versions"]["go"].split()
        return gl({"go": go, "os": plat.split("/")[0], "arch": plat.split("/")[1], "int_bits": int(bits[3:])})
    from cport.rules import language as cl
    return cl()


# ---------------------------------------------------------------- inputs

def pool(bits):
    hi, lo = (1 << (bits - 1)) - 1, -(1 << (bits - 1))
    return [0, 0, 1, -1, 2, -2, 3, 7, 10, 12345, -9999, 46341, -46341, 65536, 1 << 30, -(1 << 30), hi, hi, lo, lo, hi - 1, lo + 1]


def hostile(alg, bits, count=8):
    """Inputs outside the corpus's domains, the same for every language of one width."""
    r = random.Random(repr((alg.key, bits)))
    ints = pool(bits)
    out = []
    for _ in range(count):
        args = []
        for _, ty in alg.params:
            args.append(r.choice(ints) if ty == "int" else [r.choice(ints) for _ in range(r.choice((0, 1, 1, 2, 3, 4)))])
        out.append(tuple(args))
    return out


def tree_args(lang, args, r=None):
    """An algorithm's arguments in the order of the tree's parameters: C has the length before the first list."""
    if lang != "c":
        return [list(x) if isinstance(x, list) else x for x in args]
    out, seen = [], False
    for x in args:
        if isinstance(x, list) and not seen:
            n = len(x)
            if r is not None and r.random() < 0.2:
                n = r.choice((0, n + 1, -1))                    # a length that the array does not have
            out.append(n)
            seen = True
        out.append(list(x) if isinstance(x, list) else x)
    return out


def reference(lang, trees, name, args):
    """What the adapter's evaluator says of one call: ("ok", value), ("err", kind) or ("stuck", why)."""
    f = trees[name]
    args = [list(a) if isinstance(a, list) else a for a in args]
    if lang == "java":
        from javaport.evaluate import Run
        return Run(f).call(args)
    if lang == "go":
        from goport.evaluate import Run, new_slice
        return Run(f, trees).call([new_slice(a) if isinstance(a, list) else a for a in args])
    from cport.evaluate import Run
    return Run(f, trees).call(args)


PY_KINDS = {"ZeroDivisionError": "divisor", "IndexError": "index"}


def python_reference(algs, inputs):
    """{key: [result]} by CPython, on these inputs: the corpus's own runner and its step budget."""
    text, _ = G.render(algs, "python", "plain", 0)
    out = G.run_python(text, [dataclasses.replace(a, inputs=inputs[a.key]) for a in algs])
    fix = lambda r: r if r[0] == "ok" else ("stuck", "no end") if r[1] == "Endless" else ("err", PY_KINDS.get(r[1], r[1]))
    return {k: [fix(r) for r in rs] for k, rs in out.items()}


# ---------------------------------------------------------------- the driver

def literal(v, ty):
    lo = -(1 << (int(ty[1:]) - 1))
    if isinstance(v, bool):
        return "true" if v else "false"
    return f"({v + 1}{ty} - 1)" if v == lo else f"{v}{ty}" if v >= 0 else f"({v}{ty})"


def call_text(em, n, args):
    ty = em.t.ty
    lets, names = [], []
    for k, (p, a) in enumerate(zip(em.params, args)):
        if isinstance(a, list):
            mut = p in em.stored_lists
            lets.append(f"let {'mut ' if mut else ''}a{k}: [{ty}; {len(a)}] = [{', '.join(literal(x, ty) for x in a)}];")
            names.append(("&mut " if mut else "&") + f"a{k}")
        else:
            names.append(literal(a, ty))
    return f"    if s <= {n} && {n} < e {{ {' '.join(lets)} println!(\"{n} {{}}\", {E.ident(em.f.name)}({', '.join(names)})); }}"


def driver(emits, cases):
    """cases: [(function name, args)], numbered in order. `prog S E` runs the cases S <= n < E."""
    by = collections.defaultdict(list)
    for n, (name, args) in enumerate(cases):
        by[name].append(call_text(emits[name], n, args))
    out = []
    for name, lines in by.items():
        out += [f"fn t_{name}(s: i32, e: i32) {{", *lines, "}"]
    out += ["fn main() -> u8 {", "    let mut args = std::env::args();", "    let _ = args.next();",
            "    let s: i32 = match args.next() { Some(t) => t.parse::<i32>().unwrap(), None => 0 };",
            "    let e: i32 = match args.next() { Some(t) => t.parse::<i32>().unwrap(), None => 2147483647 };",
            *[f"    t_{name}(s, e);" for name in by], "    0", "}"]
    return "\n".join(out) + "\n"


def build(folder, name, text):
    """Build one crate over std with build.sh: (binary or None, seconds, phases, log)."""
    folder.mkdir(parents=True, exist_ok=True)
    binary, old = folder / "out" / name, folder / f"{name}.build.json"
    if binary.exists() and old.exists() and (folder / f"{name}.rt").exists() and (folder / f"{name}.rt").read_text() == text:
        o = json.loads(old.read_text())                         # the same text was built before: its measured time
        return binary, o["seconds"], o["phases"], "(built before)"
    (folder / f"{name}.rt").write_text(text)
    (folder / f"{name}.crates").write_text(f"{name} {name}.rt std\n")
    t0 = time.time()
    p = subprocess.run(["taskpolicy", "-b", "bash", str(BUILD), f"{name}.crates", "-o", f"out/{name}", "--jobs", "2", "--store", str(store())],
                       cwd=folder, env=env(), capture_output=True, text=True)
    took = time.time() - t0
    log = p.stdout + p.stderr
    (folder / f"{name}.build.log").write_text(log)
    phases = {m.group(1): float(m.group(2)) for m in re.finditer(r"phase (\S+) ([0-9.]+) s", log)}
    if p.returncode == 0 and binary.exists():
        old.write_text(json.dumps({"seconds": took, "phases": phases}))
        return binary, took, phases, log
    return None, took, phases, log


TRAPS = (("divide by zero", "divisor"), ("divisor of zero", "divisor"), ("index out of bounds", "index"), ("obligation index", "index"),
         ("obligation shift", "shift"), ("obligation overflow", "overflow"), ("with overflow", "overflow"))


def trap(p):
    """The kind of a process's death: (kind, signal or status, the message)."""
    msg = " ".join(p.stderr.split())[-160:]
    kind = next((k for text, k in TRAPS if text in p.stderr), "other")
    return kind, p.returncode, msg


def run_cases(binary, n_cases, first_err, cwd):
    """{n: ("ok", text) | ("trap", kind, status, message)}. The cases below first_err run in one process; if it dies,
    each case that it did not answer is a process of its own. So is every case from first_err on."""
    got = {}

    def single(n):
        p = subprocess.run([str(binary), str(n), str(n + 1)], capture_output=True, text=True, cwd=cwd, timeout=120)
        lines = p.stdout.splitlines()
        got[n] = ("ok", lines[0].partition(" ")[2]) if p.returncode == 0 and lines else ("trap", *trap(p))
        return got[n][0] == "ok"
    p = subprocess.run([str(binary), "0", str(first_err)], capture_output=True, text=True, cwd=cwd, timeout=600)
    for line in p.stdout.splitlines():
        n, _, v = line.partition(" ")
        got[int(n)] = ("ok", v)
    if p.returncode != 0:                                       # the batch died at a trap: the driver does not print in the
        for n in range(first_err):                              # order of the numbers, and buffered lines may be lost, so
            if n not in got:                                    # every case without a line runs again, alone
                single(n)
    for n in range(first_err, n_cases):
        single(n)
    return got


def shown(v):
    return "true" if v is True else "false" if v is False else str(v)


def corpus(d, lang, limit=None, log=print):
    L = language(d, lang)
    t = E.target(L)
    trees = {E.short(k): f for k, f in d["trees"]["plain", 0, lang].items()}
    algs = [a for a in d["algs"] if a.key in trees][:limit]
    trees_used = {a.key: trees[a.key] for a in algs}
    text, refused, emits = E.module(trees_used, L)
    algs = [a for a in algs if a.key in emits]
    res = {"language": lang, "version": L.version, "width": t.bits, "corpus cache": d["file"], "functions in the corpus": len(trees_used),
           "emitted": len(emits), "refused": refused}
    # ---- the cases and what the reference says of them
    r = random.Random(repr(("lengths", lang)))
    normal, extreme = [], []                                    # (key, the algorithm's arguments, the tree's arguments)
    for a in algs:
        for args in a.inputs:
            if lang == "c" and any(isinstance(x, list) and not x for x in args):
                continue                                        # C cannot pass an empty array under [static n]: its own harness leaves them out
            normal.append((a.key, args, tree_args(lang, args), "corpus inputs"))
        for args in hostile(a, t.bits):
            extreme.append((a.key, args, tree_args(lang, args, r), "hostile inputs"))
    if lang == "python":
        ins = collections.defaultdict(list)
        for key, args, _, _ in normal + extreme:
            ins[key].append(args)
        ref = python_reference(algs, ins)
        want = [ref[key].pop(0) for key, _, _, _ in normal + extreme]
    else:
        want = []
        for key, _, targs, _ in normal + extreme:
            try:
                want.append(reference(lang, trees, key, targs))
            except Exception as x:                              # the evaluator itself gave up (Python's own limits)
                want.append(("stuck", f"the evaluator raised {type(x).__name__}"))
                res["calls on which the evaluator itself raised (left out)"] = res.get("calls on which the evaluator itself raised (left out)", 0) + 1
    cases = [(c, w) for c, w in zip(normal + extreme, want) if w[0] in ("ok", "err")]
    res["calls the reference could not finish (left out)"] = len(want) - len(cases)
    cases.sort(key=lambda cw: cw[1][0] != "ok")                 # the calls that end in an error last, one process each
    first_err = sum(1 for _, w in cases if w[0] == "ok")
    # ---- build and run
    main = driver(emits, [(key, targs) for (key, _, targs, _), _ in cases])
    folder = SCRATCH / "corpus" / lang
    binary, took, phases, blog = build(folder, f"x{lang}", text + main)
    res.update({"build seconds": round(took, 1), "build phases": phases, "source lines": (text + main).count("\n"),
                "cases": len(cases), "cases the reference ends with an error": len(cases) - first_err})
    if binary is None:
        res["compiled"] = 0
        res["build error"] = blog[-3000:]
        log(blog[-3000:])
        return res
    res["compiled"] = len(emits)
    res["binary bytes"] = binary.stat().st_size
    t0 = time.time()
    got = run_cases(binary, len(cases), first_err, folder)
    res["run seconds"] = round(time.time() - t0, 1)
    stats, bad, per, traps = collections.Counter(), [], collections.defaultdict(lambda: [0, 0]), collections.Counter()
    for n, ((key, args, targs, group), w) in enumerate(cases):
        g = got.get(n, ("missing",))
        if w[0] == "ok":
            same = g[0] == "ok" and g[1] == shown(w[1])
            width = not same and g[0] == "trap" and g[1] == "overflow" and t.unbounded
            verdict = "agree" if same else "trap: 64 bits were not enough (the source is unbounded)" if width else "DISAGREE"
        else:
            same = g[0] == "trap" and g[1] == w[1]
            verdict = "agree: a trap of the same kind" if same else "a trap of another kind" if g[0] == "trap" else "DISAGREE: no trap"
            traps[f"reference {w[1]} -> Rattle {g[1] if g[0] == 'trap' else 'no trap'}"] += 1
            if g[0] == "trap":
                stats["status of a trap: " + str(g[2])] += 1
        stats[f"{group}: {verdict}"] += 1
        per[key][0 if verdict.startswith("agree") or verdict.startswith("trap: 64") else 1] += 1
        if not verdict.startswith("agree") and len(bad) < 40:
            bad.append({"function": key, "args": targs, "reference": list(w), "rattle": list(g), "verdict": verdict})
    res["calls"] = dict(sorted(stats.items()))
    res["traps by kind"] = dict(sorted(traps.items()))
    res["functions that agree on every call"] = sum(1 for k in per.values() if k[1] == 0)
    res["functions with a call that does not agree"] = sum(1 for k in per.values() if k[1])
    res["examples that do not agree"] = bad
    return res


def samples(log=print):
    """Functions that call functions: compile/samples/calls.c, lowered by cport here (clang), emitted as one crate,
    and compared with cport's evaluator on random and hostile arguments."""
    from cport.cdump import Unit
    from cport.clower import functions
    from cport.rules import language as cl
    from cport.evaluate import Run
    L = cl()
    t = E.target(L)
    (SCRATCH / "samples").mkdir(parents=True, exist_ok=True)
    trees = {n: f for n, _, f, why in functions(Unit(ROOT / "compile" / "samples" / "calls.c", out=SCRATCH / "samples" / "calls.json")) if f is not None}
    text, refused, emits = E.module(trees, L)
    r = random.Random("calls")
    ints = pool(t.bits) + list(range(-6, 7)) * 3
    cases = []
    for name, em in emits.items():
        length = {l.id for op, l, rr, why in em.f.given if isinstance(l, T.Name) and "items" in why[1]} | \
                 {rr.id for op, l, rr, why in em.f.given if isinstance(rr, T.Name) and "items" in why[1]}
        for _ in range(40):
            xs = [r.choice(ints) for _ in range(r.choice((1, 2, 3, 5)))]
            args = [list(xs) if em.kinds[p] == "list" else (len(xs) if p in length and r.random() < 0.9 else r.choice(ints)) for p in em.params]
            w = Run(trees[name], trees).call([list(a) if isinstance(a, list) else a for a in args])
            if w[0] in ("ok", "err"):
                cases.append((name, args, w))
    cases.sort(key=lambda c: c[2][0] != "ok")
    first_err = sum(1 for c in cases if c[2][0] == "ok")
    binary, took, phases, blog = build(SCRATCH / "samples" / "calls", "calls", text + driver(emits, [(n, a) for n, a, _ in cases]))
    res = {"functions": len(trees), "emitted": len(emits), "refused": refused, "build seconds": round(took, 1), "cases": len(cases),
           "cases the reference ends with an error": len(cases) - first_err}
    if binary is None:
        res["build error"] = blog[-3000:]
        return res
    got = run_cases(binary, len(cases), first_err, SCRATCH / "samples" / "calls")
    stats, bad = collections.Counter(), []
    for n, (name, args, w) in enumerate(cases):
        g = got.get(n, ("missing",))
        if w[0] == "ok":
            v = "agree" if g[0] == "ok" and g[1] == shown(w[1]) else "DISAGREE"
        else:
            v = f"reference {w[1]} -> Rattle {g[1] if g[0] == 'trap' else 'no trap'}"
        stats[v] += 1
        if v == "DISAGREE" or (w[0] == "err" and (g[0] != "trap" or g[1] != w[1])):
            bad.append({"function": name, "args": args, "reference": list(w), "rattle": list(g)})
    res["calls"] = dict(sorted(stats.items()))
    res["examples that do not agree"] = bad[:20]
    return res


def sizes(d, lang, log=print):
    """Build time and binary size against the number of functions, with one call each: where the time goes."""
    L = language(d, lang)
    trees = {E.short(k): f for k, f in d["trees"]["plain", 0, lang].items()}
    algs = {a.key: a for a in d["algs"]}
    rows = []
    for n in (1, 10, 50, 150, 400):
        keys = [k for k in trees if k in algs][:n]
        text, refused, emits = E.module({k: trees[k] for k in keys}, L)
        cases = [(k, tree_args(lang, algs[k].inputs[-1])) for k in emits]
        binary, took, phases, blog = build(SCRATCH / "sizes" / f"{lang}{n}", f"s{lang}{n}", text + driver(emits, cases))
        rows.append({"functions": len(emits), "source lines": (text + driver(emits, cases)).count("\n"), "seconds": round(took, 1), "phases": phases,
                     "binary bytes": binary.stat().st_size if binary else None})
        log(json.dumps(rows[-1]))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("corpus", "sizes", "samples"))
    ap.add_argument("--langs", default="java,go,c,python")
    ap.add_argument("--lang", default="java")
    ap.add_argument("--limit", type=int)
    a = ap.parse_args(argv)
    d = load()
    SCRATCH.mkdir(parents=True, exist_ok=True)
    if a.what == "samples":
        res = samples()
        (SCRATCH / "results-samples.json").write_text(json.dumps(res, indent=1, default=str))
        print(json.dumps(res, indent=1, default=str))
        return 0
    if a.what == "sizes":
        rows = sizes(d, a.lang)
        (SCRATCH / f"sizes-{a.lang}.json").write_text(json.dumps(rows, indent=1))
        return 0
    for lang in a.langs.split(","):
        res = corpus(d, lang, a.limit)
        (SCRATCH / f"results-{lang}{'-' + str(a.limit) if a.limit else ''}.json").write_text(json.dumps(res, indent=1, default=str))
        brief = {k: v for k, v in res.items() if k not in ("refused", "examples that do not agree", "build error")}
        print(json.dumps(brief, indent=1, default=str))
        print("refused:", collections.Counter(res["refused"].values()).most_common(8))
        for b in res.get("examples that do not agree", [])[:6]:
            print("  ", json.dumps(b, default=str)[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())

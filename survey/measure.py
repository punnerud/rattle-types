"""Measures the checking path on the fixed sample of sample.json: one function at a time, each through AnTT.

    measure.py [--dev] [--limit N]     run what is not done yet; each function is saved, so a stopped run goes on
    measure.py [--dev] --report        the tables

The library is read as text. Nothing of it is imported or run. Results of another version of the tools are dropped.
"""
import ast
import collections
import json
import os
import shutil
import sys
import sysconfig
import time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE)
sys.path[:0] = [HERE, HOME]
from sample import eligible, sites
from pyport import loose
from pyport.index import LANGUAGE, VERSIONS
from shared import check, prove, tree

WHICH = "development" if "--dev" in sys.argv else "sample"
SAVE = os.path.join(HOME, "scratch", WHICH + ".jsonl")
TOOLS = VERSIONS["obligations"][:16] + VERSIONS["trusted"][:16]
CLASSES = {"declared": "a declared type is true", "guess": "a value has a kind that its use suggests", "method": "a method name means a builtin kind",
           "test": "a test says what kind a value has", "fixed": "unknown code does not change a length", "operators": "operators of unknown values run no code that matters",
           "alias": "two arguments are not the same object", "name": "a module-level name is not rebound"}


def done():
    if not os.path.exists(SAVE):
        return {}
    with open(SAVE, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.endswith("\n")]
    return {r["name"]: r for r in rows if r["tools"] == TOOLS}


def one(antt, number, name, m, n, mod, lines):
    t = time.perf_counter()
    f = loose.function(mod, n, name.split(":", 1)[1])
    spent = [0.0]

    class Timed:
        times, build = {}, None

        def accepted(self, module, texts):
            t = time.perf_counter()
            try:
                return antt.accepted(module, texts)
            finally:
                self.times = antt.times
                spent[0] = time.perf_counter() - t
    plans, run, planner, yes = loose.results(mod, n, f.name, lines, Timed(), f"F{number:03}")
    whole = time.perf_counter() - t
    nodes = list(tree.walk(f.body))
    out = {"name": name, "tools": TOOLS, "seconds": whole, "antt": spent[0], "theorems": len(yes), "nodes": len(nodes),
           "unknown": sum(isinstance(x, tree.Unknown) for x in nodes), "large": bool(getattr(run, "too_large", False)), "sites": []}
    for kind, x in sites(n):
        key = {"division": "divisor"}.get(kind, kind), (x.lineno, x.col_offset, x.end_lineno, x.end_col_offset)
        r = plans.get(key)
        out["sites"].append({"kind": kind, "line": x.lineno, "text": ast.unparse(x)[:80], "result": "unknown", "reason": "the checker gives no result for it"} if r is None else
                            {"kind": kind, "line": x.lineno, "text": ast.unparse(x)[:80], "trivial": r.trivial, "repeat": r.repeat, **r.record(planner.texts)})
    return out


def run(limit):
    with open(os.path.join(HERE, "sample.json"), encoding="utf-8") as f:
        want = json.load(f)[WHICH]
    have, folder = done(), os.path.join(HOME, "scratch", "measure-" + WHICH)
    if not have:                                                # a cache of its own, empty: every verdict is made in this run
        shutil.rmtree(folder, ignore_errors=True)
        open(SAVE, "w").close()
    os.environ["ANTT_CACHE_DIR"] = os.path.join(folder, "cache")
    antt = prove.Antt(folder, HOME, low=["/usr/sbin/taskpolicy", "-b"])
    antt.accepted("Warm", dict([prove.theorem([], [("ne", check.Lin(1))])]))      # the libraries, once, outside the times
    all_, mods = eligible(sysconfig.get_path("stdlib")), {}
    with open(SAVE, "a", encoding="utf-8") as out:
        for i, w in enumerate(want):
            if w["name"] in have or limit == 0:
                continue
            limit -= 1
            m, n, _ = all_[w["name"]]
            if m.name not in mods:
                mods[m.name] = loose.Module(m.tree), m.lines
            out.write(json.dumps(one(antt, i, w["name"], m, n, *mods[m.name])) + "\n")
            out.flush()


def report():
    rows = list(done().values())
    all_ = [s for r in rows for s in r["sites"]]
    print(f"{WHICH}: {len(rows)} functions, {len(all_)} sites; Python {LANGUAGE['language version']}; tools {TOOLS}")
    real = [s for s in all_ if s["result"] != "none"]
    easy = [s for s in real if s.get("trivial")]
    again = [s for s in real if s.get("repeat")]
    rest = [s for s in real if not s.get("trivial") and not s.get("repeat")]
    states = ("proved", "refuted", "moved", "unknown")

    def line(what, xs):
        c = collections.Counter(x["result"] for x in xs)
        print(f"{what:44}{len(xs):6}" + "".join(f"{c[s]:8} {100 * c[s] / max(1, len(xs)):4.1f}%" for s in states))
    print(f"\n{'':44}{'all':>6}" + "".join(f"{s:>14}" for s in states))
    line("every obligation", real)
    line("  trivial: its goal has no unknowns", easy)
    line("  repeated: met before on the same paths", again)
    line("  the others", rest)
    for k in ("division", "index", "shift"):
        line(f"    {k}", [s for s in rest if s["kind"] == k or k == "division" and s["kind"] == "divisor"])
    print(f"sites without an obligation (text formatting, storing in a map): {len(all_) - len(real)}")
    for s in ("proved", "moved"):
        xs = [x for x in rest if x["result"] == s]
        c = collections.Counter(k for x in xs for k in {a[0] for a in x["assumes"]})
        print(f"\nof the other obligations that are {s}: {sum(not x['assumes'] for x in xs)} with no assumption, {sum(bool(x['assumes']) for x in xs)} with")
        for k, v in c.most_common():
            print(f"  {v:5}  {k:10} {CLASSES.get(k, '')}")
    print("\nwhy unknown")
    for k, v in collections.Counter(x["reason"].split(":")[0] for x in rest if x["result"] == "unknown").most_common(14):
        print(f"  {v:5}  {k}")
    whole = [all(x["result"] in ("proved", "none") for x in r["sites"]) for r in rows]
    print(f"\nfunctions with every obligation proved: {sum(whole)} of {len(rows)}; given up as too large for separate paths: {sum(r['large'] for r in rows)}")
    print(f"nodes {sum(r['nodes'] for r in rows)}, of them Unknown {sum(r['unknown'] for r in rows)} ({100 * sum(r['unknown'] for r in rows) / max(1, sum(r['nodes'] for r in rows)):.2f}%)")
    pick = lambda xs, q: sorted(xs)[min(len(xs) - 1, int(len(xs) * q))]
    for what, xs in (("whole", [r["seconds"] for r in rows]), ("without AnTT", [r["seconds"] - r["antt"] for r in rows]), ("AnTT, where it ran", [r["antt"] for r in rows if r["theorems"]] or [0])):
        print(f"seconds per function, {what:20} median {pick(xs, .5):7.3f}   95% {pick(xs, .95):7.3f}   most {max(xs):7.3f}   sum {sum(xs):7.1f}")
    print("\nattempts, in milliseconds (search: the helper's, which settles nothing; the others: in AnTT)")
    tries = collections.defaultdict(list)
    for s in real:
        for how, us, ok in s.get("attempts", ()):
            tries[how].append((us / 1000, ok))
    for how, xs in sorted(tries.items()):
        ms = [x[0] for x in xs]
        print(f"  {how:12}{len(xs):6} tried {sum(x[1] for x in xs):6} worked   median {pick(ms, .5):8.2f}   95% {pick(ms, .95):8.2f}")
    print("the helper expected a proof and AnTT refused:", sum("AnTT did not accept" in x.get("reason", "") for x in real))


if __name__ == "__main__":
    if "--report" in sys.argv:
        report()
    else:
        run(int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else -1)
        report()

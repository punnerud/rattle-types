"""Measures the checking path on the fixed sample of sample.json: one function at a time, each through AnTT.

    measure.py [--dev] [--limit N]     run what is not done yet; each function is saved, so a stopped run goes on
    measure.py [--dev] --report        the tables
    --typed            the typed sample (typed-sample.json) in place of the library's: its test half, or with --dev its
                       development half; the project is then the packages of survey/typed.py
    --tag X            results of their own, scratch/<which>-X.jsonl
    --without a,b      levers switched off, to measure what each gives: stubs, annotations, templates, borrowed,
                       mapkeys, narrow, suggestion, border (the callers are not checked, so nothing counts as checked)
    --bank FILE        the bank of accepted proofs to start from (borrow.py); --save-bank FILE: where it goes afterwards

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
from sample import sites
from survey import Library, units
from pyport import declared, loose, project
from pyport.index import LANGUAGE, VERSIONS
from shared import assume, borrow, check, demand, prove, tree
from shared import project as boundary

TYPED = "--typed" in sys.argv
WHICH = ("typed-" if TYPED else "") + ("development" if "--dev" in sys.argv else "test" if TYPED else "sample")
WITHOUT = set(sys.argv[sys.argv.index("--without") + 1].split(",")) if "--without" in sys.argv else set()
option = lambda name: sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None
check.OFF |= WITHOUT & {"templates", "mapkeys", "narrow"}
demand.OFF |= {{"templates": "template"}.get(w, w) for w in WITHOUT} & {"template", "borrowed", "suggestion"}
TAG = sys.argv[sys.argv.index("--tag") + 1] if "--tag" in sys.argv else ""     # --tag X: results of their own
SAVE = os.path.join(HOME, "scratch", WHICH + (f"-{TAG}" if TAG else "") + ".jsonl")
TOOLS = VERSIONS["obligations"][:16] + VERSIONS["trusted"][:16]
CLASSES = {"declared": "a declared type is true", "guess": "a value has a kind that its use suggests", "method": "a method name means a builtin kind",
           "test": "a test says what kind a value has", "fixed": "unknown code does not change a length", "operators": "operators of unknown values run no code that matters",
           "alias": "two arguments are not the same object", "name": "a module-level name is not rebound",
           "self": "a method's receiver is an instance of its class", "closed": "the project shows every place that sets an attribute or replaces a method",
           "library": "another library runs as its source reads", "boundary": "a result is checked at run time"}
CLASSES = {**assume.TEXT, **CLASSES}
GUESSED = assume.GUESSED                       # guessed from use; the others are declared or stated


def container(n, x, kw, params, assigned, module_names):
    """Where the container of an item `c[k]` comes from, and what the key is: for the report on text keys."""
    c, k = x.value, x.slice
    key = "a literal" if isinstance(k, ast.Constant) else "a name" if isinstance(k, ast.Name) else "computed"
    if isinstance(c, ast.Name):
        if c.id == kw:
            what = "the function's ** parameter"
        elif c.id in params:
            what = "a parameter"
        elif c.id in assigned:
            vs = assigned[c.id]
            what = "a local map built in the function" if all(isinstance(v, (ast.Dict, ast.DictComp)) or isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "dict" for v in vs) \
                else "a local from a call" if all(isinstance(v, ast.Call) for v in vs) else "a local from another value"
        elif c.id in module_names:
            what = "a module-level literal map" if isinstance(module_names[c.id], ast.Dict) else "a module-level value"
        else:
            what = "another local (a loop variable, a with target)"
    elif isinstance(c, ast.Attribute):
        what = "an attribute of the receiver" if isinstance(c.value, ast.Name) and c.value.id in ("self", "cls") else "an attribute of another value"
    elif isinstance(c, ast.Subscript):
        what = "an item of a container"
    elif isinstance(c, ast.Call):
        what = "a call's result"
    else:
        what = "a display" if isinstance(c, ast.Dict) else "another expression"
    return what, key, "stored" if isinstance(x.ctx, ast.Store) else "deleted" if isinstance(x.ctx, ast.Del) else "read"


def done():
    if not os.path.exists(SAVE):
        return {}
    with open(SAVE, encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.endswith("\n")]
    return {r["name"]: r for r in rows if r["tools"] == TOOLS}


PROJECT = "--alone" not in sys.argv            # --alone: each function by itself, as milestone A did


def border(antt, number, name, plans, modules, ledger):
    """What crosses the border of the function `name` (the border, shared/project.py, DESIGN.md section 11.6): the type and
    requirement obligations at its calls and returns; what it asks of its callers, and how each call that the
    project shows fared; and the same for its declared parameters. The callers are checked for this, each once: only
    their obligations at calls and returns, by the first step. Then the results of `name` that rest on a declaration
    which the project's code was proved to meet say so (class `checked`). Every proof that counts is one that AnTT
    accepted."""
    proj = modules.project
    f = proj.tree(name)
    if f is None:
        return {}
    reqs = proj.requirements(name) or {}
    claims = getattr(f.claims, "params", None) or {}
    typed = {p: c for p, c in claims.items() if c[0].known() and {x for x, _ in c[1]} <= {"declared", "stub"}}
    ledger.add(name, plans)
    callers, callees = ledger.needs(name, plans)
    if reqs or typed:
        calls, open_ = ledger.callers(name)
        callers = sorted({c for c, _ in calls})
    for k, u in enumerate(dict.fromkeys(callers + callees)):
        if u in ledger.done or proj.tree(u) is None:
            continue
        try:                                                    # only its obligations at calls and returns, by the first step
            run = check.check(proj.tree(u), loose.PYTHON, proj.context(u))
            planner = prove.Planner(run)
            got = {key: planner.plan(site) for key, site in run.sites.items() if site.about}
            need = set().union(*(r.theorems for r in got.values())) if got else set()
            yes, in_time = demand.accepted(antt, f"F{number:03}B{k}", {x: planner.texts[x] for x in need}, demand.SECONDS)
            for r in got.values():
                demand.settle(r, planner, antt, yes, in_time, "omega")
        except (tree.Unsupported, RecursionError):
            continue                                            # no result for this caller: its calls count as unchecked
        ledger.add(u, got)
    ledger.upgrade(name, plans)
    count = lambda what, key: {k: v for k, v in ledger.count(name, what, key).items() if k != "assumes"}
    return {"border": [{"kind": r.kind, "what": r.about[0], "of": str(r.about[1]), "line": at[0], "result": r.status, "reason": r.reason,
                        "assumes": [list(a) for a in r.assumptions], "text": r.about[3] if r.about[0] == "requirement" else str(r.about[2]) if r.about[0] == "argument" else ""}
                       for (_, at), r in sorted(plans.items(), key=lambda x: (x[0][1][:4], str(x[0][1][4:]))) if r.about],
            "asks": [{"text": q.text, "kind": q.kind, "depth": q.depth, **count("requirement", key)} for key, q in sorted(reqs.items())],
            "declared": [{"param": p, "type": boundary.show(c[0]), "settled": boundary.settled_type(c[0]), **count("argument", p)} for p, c in sorted(typed.items())]}


def one(antt, number, name, m, n, mod, lines, modules=None, steps=None, ledger=None):
    t = time.perf_counter()
    f = loose.function(mod, n, name.split(":", 1)[1])
    spent = [0.0]

    class Timed:
        times, build, late = {}, None, False

        def accepted(self, module, texts, limit=None):
            t = time.perf_counter()
            try:
                return antt.accepted(module, texts, limit)
            finally:
                self.times, self.late = antt.times, antt.late
                spent[0] += time.perf_counter() - t
    plans, run, planner, yes = loose.results(mod, n, f.name, lines, Timed(), f"F{number:03}", modules, name, **(steps or {}))
    whole, own = time.perf_counter() - t, spent[0]
    edge = border(Timed(), number, name, plans, modules, ledger) if ledger is not None and run.context is not None and run.context.unit else {}
    edge["border seconds"] = time.perf_counter() - t - whole      # the callers' checks, not part of `seconds`
    nodes = list(tree.walk(f.body))
    out = {"name": name, "tools": TOOLS, "seconds": whole, "antt": own, "theorems": len(yes), "nodes": len(nodes),
           "unknown": sum(isinstance(x, tree.Unknown) for x in nodes), "large": bool(getattr(run, "too_large", False)), "sites": [],
           "calls": sorted(run.context.used) if run.context else [], "known calls": sum(g not in run.context.group and modules.project.faces[g].known() for g in run.context.used) if run.context else 0}
    params = {a.arg for a in n.args.posonlyargs + n.args.args + n.args.kwonlyargs}
    assigned = {}
    for x in ast.walk(n):
        for tg in x.targets if isinstance(x, ast.Assign) else [x.target] if isinstance(x, ast.AnnAssign) and x.value else []:
            if isinstance(tg, ast.Name):
                assigned.setdefault(tg.id, []).append(x.value)
    for kind, x in sites(n):
        key = {"division": "divisor"}.get(kind, kind), (x.lineno, x.col_offset, x.end_lineno, x.end_col_offset)
        r = plans.get(key)
        missing = demand.missing(run)
        row = {"kind": kind, "line": x.lineno, "text": ast.unparse(x)[:80], "result": missing[0], "reason": missing[1]} if r is None else \
            {"kind": kind, "line": x.lineno, "text": ast.unparse(x)[:80], "trivial": r.trivial, "repeat": r.repeat, **r.record(planner.texts)}
        if kind == "index":
            row["where"] = list(container(n, x, n.args.kwarg.arg if n.args.kwarg else None, params, assigned, mod.value))
        out["sites"].append(row)
    out.update(edge)
    return out


def run(limit):
    with open(os.path.join(HERE, "typed-sample.json" if TYPED else "sample.json"), encoding="utf-8") as f:
        want = json.load(f)[WHICH.removeprefix("typed-")]
    have, folder = done(), os.path.join(HOME, "scratch", "measure-" + WHICH + (f"-{TAG}" if TAG else ""))
    if not have:                                                # a cache of its own, empty: every verdict is made in this run
        shutil.rmtree(folder, ignore_errors=True)
        open(SAVE, "w").close()
    os.environ["ANTT_CACHE_DIR"] = os.path.join(folder, "cache")
    antt = prove.Antt(folder, HOME, low=["/usr/sbin/taskpolicy", "-b"])
    antt.accepted("Warm", dict([prove.theorem([], [("ne", check.Lin(1))])]))      # the libraries, once, outside the times
    if TYPED:
        import typed
        lib, mods = typed.Corpus(), {}
        all_ = typed.eligible(lib)
    else:
        lib, all_, mods = Library(sysconfig.get_path("stdlib")), {}, {}
        for m in sorted(lib.mods.values(), key=lambda m: m.name):      # as sample.eligible, from the same Library
            for name, n, meth in units(m):
                key = f"{m.name}:{name}"
                if key in all_:
                    key += f"@{n.lineno}"
                if sites(n):
                    all_[key] = (m, n, meth)
    use = {"annotations", "stubs"} - WITHOUT
    said = (lambda ms: declared.Declared(ms, use=use)) if use else None
    modules = project.Modules({name: (m.tree, m.lines, m.package) for name, m in lib.mods.items()}, declared=said) if PROJECT else None
    bank, prints = borrow.Bank(), {}
    if option("--bank") and os.path.exists(option("--bank")):
        bank.load(option("--bank"))
        with open(option("--bank") + ".prints", encoding="utf-8") as f:
            prints = {k: set(v) for k, v in json.load(f).items()}
    from index import features

    def similar(unit):
        """The units with loop facts in the bank whose code is most like this one's, by the index's fingerprints."""
        mine = {h.hex() for h in features.features(all_[unit][1])}
        scored = sorted(((len(mine & p) / max(1, len(mine | p)), u) for u, p in prints.items() if u != unit and u in bank.facts), reverse=True)
        return [u for score, u in scored[:5] if score >= 0.15]
    steps = {"bank": bank, "similar": similar, "suggestions": demand.suggest}
    ledger = boundary.Ledger(modules.project) if modules is not None and "border" not in WITHOUT else None
    with open(SAVE, "a", encoding="utf-8") as out:
        for i, w in enumerate(want):
            if w["name"] in have or limit == 0:
                continue
            limit -= 1
            m, n, _ = all_[w["name"]]
            if m.name not in mods:
                mods[m.name] = (modules.info(m.name).loose if modules else loose.Module(m.tree)), m.lines
            row = one(antt, i, w["name"], m, n, *mods[m.name], modules, steps, ledger)
            if w["name"] in bank.facts:
                prints[w["name"]] = {h.hex() for h in features.features(n)}
            out.write(json.dumps(row) + "\n")
            out.flush()
    print(f"borrowing: {bank.searches} searches, {bank.found} donors found, {bank.micros / 1000:.1f} ms of search; the bank has {sum(map(len, bank.goals.values()))} proofs of {len(bank.goals)} goal shapes, and loop facts of {len(bank.facts)} functions")
    if option("--save-bank"):
        bank.save(option("--save-bank"))
        with open(option("--save-bank") + ".prints", "w", encoding="utf-8") as f:
            json.dump({k: sorted(v) for k, v in sorted(prints.items())}, f)


def edges(rows, rest):
    """Milestone D: the obligations at calls and returns, and what was moved to the callers."""
    sites = [b for r in rows for b in r.get("border", ())]
    if not any("border" in r for r in rows):
        return
    print("\nobligations at the border of a function (not among the sites above): at the calls that the project resolves, and at the returns")
    print(f"{'':52}{'all':>6}{'proved':>8}{'moved':>8}{'unknown':>9}{'not tried':>11}")
    for what, xs in (("an argument has the declared type", [b for b in sites if b["what"] == "argument"]),
                     ("a returned value has the declared type", [b for b in sites if b["what"] == "return"]),
                     ("a call meets what the callee asks", [b for b in sites if b["what"] == "requirement"])):
        c = collections.Counter(b["result"] for b in xs)
        print(f"  {what:50}{len(xs):6}{c['proved']:8}{c['moved']:8}{c['unknown'] + c['refuted']:9}{c['not tried']:11}")
        g = collections.Counter(assume.standing(b["assumes"]) for b in xs if b["result"] == "proved")
        print(f"  {'  proved, by what it rests on':50}      none {g['none']}, checked {g['checked']}, declared or stated {g['declared']}, guessed {g['guessed']}")
    why = collections.Counter((b["what"], b["reason"].split(":")[0].split(" (")[0][:70]) for b in sites if b["result"] == "unknown")
    print("  why unknown")
    for (what, reason), v in why.most_common(12):
        print(f"  {v:5}  {what:12} {reason}")
    asks = [(r["name"], a) for r in rows for a in r.get("asks", ())]
    met = lambda a: a["calls"] > 0 and a["proved"] == a["calls"] and not a["open"]
    print(f"\nrequirements moved to the callers: {len(asks)}, of {len({n for n, _ in asks})} functions; by the kind of obligation: "
          + ", ".join(f"{k} {v}" for k, v in collections.Counter("a key of a map" if " in " in a["text"] and "<=" not in a["text"] and "!=" not in a["text"] else a["kind"] for _, a in asks).most_common()))
    print(f"  moved on from a callee's requirement (depth > 0): {sum(a['depth'] > 0 for _, a in asks)}")
    print(f"  required of callers outside (no call of the function is resolved in the project): {sum(a['calls'] == 0 and a.get('followed', True) for _, a in asks)}")
    print(f"  not followed (more than {project.CALLERS} units use the function's name; none of them was read): {sum(not a.get('followed', True) for _, a in asks)}")
    inside = [a for _, a in asks if a["calls"]]
    print(f"  with calls in the project: {len(inside)}, charged at {sum(a['calls'] for a in inside)} calls: proved {sum(a['proved'] for a in inside)}, moved on {sum(a['moved'] for a in inside)}, "
          f"unknown {sum(a['unknown'] for a in inside)}, not tried {sum(a['not tried'] for a in inside)}, the caller not checked {sum(a['unchecked'] for a in inside)}")
    print(f"  met at every call, and the project shows every call: {sum(map(met, (a for _, a in asks)))}; the function may also be called where the project does not see it: {sum(a['open'] for a in inside)} of the {len(inside)}")
    moved = [x for x in rest if x["result"] == "moved"]
    print(f"  sites that are moved: {len(moved)} of the other obligations")
    decl = [d for r in rows for d in r.get("declared", ())]
    print(f"\ndeclared parameter types of the sampled functions: {len(decl)}")
    print(f"  no call in the project (a claim about callers outside): {sum(d['calls'] == 0 and d.get('followed', True) for d in decl)}; not followed: {sum(not d.get('followed', True) for d in decl)}")
    some = [d for d in decl if d["calls"]]
    print(f"  with calls in the project: {len(some)}, at {sum(d['calls'] for d in some)} calls: proved {sum(d['proved'] for d in some)}, unknown {sum(d['unknown'] for d in some)}, "
          f"not tried {sum(d['not tried'] for d in some)}, the caller not checked {sum(d['unchecked'] for d in some)}")
    print(f"  proved at every call, the project shows every call, and the type is one that a check at entry settles (so: checked): {sum(met(d) and d['settled'] for d in decl)}")
    print(f"  proved at every call, but the function may be called where the project does not see it: {sum(d['calls'] > 0 and d['proved'] == d['calls'] and d['open'] for d in decl)}")
    for st in ("proved", "moved"):
        g = collections.Counter(assume.standing(x["assumes"]) for x in rest if x["result"] == st)
        print(f"  the other obligations that are {st}, with `declared` told apart: none {g['none']}, checked {g['checked']}, declared or stated {g['declared']}, guessed {g['guessed']}")
    print(f"seconds for the callers' checks (not in the times below): {sum(r.get('border seconds', 0) for r in rows):.1f}")


def report():
    rows = list(done().values())
    all_ = [s for r in rows for s in r["sites"]]
    print(f"{WHICH}: {len(rows)} functions, {len(all_)} sites; Python {LANGUAGE['language version']}; tools {TOOLS}")
    real = [s for s in all_ if s["result"] != "none"]
    easy = [s for s in real if s.get("trivial")]
    again = [s for s in real if s.get("repeat")]
    rest = [s for s in real if not s.get("trivial") and not s.get("repeat")]
    states = ("proved", "refuted", "moved", "unknown", "not tried")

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
    none = [s for s in all_ if s["result"] == "none"]
    print(f"sites without an obligation (text formatting, storing in a map): {len(none)}; of them {sum(assume.grade(s.get('assumes', ())) == 'guessed' for s in none)} only "
          f"under a guess (a store by a text or tuple into a value that is guessed to be one of the language's own containers), {sum(assume.grade(s.get('assumes', ())) == 'declared' for s in none)} under a declaration")
    print("\nthe other obligations, by what the result rests on        none  only declared or stated  (of these: only annotations and stubs)   guessed")
    for st in ("proved", "moved"):
        xs = [x for x in rest if x["result"] == st]
        g = collections.Counter(assume.grade(x["assumes"]) for x in xs)
        print(f"  {st:52}{g['none']:6}{g['declared']:14}{sum(assume.written(x['assumes']) for x in xs):26}{g['guessed']:26}")
    xs = [x for x in real if x["result"] == "proved"]
    g = collections.Counter(assume.grade(x["assumes"]) for x in xs)
    print(f"  {'every proved one, the trivial and repeated too':52}{g['none']:6}{g['declared']:14}{sum(assume.written(x['assumes']) for x in xs):26}{g['guessed']:26}")
    print("\nwhat the proved and moved ones of the others rest on, by lever (one result can rest on several)")
    pm = [x for x in rest if x["result"] in ("proved", "moved")]
    has = lambda x, cls, text="": any(a[0] == cls and text in a[1] for a in x["assumes"])
    for what, test in (("a stub of the library (stub)", lambda x: has(x, "stub")), ("a written annotation (declared)", lambda x: has(x, "declared")),
                       ("a module-level map that nothing changes", lambda x: has(x, "closed", "the map ")),
                       ("a loop fact from a template", lambda x: x.get("settled") == "template"), ("a borrowed proof or loop fact", lambda x: x.get("settled") == "borrowed"),
                       ("a suggestion", lambda x: x.get("settled") == "suggestion")):
        print(f"  {sum(map(test, pm)):5}  {what}")
    print("\nthe step that settled each of the other obligations that are proved or moved")
    for k, v in collections.Counter(x.get("settled", "?") for x in rest if x["result"] in ("proved", "moved")).most_common():
        print(f"  {v:5}  {k}")
    for s in ("proved", "moved"):
        xs = [x for x in rest if x["result"] == s]
        c = collections.Counter(k for x in xs for k in {a[0] for a in x["assumes"]})
        print(f"\nof the other obligations that are {s}: {sum(not x['assumes'] for x in xs)} with no assumption, {sum(bool(x['assumes']) for x in xs)} with; "
              f"{sum(not {a[0] for a in x['assumes']} & GUESSED for x in xs)} with no guessed assumption (only stated ones, or none)")
        for k, v in c.most_common():
            print(f"  {v:5}  {k:10} {CLASSES.get(k, '')}")
    print("\nwhy unknown")
    for k, v in collections.Counter(x["reason"].split(":")[0] for x in rest if x["result"] == "unknown").most_common(14):
        print(f"  {v:5}  {k}")
    print("\nwhy not tried")
    for k, v in collections.Counter(x.get("reason", "").split(":")[0] for x in rest if x["result"] == "not tried").most_common():
        print(f"  {v:5}  {k}")
    keyed = [x for x in real if x["result"] in ("unknown", "none") and x.get("where") and (x.get("reason", "").startswith(("an item by a text", "an item by a tuple", "a map may lack")) or x["result"] == "none" and x["kind"] == "index")]
    print(f"\nitems by a key that are unknown, or have no obligation: where the container comes from, the key, read or stored ({len(keyed)})")
    for (st, where), v in sorted(collections.Counter((x["result"], " / ".join(x["where"])) for x in keyed).items(), key=lambda kv: (kv[0][0], -kv[1])):
        print(f"  {v:5}  {'unknown      ' if st == 'unknown' else 'no obligation'}  {where}")
    edges(rows, rest)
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
        t0 = time.perf_counter()
        run(int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else -1)
        print(f"wall time of this run, reading the library and building the project included: {time.perf_counter() - t0:.0f} s")
        report()

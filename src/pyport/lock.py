"""A lock file that plain Python can check: which functions are as they were, and which must be proved again.

    python3 -m pyport.lock write LOCK FILE..     parse the files and write their hashes; nothing is proved
    python3 -m pyport.lock prove LOCK FILE..     the same, and let AnTT decide the obligations of what has changed
    python3 -m pyport.lock check LOCK            exit 0 if nothing has to be proved again, else 1 and why

`check` needs no AnTT. The checked code is parsed, never imported or run. A match says that the CODE and its obligations
are those that the lock file was written for. It does not say that AnTT ever saw them: DESIGN.md section 7.
"""
import ast
import builtins
import io
import json
import os
import sys
import tokenize
import warnings
from . import core as C
from .front import forward
from shared import prove as P
from . import loose
from .index import LANGUAGE, VERSIONS, digest, index

DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
NOT_PROVED = "not proved"
WHY = {"below": "a function that it reaches changed; its own key stands", "gone": "in the lock, not in the source"}
pack = lambda x: json.dumps(x, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode()


class File:
    """One source file: its tokens without comments and layout, and its functions."""

    def __init__(self, source):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.tree = ast.parse(source)
        skip = {tokenize.COMMENT, tokenize.NL, tokenize.ENCODING, tokenize.ENDMARKER}
        blank = {tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT}      # they count, but not how they are written
        self.tokens = [(t.start, tokenize.tok_name[t.type], "" if t.type in blank else t.string)
                       for t in tokenize.tokenize(io.BytesIO(source).readline) if t.type not in skip]
        self.lines = source.splitlines()
        self.units, inside, self.bound, self.star = {}, [], {}, False
        self.walk(self.tree.body, "", inside)
        for n in ast.walk(self.tree):
            if isinstance(n, ast.Global):                                 # a function may rebind a module's name
                for name in n.names:
                    self.bound[name] = self.bound.get(name, 0) + 1
        # all that stands outside functions: imports, constants, class heads
        self.context = digest("context", pack([t[1:] for t in self.tokens if not any(a <= t[0] < b for a, b in inside)]))

    def pos(self, line, col):
        return line, len(self.lines[line - 1][:col].decode())

    def span(self, n):
        first = min([n] + n.decorator_list, key=lambda x: x.lineno)
        start = self.pos(first.lineno, first.col_offset)
        if n.decorator_list:
            start = (start[0], 0)                                         # the @ stands before the expression
        return start, self.pos(n.end_lineno, n.end_col_offset)

    def walk(self, body, prefix, inside):
        for n in body:
            for name in names_bound(n) if not prefix else ():
                self.bound[name] = self.bound.get(name, 0) + 1
            self.star |= isinstance(n, ast.ImportFrom) and n.names[0].name == "*"
            if isinstance(n, DEFS):
                name = prefix + n.name
                while name in self.units:                                 # defined again: each is a function
                    name += "'"
                self.units[name] = n
                inside.append(self.span(n))
            elif isinstance(n, ast.ClassDef):
                self.walk(n.body, prefix + n.name + ".", inside)
            else:
                for f in ("body", "orelse", "finalbody"):
                    self.walk(getattr(n, f, []), prefix, inside)
                for h in getattr(n, "handlers", []):
                    self.walk(h.body, prefix, inside)

    def text(self, a, b):
        return [t[1:] for t in self.tokens if a <= t[0] < b]


def names_bound(n):
    """The names that a module-level statement binds, not looking into its blocks."""
    if isinstance(n, (*DEFS, ast.ClassDef)):
        return [n.name]
    if isinstance(n, (ast.Import, ast.ImportFrom)):
        return [(a.asname or a.name).split(".")[0] for a in n.names]
    if hasattr(n, "body") and not isinstance(n, (ast.For, ast.AsyncFor, ast.With, ast.AsyncWith)):
        return [h.name for h in getattr(n, "handlers", []) if h.name]
    heads = [n] if not hasattr(n, "body") else [getattr(n, "target", None)] + [i.optional_vars for i in getattr(n, "items", [])]
    return [x.id for h in heads if h for x in ast.walk(h) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)]


def stub(n):
    return f"def {n.name}({ast.unparse(n.args)}) -> {ast.unparse(n.returns)}: raise ValueError\n"


def translate(file, name, n, called):
    """(interface, body) hashes of the core AST, or None if the function is outside the subset. The functions
    that it calls stand there as stubs, so only their signatures count."""
    used = called | {x.id for x in ast.walk(n) if isinstance(x, ast.Name) and x.id in C.RESERVED}
    if name != n.name or file.star or file.bound.get(name) != 1 or \
            any(file.bound.get(x, 0) != (x in called) for x in used - {name}):
        return None                            # a name may not mean what the subset says it means
    try:
        stubs = "".join(stub(file.units[g]) for g in sorted(called - {n.name}) if file.units[g].returns)
        e = index(forward(stubs + ast.unparse(n))[0])[n.name]
    except C.Reject:
        return None
    return e.interface, e.body


def functions(source):
    """name -> {kind, interface, body, calls, assumes, result, subtree} of one file."""
    file, out = File(source), {}
    for name, n in file.units.items():
        called, assumes = set(), set()
        for x in ast.walk(n):
            if isinstance(x, ast.Name) and x.id in file.units:            # called, or passed on to be called
                called.add(x.id)
            if isinstance(x, ast.Call):
                f = x.func
                if isinstance(f, ast.Name) and f.id in file.units and file.bound.get(f.id) == 1 and not file.star:
                    pass
                elif isinstance(f, ast.Name) and f.id in dir(builtins) and f.id not in file.bound:
                    assumes.add(f"builtin {f.id}")
                else:
                    assumes.add(f"call {ast.unparse(f)[:80]}")
        core = translate(file, name, n, called)
        if core:
            kind, (interface, body) = "core", core
            assumes = {"trusted " + a for a in assumes}                   # the types in trusted.json
        else:
            kind, (a, b) = "source", file.span(n)
            mid = file.pos(n.body[0].lineno, n.body[0].col_offset)
            interface = digest("source interface", pack([name, file.text(a, mid)]))
            body = digest("source body", pack([file.context, file.text(mid, b)]))
            assumes.add("outside the subset: checked as source text only")
        out[name] = {"kind": kind, "interface": interface, "body": body, "calls": sorted(called),
                     "assumes": sorted(assumes), "result": NOT_PROVED}
    for group in components({k: e["calls"] for k, e in out.items()}):     # callees come before their callers
        below = sorted({(g, out[g]["subtree"]) for k in group for g in out[k]["calls"] if g not in group})
        own = [(k, out[k]["kind"], out[k]["interface"], out[k]["body"], out[k]["assumes"]) for k in sorted(group)]
        whole = digest("group", pack([own, below]))
        for k in group:
            out[k]["subtree"] = digest("subtree", pack([k, whole]))
    return out


def components(graph):
    """Tarjan's strongly connected components, without recursion; each after those that it calls."""
    num, low, stack, on, out = {}, {}, [], set(), []
    for root in graph:
        work = [(root, iter(graph[root]))] if root not in num else []
        while work:
            v, rest = work[-1]
            if v not in num:
                num[v] = low[v] = len(num)
                stack.append(v)
                on.add(v)
            for w in rest:
                if w not in num:
                    work.append((w, iter(graph[w])))
                    break
                if w in on:
                    low[v] = min(low[v], num[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == num[v]:
                    group = set()
                    while v not in group:
                        group.add(stack.pop())
                    on -= group
                    out.append(group)
    return out


def versions():
    return {**LANGUAGE, **VERSIONS}


def decide(file, name, antt, module=None, project=None, unit=None):
    """The obligations of one function in the order of its text, as a lock file keeps them. Without `antt` they are
    only stated: what AnTT would have to accept. project, unit: the calls take their results from the interfaces."""
    module = module or loose.Module(file.tree)
    if project is not None and project.info(unit.partition(":")[0]) is not None:
        module = project.info(unit.partition(":")[0]).loose
    plans, _, planner, _ = loose.results(module, file.units[name], name, [x.decode("utf-8", "replace") for x in file.lines], antt, "Lock",
                                         project if unit else None, unit)
    return [r.record(planner.texts) for _, r in sorted(plans.items(), key=lambda x: (x[0][1], x[0][0]))]


def verdict(obligations):
    """`proved` only if AnTT accepted every obligation that there is."""
    if obligations is None:
        return NOT_PROVED
    real = [o for o in obligations if o["result"] != "none"]
    return "no obligations" if not real else "proved" if all(o["result"] == "proved" for o in real) else NOT_PROVED


def prove(sources, antt, old=None):
    """The lock, with AnTT's results. A function's results are taken from `old` only if its whole key is the same and
    its obligations, worked out again now, are the ones that the old results are about."""
    lock = make(sources)
    keep = {(f, n) for f, n, state, _ in compare(old, lock) if state in ("unchanged", "below")} if old else set()
    keep -= {(f, n) for f, n, _ in stale(old, sources)} if old else set()
    names, project = project_of(sources)
    for f, es in lock["files"].items():
        file = File(sources[f])
        module = loose.Module(file.tree)
        for n, e in es.items():
            was = old["files"][f][n].get("obligations") if (f, n) in keep else None
            e["obligations"] = was if was is not None else decide(file, n, antt, module, project, f"{names.get(f)}:{n}")
            e["result"] = verdict(e["obligations"])
        if f in lock["modules"]:
            lock["modules"][f]["verdict"] = module_verdict(es)
    lock["prover"] = getattr(antt, "build", None) or (old or {}).get("prover")
    return lock


def module_verdict(es):
    """One verdict per module: proved only if every function in it is proved or has no obligations."""
    got = {e["result"] for e in es.values()}
    return "no obligations" if got <= {"no obligations"} else "proved" if got <= {"proved", "no obligations"} else NOT_PROVED


def stale(lock, sources):
    """The functions whose stored obligations are not the ones that their code has now. A result is never taken from
    the lock file for a goal, an assumption or a proof text that has changed, whatever the other hashes say."""
    out = []
    said = lambda o: (o["kind"], o["proof"], o["assumes"], o.get("preconditions"))

    def holds(o, p):                                            # p: worked out now, without AnTT; o: in the lock
        if "refuted" in (o["result"], p["result"]):
            return o["result"] == p["result"] and o.get("example") == p.get("example")
        return o["result"] not in ("proved", "moved") or o["proof"] and said(o) == said(p)
    names, project = project_of(sources)
    for f, es in lock["files"].items():
        file = File(sources[f]) if f in sources else None
        module = loose.Module(file.tree) if file else None
        for n, e in es.items():
            if e.get("obligations") is None or file is None or n not in file.units:
                if e["result"] != NOT_PROVED and e.get("obligations") is None:
                    out.append((f, n, "a result without obligations"))
                continue
            now = decide(file, n, None, module, project, f"{names.get(f)}:{n}")
            if len(now) != len(e["obligations"]) or not all(map(holds, e["obligations"], now)):
                out.append((f, n, "an obligation changed"))
            elif e["result"] != verdict(e["obligations"]):
                out.append((f, n, "the result is not what its obligations say"))
        m = lock.get("modules", {}).get(f)
        if m and "verdict" in m and m["verdict"] != module_verdict(es):
            out += [(f, n, "the module's verdict is not what its functions say") for n in es]
    return out


def module_name(path):
    """The module that a file is, by its path: a/b.py is a.b, a/__init__.py is a."""
    parts = os.path.normpath(path)[:-3].split(os.sep) if path.endswith(".py") else [os.path.normpath(path)]
    parts = [p for p in parts if p not in (".", "")]
    return ".".join(parts[:-1] if parts[-1] == "__init__" and len(parts) > 1 else parts)


def project_of(sources):
    """The files as one project (pyport/project.py): {path: module name}, and the project."""
    from .project import Modules
    names, mods = {}, {}
    for path, src in sorted(sources.items()):
        try:
            tree = File(src).tree
        except (SyntaxError, ValueError):
            continue
        names[path] = module_name(path)
        mods[names[path]] = (tree, src.decode("utf-8", "replace").split("\n"), path.endswith("__init__.py"))
    return names, Modules(mods, maps=False)


def gateways(files, sources):
    """Each function's interface (`face`) and the interfaces it uses; each module's gateway. DESIGN.md section 11.1."""
    from shared import project as SP
    names, mods = project_of(sources)
    out = {}
    for path, es in files.items():
        mod = names.get(path)
        for n, e in es.items():
            unit = f"{mod}:{n}"
            mods.project.interface(unit)
            run = mods.project.runs.get(unit)
            e["face"] = mods.project.contract(unit)          # the interface, and what the unit asks of its callers
            e["uses"] = {g: mods.project.contract(g) for g in sorted(run.context.used)} if run is not None else {}
    for path in files:
        mod = names.get(path)
        info = mods.info(mod)
        if info is None:
            continue
        used = {g: d for p, es in files.items() if p != path for e in es.values() for g, d in e["uses"].items() if g.partition(":")[0] == mod}
        imported = set()
        for p, m in names.items():                    # from mod import name, in the other files
            other = mods.info(m)
            if p != path and other is not None:
                imported |= {a.name for x in ast.walk(other.tree) if isinstance(x, ast.ImportFrom) and other.absolute(x) == mod for a in x.names}
        imported = sorted(imported)
        for name in imported:                         # what other modules import by name, whatever it is
            if f"{mod}:{name}" not in used:
                b = info.binds.get(name)
                used[name] = SP.digest("binding", [repr(b), [ast.dump(x) for x in info.tree.body if name in loose.stored([x])]])
        opened = sorted(n for n, b in info.binds.items() if len(b) > 1 or n in info.loose.rebound) + sorted(mods.open.get(mod, ()))
        if info.star or info.dynamic:
            opened.append("*")
        out[path] = {"gateway": SP.gateway(used, info.top, opened), "top": info.top, "open": opened, "exports": dict(sorted(used.items()))}
    return out


def make(sources):
    """The lock of {file name: bytes}."""
    files = {name: functions(src) for name, src in sorted(sources.items())}
    modules = gateways(files, sources)
    return {"format": 2, "versions": versions(), "files": files, "modules": modules, "root": root(files, modules)}


def root(files, modules=None):
    return digest("root", pack([[[f, n, e["subtree"], e.get("face"), e.get("uses")] for f, es in sorted(files.items()) for n, e in sorted(es.items())],
                                sorted((f, m["gateway"]) for f, m in (modules or {}).items())]))


def compare(lock, now):
    """(file, function, state, why). State: unchanged, below (only a subtree result changes), prove, gone."""
    tools = sorted(k for k, v in now["versions"].items() if lock["versions"].get(k) != v)
    if not tools and lock["root"] == now["root"] and lock["files"].keys() == now["files"].keys():
        return [(f, n, "unchanged", "") for f, es in now["files"].items() for n in es]        # one comparison
    rows = []
    for f, es in now["files"].items():
        old = lock["files"].get(f, {})
        for n, e in es.items():
            was = old.get(n)
            if was is None:
                rows.append((f, n, "prove", "new"))
                continue
            why = [f"new version of {', '.join(tools)}"] if tools else []
            why += [f"{part} changed" for part in ("kind", "interface", "body", "assumes") if was[part] != e[part]]
            why += [f"interface of {g} changed" for g in e["calls"]
                    if g != n and g in old and old[g]["interface"] != es[g]["interface"]]
            why += [f"the checked interface of {g} changed" for g, d in sorted(e.get("uses", {}).items()) if was.get("uses", {}).get(g) != d]
            why += [f"no longer calls {g}" for g in sorted(set(was.get("uses", {})) - set(e.get("uses", {})))]
            state = "prove" if why else "below" if was["subtree"] != e["subtree"] else "unchanged"
            rows.append((f, n, state, "; ".join(why)))
        rows += [(f, n, "gone", "") for n in old if n not in es]
    return rows + [(f, n, "gone", "") for f in lock["files"].keys() - now["files"].keys() for n in lock["files"][f]]


def read(names):
    out = {}
    for name in names:
        try:
            with open(name, "rb") as f:
                out[name] = f.read()
        except FileNotFoundError:
            pass
    return out


def main(args):
    if len(args) < 2 or args[0] not in ("write", "prove", "check"):
        sys.exit(__doc__)
    if args[0] != "check":
        if args[0] == "write":
            lock = make(read(args[2:]))
        else:
            home = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            low = ["/usr/sbin/taskpolicy", "-b"] if os.path.exists("/usr/sbin/taskpolicy") else []
            old = None
            if os.path.exists(args[1]):
                with open(args[1], encoding="utf-8") as f:
                    old = json.load(f)
            lock = prove(read(args[2:]), P.Antt(os.path.join(home, "scratch", "lock"), home, low=low), old)
        with open(args[1], "w", encoding="utf-8") as f:
            json.dump(lock, f, indent=1, sort_keys=True)
            f.write("\n")
        got = [e["result"] for es in lock["files"].values() for e in es.values()]
        print(len(got), "functions locked:", ", ".join(f"{got.count(x)} {x}" for x in ("proved", "no obligations", NOT_PROVED)))
        return 0
    with open(args[1], encoding="utf-8") as f:
        lock = json.load(f)
    sources = read(lock["files"])
    rows = compare(lock, make(sources))
    late = {(f, n): why for f, n, why in stale(lock, sources)}
    rows = [(f, n, "prove" if (f, n) in late and state in ("unchanged", "below") else state, "; ".join(x for x in (why, late.get((f, n))) if x))
            for f, n, state, why in rows]
    for f, n, state, why in rows:
        if state != "unchanged":
            print(f"{state:9} {f}:{n}  {why or WHY[state]}".rstrip())
    print(", ".join(f"{sum(r[2] == s for r in rows)} {s}" for s in ("unchanged", "below", "prove", "gone")))
    return int(any(r[2] != "unchanged" for r in rows))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

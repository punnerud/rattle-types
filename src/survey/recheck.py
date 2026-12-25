"""How much is worked out again after one function of a real library module changes: with gateways, and without.

    recheck.py          the experiments below, on the installed standard library; prints a table

Without gateways, a change in a module rechecks every function of that module and of every module that imports it,
directly or not: what a build tool does with files. With gateways (DESIGN.md 11.1), a function is rechecked only if its
own key changed: its checking tree, or the checked interface of a function that it calls. The search leaves a module
only if the module's gateway changed, and then only for the modules that import it.

The library is read as text, edited in memory, and never imported or run.
"""
import ast
import os
import sys
import sysconfig
import time
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
from pyport.project import Modules
from shared import hashing

ROOT = sysconfig.get_path("stdlib")
# (package or modules, the function, the edit): "body" adds a statement and keeps the result; "result" adds a return of
# another kind, which changes the checked interface where it was known
EXPERIMENTS = [
    ("json", "json.decoder:py_scanstring", "body"),
    ("json", "json.scanner:py_make_scanner", "body"),
    ("tomllib", "tomllib._parser:skip_chars", "body"),
    ("tomllib", "tomllib._re:match_to_datetime", "result"),
    ("urllib", "urllib.parse:_splitport", "body"),
    ("urllib", "urllib.parse:_splitport", "result"),
    ("email", "email._encoded_words:decode_b", "body"),
    ("email", "email._encoded_words:decode_b", "result"),
    ("email", "email.utils:_has_surrogates", "result"),
    ("email", "email._header_value_parser:get_addr_spec", "body"),
    ("email", "email._header_value_parser:get_addr_spec", "result"),
]


def package(name):
    """{module: (tree, lines, is a package)} of a package, read from the library."""
    out, base = {}, os.path.join(ROOT, *name.split("."))
    paths = [base + ".py"] if os.path.exists(base + ".py") else \
        [os.path.join(d, f) for d, _, fs in sorted(os.walk(base)) if "__pycache__" not in d and "test" not in os.path.relpath(d, ROOT).split(os.sep) for f in sorted(fs) if f.endswith(".py")]
    for p in paths:
        parts = os.path.relpath(p, ROOT)[:-3].split(os.sep)
        pkg = parts[-1] == "__init__"
        mod = ".".join(parts[:-1] if pkg else parts)
        with open(p, "rb") as f:
            src = f.read().decode("utf-8", "replace")
        out[mod] = src, pkg
    return out


def edit(src, fn, how):
    """The module's text with one function changed."""
    tree = ast.parse(src)
    qual = fn.partition(":")[2].split(".")
    body = tree.body
    for part in qual[:-1]:
        body = next(n for n in body if isinstance(n, ast.ClassDef) and n.name == part).body
    n = next(x for x in body if isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x.name == qual[-1])
    first = n.body[1] if ast.get_docstring(n) is not None and len(n.body) > 1 else n.body[0]
    lines = src.split("\n")
    pad = " " * first.col_offset
    new = f"{pad}_edited = len(())" if how == "body" else f"{pad}if _EDITED:\n{pad}    return ()"
    lines.insert(first.lineno - 1, new)
    return "\n".join(lines)


def build(texts):
    return Modules({m: (ast.parse(src), src.split("\n"), pkg) for m, (src, pkg) in texts.items()})


def importers(mods):
    """module -> the modules of the set that import it."""
    out = {}
    for m, info in mods.infos.items():
        for x in ast.walk(info.tree):
            names = [a.name for a in x.names] if isinstance(x, ast.Import) else \
                [info.absolute(x)] + [f"{info.absolute(x)}.{a.name}" for a in x.names] if isinstance(x, ast.ImportFrom) else []
            for n in names:
                parts = (n or "").split(".")
                for i in range(1, len(parts) + 1):
                    if ".".join(parts[:i]) in mods.infos and ".".join(parts[:i]) != m:
                        out.setdefault(".".join(parts[:i]), set()).add(m)
    return out


def keys(mods, mod):
    """unit -> its key: the hash of its tree with the checked interfaces of what it calls."""
    out = {}
    for q in sorted(mods.infos[mod].defs):
        unit = f"{mod}:{q}"
        f = mods.project.tree(unit)
        if f is None:
            continue
        mods.project.interface(unit)
        run = mods.project.runs.get(unit)
        out[unit] = hashing.exact(f), sorted(run.context.used.items()) if run else ()
    return out


def exports(mods, mod, users):
    """The units of mod that the modules importing it call. Worked out once, on the old text, as a lock file keeps it."""
    used = set()
    for m in users:
        for q in sorted(mods.infos[m].defs):
            mods.project.interface(f"{m}:{q}")
            run = mods.project.runs.get(f"{m}:{q}")
            used |= {g for g in (run.context.used if run else ()) if g.partition(":")[0] == mod}
    return used


def gateway(mods, mod, used):
    from shared import project as P
    info = mods.infos[mod]
    opened = sorted(n for n, b in info.binds.items() if len(b) > 1 or n in info.loose.rebound) + sorted(mods.open.get(mod, ()))
    return P.gateway({g: mods.project.interface(g).digest() for g in used}, info.top, opened + (["*"] if info.star or info.dynamic else []))


def experiment(pkg, fn, how):
    texts = package(pkg)
    mod = fn.partition(":")[0]
    new = dict(texts)
    new[mod] = edit(texts[mod][0], fn, how), texts[mod][1]
    old, now = build(texts), build(new)
    users = importers(old)
    closure, todo = set(), [mod]
    while todo:
        m = todo.pop()
        for u in users.get(m, ()):
            if u not in closure and u != mod:
                closure.add(u)
                todo.append(u)
    total = sum(len(i.defs) for i in old.infos.values())
    without = len(old.infos[mod].defs) + sum(len(old.infos[m].defs) for m in closure)
    used = {m: exports(old, m, users.get(m, ())) for m in [mod, *sorted(closure)]}      # from the lock file, in real use
    for m in old.infos:                                     # the old keys, as the lock file has them
        keys(old, m)
    t = time.perf_counter()
    rechecked, visited, todo, crossed = set(), {mod}, [mod], 0
    while todo:
        m = todo.pop()
        a, b = keys(old, m), keys(now, m)
        rechecked |= {u for u in b if a.get(u) != b[u]}
        if gateway(old, m, used.get(m, ())) != gateway(now, m, used.get(m, ())):
            crossed += 1
            for u in sorted(users.get(m, ())):
                if u not in visited:
                    visited.add(u)
                    todo.append(u)
    spent = time.perf_counter() - t
    face = (old.project.interface(fn).digest() != now.project.interface(fn).digest())
    return {"package": pkg, "function": fn, "edit": how, "modules": len(old.infos), "functions": total, "importers": len(closure),
            "without": without, "with": len(rechecked), "visited": len(visited), "interface changed": face, "gateways changed": crossed,
            "seconds": spent, "rechecked": sorted(rechecked)}


if __name__ == "__main__":
    print(f"{'function':48}{'edit':8}{'modules':>8}{'functions':>10}{'without':>9}{'with':>6}{'modules seen':>14}{'interface':>11}{'s':>7}")
    for pkg, fn, how in EXPERIMENTS:
        r = experiment(pkg, fn, how)
        print(f"{fn:48}{how:8}{r['modules']:8}{r['functions']:10}{r['without']:9}{r['with']:6}{r['visited']:14}{'changed' if r['interface changed'] else 'same':>11}{r['seconds']:7.1f}")
        print("      rechecked:", ", ".join(r["rechecked"])[:300])

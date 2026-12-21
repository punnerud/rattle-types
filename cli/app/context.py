"""The project around a function: the dependency records that the multi-agent commands compare.

A `State` is one version of a code base: {path: bytes} of its Python files (a commit, the staged version, the
working tree, a merge result in memory). Nothing of it is imported or run: files are parsed only. For a state the
checker's project layer (pyport/project.py, shared/project.py) and a pass over the syntax give:

  a function   `path::Qualified.name`, with
               hash     the core-tree hash (the index's key: the function alone in its module)
               own      the same tree without the module constants: "was this function written?"
               code     a hash of Python's own syntax tree of the def, without its docstring: it sees what the
                        lowering turns into `Unknown`. Compared only inside one run (it may differ by Python version)
               key      the hash under which a checking result may be reused: its project tree (calls resolved,
                        constants, receiver facts) and the checked interface of every unit it calls
               reads    what it reads of the project, each with the hash of what was read (below)
  an item      a module-level name `module:name`, or a class member `module:Class.name`: what can be read. Its hash
               covers what a reader may rely on: for a def the signature (parameters, defaults, decorators, the
               declared types as written, async, generator), for a class its bases and decorators, for a value the
               statements that bind it, for an import its target. A unit that is called also has its checked
               interface (shared/project.py `Interface.digest`: the signature and the facts of its returns)
  a module     its gateway (shared/project.py), and the hash of the top-level code that only does something

Reads are edges of three strengths, and the reports keep them apart:

  resolved     the text leaves one reading: a name bound at module level (imports followed through the project), an
               attribute of a module or of a class named so, `self.x` found in the class or its bases in the project,
               a call that the checker resolved
  member       `.name` on a receiver that is not resolved: it may be any class's `name`. Reported as `cannot tell`
  dynamic      the function uses getattr with a computed name, globals(), eval, exec, __import__, import_module or
               __dict__: it may read anything of the modules its module imports. Reported as `cannot tell`

Caches (below the cache folder, `deps/<tool hash>-py<version>/`): one record per file by blob hash, one per state by
the hash of its (path, blob) list, and two append-only tables: checked interfaces and checking results, by key.
"""
import ast
import dataclasses
import hashlib
import json
import os
import posixpath
import sys

from index import features as X
from pyport import loose
from pyport import project as PP
from pyport.lang import PYTHON
from shared import hashing as H
from shared import project as P
from shared import tree as T

from . import info, pyadapter, source

FORMAT = "rtcheck/deps-1"
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
DYNAMIC_CALLS = {"globals", "locals", "vars", "eval", "exec", "__import__"}
BY_NAME = {"getattr", "setattr", "delattr", "hasattr"}
DYNAMIC_ATTRS = {"import_module", "__dict__", "__getattribute__"}
KEEP_STATES = 40                 # records of whole states that the cache keeps (the newest)
pack = lambda x: json.dumps(x, separators=(",", ":"), sort_keys=True, ensure_ascii=True, default=repr).encode()


def digest(tag, x):
    return hashlib.sha256(f"{FORMAT}/{tag}\0".encode() + pack(x)).hexdigest()


def short(text):
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


# ---------------------------------------------------------------- the cache

class Cache:
    """Records on disk, all of them worked out from bytes alone and so safe to keep: nothing in them depends on a
    path of this machine. on=False: nothing is read or written."""

    def __init__(self, on=True, env=None):
        env = os.environ if env is None else env
        self.dir = None
        if on:
            base = env.get(info.ENV_CACHE) or os.path.join(source.cache_root(env), info.NAME)
            self.dir = os.path.join(base, "deps", f"{info.build_info()['tool_hash'][:16]}-py{sys.version_info[0]}.{sys.version_info[1]}")
        self.tables, self.hits, self.misses = {}, {}, {}

    def count(self, kind, hit):
        d = self.hits if hit else self.misses
        d[kind] = d.get(kind, 0) + 1

    def _path(self, kind, key):
        return os.path.join(self.dir, kind, key[:2], key + ".json")

    def load(self, kind, key):
        """One record kept as a file of its own (`files`, `states`), or None."""
        if self.dir is None:
            return None
        try:
            with open(source.longpath(self._path(kind, key)), "rb") as f:
                got = json.loads(f.read().decode("utf-8"))
        except (OSError, ValueError):
            self.count(kind, False)
            return None
        self.count(kind, True)
        return got

    def save(self, kind, key, value):
        if self.dir is None:
            return
        path = self._path(kind, key)
        try:
            os.makedirs(os.path.dirname(source.longpath(path)), exist_ok=True)
            tmp = f"{path}.{os.getpid()}.tmp"
            with open(source.longpath(tmp), "wb") as f:
                f.write(pack(value))
            os.replace(source.longpath(tmp), source.longpath(path))       # another process may have written the same record
            if kind == "states":
                self.prune(kind)
        except OSError:
            pass

    def prune(self, kind, keep=KEEP_STATES):
        """A state's record is large (every function's reads) and a working tree makes a new one at every edit: only
        the newest are kept. Records per file and the two tables are small and are never removed here."""
        found = []
        for d, _, fs in os.walk(source.longpath(os.path.join(self.dir, kind))):
            found += [os.path.join(d, f) for f in fs if f.endswith(".json")]
        if len(found) > keep:
            found.sort(key=lambda p: os.path.getmtime(p))
            for p in found[:len(found) - keep]:
                try:
                    os.remove(p)
                except OSError:
                    pass

    def table(self, kind):
        """An append-only table (`faces`, `results`): one JSON line per key. A broken line (a writer that was
        stopped) is skipped."""
        if kind not in self.tables:
            t = self.tables[kind] = {}
            if self.dir is not None:
                try:
                    with open(source.longpath(os.path.join(self.dir, kind + ".jsonl")), "rb") as f:
                        for line in f:
                            try:
                                k, v = json.loads(line)
                                t[k] = v
                            except ValueError:
                                pass
                except OSError:
                    pass
        return self.tables[kind]

    def get(self, kind, key):
        got = self.table(kind).get(key)
        self.count(kind, got is not None)
        return got

    def put(self, kind, key, value):
        self.table(kind)[key] = value
        if self.dir is None:
            return
        try:
            os.makedirs(source.longpath(self.dir), exist_ok=True)
            with open(source.longpath(os.path.join(self.dir, kind + ".jsonl")), "ab") as f:
                f.write(pack([key, value]) + b"\n")                       # one write: lines of two writers do not mix
        except OSError:
            pass

    def temp(self):
        """A folder for the three files of a text merge, below the cache folder (never the working tree)."""
        import tempfile
        base = os.path.join(os.path.dirname(os.path.dirname(self.dir)), "tmp") if self.dir else None
        if base:
            os.makedirs(source.longpath(base), exist_ok=True)
        return tempfile.mkdtemp(prefix="merge-", dir=base)

    def report(self):
        """{"where", "files", "bytes", "hits", "misses"} for the output."""
        n = size = 0
        if self.dir and os.path.isdir(source.longpath(self.dir)):
            for d, _, fs in os.walk(source.longpath(self.dir)):
                for f in fs:
                    n += 1
                    try:
                        size += os.path.getsize(os.path.join(d, f))
                    except OSError:
                        pass
        return {"where": self.dir.replace(os.sep, "/") if self.dir else None, "files": n, "bytes": size,
                "hits": dict(sorted(self.hits.items())), "misses": dict(sorted(self.misses.items()))}


# ---------------------------------------------------------------- one file, alone

def code_hash(n):
    """Python's own syntax of a def, without places and without a docstring."""
    body = n.body[1:] if n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant) and isinstance(n.body[0].value.value, str) else n.body
    return short("\n".join([type(n).__name__, n.name, ast.dump(n.args), ast.dump(n.returns) if n.returns else "", *map(ast.dump, n.decorator_list), *map(ast.dump, body)]))


def own_hash(f):
    """The checking tree of a function alone in its module, without the module constants that it names."""
    return H.exact(dataclasses.replace(f, constants={}))


def file_record(data, cache):
    """({"status", "functions": [identity], "not_lowered"}, the parsed pyadapter.Module or None if the record came
    from the cache)."""
    blob = source.blob_hash(data)
    rec = cache.load("files", blob)
    if rec is not None:
        return rec, None
    try:
        m = pyadapter.Module(data)
    except pyadapter.SourceError as e:
        rec, m = {"status": "syntax error", "detail": str(e), "functions": [], "not_lowered": []}, None
    else:
        rec = {"status": "ok", "not_lowered": list(m.failed),
               "functions": [{"name": d["qualname"], "line": d["line"], "end_line": d["end_line"], "unit": d["unit"],
                              "hash": d["hash"].hex(), "anchor": d["anchor"].hex(), "own": own_hash(d["tree"]),
                              "code": code_hash(d["def"])} for d in m.functions]}
    cache.save("files", blob, rec)
    return rec, m


# ---------------------------------------------------------------- names of modules

def module_names(paths):
    """{path: (module name, is a package)}. A file's module is named from the topmost folder that is a package (has
    an `__init__.py` in this state): `src/pkg/sub/m.py` is `pkg.sub.m`. A file outside every package is named by its
    own name; a second file with a name already taken is named by its whole path, so that nothing is left out (no
    import will find it under that name). Folders without `__init__.py` (namespace packages) are not followed."""
    inits = {posixpath.dirname(p) for p in paths if posixpath.basename(p) in ("__init__.py", "__init__.pyw")}
    out, taken = {}, set()
    for p in sorted(paths, key=lambda p: (p.count("/"), p)):
        d, base = posixpath.split(p)
        stem = base.rsplit(".", 1)[0]
        package = stem == "__init__"
        parts = [] if package else [stem]
        while d in inits:
            d, tail = posixpath.split(d)
            parts.insert(0, tail or "__root__")
        name = ".".join(parts) or "__init__"
        if name in taken:
            name = p.rsplit(".", 1)[0].replace("/", ".") + "@path"
        taken.add(name)
        out[p] = name, package
    return out


# ---------------------------------------------------------------- signatures and bindings

def generator(n):
    todo = list(n.body)
    while todo:
        x = todo.pop()
        if isinstance(x, (ast.Yield, ast.YieldFrom)):
            return True
        if not isinstance(x, (*DEFS, ast.Lambda, ast.ClassDef)):
            todo += ast.iter_child_nodes(x)
    return False


def signature(n):
    """What a caller may rely on, from the def's own text."""
    a = n.args
    plain = a.posonlyargs + a.args
    params = [[x.arg, "posonly"] for x in a.posonlyargs] + [[x.arg, "plain"] for x in a.args] + ([[a.vararg.arg, "star"]] if a.vararg else []) \
        + [[x.arg, "kwonly"] for x in a.kwonlyargs] + ([[a.kwarg.arg, "kwstar"]] if a.kwarg else [])
    defaults = {p.arg: short(ast.dump(v)) for p, v in zip(plain[::-1], a.defaults[::-1])}
    defaults.update({p.arg: short(ast.dump(v)) for p, v in zip(a.kwonlyargs, a.kw_defaults) if v is not None})
    every = plain + a.kwonlyargs + [x for x in (a.vararg, a.kwarg) if x]
    declared = {x.arg: short(ast.dump(x.annotation)) for x in every if x.annotation is not None}
    if n.returns is not None:
        declared["return"] = short(ast.dump(n.returns))
    try:
        shown = ast.unparse(a)
    except (ValueError, RecursionError):
        shown = ", ".join(p[0] for p in params)
    return {"params": params, "defaults": defaults, "declared": declared, "decorators": [short(ast.dump(d)) for d in n.decorator_list],
            "async": isinstance(n, ast.AsyncFunctionDef), "generator": generator(n), "shown": shown if len(shown) <= 160 else shown[:157] + "..."}


def sig_hash(sig):
    return digest("signature", {k: v for k, v in sig.items() if k != "shown"})


def class_head(n):
    return digest("class", [[ast.dump(b) for b in n.bases], [ast.dump(k) for k in n.keywords], [ast.dump(d) for d in n.decorator_list]])


class Bindings:
    """The module-level names of one file and what binds each, the members of its classes, and the top-level code
    that binds no name (it only does something when the module is imported)."""

    def __init__(self, tree):
        self.names, self.members, self.bases, self.effects, self.stars = {}, {}, {}, [], []
        self.go(tree.body)

    def add(self, name, kind, text, node, sig=None):
        self.names.setdefault(name, []).append({"kind": kind, "text": text, "line": getattr(node, "lineno", 0), "sig": sig})

    def go(self, body):
        for n in body:
            if isinstance(n, DEFS):
                sig = signature(n)
                self.add(n.name, "def", sig_hash(sig), n, sig)
            elif isinstance(n, ast.ClassDef):
                self.add(n.name, "class", class_head(n), n)
                self.bases.setdefault(n.name, list(n.bases))
                self.klass(n)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    self.add(a.asname or a.name.split(".")[0], "import", f"import {a.name} as {a.asname}", n)
            elif isinstance(n, ast.ImportFrom):
                for a in n.names:
                    if a.name == "*":
                        self.stars.append(n)
                        self.effects.append(f"from {'.' * n.level}{n.module or ''} import *")
                    else:
                        self.add(a.asname or a.name, "import", f"from {'.' * n.level}{n.module or ''} import {a.name}", n)
            elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                names = [x.id for t in targets for x in ast.walk(t) if isinstance(x, ast.Name) and isinstance(x.ctx, (ast.Store, ast.Del))]
                text = short(ast.dump(n))
                for name in names:
                    self.add(name, "value", text, n)
                if not names or not all(isinstance(t, (ast.Name, ast.Tuple, ast.List)) for t in targets):
                    self.effects.append(text)                             # a store into something: it does, it does not define
            elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):
                continue
            elif any(hasattr(n, f) for f in ("body", "cases")):
                heads = [getattr(n, f, None) for f in ("test", "iter", "subject")] + [i.context_expr for i in getattr(n, "items", [])]
                text = short(type(n).__name__ + "".join(ast.dump(h) for h in heads if h is not None))
                self.effects.append(text)
                bound = [getattr(n, "target", None)] + [i.optional_vars for i in getattr(n, "items", [])]
                for t in bound:
                    for x in (ast.walk(t) if t is not None else ()):
                        if isinstance(x, ast.Name):
                            self.add(x.id, "value", text, n)
                for h in getattr(n, "handlers", []):
                    if h.name:
                        self.add(h.name, "value", text, h)
                    self.go(h.body)
                for f in ("body", "orelse", "finalbody"):
                    self.go(getattr(n, f, []))
                for c in getattr(n, "cases", []):
                    self.go(c.body)
            else:
                self.effects.append(short(ast.dump(n)))

    def klass(self, c):
        for x in c.body:
            if isinstance(x, DEFS):
                sig = signature(x)
                self.members.setdefault(f"{c.name}.{x.name}", []).append({"kind": "method", "text": sig_hash(sig), "line": x.lineno, "sig": sig})
            elif isinstance(x, ast.ClassDef):
                self.members.setdefault(f"{c.name}.{x.name}", []).append({"kind": "class", "text": short(ast.dump(x)), "line": x.lineno, "sig": None})
            elif isinstance(x, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                for t in (x.targets if isinstance(x, ast.Assign) else [x.target]):
                    for y in ast.walk(t):
                        if isinstance(y, ast.Name):
                            self.members.setdefault(f"{c.name}.{y.id}", []).append({"kind": "class attribute", "text": short(ast.dump(x)), "line": x.lineno, "sig": None})
            elif not (isinstance(x, ast.Expr) and isinstance(x.value, ast.Constant)) and not isinstance(x, ast.Pass):
                self.effects.append(short(c.name + ast.dump(x)))


def item_of(binds, is_open, whole=False):
    """`is_open`: this name is assigned from outside its module, which is part of what the name is. `whole`: the
    whole module is open (a star import, `globals()`): that is the module's matter (its record says it, and readers
    of the module get `cannot tell` when it changes), not a change of every name in it."""
    kinds = sorted({b["kind"] for b in binds})
    one = binds[0] if len(binds) == 1 else None
    out = {"kind": kinds[0] if len(kinds) == 1 else "mixed", "hash": digest("item", [[b["kind"], b["text"]] for b in binds] + [bool(is_open)]),
           "line": binds[0]["line"], "bindings": len(binds), "open": bool(is_open or whole)}
    if one is not None and one["sig"] is not None:
        out["sig"] = one["sig"]
    return out


# ---------------------------------------------------------------- what a function reads

def locals_of(n):
    """The names that are local somewhere inside a def (its own and those of the defs inside it: an approximation
    that errs towards "local", see cli/NOTES.md), and the imports that it makes itself: {alias: bindings}."""
    out, imports, global_ = set(), {}, set()
    for x in ast.walk(n):
        if isinstance(x, ast.arg):
            out.add(x.arg)
        elif isinstance(x, ast.Name) and isinstance(x.ctx, (ast.Store, ast.Del)):
            out.add(x.id)
        elif isinstance(x, (*DEFS, ast.ClassDef)) and x is not n:
            out.add(x.name)
        elif isinstance(x, ast.ExceptHandler) and x.name:
            out.add(x.name)
        elif isinstance(x, (ast.Global, ast.Nonlocal)):
            global_ |= set(x.names) if isinstance(x, ast.Global) else set()
        elif isinstance(x, ast.Import):
            for a in x.names:
                imports.setdefault(a.asname or a.name.split(".")[0], []).append(("module", a.name if a.asname else a.name.split(".")[0]))
        elif isinstance(x, ast.ImportFrom):
            for a in x.names:
                if a.name != "*":
                    imports.setdefault(a.asname or a.name, []).append(("from", x, a.name))
        elif isinstance(x, (ast.MatchAs, ast.MatchStar)) and x.name:
            out.add(x.name)
    return out - global_ - set(imports), imports


def top_defs(tree):
    """{qualified name: (def node, its class at module level or None)} of the functions and methods that are not
    inside another function, also those inside an `if` or `try` of the module. The first definition of a name."""
    out = {}

    def go(body, cls):
        for n in body:
            if isinstance(n, DEFS):
                out.setdefault(f"{cls}.{n.name}" if cls else n.name, (n, cls))
            elif isinstance(n, ast.ClassDef):
                if cls is None:
                    go(n.body, n.name)
            else:
                for f in ("body", "orelse", "finalbody"):
                    go(getattr(n, f, []), cls)
                for h in getattr(n, "handlers", []):
                    go(h.body, cls)
                for c in getattr(n, "cases", []):
                    go(c.body, cls)
    go(tree.body, None)
    return out


class Reads:
    """The syntactic pass over one state: items, and what every top-level function and method reads of them."""

    def __init__(self, mods, paths):
        self.mods, self.infos = mods, mods.infos
        self.binds = {m: Bindings(i.tree) for m, i in self.infos.items()}
        self.items, self.modules = {}, {}
        for m, b in self.binds.items():
            i = self.infos[m]
            opened = sorted({n for n, bs in i.binds.items() if len(bs) > 1} | set(i.loose.rebound) | set(mods.open.get(m, ())))
            everything = i.star or i.dynamic or "*" in mods.open.get(m, ())
            for name, binds in b.names.items():
                self.items[f"{m}:{name}"] = {**item_of(binds, name in opened and len(binds) == 1, everything), "path": paths.get(m)}
            for name, binds in b.members.items():
                self.items[f"{m}:{name}"] = {**item_of(binds, False), "path": paths.get(m), "member": True}
            imports = set()
            for binds in i.binds.values():
                for kind, data in binds:
                    if kind == "module":
                        imports |= {data} & set(self.infos)
                    elif kind == "from" and data[0]:
                        imports |= {data[0], f"{data[0]}.{data[1]}"} & set(self.infos)
            for n in b.stars:
                imports |= {i.absolute(n)} & set(self.infos)
            self.modules[m] = {"path": paths.get(m), "effects": digest("effects", [b.effects, bool(i.star), bool(i.dynamic), everything]),
                               "top": i.top, "open": opened + (["*"] if everything else []), "imports": sorted(imports - {m})}

    def follow(self, mod, name, binds=None, depth=0):
        """(items read, the module that the name means or None) for a module-level name, imports followed."""
        info = self.infos.get(mod)
        if info is None or depth > 8:
            return [], None
        if binds is None:
            binds = info.binds.get(name, [])
            if not binds:
                return [], (f"{mod}.{name}" if f"{mod}.{name}" in self.infos else None)
            items = [f"{mod}:{name}"]
        else:
            items = []
        ref = None
        for b in binds:
            kind, data = b[0], b[1]
            if kind == "module":
                ref = ref or (data if data in self.infos else None)
            elif kind == "from":
                base, real = (info.absolute(b[1]), b[2]) if len(b) == 3 else data          # an import inside a def carries its node
                if not base:
                    continue
                if f"{base}.{real}" in self.infos and (base not in self.infos or not self.infos[base].binds.get(real)):
                    ref = ref or f"{base}.{real}"
                elif base in self.infos:
                    its, r = self.follow(base, real, None, depth + 1)
                    items += its
                    ref = ref or r
        return items, ref

    def kind(self, item):
        return (self.items.get(item) or {}).get("kind")

    def member(self, cls, attr, depth=0):
        """The item that `attr` of a class of the project names: in the class, or in a base that the project shows."""
        if f"{cls}.{attr}" in self.items:
            return f"{cls}.{attr}"
        mod, _, name = cls.partition(":")
        if depth > 8 or mod not in self.binds:
            return None
        for b in self.binds[mod].bases.get(name, ()):
            got = self.expr(mod, b)
            if got and self.kind(got) == "class":
                found = self.member(got, attr, depth + 1)
                if found:
                    return found
        return None

    def expr(self, mod, e):
        """The item that a plain expression (a name, or attributes of one) names at module level, or None."""
        parts = []
        while isinstance(e, ast.Attribute):
            parts.append(e.attr)
            e = e.value
        if not isinstance(e, ast.Name):
            return None
        items, ref = self.follow(mod, e.id)
        last = items[-1] if items else None
        for a in reversed(parts):
            if ref is None:
                return None
            its, ref = self.follow(ref, a)
            last = its[-1] if its else None
        return last

    def of(self, info, n, cls):
        """{"reads": {item: how}, "members": [...], "dynamic": [...], "modules": [...]} of one def. cls: the name of
        its class at module level, or None."""
        mod = info.name
        local, imports = locals_of(n)
        first = (n.args.posonlyargs + n.args.args)[:1]
        static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in n.decorator_list)
        recv = first[0].arg if cls and first and not static else None
        reads, members, dynamic, modules = {}, set(), set(), set()
        inner = {id(x.value) for x in ast.walk(n) if isinstance(x, ast.Attribute)}
        calls = {id(x.func) for x in ast.walk(n) if isinstance(x, ast.Call)}

        def add(item, how):
            if item in self.items:
                reads.setdefault(item, how)
                m = item.partition(":")[0]
                if m != mod:
                    modules.add(m)

        def chain(root, attrs, called):
            if root in imports:
                items, ref = self.follow(mod, root, imports[root])
            elif root in local:
                if root == recv and attrs:
                    got = self.member(f"{mod}:{cls}", attrs[0])
                    if got:
                        add(got, "self")
                    members.update(attrs[1:])
                else:
                    members.update(attrs)
                return
            elif root in info.binds:
                items, ref = self.follow(mod, root)
            else:
                if info.star and not info.loose.builtin(root):
                    members.add(root)                                   # a star import may bind it: which, is not known
                members.update(attrs)
                return
            for it in items:
                add(it, "name")
            last, i = (items[-1] if items else None), 0
            while ref is not None and i < len(attrs):
                modules.add(ref) if ref != mod else None
                its, ref2 = self.follow(ref, attrs[i])
                if not its and ref2 is None:
                    break                                               # nothing of the project by that name
                for it in its:
                    add(it, "attribute")
                last, ref, i = (its[-1] if its else None), ref2, i + 1
            if ref is not None and ref != mod:
                modules.add(ref)
            rest = attrs[i:]
            if last is not None and self.kind(last) == "class":
                if rest:
                    got = self.member(last, rest[0])
                    if got:
                        add(got, "attribute")
                        rest = rest[1:]
                elif called:
                    got = self.member(last, "__init__")
                    if got:
                        add(got, "constructor")
            members.update(rest)

        for x in ast.walk(n):
            if isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id not in local:
                f = x.func.id
                if f in BY_NAME:
                    if len(x.args) > 1 and isinstance(x.args[1], ast.Constant) and isinstance(x.args[1].value, str):
                        members.add(x.args[1].value)
                    else:
                        dynamic.add(f"{f} with a computed name")
                elif f in DYNAMIC_CALLS:
                    dynamic.add(f"{f}()")
            if isinstance(x, ast.Attribute):
                if x.attr in DYNAMIC_ATTRS:
                    dynamic.add(x.attr)
                if id(x) in inner:
                    continue
                parts, e = [], x
                while isinstance(e, ast.Attribute):
                    parts.append(e.attr)
                    e = e.value
                if isinstance(e, ast.Name):
                    chain(e.id, parts[::-1], id(x) in calls)
                else:
                    members.update(parts)
            elif isinstance(x, ast.Name) and id(x) not in inner and isinstance(x.ctx, ast.Load):
                chain(x.id, [], id(x) in calls)
        for binds in imports.values():                                  # an import inside the def reads what it imports
            its, ref = self.follow(mod, "", binds)
            for it in its:
                add(it, "import")
            if ref and ref != mod:
                modules.add(ref)
        me = f"{mod}:{cls}.{n.name}" if cls else f"{mod}:{n.name}"
        reads.pop(me, None)                                             # a recursive call is no dependency on another
        return {"reads": dict(sorted(reads.items())), "members": sorted(members), "dynamic": sorted(dynamic), "modules": sorted(modules)}


# ---------------------------------------------------------------- a state

def face_json(face, steps):
    return {"fn": face.fn, "status": face.status, "kind": face.kind, "length": list(face.length), "value": list(face.value), "fresh": face.fresh,
            "assumes": [list(a) for a in face.assumes], "why": face.why, "signature": [list(p) for p in face.signature], "steps": steps}


def face_back(j):
    return P.Interface(j["fn"], j["status"], j["kind"], tuple(j["length"]), tuple(j["value"]), j["fresh"], tuple(tuple(a) for a in j["assumes"]),
                       j["why"], tuple(tuple(p) for p in j["signature"]))


class State:
    """One version of the code base. blobs: {path: blob hash} of its Python files (forward slashes, relative to the
    repository or project root); fetch: paths -> {path: bytes in blob form}. The records are read from the cache by
    the state's key if they are there; the project itself (parsed files, trees) is built only when something has to
    be checked."""

    def __init__(self, label, blobs, fetch, cache, declared=None):
        self.label, self.blobs, self.fetch, self.cache, self.declared = label, dict(blobs), fetch, cache, declared
        self.key = digest("state", sorted(self.blobs.items()))
        self.rec = self.mods = None
        self.data, self.pym, self.names, self.from_cache = {}, {}, {}, False

    # ---- the records
    def load(self):
        if self.rec is None:
            self.rec = self.cache.load("states", self.key) if self.declared is None else None
            self.from_cache = self.rec is not None
            if self.rec is None:
                self.build()
                if self.declared is None:
                    self.cache.save("states", self.key, self.rec)
        return self

    @property
    def functions(self):
        return self.load().rec["functions"]

    @property
    def items(self):
        return self.load().rec["items"]

    @property
    def modules(self):
        return self.load().rec["modules"]

    def project(self):
        """The parsed project, for a check. Built now if the records came from the cache."""
        self.load()
        if self.mods is None:
            self.build(records=False)
        return self.mods

    def build(self, records=True):
        self.data = self.fetch(sorted(self.blobs))
        names = self.names = module_names(self.blobs)
        files, sources, recs = {}, {}, {}
        for path in sorted(self.blobs):
            rec, m = file_record(self.data[path], self.cache)
            mod, package = names[path]
            files[path] = {"status": rec["status"], "module": mod, "blob": self.blobs[path], **({"detail": rec["detail"]} if rec.get("detail") else {}),
                           **({"not_lowered": rec["not_lowered"]} if rec.get("not_lowered") else {})}
            if rec["status"] != "ok":
                continue
            recs[path] = rec
            if m is not None:
                self.pym[path] = m
            try:
                tree = m.tree if m is not None else X.parse(self.data[path])
            except (SyntaxError, ValueError, RecursionError):           # cached as ok by another Python: not here
                files[path]["status"] = "syntax error"
                continue
            sources[mod] = (tree, self.data[path].decode("utf-8", "replace").split("\n"), package)
        self.mods = mods = PP.Modules(sources, declared=self.declared)
        self.by_module = {names[p][0]: p for p in recs if files[p]["status"] == "ok"}
        proj = mods.project
        units, ptree, calls, notes = {}, {}, {}, {}
        for path, rec in recs.items():
            if files[path]["status"] != "ok":
                continue
            mod = names[path][0]
            defs = mods.infos[mod].defs
            for fr in rec["functions"]:
                if fr["unit"] and defs.get(fr["name"]) is not None:
                    unit = f"{mod}:{fr['name']}"
                    try:
                        f = proj.tree(unit)
                    except RecursionError:
                        f, notes[unit] = None, "nested too deeply for the project's lowering"
                        proj.trees[unit] = None
                    if f is None:
                        continue
                    used = {x.id for x in T.walk(f.body) if isinstance(x, T.Name)}
                    f.constants = {k: v for k, v in f.constants.items() if k in used}     # as the index does: only what the body names
                    claims = None
                    if f.claims is not None:                              # declarations are objects: their hash is taken apart
                        claims = sorted((k, repr(v)) for k, v in getattr(f.claims, "params", {}).items())
                    ptree[unit] = digest("ptree", [H.exact(dataclasses.replace(f, claims=None)), claims])
                    calls[unit] = sorted(P.calls(f))
                    units[unit] = f"{path}::{fr['name']}"
        self.unit_of = {fid: u for u, fid in units.items()}
        faces = self.faces(sorted(ptree), ptree)              # of every unit: one that nothing calls yet may be called by the other side
        if not records:
            return
        reads = Reads(mods, self.by_module)
        functions = {}
        for path, rec in recs.items():
            if files[path]["status"] != "ok":
                continue
            mod = names[path][0]
            info = mods.infos[mod]
            nodes = top_defs(info.tree)
            for fr in rec["functions"]:
                fid = f"{path}::{fr['name']}"
                unit = self.unit_of.get(fid)
                out = {"path": path, "name": fr["name"], "line": fr["line"], "end_line": fr["end_line"], "hash": fr["hash"], "own": fr["own"],
                       "code": fr["code"], "anchor": fr["anchor"], "unit": unit, "nested": not fr["unit"]}
                plain = fr["unit"] and "'" not in fr["name"]
                if plain and f"{mod}:{fr['name']}" in reads.items:
                    out["item"] = f"{mod}:{fr['name']}"
                if unit is not None:
                    group = proj.groups.get(unit, frozenset({unit}))
                    out["calls"] = {c: faces[c]["digest"] for c in calls[unit]}
                    out["key"] = digest("key", [ptree[unit], sorted(out["calls"].items()), sorted(c for c in calls[unit] if c in group), PYTHON.name, PYTHON.version])
                elif fr["unit"]:
                    out["key"] = digest("alone", [fr["hash"], PYTHON.name, PYTHON.version])
                    out["note"] = notes.get(f"{mod}:{fr['name']}") or "defined more than once in its module, or in a nested class: checked alone, and no call to it is resolved"
                if plain and fr["name"] in nodes:
                    out.update(reads.of(info, *nodes[fr["name"]]))
                functions[fid] = out
        exports = {}
        for fr in functions.values():
            for item in fr.get("reads", ()):
                m, _, name = item.partition(":")
                if m != files[fr["path"]]["module"] and item in reads.items:
                    exports.setdefault(m, {})[name] = reads.items[item]["hash"]
        for m, rec in reads.modules.items():
            rec["gateway"] = P.gateway(exports.get(m, {}), rec["top"], rec["open"])
            rec["exports"] = len(exports.get(m, {}))
        self.rec = {"files": files, "functions": functions, "items": reads.items, "modules": reads.modules,
                    "faces": {u: {k: f[k] for k in ("digest", "status", "kind", "why")} for u, f in faces.items()}}

    def faces(self, called, ptree):
        """{unit: the checked interface} of every unit that something calls, callees first. An interface is read from
        the cache under the hash of what it was worked out from: the trees of its cycle of calls and the interfaces
        below it."""
        proj, out = self.mods.project, {}
        for group in P.components(proj.edges, called):
            if not all(g in proj.faces for g in group):
                outside = sorted({c for g in group for c in proj.edges(g)} - group)
                key = digest("face", [sorted((g, ptree.get(g)) for g in group), [(c, proj.faces[c].digest()) for c in outside if c in proj.faces],
                                      PYTHON.name, PYTHON.version])
                got = self.cache.get("faces", key) if self.declared is None else None
                if got is not None and set(got) == set(group):
                    for g in group:
                        proj.faces[g], proj.own[g], proj.groups[g] = face_back(got[g]), got[g]["steps"], group
                else:
                    for g in sorted(group):
                        try:
                            proj.interface(g)
                        except RecursionError:
                            proj.faces[g] = P.unknown(g, "nested too deeply for the checker", "not tried")
                            proj.groups[g] = group
                    if self.declared is None:
                        self.cache.put("faces", key, {g: face_json(proj.faces[g], proj.own.get(g, 0)) for g in group})
            for g in group:
                f = proj.faces[g]
                out[g] = {"digest": f.digest(), "status": f.status, "kind": f.kind, "why": f.why}
        return out

    # ---- checking
    def module(self, path):
        if path not in self.pym:
            self.project()
            self.pym[path] = pyadapter.Module(self.data[path])
        return self.pym[path]

    def result(self, fid):
        """The checking result of one function in this state's project: {"mode", "sites": [...], "used": {callee:
        interface hash}}. From the cache if a result is there for the same key and the same text."""
        fr = self.functions[fid]
        if fr.get("key") is None:
            return {"mode": "nested", "sites": [], "used": {}}
        rk = digest("result", [fr["key"], fr["anchor"]])
        got = self.cache.get("results", rk) if self.declared is None else None
        if got is None:
            got = self.check(fid)
            got = {"mode": got["mode"], "used": got["used"], "too_large": got["too_large"],
                   "sites": [{"n": s["n"], "kind": s["kind"], "rel": s["line"] - fr["line"], "col": s["col"], "text": s["text"], "status": s["status"],
                              "grade": s["grade"], "guessed": s["guessed"], "moved_to_caller": s["moved_to_caller"],
                              **({"preconditions": s["local"]["preconditions"]} if s["local"].get("preconditions") else {}),
                              **({"reason": s["local"]["reason"]} if s["local"].get("reason") else {})} for s in got["sites"]]}
            if self.declared is None:
                self.cache.put("results", rk, got)
        return {**got, "sites": [{**s, "line": fr["line"] + s["rel"]} for s in got["sites"]]}

    def check(self, fid, detail=False, antt=None):
        """One function checked now, with the project around it if it is a unit of the project: the full findings of
        pyadapter, and "mode", "used"."""
        fr = self.functions[fid]
        mods = self.project()
        m = self.module(fr["path"])
        d = next(d for d in m.functions if d["qualname"] == fr["name"])
        unit = fr.get("unit")
        if unit is None:
            got = pyadapter.findings(m, d, antt, detail) or {"sites": [], "too_large": False}
            return {**got, "mode": "module", "used": {}}
        ctx = mods.project.context(unit)
        try:
            got = pyadapter.findings(m, d, antt, detail, context=ctx, tree=mods.project.tree(unit))
        except RecursionError:
            got = {"sites": [], "too_large": True}
        return {**got, "mode": "project", "used": dict(sorted(ctx.used.items()))}

    # ---- what the records give
    def readers(self):
        """({item: [function ids]}, {member name: [function ids]}) over the whole state."""
        if not hasattr(self, "_readers"):
            by, mem = {}, {}
            for fid, fr in self.functions.items():
                for item in fr.get("reads", ()):
                    by.setdefault(item, []).append(fid)
                for c in fr.get("calls", ()):
                    it = c
                    if it not in fr.get("reads", ()):
                        by.setdefault(it, []).append(fid)
                for name in fr.get("members", ()):
                    mem.setdefault(name, []).append(fid)
            self._readers = by, mem
        return self._readers

    def counts(self):
        fs = self.functions
        return {"files": len(self.load().rec["files"]), "files_not_parsed": sorted(p for p, f in self.rec["files"].items() if f["status"] != "ok"),
                "modules": len(self.modules), "functions": len(fs), "units": sum(1 for f in fs.values() if f.get("unit")),
                "items": len(self.items), "from_cache": self.from_cache}


def leaf(item):
    return item.partition(":")[2].rpartition(".")[2]


def empty(cache):
    return State("nothing", {}, lambda paths: {}, cache)


# ---------------------------------------------------------------- moved preconditions at call sites

def _tokens(text):
    out, i = [], 0
    text = text.replace("the length of ", "len:")
    while i < len(text):
        c = text[i]
        if c.isspace():
            i += 1
        elif c.isdigit():
            j = i
            while j < len(text) and text[j].isdigit():
                j += 1
            out.append(("int", int(text[i:j])))
            i = j
        elif c.isalpha() or c == "_":
            j = i
            while j < len(text) and (text[j].isalnum() or text[j] in "_:"):
                j += 1
            out.append(("name", text[i:j]))
            i = j
        elif text[i:i + 2] in ("<=", "==", "!=", "//"):
            out.append(("op", text[i:i + 2]))
            i += 2
        elif c in "+-*%()":
            out.append(("op", c))
            i += 1
        else:
            raise ValueError(c)
    return out


def _value(toks, env):
    """A sum of products over ints, parameter names and `len:name`, as shared/prove.py's `words` writes them."""
    pos = [0]

    def peek():
        return toks[pos[0]] if pos[0] < len(toks) else (None, None)

    def atom():
        kind, v = peek()
        pos[0] += 1
        if kind == "int":
            return v
        if kind == "name":
            name = v.removeprefix("len:")
            if name not in env:
                raise KeyError(name)
            x = env[name]
            if v.startswith("len:"):
                return len(x)
            if isinstance(x, bool) or not isinstance(x, int):
                raise KeyError(name)
            return x
        if (kind, v) == ("op", "("):
            x = total()
            if peek() != ("op", ")"):
                raise ValueError("(")
            pos[0] += 1
            return x
        if (kind, v) == ("op", "-"):
            return -atom()
        raise ValueError(v)

    def product():
        x = atom()
        while peek() in (("op", "*"), ("op", "//"), ("op", "%")):
            op = peek()[1]
            pos[0] += 1
            y = atom()
            if op != "*" and y == 0:
                raise ValueError("division by zero")
            x = x * y if op == "*" else x // y if op == "//" else x % y
        return x

    def total():
        x = product()
        while peek() in (("op", "+"), ("op", "-")):
            op = peek()[1]
            pos[0] += 1
            y = product()
            x = x + y if op == "+" else x - y
        return x
    x = total()
    if pos[0] != len(toks):
        raise ValueError("trailing")
    return x


def holds(precondition, env):
    """True, False, or None (cannot be worked out from constants) for a precondition in the checker's words:
    `b != 0`, `1 <= the length of xs`, `if 0 <= i: i + 1 <= the length of xs`."""
    try:
        when, _, then = precondition.rpartition(": ") if precondition.startswith("if ") else ("", "", precondition)
        when = when.removeprefix("if ")

        def every(text):
            for part in text.split(" and "):
                toks = _tokens(part)
                at = next(i for i, t in enumerate(toks) if t in (("op", "<="), ("op", "=="), ("op", "!=")))
                a, b = _value(toks[:at], env), _value(toks[at + 1:], env)
                if not {"<=": a <= b, "==": a == b, "!=": a != b}[toks[at][1]]:
                    return False
            return True
        if when and not every(when):
            return True
        return every(then)
    except (KeyError, ValueError, StopIteration, TypeError, RecursionError):
        return None


def bind(call, sig_params, defaults, skip):
    """{parameter: constant} of the arguments of a call that are literals. skip: 1 if the receiver takes the first
    parameter. defaults: {parameter: ast node}."""
    env = {}
    params = [p for p in sig_params if p[1] in ("posonly", "plain")][skip:]

    def lit(e):
        try:
            v = ast.literal_eval(e)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            return None
        return v if isinstance(v, (int, str, bytes, tuple, list)) else None
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return env
    for p, a in zip(params, call.args):
        v = lit(a)
        if v is not None:
            env[p[0]] = v
    given = {p[0] for p, _ in zip(params, call.args)} | {k.arg for k in call.keywords}
    for k in call.keywords:
        v = lit(k.value)
        if v is not None:
            env[k.arg] = v
    for name, node in defaults.items():
        if name not in given:
            v = lit(node)
            if v is not None:
                env[name] = v
    return env


def call_sites(state, fid):
    """[{"callee", "line", "text", "precondition", "status": met | violated | not shown, "why"}] for every call in
    one function to a unit of the project whose result moved a condition to its callers."""
    fr = state.functions[fid]
    if not fr.get("item") or not fr.get("reads"):
        return []
    targets = {}
    for item, how in fr["reads"].items():
        it = state.items.get(item) or {}
        if it.get("kind") in ("def", "method") and it.get("sig"):
            cfid = f"{it['path']}::{item.partition(':')[2]}"
            if cfid in state.functions:
                pre = [(s["n"], p) for s in state.result(cfid)["sites"] if s.get("moved_to_caller") for p in s.get("preconditions", ())]
                if pre:
                    targets[item] = cfid, pre, it
    if not targets:
        return []
    mods = state.project()
    path, mod = fr["path"], state.rec["files"][fr["path"]]["module"]
    info = mods.infos[mod]
    cls, _, name = fr["name"].rpartition(".")
    node = info.defs.get(fr["name"])
    if node is None:
        return []
    reads = Reads.__new__(Reads)
    reads.mods, reads.infos, reads.items = mods, mods.infos, state.items
    reads.binds = {}
    local, imports = locals_of(node)
    first = (node.args.posonlyargs + node.args.args)[:1]
    recv = first[0].arg if cls and first else None
    lines = state.module(path).text()[1]
    out = []
    for x in ast.walk(node):
        if not isinstance(x, ast.Call):
            continue
        f, item, skip = x.func, None, 0
        if isinstance(f, ast.Name) and f.id not in local and f.id in info.binds:
            its, _ = reads.follow(mod, f.id)
            item = its[-1] if its else None
        elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == recv and cls:
            item, skip = next((t for t in targets if t.rpartition(".")[2] == f.attr and fr["reads"].get(t) == "self"), None), 1
        elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id not in local:
            base, ref = reads.follow(mod, f.value.id)
            if ref:
                its, _ = reads.follow(ref, f.attr)
                item = its[-1] if its else None
        if item not in targets:
            continue
        cfid, pre, it = targets[item]
        cmods = state.mods.infos[item.partition(":")[0]]
        cnode = cmods.defs.get(item.partition(":")[2])
        defaults = {}
        if cnode is not None:
            a = cnode.args
            defaults = dict(zip([p.arg for p in (a.posonlyargs + a.args)[::-1]], a.defaults[::-1]))
            defaults.update({p.arg: v for p, v in zip(a.kwonlyargs, a.kw_defaults) if v is not None})
        env = bind(x, it["sig"]["params"], defaults, skip)
        for n, p in pre:
            got = holds(p, env)
            out.append({"callee": item, "callee_site": n, "line": x.lineno, "text": source.segment(lines, x.lineno, x.col_offset, x.end_lineno, x.end_col_offset),
                        "precondition": p, "status": "met" if got else "violated" if got is False else "not shown",
                        "why": "the arguments are constants" if got is not None else "an argument that the condition speaks of is not a constant at the call: nothing here checks it"})
    return out

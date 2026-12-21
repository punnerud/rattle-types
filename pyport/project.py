"""Python modules as one project for shared/project.py: names qualified by module, imports followed, calls resolved.

A call is resolved to a unit `module:name` (a function, or `module:Class.method`) only where the text leaves no other
reading: the name is bound once in its module, by a `def` without decorators, by `from .. import` of such a name, or as
`module.name` with `module` bound once by an import. A name is open, and never resolved, if anything may rebind it:
`global`, a star import, `globals()`, `vars()`, `__dict__`, `setattr` on the module, or an assignment `module.name = ..`
seen anywhere in the project (visible monkeypatching). Monkeypatching that the project does not show is a standing
assumption, as in milestone A.

Nothing is imported or run: modules are read as text.
"""
import ast
from shared import project as P, tree as T
from . import loose
from .lang import PYTHON

DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
DYNAMIC = {"globals", "vars", "locals", "exec", "eval", "__import__"}


class Info:
    """What one module's text says about its names."""

    def __init__(self, name, tree, lines, package):
        self.name, self.tree, self.lines, self.package = name, tree, lines, package
        self.binds, self.defs, self.classes, self.star, self.dynamic = {}, {}, {}, False, False
        self.loose = loose.Module(tree)
        self.scan(tree.body)
        for n in tree.body:
            if isinstance(n, ast.ClassDef):
                for x in n.body:
                    if isinstance(x, DEFS):
                        q = f"{n.name}.{x.name}"
                        self.defs[q] = x if q not in self.defs else None      # defined twice: neither is resolved
            elif isinstance(n, DEFS):
                self.defs[n.name] = n if n.name not in self.defs else None
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in DYNAMIC:
                self.dynamic = True                         # any name of this module may be rebound
            if isinstance(n, ast.Attribute) and n.attr == "__dict__":
                self.dynamic = True
        self.top = self.top_code()

    def scan(self, body):
        for n in body:
            if isinstance(n, DEFS):
                self.bind(n.name, ("def", n.name))
            elif isinstance(n, ast.ClassDef):
                self.bind(n.name, ("class", n.name))
            elif isinstance(n, ast.Import):
                for a in n.names:
                    self.bind(a.asname or a.name.split(".")[0], ("module", a.name if a.asname else a.name.split(".")[0]))
            elif isinstance(n, ast.ImportFrom):
                base = self.absolute(n)
                for a in n.names:
                    if a.name == "*":
                        self.star = True
                    else:
                        self.bind(a.asname or a.name, ("from", (base, a.name)))
            else:
                if not any(hasattr(n, f) for f in ("body", "cases")):
                    for x in ast.walk(n):
                        if isinstance(x, ast.Name) and isinstance(x.ctx, (ast.Store, ast.Del)):
                            self.bind(x.id, ("value", None))
                else:
                    for name in loose.stored([n]) - loose.stored(getattr(n, "body", []) + getattr(n, "orelse", [])
                                                                 + getattr(n, "finalbody", []) + [y for h in getattr(n, "handlers", []) for y in h.body]):
                        self.bind(name, ("value", None))           # the head of a for or with, a handler's name
                    for f in ("body", "orelse", "finalbody"):
                        self.scan(getattr(n, f, []))
                    for h in getattr(n, "handlers", []):
                        self.scan(h.body)
                    for c in getattr(n, "cases", []):
                        self.scan(c.body)

    def bind(self, name, what):
        self.binds.setdefault(name, []).append(what)

    def absolute(self, n):
        if not n.level:
            return n.module
        parts = self.name.split(".")
        parts = parts[:len(parts) - n.level + self.package]
        return ".".join(parts + ([n.module] if n.module else []))

    def once(self, name):
        """The one binding of a name, or None if it has more, none, or may be rebound."""
        b = self.binds.get(name, [])
        if len(b) != 1 or self.star or self.dynamic or name in self.loose.rebound:
            return None
        return b[0]

    def top_code(self):
        """The hash of the module-level statements that do more than define names, or None if there are none: imports,
        defs without decorators, classes without decorators, keywords or a body that runs code, docstrings and
        assignments of literals only define names."""
        doing, imports = [], []
        for n in self.tree.body:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                imports.append(import_text(n))
                continue
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):
                continue
            if isinstance(n, (*DEFS, ast.ClassDef)):
                runs = running(n)                         # what of a def or class runs on import: never a body of a def
                if runs:
                    doing.append(runs)
                continue
            if literal(n):
                continue
            doing.append(ast.dump(n, annotate_fields=False))
        if any(lazy for _, lazy in imports):            # a lazy import moves the imported module's code to the first use
            doing.append(["imports", imports])
        return P.digest("top", doing) if doing else None


def running(n):
    """The parts of a def or class that run when the module is imported: decorators, defaults, annotations of a class,
    bases and keywords, and a class body's statements other than plain defs, docstrings and literal assignments."""
    dump = lambda xs: [ast.dump(x, annotate_fields=False) for x in xs if x is not None]
    if isinstance(n, DEFS):
        parts = dump(n.decorator_list) + dump(n.args.defaults) + dump(n.args.kw_defaults)
        return [n.name, parts] if parts else None
    parts = dump(n.decorator_list) + dump(n.bases) + dump(n.keywords)
    for x in n.body:
        if isinstance(x, (*DEFS, ast.ClassDef)):
            got = running(x)
            if got:
                parts.append(got)
        elif not (isinstance(x, ast.Expr) and isinstance(x.value, ast.Constant) or literal(x) or isinstance(x, ast.Pass)):
            parts.append(ast.dump(x, annotate_fields=False))
    plain = not n.decorator_list and not n.keywords and all(isinstance(b, ast.Name) for b in n.bases) and parts == dump(n.bases)
    return None if plain else [n.name, parts]


def import_text(n):
    """An import, and whether it is lazy (Python 3.15: `lazy import x`). An eager import runs the other module's top
    level now, a lazy one at the first use of the name; so the two are different top-level code."""
    return ast.dump(n, annotate_fields=False), bool(getattr(n, "is_lazy", 0))


def literal(n):
    """An assignment of a literal to plain names."""
    if not isinstance(n, (ast.Assign, ast.AnnAssign)) or n.value is None:
        return False
    targets = n.targets if isinstance(n, ast.Assign) else [n.target]
    if not all(isinstance(t, ast.Name) for t in targets):
        return False
    try:
        ast.literal_eval(n.value)
        return True
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return False


POLICIES = ("verified", "boundary", "assumed")


class Modules:
    """The adapter: {module name: (tree, lines, is a package)}, all read before anything is resolved, so that
    monkeypatching anywhere in them is seen.

    A call from one library (top-level package) into another follows the import policy of the one called:
      assumed    (the default) its interfaces are used, and every result that uses one lists the assumption that the
                 library runs as its source reads: no C version in its place, the same version as was read
      boundary   its interfaces are used, and rest on a check at run time of the result at the call. Such a check is
                 listed, NOT inserted: inserting it is not built
      verified   its interfaces are used with no assumption of their own. Nothing marks a library as verified yet
    strict: only verified libraries are used; a call into any other is unknown."""

    def __init__(self, sources, policy=None, strict=False, declared=None, maps=True):
        """declared: a function (this) -> declared.Declared, for what annotations and stubs say; None: nothing.
        maps: use the module-level maps that nothing changes (mapkeys.py). The lock file switches it off: whether a map
        is changed is read from every module of the project, and the lock's gateways do not cover that yet."""
        self.policy, self.strict, self.maps = dict(policy or {}), strict, maps
        self.infos = {name: Info(name, *x) for name, x in sources.items()}
        self.open = {}                                       # module -> names that some module assigns from outside
        for info in self.infos.values():
            self.patches(info)
        self.project = P.Project(self, PYTHON)
        self._classes = None
        self.declared = declared(self) if declared else None
        self.frozen = {}                                     # module -> its maps that nothing changes: mapkeys.py
        self._calls, self._callers, self._mentions = {}, {}, None
        self.crowded = set()                                 # units whose name more than CALLERS units use: their calls are not followed

    @property
    def classes(self):
        if self._classes is None:
            self._classes = Classes(self)
        return self._classes

    def patches(self, info):
        """Assignments to attributes of modules, and setattr on them, anywhere in this module's text."""
        aliases = {}
        for n in ast.walk(info.tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    aliases.setdefault(a.asname or a.name.split(".")[0], set()).add(a.name if a.asname else a.name.split(".")[0])
            elif isinstance(n, ast.ImportFrom) and not any(a.name == "*" for a in n.names):
                base = info.absolute(n)
                for a in n.names:                            # from package import submodule
                    aliases.setdefault(a.asname or a.name, set()).add(f"{base}.{a.name}")
        for n in ast.walk(info.tree):
            target, name = None, None
            if isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del)):
                target, name = n.value, n.attr
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("setattr", "delattr") and n.args:
                target = n.args[0]
                name = n.args[1].value if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) and isinstance(n.args[1].value, str) else "*"
            if isinstance(target, ast.Name):
                for m in aliases.get(target.id, ()):
                    self.open.setdefault(m, set()).add(name)

    def info(self, name):
        return self.infos.get(name)

    def resolve(self, mod, name, depth=0):
        """("def", unit), ("class", module:Class) or ("module", name) for a module-level name, or None."""
        info = self.infos.get(mod)
        if info is None or depth > 8 or name in self.open.get(mod, ()) or "*" in self.open.get(mod, ()):
            return None
        b = info.once(name)
        if b is None:
            if not info.binds.get(name) and f"{mod}.{name}" in self.infos and not info.star and not info.dynamic:
                return "module", f"{mod}.{name}"            # a submodule, as an attribute of its package
            return None
        kind, data = b
        if kind == "def":
            n = info.defs.get(name)
            return ("def", f"{mod}:{name}") if n is not None and not n.decorator_list else None
        if kind == "class":
            return "class", f"{mod}:{name}"
        if kind == "module":
            return ("module", data) if data in self.infos else None
        if kind == "from":
            base, real = data
            if f"{base}.{real}" in self.infos and (base not in self.infos or not self.infos[base].binds.get(real)):
                return "module", f"{base}.{real}"
            return self.resolve(base, real, depth + 1)
        return None

    def callee(self, mod, f, local, owner=None):
        """(unit, assumptions) of what the call's function expression names, or None. local: names local to the caller;
        owner: (class, receiver) in a method."""
        got = self.callee1(mod, f, local, owner)
        if got is None or got[0].split(".")[0].partition(":")[0] == mod.split(".")[0]:
            return got
        lib = got[0].partition(":")[0].split(".")[0]
        how = self.policy.get(lib, "assumed")
        if self.strict and how != "verified":
            return None
        extra = {"assumed": (("library", f"the library {lib} runs as its source reads"),),
                 "boundary": (("boundary", f"a check at run time of the result of {got[0]}"),), "verified": ()}[how]
        return got[0], got[1] + extra

    def callee1(self, mod, f, local, owner):
        if owner and isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == owner[1]:
            return self.classes.method(owner[0], f.attr)
        if isinstance(f, ast.Name):
            if f.id in local:
                return None
            got = self.resolve(mod, f.id)
        elif isinstance(f, ast.Attribute):
            base = self.module_of(mod, f.value, local)
            got = self.resolve(base, f.attr) if base else None
        else:
            return None
        return (got[1], ()) if got and got[0] == "def" else None

    def module_of(self, mod, e, local):
        """The module that an expression names, or None."""
        if isinstance(e, ast.Name):
            got = None if e.id in local else self.resolve(mod, e.id)
        elif isinstance(e, ast.Attribute):
            base = self.module_of(mod, e.value, local)
            got = self.resolve(base, e.attr) if base else None
        else:
            return None
        return got[1] if got and got[0] == "module" else None

    # ---- what shared/project.py asks
    def node(self, fn):
        mod, _, qual = fn.partition(":")
        info = self.infos.get(mod)
        return info, info.defs.get(qual) if info else None

    def tree(self, fn):
        info, n = self.node(fn)
        if n is None:
            return None
        return translate(self, info, n, fn.partition(":")[2])

    def module(self, fn):
        return fn.partition(":")[0]

    # ---- what the border of shared/project.py asks: how a call's arguments meet the parameters, and who calls a unit
    def binding(self, unit, call):
        """{parameter of the callee: the index among the call's reads of the argument that it gets, or
        ("const", value) for a default that is a constant}, as Python binds them, for a Call node of the unit's tree.
        A parameter that is left out gets something that is not seen here (a default that is computed, the receiver).
        None: the arguments cannot be matched (`*` or `**` at the call, or the call would not bind at all)."""
        if unit not in self._calls:
            info, n = self.node(unit)
            found = {}
            for x in ast.walk(n) if n is not None else ():
                if isinstance(x, ast.Call):
                    at = tuple(getattr(x, f, 0) for f in ("lineno", "col_offset", "end_lineno", "end_col_offset"))
                    found[at] = x if at not in found else None
            self._calls[unit] = found
        x = self._calls[unit].get(tuple(call.at))
        _, d = self.node(call.fn)
        if x is None or d is None:
            return None
        return bind(x, d, len(call.reads), "." in call.fn.partition(":")[2])

    def mentions(self):
        """name -> the units that name it (as a name, an attribute or a text), with how often; and the names that code
        outside every unit names: top-level code, a class body, a decorator, a default."""
        if self._mentions is None:
            inside, outside = {}, set()
            for mod, info in self.infos.items():
                units = {id(n): f"{mod}:{q}" for q, n in info.defs.items() if n is not None}

                def walk(x, unit):
                    if isinstance(x, DEFS) and id(x) in units and unit is None:
                        for y in x.decorator_list + x.args.defaults + [k for k in x.args.kw_defaults if k is not None]:
                            walk(y, None)
                        for y in x.body:
                            walk(y, units[id(x)])
                        return
                    name = x.id if isinstance(x, ast.Name) else x.attr if isinstance(x, ast.Attribute) else \
                        x.value if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value.isidentifier() else None
                    if name is not None and unit is None:
                        outside.add(name)
                    elif name is not None:
                        inside.setdefault(name, {}).setdefault(unit, 0)
                        inside[name][unit] += 1
                    for y in ast.iter_child_nodes(x):
                        walk(y, unit)
                for x in info.tree.body:
                    if isinstance(x, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in x.targets):
                        continue                              # the names that `import *` takes: a use only where one is used
                    walk(x, None)
            self._mentions = inside, outside
        return self._mentions

    def callers(self, unit):
        """([(caller, place of the call)], open): every call of the unit that the project resolves; and whether it
        may be called where the project does not resolve the call. It is open unless every place in the project's
        text that has its name (as a name, an attribute, or a text that is the name) is a call that is resolved to
        it; a method also if its class has a base, or the method a special name. A call by a computed name
        (getattr with a text that is put together) is not seen: an assumption, listed where this is used."""
        if unit in self._callers:
            return self._callers[unit]
        mod, _, qual = unit.partition(":")
        info, n = self.node(unit)
        short = qual.rpartition(".")[2]
        inside, outside = self.mentions()
        users = inside.get(short, {})
        open_ = n is None or bool(n.decorator_list) or info.dynamic or info.star or short in outside or short.startswith("__") \
            or short in self.open.get(mod, ()) or "*" in self.open.get(mod, ()) or len(users) > CALLERS
        if "." in qual and not open_:
            c = next((x for x in info.tree.body if isinstance(x, ast.ClassDef) and x.name == qual.partition(".")[0]), None)
            open_ = c is None or bool(c.bases or c.keywords or c.decorator_list) or sum(isinstance(x, ast.ClassDef) and x.name == c.name for x in info.tree.body) != 1
        calls = []
        if len(users) > CALLERS:
            self.crowded.add(unit)
        for user in sorted(users) if len(users) <= CALLERS else ():
            try:
                f = self.project.tree(user)
            except (T.Unsupported, RecursionError):
                f = None
            mine = [x for x in T.walk(f.body) if isinstance(x, T.Call) and x.fn == unit] if f is not None else []
            calls += [(user, tuple(x.at)) for x in mine]
            if len(mine) != users[user] or len({x.at for x in mine}) != len(mine):
                open_ = True                                  # a use that is no resolved call: a value, a callback, another receiver
        self._callers[unit] = calls, open_
        return self._callers[unit]


CALLERS = 40      # a name that more units than this use is not followed: the unit counts as open


def bind(call, d, reads, method):
    """Python's binding of the arguments of the ast.Call to the parameters of the def `d` (Modules.binding). reads:
    how many reads the tree's Call has; a module expression that is no plain name comes first among them."""
    if any(isinstance(x, ast.Starred) for x in call.args) or any(k.arg is None for k in call.keywords):
        return None
    first = reads - len(call.args) - len(call.keywords)
    if first not in (0, 1):
        return None
    a = d.args
    pos = [p.arg for p in a.posonlyargs + a.args]
    names = pos[len(a.posonlyargs):] + [p.arg for p in a.kwonlyargs]
    defaults = dict(zip(pos[::-1], a.defaults[::-1])) | {p.arg: v for p, v in zip(a.kwonlyargs, a.kw_defaults) if v is not None}
    out, given = {}, set()
    if method:                                                # self.m(..): the receiver is not among the reads
        if not pos:
            return None
        given.add(pos[0])
        pos = pos[1:]
    for i, _ in enumerate(call.args):
        if i < len(pos):
            out[pos[i]] = first + i
            given.add(pos[i])
        elif a.vararg is None:
            return None
    for j, k in enumerate(call.keywords):
        if k.arg in given:
            return None
        if k.arg in names:
            out[k.arg] = first + len(call.args) + j
            given.add(k.arg)
        elif a.kwarg is None:
            return None
    for p in [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs]:
        if p in given:
            continue
        v = defaults.get(p)
        if v is None:
            return None                                       # no argument and no default: the call does not bind
        if isinstance(v, ast.Constant) and (v.value is None or isinstance(v.value, (bool, int, float, str, bytes))):
            out[p] = ("const", v.value)
    return out


def translate(mods, info, n, name):
    """The checking tree of one function, with the calls that the project resolves, and its receiver if it is a method
    of a class whose family the project shows whole."""
    me, owner = None, None
    cls, _, meth = name.rpartition(".")
    q = f"{info.name}:{cls}"
    if cls and "." not in cls and q in mods.classes.found and n in mods.classes.found[q][1].body and receiver(n):
        got = mods.classes.facts(q)
        if got is not None:
            r = receiver(n)
            owner = q, r
            me = {"param": r, "class": q, "tag": ("self", f"{r}: an instance of {cls}, or of a subclass"), "attrs": got[0], "data": frozenset(got[1])}
    t = loose.Translate(info.loose)
    t.resolve = lambda f, local: mods.callee(info.name, f, local, owner)
    if mods.declared is not None:
        t.claims = mods.declared.unit(info, n, name)
    f = t.function(n, name)
    f.me = me
    if info.name not in mods.frozen and not mods.maps:
        mods.frozen[info.name] = {}
    if info.name not in mods.frozen:
        from . import mapkeys
        mods.frozen[info.name] = mapkeys.frozen(mods, info)
    if mods.frozen[info.name]:
        f.constants = {**f.constants, **mods.frozen[info.name]}
    return f


def stdlib(library):
    """Modules of the survey's Library (survey/survey.py), as the project of the whole standard library."""
    return Modules({name: (m.tree, m.lines, m.package) for name, m in library.mods.items()})


# ---- classes: what a method's receiver is, and what its attributes hold
GETTERS = {"__getattr__", "__getattribute__", "__setattr__", "__delattr__", "__get__", "__set__", "__set_name__", "__init_subclass__", "__class_getitem__"}
BUILTIN_CLASSES = {"object", "Exception", "BaseException", "ValueError", "TypeError", "KeyError", "IndexError", "RuntimeError",
                   "LookupError", "OSError", "ArithmeticError", "AttributeError", "Warning", "UserWarning", "DeprecationWarning"}


def kind_of_value(e, info, params):
    """(kind, length, assumption) of what an expression gives, from its syntax alone, or None."""
    match e:
        case ast.List() | ast.ListComp():
            return "list", None, None
        case ast.Dict() | ast.DictComp():
            return "map", None, None
        case ast.Set() | ast.SetComp():
            return "set", None, None
        case ast.Tuple(elts=xs):
            return "tuple", None if any(isinstance(x, ast.Starred) for x in xs) else len(xs), None
        case ast.JoinedStr():
            return "text", None, None
        case ast.Constant(value=v):
            k = {bool: "bool", int: "int", float: "float", str: "text", bytes: "bytes", type(None): "none"}.get(type(v))
            return (k, len(v) if isinstance(v, (str, bytes)) else None, None) if k else None
        case ast.Call(func=ast.Name(id=f), args=xs, keywords=ks) if f in ("list", "dict", "set", "tuple", "str", "int", "bytes", "frozenset") \
                and info.loose.builtin(f) and (f != "dict" or not xs) and (f in ("list", "dict", "set", "tuple", "frozenset") or len(xs) <= 1 and not ks):
            return {"list": "list", "dict": "map", "set": "set", "frozenset": "set", "tuple": "tuple", "str": "text", "int": "int", "bytes": "bytes"}[f], None, None
        case ast.Name(id=n) if n in params and params[n]:
            return params[n], None, ("declared", f"{n}: {params[n]}, as declared")
    return None


class Classes:
    """Facts about the classes of a project. A fact about an attribute rests on one assumption, that the project shows
    every place that sets it: no code outside it, and no setattr with a computed name outside the class's module."""

    def __init__(self, mods):
        self.mods, self.found, self.bases, self.outside, self.stores, self.memo = mods, {}, {}, set(), {}, {}
        selfs = set()
        for info in mods.infos.values():
            for n in info.tree.body:
                if isinstance(n, ast.ClassDef) and info.once(n.name):
                    q = f"{info.name}:{n.name}"
                    self.found[q] = (info, n)
                    for x in n.body:
                        me = receiver(x)
                        if me:
                            for y in ast.walk(x):
                                if isinstance(y, ast.Attribute) and isinstance(y.ctx, (ast.Store, ast.Del)) and isinstance(y.value, ast.Name) and y.value.id == me:
                                    selfs.add(id(y))
                                    self.stores.setdefault(q, []).append((y, x))
        for info in mods.infos.values():
            for y in ast.walk(info.tree):
                if isinstance(y, ast.Attribute) and isinstance(y.ctx, (ast.Store, ast.Del)) and id(y) not in selfs:
                    self.outside.add(y.attr)                 # set from outside: open in every class
                elif isinstance(y, ast.Call) and isinstance(y.func, ast.Name) and y.func.id in ("setattr", "delattr") and len(y.args) > 1:
                    a = y.args[1]
                    self.outside.add(a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else ("*", info.name))
        for q, (info, n) in self.found.items():
            self.bases[q] = [self.base(info, b) for b in n.bases] + (["*"] if n.keywords or n.decorator_list else [])
        self.subs = {}
        for q, bs in self.bases.items():
            for b in bs:
                self.subs.setdefault(b, set()).add(q)

    def base(self, info, b):
        if isinstance(b, ast.Name) and b.id in BUILTIN_CLASSES and info.loose.builtin(b.id):
            return "builtin"
        got = self.mods.resolve(info.name, b.id) if isinstance(b, ast.Name) else None
        if isinstance(b, ast.Attribute):
            m = self.mods.module_of(info.name, b.value, set())
            got = self.mods.resolve(m, b.attr) if m else None
        return got[1] if got and got[0] == "class" and got[1] in self.found else "*"

    def family(self, q):
        """The classes whose methods may run on an object of q: all that are linked to it by inheritance."""
        out, todo = set(), [q]
        while todo:
            c = todo.pop()
            if c in out:
                continue
            out.add(c)
            todo += [b for b in self.bases.get(c, []) if b not in ("builtin", "*")] + sorted(self.subs.get(c, ()))
        return out

    def facts(self, q):
        """(attrs, data) of class q, or None if its family has a base that the project does not show."""
        if q in self.memo:
            return self.memo[q]
        fam = self.family(q)
        if any(b == "*" for c in fam for b in self.bases[c]) or any(("*", self.found[c][0].name) in self.outside for c in fam):
            self.memo[q] = None
            return None
        defined, values = set(), {}
        for c in sorted(fam):
            info, n = self.found[c]
            for x in n.body:
                if isinstance(x, (*DEFS, ast.ClassDef)):
                    defined.add(x.name)
                elif isinstance(x, (ast.Assign, ast.AnnAssign)) and x.value is not None:
                    k = kind_of_value(x.value, info, {})
                    for t in (x.targets if isinstance(x, ast.Assign) else [x.target]):
                        if isinstance(t, ast.Name):
                            (values.setdefault(t.id, []).append(k) if k else defined.add(t.id))     # else it may be a descriptor
                elif isinstance(x, ast.AnnAssign) and isinstance(x.target, ast.Name):
                    values.setdefault(x.target.id, []).append(None)      # a field that something else fills
                else:
                    for t in ast.walk(x):
                        if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store):
                            defined.add(t.id)
            for y, meth in self.stores.get(c, ()):
                params = {a.arg: kind_name(a.annotation) for a in meth.args.posonlyargs + meth.args.args + meth.args.kwonlyargs}
                p = self.parent(meth, y)
                if isinstance(p, ast.Assign) and len(p.targets) == 1 and p.targets[0] is y:
                    values.setdefault(y.attr, []).append(kind_of_value(p.value, info, params))
                elif isinstance(p, ast.AnnAssign) and p.target is y and p.value is not None:
                    values.setdefault(y.attr, []).append(kind_of_value(p.value, info, params))
                elif isinstance(p, ast.AugAssign) and p.target is y:
                    k = kind_of_value(p.value, info, params)
                    values.setdefault(y.attr, []).append((k[0], None, k[2]) if k and k[0] in ("list", "int", "text", "bytes") and isinstance(p.op, ast.Add) else None)
                else:
                    values.setdefault(y.attr, []).append(None)          # deleted, or set by unpacking
        if defined & GETTERS:
            self.memo[q] = None
            return None
        attrs, data = {}, set()
        names = ", ".join(sorted(fam))
        for name, ks in values.items():
            if name in defined or name in self.outside or name.startswith("__") and name.endswith("__"):
                continue
            data.add(name)
            kinds = {k[0] if k else None for k in ks}
            if None in kinds or len(kinds) != 1:
                continue
            kind = kinds.pop()
            lens = {k[1] for k in ks}
            length = lens.pop() if len(lens) == 1 and kind in ("tuple", "text", "bytes") else None
            why = [("closed", f"{q.split(':')[1]}.{name} is set only where the project shows (in {names})")]
            why += sorted({k[2] for k in ks if k[2]})
            attrs[name] = (kind, length, tuple(why))
        self.memo[q] = attrs, data
        return self.memo[q]

    def parent(self, meth, y):
        if not hasattr(meth, "_parents"):
            meth._parents = {id(c): p for p in ast.walk(meth) for c in ast.iter_child_nodes(p)}
        return meth._parents.get(id(y))

    def method(self, q, name):
        """The unit that `self.name(..)` calls in a method of q, with what that rests on, or None."""
        got = self.facts(q)
        if got is None or name in got[1]:
            return None
        c, seen = q, set()
        while c not in seen:                              # q, or the one base that a chain of single bases leads to
            seen.add(c)
            info, n = self.found[c]
            if any(isinstance(x, DEFS) and x.name == name for x in n.body):
                break
            bs = [b for b in self.bases[c] if b != "builtin"]
            if len(bs) != 1 or len(self.bases[c]) != 1:
                return None
            c = bs[0]
        else:
            return None
        info, n = self.found[c]
        defs = [x for x in n.body if isinstance(x, (*DEFS, ast.ClassDef)) and x.name == name]
        bound = [x for x in n.body if name in loose.stored([x])]
        if len(defs) != 1 or len(bound) != 1 or not isinstance(defs[0], DEFS) or defs[0].decorator_list:
            return None
        if self.replaced(q, name):
            return None                                   # a class that the project shows replaces it
        return f"{info.name}:{n.name}.{name}", (("closed", f"no subclass of {q.split(':')[1]} outside the project replaces {name}"),)


def replaced(self, q, name):
    """Does a subclass of q, or another class of its family (a mixin), define this name?"""
    fam = self.family(q) - {q}
    up, c = set(), q
    while True:                                       # q's own chain of single bases is no replacement
        bs = [b for b in self.bases.get(c, []) if b != "builtin"]
        if len(bs) != 1 or bs[0] in up:
            break
        c = bs[0]
        up.add(c)
    return any(any(getattr(x, "name", None) == name or isinstance(x, (ast.Assign, ast.AnnAssign)) and name in loose.stored([x])
                   for x in self.found[d][1].body) for d in fam - up)


Classes.replaced = replaced


def receiver(x):
    """The name of a method's receiver, or None for a static or class method, or one that rebinds it."""
    if not isinstance(x, DEFS) or not x.args.posonlyargs + x.args.args:
        return None
    if any(isinstance(d, ast.Name) and d.id in ("staticmethod", "classmethod") or not isinstance(d, ast.Name) for d in x.decorator_list):
        return None
    me = (x.args.posonlyargs + x.args.args)[0].arg
    return None if me in loose.stored(x.body) else me


def kind_name(n):
    from .lang import kind_of
    return kind_of(n) if n is not None else None

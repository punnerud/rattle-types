"""What Python's declarations say: written annotations in the code, and the stubs of typeshed for libraries.

Both are CLAIMS. Python does not enforce an annotation, and a stub describes a library from outside. So nothing here
is taken as a fact: every type that this module gives carries an assumption, class `declared` for an annotation that
is written in the code that is read, and `stub` for a claim of a stub file. A result that rests on one lists it.

Stubs are read from a clone of typeshed (its `stdlib/` folder; $TYPESHED, or the default below), with `ast` only;
nothing of it is copied or imported. Version guards on `sys.version_info` are evaluated for VERSION; a guard on
anything else (the platform) keeps both branches, and what the two then say of one name is joined.

A type becomes a shared `types.Ty` only where the checker has an exact kind for it: int, bool, float, str, bytes, list,
tuple (with its shape), dict, set, None, an optional of these, and an instance of a class (for its attributes and
methods). Everything else (unions of different kinds, protocols such as Sequence, type variables) is `any`: nothing is
claimed. An overloaded function gives the join of the overloads that the call's arguments allow.
"""
import ast
import os
from dataclasses import replace
from shared.types import ANY, Ty, join
from .lang import KIND

TYPESHED = os.environ.get("TYPESHED", "/Volumes/StorSSD/data/typeshed")
VERSION = (3, 15)
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
TYPING = {"typing", "typing_extensions", "collections.abc", "_collections_abc", "_typeshed", "collections", "types", "builtins", "abc"}
MAPS = {"Dict", "Mapping", "MutableMapping", "OrderedDict", "dict"}
GENERIC = {"List": "list", "list": "list", "Set": "set", "set": "set", "FrozenSet": "set", "frozenset": "set", "Tuple": "tuple", "tuple": "tuple",
           **{m: "map" for m in MAPS}}
WRAPS = {"Annotated", "Final", "ClassVar", "Required", "NotRequired", "ReadOnly"}
NOTHING = {"Any", "object", "Incomplete", "Unused", "NoReturn", "Never", "TypeVar", "ParamSpec", "Callable", "Generic", "Protocol"}
PLAIN = {"overload", "staticmethod", "classmethod", "abstractmethod", "final", "override", "deprecated", "type_check_only", "disjoint_base"}
PROPERTY = {"property", "cached_property", "abstractproperty"}


def guard(t, consts=None):
    """True, False, or None (not known here) for the test of a module-level `if`. consts: the module's names that are
    bound once, at its top level, to True or False."""
    if isinstance(t, ast.BoolOp):
        vs = [guard(v, consts) for v in t.values]
        if isinstance(t.op, ast.And):
            return False if False in vs else None if None in vs else True
        return True if True in vs else None if None in vs else False
    if isinstance(t, ast.UnaryOp) and isinstance(t.op, ast.Not):
        g = guard(t.operand, consts)
        return None if g is None else not g
    if isinstance(t, ast.Name) and consts and t.id in consts:
        return consts[t.id]
    if isinstance(t, ast.Name) and t.id == "TYPE_CHECKING" or isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING":
        return True
    if isinstance(t, ast.Compare) and len(t.ops) == 1 and ast.unparse(t.left) == "sys.version_info" and isinstance(t.comparators[0], ast.Tuple):
        try:
            v = tuple(c.value for c in t.comparators[0].elts)
        except AttributeError:
            return None
        cur, op = VERSION[:len(v)] if len(v) <= len(VERSION) else VERSION, type(t.ops[0])
        table = {ast.GtE: cur >= v, ast.Gt: cur > v, ast.Lt: cur < v, ast.LtE: cur <= v, ast.Eq: cur == v, ast.NotEq: cur != v}
        return table.get(op)
    return None


def guarded(body, consts=None):
    """The statements of a body, through the `if`s that the guards let in, and through try."""
    for n in body:
        if isinstance(n, ast.If):
            g = guard(n.test, consts)
            if g is not False:
                yield from guarded(n.body, consts)
            if g is not True:
                yield from guarded(n.orelse, consts)
        elif isinstance(n, ast.Try):
            yield from guarded(n.body + n.orelse + [x for h in n.handlers for x in h.body] + n.finalbody, consts)
        else:
            yield n


def flags(tree):
    """The names that a module binds exactly once, at its top level and by `NAME = True` or `NAME = False`: a guard may
    read them (`MYPY = False`, then `if not MYPY:`). TYPE_CHECKING is not one: guard takes it as true."""
    stores, out = {}, {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            stores[n.id] = stores.get(n.id, 0) + 1
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            for name in n.names:
                stores[name] = 2
        elif isinstance(n, ast.alias):
            stores[(n.asname or n.name).split(".")[0]] = 2
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            stores[n.name] = 2
    for n in tree.body:
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) and isinstance(n.value, ast.Constant) \
                and isinstance(n.value.value, bool) and stores.get(n.targets[0].id) == 1 and n.targets[0].id != "TYPE_CHECKING":
            out[n.targets[0].id] = n.value.value
    return out


class Scope:
    """The names of one module, as its text binds them: name -> [(kind, data)], every binding that a guard lets in."""

    def __init__(self, name, tree, package, stub):
        self.name, self.package, self.stub, self.binds, self.stars = name, package, stub, {}, []
        for n in guarded(tree.body, None if stub else flags(tree)):
            if isinstance(n, DEFS):
                self.bind(n.name, "def", n)
            elif isinstance(n, ast.ClassDef):
                self.bind(n.name, "class", n)
            elif isinstance(n, ast.Import):
                for a in n.names:
                    self.bind(a.asname or a.name.split(".")[0], "module", a.name if a.asname else a.name.split(".")[0])
            elif isinstance(n, ast.ImportFrom):
                base = self.absolute(n)
                for a in n.names:
                    if a.name == "*":
                        self.stars.append(base)
                    else:
                        self.bind(a.asname or a.name, "from", (base, a.name))
            elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
                alias = n.value is not None and ast.unparse(n.annotation).split(".")[-1] == "TypeAlias"
                self.bind(n.target.id, "alias" if alias else "var", n.value if alias else n.annotation)
            elif isinstance(n, ast.Assign):
                for t in n.targets:
                    if isinstance(t, ast.Name):
                        self.bind(t.id, "alias", n.value)
            elif isinstance(n, getattr(ast, "TypeAlias", ())) and isinstance(n.name, ast.Name):
                self.bind(n.name.id, "alias", n.value)

    def bind(self, name, kind, data):
        self.binds.setdefault(name, []).append((kind, data))

    def absolute(self, n):
        if not n.level:
            return n.module or ""
        parts = self.name.split(".")
        parts = parts[:len(parts) - n.level + self.package]
        return ".".join(parts + ([n.module] if n.module else []))


def members(node, source):
    """{name: [(kind, data)]} of a class body: def, ann (an annotation), value (an assignment without one). For
    source, also the annotated `self.x: T` of its methods."""
    out = {}
    for n in guarded(node.body):
        if isinstance(n, DEFS):
            out.setdefault(n.name, []).append(("def", n))
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
            out.setdefault(n.target.id, []).append(("ann", n.annotation))
        elif isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    out.setdefault(t.id, []).append(("value", n.value))
        elif isinstance(n, ast.ClassDef):
            out.setdefault(n.name, []).append(("value", None))
    if source:
        for m in node.body:
            if isinstance(m, DEFS) and m.args.posonlyargs + m.args.args:
                me = (m.args.posonlyargs + m.args.args)[0].arg
                for x in ast.walk(m):
                    if isinstance(x, ast.AnnAssign) and isinstance(x.target, ast.Attribute) and isinstance(x.target.value, ast.Name) \
                            and x.target.value.id == me and x.target.attr not in out:
                        out.setdefault(("self", x.target.attr), []).append(("ann", x.annotation))
        for (_, name), v in [(k, v) for k, v in out.items() if isinstance(k, tuple)]:
            del out["self", name]
            if len({ast.dump(a) for _, a in v}) == 1:
                out[name] = v[:1]
    return out


def decorators(n):
    return {ast.unparse(d.func if isinstance(d, ast.Call) else d).split(".")[-1] for d in n.decorator_list}


class Declared:
    """The declarations of a project (pyport.project.Modules) and of the stubs under `root`.
    use: annotations (written in the code), stubs. Either can be left out, to measure what the other gives."""

    def __init__(self, mods=None, root=TYPESHED, use=("annotations", "stubs"), texts=None):
        self.mods, self.root, self.use, self.texts = mods, os.path.join(root, "stdlib"), set(use), texts
        self.scopes, self.stubs, self.memo, self.mem = {}, {}, {}, {}

    # ---- modules
    def stub(self, name):
        """The scope of a module's stub, or None. texts: {module: stub text} in place of the folder (tests)."""
        if name not in self.stubs:
            self.stubs[name] = None
            if "stubs" in self.use and name:
                if self.texts is not None:
                    src, package = self.texts.get(name), False
                else:
                    base, src, package = os.path.join(self.root, *name.split(".")), None, False
                    for path, pk in ((base + ".pyi", False), (os.path.join(base, "__init__.pyi"), True)):
                        if os.path.isfile(path):
                            with open(path, encoding="utf-8") as f:
                                src, package = f.read(), pk
                            break
                if src is not None:
                    try:
                        self.stubs[name] = Scope(name, ast.parse(src), package, True)
                    except SyntaxError:
                        pass
        return self.stubs[name]

    def source(self, name):
        info = self.mods.infos.get(name) if self.mods is not None else None
        if info is None:
            return None
        if name not in self.scopes:
            self.scopes[name] = Scope(name, info.tree, info.package, False)
        return self.scopes[name]

    def scope(self, name):
        return self.source(name) or self.stub(name)

    # ---- names
    def lookup(self, scope, name, depth=0):
        """What a name of a module means for types: (class, scope, node), (defs, scope, nodes), (module, name),
        (alias, scope, expression), (var, scope, annotation), (special, name), or None if it has more than one meaning."""
        if scope is None or depth > 8:
            return None
        entries = scope.binds.get(name)
        if not entries:
            for m in scope.stars:
                got = self.lookup(self.scope(m), name, depth + 1)
                if got:
                    return got
            return self.lookup(self.stub("builtins"), name, depth + 1) if scope.name != "builtins" else None
        if all(k == "def" for k, _ in entries):
            return "defs", scope, [d for _, d in entries]
        if len(entries) != 1:
            return None
        kind, data = entries[0]
        if kind == "class":
            return "class", scope, data
        if kind == "module":
            return "module", data
        if kind == "alias" and isinstance(data, (ast.Name, ast.Attribute)):      # another name for a module, class or function
            got = self.named(scope, data, depth + 1) if not (isinstance(data, ast.Name) and data.id == name) else None
            if got and got[0] in ("module", "class", "defs", "special"):
                return got
        if kind in ("alias", "var"):
            return kind, scope, data
        mod, real = data
        if mod in TYPING and (real in GENERIC or real in WRAPS or real in NOTHING or real in ("Optional", "Union", "Literal", "Self", "NamedTuple", "TypedDict", "Type", "type", "LiteralString", "Text")):
            return "special", real
        got = self.of_module(mod, real, depth + 1)
        return got if got else ("special", real) if mod in TYPING else None

    def of_module(self, mod, name, depth):
        """What `mod.name` means: a submodule first if the module only passes it on, then what the module's code
        binds, then what its stub binds."""
        sub = self.scope(f"{mod}.{name}") is not None
        for scope in (self.source(mod), self.stub(mod)):
            if scope is None or not (name in scope.binds or scope.stars):
                continue
            if sub and not any(k in ("def", "class") for k, _ in scope.binds.get(name, ())):
                break
            got = self.lookup(scope, name, depth)
            if got:
                return got
        return ("module", f"{mod}.{name}") if sub else None

    def named(self, scope, e, depth=0):
        """lookup, for a name or a dotted name."""
        if isinstance(e, ast.Name):
            return self.lookup(scope, e.id, depth)
        if isinstance(e, ast.Attribute):
            base = self.named(scope, e.value, depth + 1)
            if base and base[0] == "module":
                if base[1] in TYPING and (e.attr in GENERIC or e.attr in WRAPS or e.attr in NOTHING or e.attr in ("Optional", "Union", "Literal", "Self", "NamedTuple", "TypedDict")):
                    return "special", e.attr
                return self.of_module(base[1], e.attr, depth + 1)
        return None

    # ---- types
    def ty(self, e, scope, me=None, depth=0):
        """The shared type that an annotation names. ANY wherever it is not exactly one of the checker's kinds."""
        if e is None or depth > 10:
            return ANY
        if isinstance(e, ast.Constant):
            if e.value is None:
                return Ty("none")
            if isinstance(e.value, str):
                try:
                    return self.ty(ast.parse(e.value, mode="eval").body, scope, me, depth + 1)
                except SyntaxError:
                    return ANY
            return ANY
        if isinstance(e, ast.BinOp) and isinstance(e.op, ast.BitOr):
            return join([self.ty(e.left, scope, me, depth + 1), self.ty(e.right, scope, me, depth + 1)])
        args = None
        if isinstance(e, ast.Subscript):
            args = e.slice.elts if isinstance(e.slice, ast.Tuple) else [e.slice]
            e = e.value
        got = self.named(scope, e)
        if got is None:
            return ANY
        sub = lambda x: self.ty(x, scope, me, depth + 1)
        if got[0] == "special" or got[0] == "class" and (got[1].name == "builtins" or got[1].name in TYPING and got[2].name in GENERIC):
            name = got[1] if got[0] == "special" else got[2].name
            if name in ("Optional",) and args:
                return join([sub(args[0]), Ty("none")])
            if name == "Union" and args:
                return join(map(sub, args))
            if name == "Literal" and args:
                kinds = {KIND.get(type(a.value).__name__) if isinstance(a, ast.Constant) and a.value is not None else "none" if isinstance(a, ast.Constant) else None for a in args}
                return join([Ty(k) if k else ANY for k in kinds])
            if name in WRAPS:
                return sub(args[0]) if args else ANY
            if name == "Self":
                return Ty("other", cls=me) if me else ANY
            if name in ("LiteralString", "Text"):
                return Ty("text")
            kind = GENERIC.get(name) or KIND.get(name)
            if kind is None:
                if got[0] == "class" and name not in NOTHING and name not in ("type",):
                    return Ty("other", cls=f"builtins:{name}")
                return ANY
            if not args or kind not in ("list", "set", "tuple", "map"):
                return Ty(kind)
            if kind == "tuple":
                if len(args) == 2 and isinstance(args[1], ast.Constant) and args[1].value is ...:
                    return Ty("tuple", item=self.known(sub(args[0])))
                if len(args) == 1 and isinstance(args[0], ast.Tuple) and not args[0].elts:
                    return Ty("tuple", items=())
                if any(isinstance(a, ast.Starred) for a in args):
                    return Ty("tuple")
                return Ty("tuple", items=tuple(map(sub, args)))
            return Ty(kind, item=self.known(sub(args[-1] if kind == "map" else args[0])) if (len(args) == 2 if kind == "map" else len(args) == 1) else None)
        if got[0] == "alias":
            return self.ty(got[2], got[1], me, depth + 1) if isinstance(got[2], ast.expr) and not isinstance(got[2], ast.Call) else ANY
        if got[0] == "class":
            if got[1].name in TYPING and got[2].name not in ("NamedTuple",):
                return ANY                         # a protocol such as Sequence or Iterable: no kind of the checker's says it exactly
            return self.instance(got[1], got[2])
        return ANY

    def builtin_base(self, scope, node, depth=0):
        """Is the class a subclass of one of the language's own containers or numbers, as far as its bases can be read?
        Then an instance may be indexed by the language's own rules, and is not taken for a plain object."""
        for b in node.bases:
            got = self.named(scope, b.value if isinstance(b, ast.Subscript) else b)
            if got is None or got[0] == "special" and got[1] in GENERIC:
                return True
            if got[0] == "class" and (got[1].name == "builtins" and got[2].name in KIND or got[1].name in TYPING and got[2].name in GENERIC
                                      or depth < 6 and got[1].name not in TYPING and self.builtin_base(got[1], got[2], depth + 1)):
                return True
        return False

    def known(self, t):
        return t if t.known() else None

    def instance(self, scope, node):
        """The type of an instance of a class: a tuple for a NamedTuple, a map for a TypedDict, else an object."""
        key = (scope.name, scope.stub, node.name, "instance")
        if key not in self.memo:
            self.memo[key] = Ty("other", cls=f"{scope.name}:{node.name}")           # for a class that names itself
            bases = [self.named(scope, b.value if isinstance(b, ast.Subscript) else b) for b in node.bases]
            names = {b[1] for b in bases if b and b[0] == "special"} | {b[2].name for b in bases if b and b[0] == "class" and b[1].name in TYPING}
            fields = [(n.target.id, n.annotation) for n in guarded(node.body) if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)]
            me = f"{scope.name}:{node.name}"
            if "NamedTuple" in names:
                self.memo[key] = Ty("tuple", items=tuple(self.ty(a, scope, me) for _, a in fields))
            elif any(isinstance(b, ast.Subscript) and self.ty(b, scope, me).kind == "tuple" for b in node.bases):
                self.memo[key] = next(t for b in node.bases if isinstance(b, ast.Subscript) and (t := self.ty(b, scope, me)).kind == "tuple")
            else:
                below = [self.instance(b[1], b[2]) for b in bases if b and b[0] == "class" and b[1].name not in TYPING]
                if "TypedDict" in names or below and len(below) == len(node.bases) and all(t.kind == "map" and t.cls == "TypedDict" for t in below):
                    # the keys that are always there: every field of a total class that is not NotRequired, the Required
                    # fields of one that is not total, and those of the TypedDicts that it extends
                    total = not any(k.arg == "total" and isinstance(k.value, ast.Constant) and k.value.value is False for k in node.keywords)
                    wrap = lambda a: ast.unparse(a.value).split(".")[-1] if isinstance(a, ast.Subscript) else ""
                    keys = {("const", "text", repr(n)) for n, a in fields if wrap(a) == "Required" or total and wrap(a) != "NotRequired"}
                    keys -= {("const", "text", repr(n)) for n, a in fields if wrap(a) == "NotRequired"}
                    for t in below:
                        keys |= set(t.keys or ()) - {("const", "text", repr(n)) for n, _ in fields}
                    self.memo[key] = Ty("map", cls="TypedDict", keys=tuple(sorted(keys)) or None)
        return self.memo[key]

    # ---- members of classes
    def cls(self, ident):
        """[(scope, class node)] for a class's name `module:Class`: in the code that is read, then in its stub."""
        mod, _, name = ident.partition(":")
        out = []
        for scope in (self.source(mod) if "annotations" in self.use else None, self.stub(mod)):
            e = scope.binds.get(name) if scope is not None else None
            if e and len(e) == 1 and e[0][0] == "class":
                out.append((scope, e[0][1]))
        return out

    def member(self, ident, name, depth=0):
        """(attr | property | method, Ty, ((class, text), ..)) of an attribute of the instances of a class, or None."""
        key = (ident, name)
        if key in self.mem:
            return self.mem[key]
        self.mem[key] = None
        found = self.cls(ident)
        for scope, node in found:
            got = members(node, not scope.stub).get(name)
            if not got:
                continue
            out = self.said(scope, node, ident, name, got)
            if out is not None or scope.stub:
                self.mem[key] = out
                return out
        if depth < 6:                                # not set in the class itself: its bases, the first that has it
            for scope, node in found[:1]:
                for b in node.bases:
                    base = self.named(scope, b.value if isinstance(b, ast.Subscript) else b)
                    if base and base[0] == "class" and base[1].name not in ("builtins",):
                        out = self.member(f"{base[1].name}:{base[2].name}", name, depth + 1)
                        if out is not None:
                            self.mem[key] = out
                            return out
        return None

    def said(self, scope, node, ident, name, entries):
        cls, how = ("stub", "typeshed: ") if scope.stub else ("declared", "")
        shown = f"{how}{scope.name}.{node.name}.{name}"
        if all(k == "ann" for k, _ in entries):
            t = join([self.ty(a, scope, ident) for _, a in entries])
            return ("attr", t, ((cls, f"{shown}: {ast.unparse(entries[0][1])[:60]}, a plain attribute{', as declared' * (not scope.stub)}"),)) if t.known() else None
        if not all(k == "def" for k, _ in entries):
            return None
        defs = [d for _, d in entries]
        decs = set().union(*map(decorators, defs))
        if decs & {"setter", "deleter", "getter"}:
            defs = [d for d in defs if not decorators(d) & {"setter", "deleter"}]
            decs = set().union(*map(decorators, defs)) - {"getter"}
        if not scope.stub and decs - PLAIN - PROPERTY or any(isinstance(d, ast.AsyncFunctionDef) or d.returns is None for d in defs):
            return None
        t = join([self.ty(d.returns, scope, ident) for d in defs])
        if not t.known():
            return None
        said = f"{shown}{'' if decs & PROPERTY else '()'} gives {ast.unparse(defs[0].returns)[:60]}{', as declared' * (not scope.stub)}"
        return "property" if decs & PROPERTY else "method", t, ((cls, said),)

    # ---- one function of the project
    def unit(self, info, node, qual):
        return Unit(self, info, node, qual)


class Unit:
    """The declarations that one function sees: `tree.Function.claims`, and the adapter's questions while it
    translates (the type of a call, of a module-level value, of an annotation)."""

    def __init__(self, d, info, node, qual):
        self.d, self.info, self.qual = d, info, qual
        self.scope = d.source(info.name)
        self.params = self.parameters(node) if self.scope is not None else {}
        self.result = self.returned(node) if self.scope is not None else None      # (Ty, assumptions) or None

    def returned(self, node):
        """The declared type of the result: the annotation, which every return of the body is then held to
        (the border, shared/project.py). Not of a generator or a coroutine, whose call gives something else, and not under a
        decorator, which may put another function in its place."""
        if node.returns is None or "annotations" not in self.d.use or isinstance(node, ast.AsyncFunctionDef) or node.decorator_list:
            return None
        if any(isinstance(y, (ast.Yield, ast.YieldFrom)) for y in ast.walk(node)):
            return None
        cls = self.qual.rpartition(".")[0]
        t = self.d.ty(node.returns, self.scope, f"{self.info.name}:{cls}" if cls and "." not in cls else None)
        if not t.known():
            return None
        return t, (("declared", f"{self.info.name}.{self.qual}() gives {ast.unparse(node.returns)[:50]}, as declared"),)

    def member(self, cls, name):
        return self.d.member(cls, name)

    def parameters(self, node):
        d, out = self.d, {}
        cls, _, _ = self.qual.rpartition(".")
        me = f"{self.info.name}:{cls}" if cls and "." not in cls else None
        a = node.args
        plain = a.posonlyargs + a.args + a.kwonlyargs
        defaults = dict(zip([p.arg for p in (a.posonlyargs + a.args)[::-1]], a.defaults[::-1])) | {p.arg: v for p, v in zip(a.kwonlyargs, a.kw_defaults) if v is not None}
        stub = None
        s = d.stub(self.info.name)
        if s is not None:                                     # the same function in its module's stub
            if not cls:
                got = d.lookup(s, self.qual) if self.qual in s.binds else None
                stub = (got[1], got[2]) if got and got[0] == "defs" and got[1].stub else None
            elif me:
                e = s.binds.get(cls)
                if e and len(e) == 1 and e[0][0] == "class":
                    ds = [x for k, x in members(e[0][1], False).get(self.qual.rpartition(".")[2], []) if k == "def"]
                    stub = (s, ds) if ds else None
        from .project import receiver
        for i, p in enumerate(plain):
            none = isinstance(defaults.get(p.arg), ast.Constant) and defaults[p.arg].value is None
            if i == 0 and me and receiver(node) == p.arg and p in (a.posonlyargs + a.args)[:1]:
                e = self.scope.binds.get(cls)
                if d.use and e and len(e) == 1 and e[0][0] == "class" and not d.builtin_base(self.scope, e[0][1]):
                    out[p.arg] = Ty("other", cls=me), (("self", f"{p.arg}: an instance of {cls}, or of a subclass"),)
            elif p.annotation is not None and "annotations" in d.use:
                t = d.ty(p.annotation, self.scope, me)
                if t.known():
                    out[p.arg] = replace(t, opt=True) if none and t.kind != "none" else t, (("declared", f"{p.arg}: {ast.unparse(p.annotation)[:60]}, as declared"),)
            elif p.annotation is None and stub is not None:
                anns = [q.annotation for ds in [stub[1]] for x in ds for q in x.args.posonlyargs + x.args.args + x.args.kwonlyargs if q.arg in (p.arg, "__" + p.arg)]
                if anns and len(anns) == len(stub[1]) and all(anns):
                    t = join([d.ty(x, stub[0], me) for x in anns])
                    if t.known():
                        out[p.arg] = replace(t, opt=True) if none and t.kind != "none" else t, \
                            (("stub", f"typeshed: {self.info.name}.{self.qual}: {p.arg}: {' | '.join(dict.fromkeys(ast.unparse(x)[:40] for x in anns))}"),)
        return out

    def root_ok(self, e, local):
        """Does the expression start at a module-level name that the module binds once (or a builtin)?"""
        while isinstance(e, ast.Attribute):
            e = e.value
        if not isinstance(e, ast.Name) or e.id in local:
            return False
        mods = self.d.mods
        if e.id in mods.open.get(self.info.name, ()) or "*" in mods.open.get(self.info.name, ()):
            return False
        return self.info.once(e.id) is not None or self.info.loose.builtin(e.id)

    def call(self, f, xs, ks, local):
        """(Ty, assumptions) of the result of a call of what `f` names, or None."""
        if self.scope is None or not self.root_ok(f, local):
            return None
        d, got = self.d, self.d.named(self.scope, f)
        if got is None:
            return None
        if got[0] == "class":
            scope, node = got[1], got[2]
            if not scope.stub and "annotations" not in d.use:
                return None
            t = d.ty(f, self.scope)
            if not t.known() or not scope.stub and (node.decorator_list and decorators(node) - {"dataclass", "final", "total_ordering", "runtime_checkable"} or
                                                   any(k.arg == "metaclass" for k in node.keywords) or "__new__" in members(node, False)):
                return None
            return t, (("stub" if scope.stub else "declared", f"{'typeshed: ' * scope.stub}a call of the class {scope.name}.{node.name} gives an instance of it"),)
        if got[0] != "defs":
            return None
        scope, defs = got[1], got[2]
        if not scope.stub and (any(d.returns is None for d in defs) or "annotations" not in d.use or any(decorators(x) - PLAIN for x in defs)):
            s = d.stub(scope.name)                            # no usable annotation in the code: what its stub says
            e = d.lookup(s, defs[0].name) if s is not None and defs[0].name in s.binds else None
            if not e or e[0] != "defs" or not e[1].stub:
                return None
            scope, defs = s, e[2]
        fits = pick(defs, xs, ks, lambda a: d.ty(a, scope))
        if not fits or any(isinstance(x, ast.AsyncFunctionDef) or x.returns is None for x in fits):
            return None
        if not scope.stub and any(isinstance(y, (ast.Yield, ast.YieldFrom)) for x in fits for y in ast.walk(x)):
            return None
        t = join([d.ty(x.returns, scope) for x in fits])
        if not t.known():
            return None
        text = f"{scope.name}.{defs[0].name}() gives {' | '.join(dict.fromkeys(ast.unparse(x.returns)[:50] for x in fits))}"
        return t, ((("stub", f"typeshed: {text}"),) if scope.stub else (("declared", f"{text}, as declared"),))

    def value(self, e, local):
        """(Ty, assumptions) of a module-level variable that an annotation or a stub describes, or None."""
        if self.scope is None or isinstance(e, ast.Name) and self.info.loose.builtin(e.id) or not self.root_ok(e, local):
            return None
        got = self.d.named(self.scope, e)
        if got is None or got[0] != "var":
            if isinstance(e, ast.Attribute):                  # a variable of a module whose source has no annotation
                base = self.d.named(self.scope, e.value)
                s = self.d.stub(base[1]) if base and base[0] == "module" else None
                got = self.d.lookup(s, e.attr) if s is not None and e.attr in s.binds else None
            if got is None or got[0] != "var":
                return None
        scope, ann = got[1], got[2]
        if not scope.stub and "annotations" not in self.d.use:
            return None
        t = self.d.ty(ann, scope)
        if not t.known():
            return None
        said = f"{scope.name}.{ast.unparse(e).split('.')[-1]}: {ast.unparse(ann)[:60]}"
        return t, ((("stub", f"typeshed: {said}"),) if scope.stub else (("declared", f"{said}, as declared"),))

    def ann(self, annotation, target):
        """(Ty, assumptions) of an annotated assignment in the function's body, or None."""
        if self.scope is None or "annotations" not in self.d.use:
            return None
        cls = self.qual.rpartition(".")[0]
        t = self.d.ty(annotation, self.scope, f"{self.info.name}:{cls}" if cls and "." not in cls else None)
        return (t, (("declared", f"{ast.unparse(target)[:40]}: {ast.unparse(annotation)[:60]}, as declared"),)) if t.known() else None


def pick(defs, xs, ks, ty):
    """The overloads that a call's arguments allow: by their number and names, and by the kinds of literal arguments.
    A call with * or ** allows all."""
    if len(defs) == 1 or any(isinstance(x, ast.Starred) for x in xs) or any(k.arg is None for k in ks):
        return defs
    out = []
    for d in defs:
        a = d.args
        pos = a.posonlyargs + a.args
        static = "staticmethod" in decorators(d)
        if pos and pos[0].arg in ("self", "cls") and not static:
            pos = pos[1:]
        names = {p.arg for p in a.args + a.kwonlyargs}
        need = len(pos) - len(a.defaults)
        given = {k.arg for k in ks}
        if len(xs) > len(pos) and not a.vararg or not a.kwarg and given - names:
            continue
        if len(xs) + len(given & {p.arg for p in pos}) < need:
            continue
        if any(p.arg not in given for p, v in zip(a.kwonlyargs, a.kw_defaults) if v is None):
            continue
        ok = True
        for x, p in list(zip(xs, pos)) + [(k.value, p) for k in ks for p in a.args + a.kwonlyargs if p.arg == k.arg]:
            if isinstance(x, ast.Constant) and p.annotation is not None:
                t = ty(p.annotation)
                kind = "none" if x.value is None else KIND.get(type(x.value).__name__)
                if t.known() and kind and not (t.kind == kind or t.opt and kind == "none" or (t.kind, kind) in (("int", "bool"), ("float", "int"), ("float", "bool"))):
                    ok = False
        if ok:
            out.append(d)
    return out


def _inner(self):
    """The same declarations for a nested function: its own parameters are not the outer function's."""
    u = Unit.__new__(Unit)
    u.d, u.info, u.qual, u.scope, u.params, u.result = self.d, self.info, self.qual, self.scope, {}, None
    return u


Unit.inner = _inner

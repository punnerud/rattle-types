"""Rattle types in Python: `Annotated[int, "self != 0"]`. The rule is shared/cover.py; the command is typed.py.

    NonZero = Annotated[int, "self != 0"]          at the top of a module (or `type NonZero = ...`)

    def share(total: int, n: NonZero) -> int:      covered: nothing in it, or in what it calls, may raise
        return total // n

To Python and to mypy or Pyright, NonZero is `int`. Nothing is imported or run here.

Three readers, each for one thing:
  - `scan` walks the plain syntax tree with Python's scopes, and lists every use of a function or type of ours. It is what the
    others are held against: a call that it sees and the tree does not have, or a use that nobody can follow (a function passed
    on as a value, a condition inside `list[...]`), is reported.
  - pyport/strict.py reads a covered function, whole or not at all.
  - pyport/loose.py reads any other function that calls one of ours: only the values that it gives must be shown there.

What cannot be seen, and is said in lang/python/README.md: getattr, globals(), exec, monkey patching from code that is not
checked, and callers outside the files.
"""
import ast
import io
import os
import re
import tokenize
from dataclasses import replace

from pyport import loose
from pyport.lang import PYTHON
from pyport.strict import ANY, INT, NONE, PLAIN, Reader, Refused, Signature, hashable, ty
from shared import assume as A
from shared import cover, refine
from shared import tree as T

from .pyadapter import judge_words, plans_of

WORDS = cover.Words(trust="# rattle:trust REASON", safe="# rattle:safe", stop="raise", risk={"panic": "this exception may be raised", "index": "the index may be out of range, or the key missing"})
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
TYPING = {"typing", "typing_extensions"}
GENERIC = {"List": "list", "Dict": "dict", "Set": "set", "Tuple": "tuple"}
TYPE_ALIAS = getattr(ast, "TypeAlias", ())             # `type X = ...`, from Python 3.12


class File:
    """One module: what its top level binds."""

    def __init__(self, path, data, given=True):
        self.path, self.given, self.bad = path, given, []
        self.times = None                                      # how often the module binds each name, counted when first asked
        self.text = data.decode("utf-8-sig")
        self.tree = ast.parse(self.text)
        self.module = loose.Module(self.tree)
        self.name = os.path.splitext(os.path.abspath(path))[0].replace(os.sep, "/")
        self.name = self.name.removesuffix("/__init__")
        self.short = self.name.rsplit("/", 1)[-1]
        self.package = self.name if os.path.basename(path) == "__init__.py" else self.name.rpartition("/")[0]
        self.functions, self.aliases, self.values, self.imports, self.stars, self.nested_imports = {}, {}, {}, {}, [], []
        self.parents = {c: p for p in ast.walk(self.tree) for c in ast.iter_child_nodes(p)}
        for n in self.top(self.tree.body):
            if isinstance(n, FUNCS):
                self.functions[n.name] = n
            elif TYPE_ALIAS and isinstance(n, TYPE_ALIAS):
                self.aliases[n.name.id] = n.value
                if n.type_params:
                    self.aliases.pop(n.name.id)
            elif isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                self.values[n.targets[0].id] = n.value
            elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value:
                self.values[n.target.id] = n.value
        for n in ast.walk(self.tree):
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                if self.scope_of(n) is not self.tree:
                    self.nested_imports.append(n)
                    continue
                for a in n.names:
                    if a.name == "*":
                        self.stars.append(n)
                    elif isinstance(n, ast.Import):
                        self.imports.setdefault(a.asname or a.name.split(".")[0], []).append((0, a.name if a.asname else a.name.split(".")[0], None))
                    else:
                        self.imports.setdefault(a.asname or a.name, []).append((n.level, n.module or "", a.name))
        self.comments()

    def top(self, body):
        """Statements of the module's top level; inside `if`, `try`, `with`, loops and `match` too, where a name may be bound twice (then
        `once` says no)."""
        for n in body:
            yield n
            if not isinstance(n, (*FUNCS, ast.ClassDef)):
                for part in ("body", "orelse", "finalbody"):
                    yield from self.top(getattr(n, part, ()))
                for h in (*getattr(n, "handlers", ()), *getattr(n, "cases", ())):
                    yield from self.top(h.body)

    def scope_of(self, n):
        """The function, lambda, class or module that n stands in."""
        n = self.parents.get(n, self.tree)
        while not isinstance(n, (*FUNCS, ast.Lambda, ast.ClassDef, ast.Module)):
            n = self.parents[n]
        return n

    def once(self, name):
        """Is this name of the module bound at one place only?"""
        if self.times is None:
            self.times = {}
            for n in ast.walk(self.tree):
                if isinstance(n, ast.Global):
                    for x in n.names:
                        self.times[x] = self.times.get(x, 0) + 2           # a function may set it at any time
                    continue
                x = n.name if isinstance(n, (*FUNCS, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) \
                    else n.id if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)) \
                    else n.asname or n.name.split(".")[0] if isinstance(n, ast.alias) else n.rest if isinstance(n, ast.MatchMapping) else None
                if x and self.scope_of(n) is self.tree and not self.in_comprehension(n):
                    self.times[x] = self.times.get(x, 0) + 1
        return self.times.get(name) == 1

    def in_comprehension(self, n):
        while n in self.parents and not isinstance(n, ast.stmt):
            n = self.parents[n]
            if isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                return True
        return False

    def comments(self):
        """`# rattle:` above functions. Any other one is an error: a promise that nobody reads would be a gap."""
        self.trust, self.safe, self.weak, above = {}, set(), set(), {}
        for t in tokenize.generate_tokens(io.StringIO(self.text).readline):
            if t.type == tokenize.COMMENT and re.match(r"#+\s*rattle\s*:(?!\s*\()", t.string, re.I):      # `rattle: (` is anyport's
                above[t.start[0]] = (t.start[1], t.string, t.line.strip().startswith("#"))
        lines = self.text.splitlines()
        first = {}
        for n in ast.walk(self.tree):
            if isinstance(n, FUNCS):
                first[min([n.lineno, *(d.lineno for d in n.decorator_list)])] = n
        for line, (col, text, own_line) in above.items():
            at = line + 1
            while at <= len(lines) and lines[at - 1].strip().startswith("#"):
                at += 1
            n, words = first.get(at), re.sub(r"^#+\s*", "", text)
            if own_line and n is not None and re.fullmatch(r"rattle:trust\s+\S.*", words):
                self.trust[n] = words.split(None, 1)[1].strip()
            elif own_line and n is not None and words.strip() == "rattle:safe":
                self.safe.add(n)
            elif own_line and n is not None and words.strip() == "rattle:weak":
                self.weak.add(n)
            else:
                self.bad.append((line, col + 1, f"`{text.strip()}` is not understood: # rattle:trust REASON, # rattle:safe or # rattle:weak stands on a line above a function"))
        for n in self.weak & (self.safe | set(self.trust)):
            self.bad.append((n.lineno, n.col_offset + 1, f"{n.name} is marked # rattle:weak and something else: only one of them can hold"))


class Program:
    def __init__(self, files):
        self.files, self.bad, self.known, self.used, self.signatures, self.absent = {}, [], {}, set(), {}, {}
        for path, data in files:
            try:
                f = File(path, data)
                self.files[f.name] = f
            except (SyntaxError, ValueError, RecursionError, tokenize.TokenError) as e:
                self.bad.append((path, getattr(e, "lineno", 0) or 0, 1, f"cannot be read as Python: {getattr(e, 'msg', None) or e}"))

    # ---- names across files
    def find(self, f, level, dotted):
        """The File that an import of module `dotted` means, or None if it is not here."""
        parts = [p for p in dotted.split(".") if p]
        folders = []
        if level:
            folder = f.package
            for _ in range(level - 1):
                folder = folder.rpartition("/")[0]
            folders = [folder]
        else:
            folder = f.name.rpartition("/")[0]
            while folder:                                  # the source root is some folder above
                folders.append(folder)
                folder = folder.rpartition("/")[0]
        for folder in folders:
            name = "/".join([folder, *parts])
            if name in self.files:
                return self.files[name]
            if name in self.absent:
                continue
            for p in (name + ".py", name + "/__init__.py"):
                if parts and os.path.isfile(p) and "/site-packages/" not in p:
                    try:
                        with open(p, "rb") as h:
                            g = File(p, h.read(), given=False)     # read for what it declares; it is not judged here
                    except (OSError, SyntaxError, ValueError, tokenize.TokenError):
                        break
                    self.files[name] = g
                    return g
            self.absent[name] = True
        return None

    def named(self, f, name, seen=()):
        """What a top-level name of a module means: ("function", File, node) | ("alias", File, name) | ("constant", value) |
        ("module", File or None, dotted) | ("other",) | None (not bound there)."""
        key = f.name, name
        if key in seen:
            return ("other",)
        if key not in self.known:
            self.known[key] = self.named_(f, name, (*seen, key))
        return self.known[key]

    def named_(self, f, name, seen):
        if name in f.imports:
            got = []
            for level, module, attr in f.imports[name]:
                if attr is None:
                    got.append(("module", self.find(f, 0, module), module))
                    continue
                g = self.find(f, level, module)
                x = self.named(g, attr, seen) if g else None
                if x is None:
                    sub = self.find(f, level, f"{module}.{attr}")
                    x = ("module", sub, attr) if sub else ("other",)
                got.append(x)
            if len(got) == 1 and f.once(name):
                return got[0]
            return ("twice", got) if any(self.ours(x) for x in got) else ("other",)
        if name in f.functions:
            x = ("function", f, f.functions[name])
            return x if f.once(name) else ("twice", [x])
        if name in f.aliases or name in f.values and self.is_type(f, f.values[name], seen):
            x = ("alias", f, name)
            return x if f.once(name) else ("twice", [x])
        if name in f.values:
            v = f.values[name]
            neg = isinstance(v, ast.UnaryOp) and isinstance(v.op, ast.USub) and isinstance(v.operand, ast.Constant) and type(v.operand.value) in (int, float)
            if f.once(name) and (neg or isinstance(v, ast.Constant) and type(v.value) in (int, str, bool, float, bytes)):
                return ("constant", -v.operand.value if neg else v.value)
            return ("other",)
        if f.module.bound.get(name):
            return ("other",)
        for s in f.stars:
            g = self.find(f, s.level, s.module or "")
            x = self.named(g, name, seen) if g and not name.startswith("_") else None
            if x:
                return x if f.module.bound.get(name) is None else ("twice", [x])
        return None

    def ours(self, x):
        """Is this a function or type that a rule here hangs on?"""
        if x and x[0] == "twice":
            return any(self.ours(y) for y in x[1])
        return bool(x) and (x[0] == "alias" and self.alias_has(x[1], x[2]) or x[0] == "function" and self.conditions(x[1], x[2]))

    def conditions(self, f, n):
        """Do the annotations of this function name a type with a condition?"""
        return any(self.mentions(f, a) for a in self.slots(n))

    def slots(self, n):
        a = n.args
        return [x.annotation for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x and x.annotation] + ([n.returns] if n.returns else [])

    def alias_has(self, f, name, seen=()):
        if (f.name, name) in seen:
            return False
        return self.mentions(f, f.aliases.get(name, f.values.get(name)), (*seen, (f.name, name)))

    def mentions(self, f, a, seen=()):
        """Does this type expression hold a condition, at any depth?"""
        for x in ast.walk(a):
            if self.condition_text(f, x) is not None:
                return True
            if isinstance(x, (ast.Name, ast.Attribute)):
                got = self.dotted(f, x)
                if got and got[0] == "alias" and self.alias_has(got[1], got[2], seen):
                    return True
            if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value.strip() and len(x.value) < 200:
                try:
                    inner = ast.parse(x.value.strip(), mode="eval").body
                except (SyntaxError, ValueError):
                    continue
                if not isinstance(inner, ast.Constant) and "self" not in x.value and self.mentions(f, inner, seen):
                    return True
        return False

    def is_type(self, f, v, seen=()):
        """Is the value of `X = ...` a type that this reader has a use for? Only then is X an alias."""
        if isinstance(v, ast.Subscript):
            head = v.value
            return self.typing(f, head) is not None or isinstance(head, ast.Name) and head.id in ("list", "dict", "set", "tuple") and f.module.builtin(head.id)
        if isinstance(v, ast.BinOp) and isinstance(v.op, ast.BitOr):
            return any(self.is_type(f, x, seen) or isinstance(x, ast.Constant) and x.value is None for x in (v.left, v.right))
        if isinstance(v, ast.Name):
            return v.id in PLAIN and f.module.builtin(v.id) or (self.named(f, v.id, seen) or ("",))[0] == "alias"
        if isinstance(v, ast.Attribute):
            return (self.dotted(f, v) or ("",))[0] == "alias"
        return False

    def dotted(self, f, n):
        """What `a.b.c` or `a` means at the top level of f."""
        if isinstance(n, ast.Name):
            return self.named(f, n.id)
        if not isinstance(n, ast.Attribute):
            return None
        o = self.dotted(f, n.value)
        if o and o[0] == "module":
            if o[1] is not None and (x := self.named(o[1], n.attr)):
                return x
            dotted = f"{o[2]}.{n.attr}"
            g = self.find(f, 0, dotted)
            return ("module", g, dotted)
        return None

    def typing(self, f, n):
        """The name in `typing` that n is, or None."""
        if isinstance(n, ast.Name):
            got = f.imports.get(n.id)
            if got and len(got) == 1 and got[0][0] == 0 and got[0][1] in TYPING and got[0][2]:
                return got[0][2]
        elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            got = f.imports.get(n.value.id)
            if got and len(got) == 1 and got[0][1] in TYPING and got[0][2] is None:
                return n.attr
        return None

    # ---- types
    def condition_text(self, f, x):
        """The strings of `Annotated[int, "..."]` that are conditions of ours, or None. One that has a comparison but no `self`
        is taken for ours too, and is then an error: it is more likely a slip than another tool's text."""
        if not isinstance(x, ast.Subscript) or self.typing(f, x.value) != "Annotated" or not isinstance(x.slice, ast.Tuple):
            return None
        out = [m for m in x.slice.elts[1:] if isinstance(m, ast.Constant) and isinstance(m.value, str) and (re.search(r"\bself\b", m.value) or re.search(r"[<>]=?|[!=]=", m.value))]
        return out or None

    def type_of(self, f, a, seen=()):
        """The type of an annotation, as pyport/strict.py's types. Raises Refused for one that it does not know."""
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            try:
                inner = ast.parse(a.value.strip(), mode="eval").body
            except (SyntaxError, ValueError):
                raise Refused(a, f"the annotation {a.value[:40]!r}") from None
            return self.type_of(f, ast.copy_location(inner, a) and self.placed(inner, a), seen)
        if isinstance(a, ast.Constant) and a.value is None:
            return NONE
        texts = self.condition_text(f, a)
        if texts:
            t, conds = self.type_of(f, a.slice.elts[0], seen), ()
            if t[0] == "must":
                conds = t[2]
            elif t != INT:
                raise Refused(a, f"a condition on {ast.unparse(a.slice.elts[0])}: only int can have one")
            for m in texts:
                try:
                    conds += refine.parse(m.value, lambda name: self.number(f, name))
                except refine.NotUnderstood as e:
                    raise Refused(m, f"the condition {m.value!r} is not understood: {e}") from None
            self.used.add(id(a))
            return "must", refine.shown(conds) if not seen else seen[-1][1], tuple(dict.fromkeys(conds))
        if isinstance(a, (ast.Name, ast.Attribute)):
            got = self.dotted(f, a)
            if got and got[0] == "alias":
                key = got[1].name, got[2]
                if key in seen:
                    raise Refused(a, f"the type {ast.unparse(a)} is made of itself")
                self.used.add(id(a))
                return self.type_of(got[1], got[1].aliases.get(got[2], got[1].values.get(got[2])), (*seen, key))
            if isinstance(a, ast.Name) and a.id in PLAIN and f.module.builtin(a.id):
                return PLAIN[a.id]
        if isinstance(a, ast.BinOp) and isinstance(a.op, ast.BitOr):
            return self.optional(a, [self.type_of(f, a.left, seen), self.type_of(f, a.right, seen)])
        if isinstance(a, ast.Subscript):
            how = self.typing(f, a.value)
            kind = GENERIC.get(how, how if how in ("Optional", "Union", "Annotated") else None) or (a.value.id if isinstance(a.value, ast.Name) and a.value.id in GENERIC.values() and f.module.builtin(a.value.id) else None)
            args = a.slice.elts if isinstance(a.slice, ast.Tuple) else [a.slice]
            if kind == "Annotated":
                return self.type_of(f, args[0], seen)
            if kind == "Optional":
                return self.optional(a, [self.type_of(f, args[0], seen), NONE])
            if kind == "Union":
                return self.optional(a, [self.type_of(f, x, seen) for x in args])
            if kind:
                many = kind == "tuple" and len(args) == 2 and isinstance(args[1], ast.Constant) and args[1].value is ...
                ts = [self.type_of(f, x, seen) for x in (args[:1] if many else args)]
                if any(self.has(t) for t in ts):
                    raise Refused(a, f"a condition inside {kind}[...]: take the plain type there, and test the value where it is used")
                if kind == "tuple":
                    return ("seq", ts[0]) if many else ("tuple", tuple(ts))
                if len(ts) == {"dict": 2}.get(kind, 1):
                    return (kind, *ts) if kind == "list" or hashable(ts[0]) else ANY      # a key of unknown type runs its own ==
        return self.unknown(f, a)

    def unknown(self, f, a):
        """The type of an annotation that names something else: a class, a library's type, Any. Nothing can be done with such a value but keep it."""
        x = a
        while isinstance(x, (ast.Attribute, ast.Subscript)):
            x = x.value
        got = self.dotted(f, x) if isinstance(x, ast.Name) else None
        if not isinstance(x, ast.Name) or got and (got[0] == "twice" or got[0] == "constant") or got is None and not f.module.builtin(x.id) or self.mentions(f, a):
            raise Refused(a, f"the type {ast.unparse(a)[:50]}")
        return ANY

    def placed(self, x, a):
        for y in ast.walk(x):
            ast.copy_location(y, a)
        return x

    def has(self, t):
        return t[0] == "must" or any(self.has(x) for x in t[1:] if isinstance(x, tuple) and x and isinstance(x[0], str)) or t[0] == "tuple" and any(map(self.has, t[1]))

    def optional(self, a, ts):
        rest = [t[1] if t[0] == "opt" else t for t in ts if t != NONE]
        if len(rest) == 1 or len(rest) > 1 and len(set(rest)) == 1:
            return ("opt", rest[0]) if NONE in ts or any(t[0] == "opt" for t in ts) else rest[0]
        if rest and not any(map(self.has, rest)):
            return ("opt", ANY) if NONE in ts or any(t[0] == "opt" for t in ts) else ANY
        raise Refused(a, f"the type {ast.unparse(a)[:50]}")

    def number(self, f, name):
        got = self.dotted(f, ast.parse(name, mode="eval").body)
        return got[1] if got and got[0] == "constant" and type(got[1]) is int else None

    def signature(self, f, n):
        """(Signature or None, why not)"""
        if n not in self.signatures:
            try:
                sig = Signature(n, lambda a: self.type_of(f, a), n in f.weak)
                for p, t, d, _ in sig.params:
                    if d is not None:
                        self.default(p, t, d)
                self.signatures[n] = sig, None
            except Refused as e:
                self.signatures[n] = None, e
        return self.signatures[n]

    def default(self, p, t, d):
        """A default is made once, when the module is loaded: it has to be a plain constant that fits."""
        v = d.value if isinstance(d, ast.Constant) else -d.operand.value if isinstance(d, ast.UnaryOp) and isinstance(d.op, ast.USub) and isinstance(d.operand, ast.Constant) and type(d.operand.value) in (int, float) else ...
        inner = t[1] if t[0] == "opt" else t
        if v is None and t[0] == "opt":
            return
        if v is not ... and inner == ANY:
            return
        want = {"must": int, "int": int, "bool": bool, "str": str, "bytes": bytes, "float": float}.get(inner[0])
        if v is ... or want is None or type(v) is not want:
            raise Refused(d, f"the default of {p} is no constant of its type")
        if inner[0] == "must" and not refine.holds(inner[2], v):
            raise Refused(d, f"the default of {p} breaks its type: {inner[1]} needs {refine.shown(inner[2])}")

    # ---- uses, by Python's scopes
    def locals_of(self, scope):
        if isinstance(scope, ast.Lambda):
            nodes, args = [], scope.args
        elif isinstance(scope, FUNCS):
            nodes, args = scope.body, scope.args
        else:
            return set()                                       # a class body's names are not seen from the functions in it
        away = {x for g in ast.walk(scope) if isinstance(g, ast.Global) for x in g.names}
        out = {a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg) if a}
        todo = list(nodes) if nodes else [scope.body]
        while todo:
            x = todo.pop()
            if isinstance(x, (*FUNCS, ast.ClassDef)):
                out.add(x.name)
                todo += x.decorator_list
            elif isinstance(x, ast.Lambda):
                pass
            elif isinstance(x, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                out |= {y.target.id for y in ast.walk(x) if isinstance(y, ast.NamedExpr)}      # := reaches out of it; its own names do not
            else:
                if isinstance(x, ast.Name) and isinstance(x.ctx, (ast.Store, ast.Del)):
                    out.add(x.id)
                elif isinstance(x, (ast.Import, ast.ImportFrom)):
                    out |= {(a.asname or a.name).split(".")[0] for a in x.names}
                elif isinstance(x, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and x.name:
                    out.add(x.name)
                elif isinstance(x, ast.MatchMapping) and x.rest:
                    out.add(x.rest)
                todo += ast.iter_child_nodes(x)
        return out - away

    def scan(self, f):
        """[(node, what it means, the scope it stands in)] of every name or dotted name that means something of ours."""
        out, names = [], {}

        def go(n, scope, hidden):
            if isinstance(n, (ast.Name, ast.Attribute)) and isinstance(getattr(n, "ctx", None), ast.Load):
                x = n
                while isinstance(x, ast.Attribute):
                    x = x.value
                if isinstance(x, ast.Name) and x.id not in hidden:
                    got = self.dotted(f, n)
                    if got and got[0] in ("function", "alias", "twice"):
                        out.append((n, got, scope))
                        return
            if isinstance(n, (*FUNCS, ast.Lambda)):
                a = n.args
                for x in [*getattr(n, "decorator_list", ()), *a.defaults, *(d for d in a.kw_defaults if d), *(self.slots(n) if isinstance(n, FUNCS) else ())]:
                    go(x, scope, hidden)
                inner = hidden | self.locals_of(n)
                for x in n.body if isinstance(n.body, list) else [n.body]:
                    go(x, n, inner)
                return
            if isinstance(n, ast.ClassDef):
                for x in [*n.decorator_list, *n.bases, *(k.value for k in n.keywords)]:
                    go(x, scope, hidden)
                for x in n.body:
                    go(x, n, hidden)
                return
            if isinstance(n, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                hidden = hidden | {y.id for g in n.generators for y in ast.walk(g.target) if isinstance(y, ast.Name)}
            for x in ast.iter_child_nodes(n):
                go(x, scope, hidden)

        for n in f.tree.body:
            go(n, f.tree, frozenset())
        return out


class Giving(loose.Translate):
    """loose.py for a function that is not covered: with the obligation at each argument that must meet a condition."""
    program = file = None
    deep = False                                               # inside an argument that must meet a condition
    top = False                                                # the module's own statements: its names are the global ones
    known = {}                                                 # parameters that are never set again -> their Rattle type
    once, params = {}, set()                                   # local names that are set once, to a call -> the call; the parameters

    def ours(self, n, f):
        """(Signature, called with) of a call of a function with Rattle types, or None."""
        x = f
        while isinstance(x, ast.Attribute):
            x = x.value
        if not isinstance(x, ast.Name) or not self.top and self.name(x.id, (0, 0)).where != "global":
            return None
        got = self.program.dotted(self.file, f)
        if not got or got[0] != "function" or not self.program.conditions(got[1], got[2]):
            return None
        return self.program.signature(got[1], got[2])[0]

    def function(self, n, name, outer=()):
        count, value = {}, {}
        for x in loose.own(n):
            if isinstance(x, ast.Name) and isinstance(x.ctx, (ast.Store, ast.Del)):
                count[x.id] = count.get(x.id, 0) + 1
            if isinstance(x, ast.Assign) and len(x.targets) == 1 and isinstance(x.targets[0], ast.Name) and isinstance(x.value, ast.Call):
                value[x.targets[0].id] = x.value
            if isinstance(x, ast.Assign) and len(x.targets) == 1 and isinstance(x.targets[0], ast.Tuple) and isinstance(x.value, ast.Tuple) and len(x.value.elts) == len(x.targets[0].elts) \
                    and not any(isinstance(y, ast.Starred) for y in (*x.value.elts, *x.targets[0].elts)):
                value.update({y.id: v for y, v in zip(x.targets[0].elts, x.value.elts) if isinstance(y, ast.Name) and isinstance(v, ast.Call)})      # a, b = f(), g()
        self.once = {k: v for k, v in value.items() if count[k] == 1} if not self.top and not isinstance(n, ast.Lambda) else {}
        return super().function(n, name, outer)

    def expr(self, n):
        e = super().expr(n)
        if isinstance(n, ast.Name) and n.id in self.known and isinstance(e, T.Name) and e.where == "local" and isinstance(n.ctx, ast.Load):
            return refine.Known(e, *self.known[n.id], at=e.at)
        if self.deep and isinstance(n, ast.Name) and n.id in self.once and isinstance(e, T.Name) and e.where == "local" and n.id not in self.params:
            sig = self.ours(self.once[n.id], self.once[n.id].func)
            t = sig and (sig.result[1] if sig.result[0] == "opt" else sig.result)
            if t and t[0] == "must" and isinstance(n.ctx, ast.Load):
                return refine.Known(e, t[1], t[2], at=e.at)    # if it is a number at all; None stays None
        if self.deep and isinstance(n, (ast.Name, ast.Attribute)):
            x = n
            while isinstance(x, ast.Attribute):
                x = x.value
            got = self.program.dotted(self.file, n) if isinstance(x, ast.Name) and (self.top or self.name(x.id, e.at).where == "global") else None
            if got and got[0] == "constant" and type(got[1]) is int:
                return T.Const(got[1], at=e.at)                # set once, to a literal; a change from outside is an error (ends)
        return e

    def give(self, n, t):
        if isinstance(n, ast.IfExp):
            return T.Choose(self.test(n.test), self.give(n.body, t), self.give(n.orelse, t), at=self.at(n))
        inner, keep, self.deep = t[1] if t[0] == "opt" else t, self.deep, True
        e, self.deep = self.expr(n), keep
        if inner[0] != "must" or t[0] == "opt" and isinstance(n, ast.Constant) and n.value is None:
            return e
        return refine.Meets(e, inner[1], inner[2], at=self.at(n))

    def later(self, n, body=None):
        got = super().later(n, body)
        return T.Later(got.params, (), got.reads, got.names, at=got.at)     # its body is a unit of its own

    def call(self, n, f, xs, ks, at):
        e = super().call(n, f, xs, ks, at)
        sig = self.ours(n, f)
        if sig is None:
            return e
        try:
            must = {id(arg): t for _, t, arg in sig.match(n)}
        except Refused:
            return e                                           # the scan lists the call, so it is reported
        reads = []
        for arg in (*xs, *(k.value for k in ks)):
            reads.append(self.give(arg, must[id(arg)]))
        claim = (ty(sig.result), (("declared", "the annotations are true"),)) if ty(sig.result).known() else None
        e = T.Unknown(tuple(reads), "call of a function with Rattle types", f"the result of {ast.unparse(f)[:60]}()", claim=claim, at=at)
        return refine.Known(e, sig.result[1], sig.result[2], at=at) if sig.result[0] == "must" else e


def branches(x):
    """The expressions that `a if c else b` may give."""
    return [z for y in (x.body, x.orelse) for z in branches(y)] if isinstance(x, ast.IfExp) else [x]


KNOWN = A.WRITTEN | A.STATED | A.CHECKED | {"test"}         # test: isinstance(x, int) is what a person is told to write


def findings(u, tree, antt=None):
    """As Adapter.findings. A result that rests on a guess about a type is no result here: the person can write the type."""
    run, planner, plans = plans_of({"tree": tree, "qualname": u.short, "line": u.line}, PYTHON, antt)
    sites = []
    for (kind, at), r in plans.items():
        site = {"kind": "division" if kind == "divisor" else kind, "line": at[0], "col": at[1], **judge_words(r, antt, planner, False)}
        if site["guessed"] and {c for c, _ in r.assumptions} - KNOWN:
            site.update(status="unknown", moved_to_caller=False, local={"status": "unknown", "reason": "a type is guessed"})
        sites.append(site)
    return {"sites": sites, "too_large": bool(getattr(run, "too_large", False))}


def problems(files, antt=None):
    """([(file, line, column, what)], facts) of all Python files that were given."""
    p = Program(files)
    out, units, readers, facts = list(p.bad), {}, {}, {"covered": 0, "functions": 0, "trusted": [], "warnings": []}
    for f in [f for f in p.files.values() if f.given]:
        judge(p, f, out, units, readers, facts)
    for f in [f for f in p.files.values() if not f.given]:     # what they declare is used, so it must be meant
        judge(p, f, [], units, readers, {"covered": 0, "functions": 0, "trusted": []}, declared_only=True)
    asked = cover.covered(units)
    for name, (f, n, sig, why) in readers.items():
        u = units[name]
        if u.trust or name not in asked and not u.weak:
            continue
        if u.weak:
            own_types = [x.annotation for x in ast.walk(n) if isinstance(x, ast.AnnAssign)] + [n.returns] * (n.returns is not None)
            promised = [x for x in own_types if p.mentions(f, x)]
            if sig is None:
                continue
        if sig is None:
            u.why = (f"line {why.at[0]}: {why.why}",)
            continue
        local = p.locals_of(n)

        def names(x, f=f, local=local):
            if x in local:
                return None
            got = p.named(f, x)
            if got is None:
                return ("builtin", x) if f.module.builtin(x) else None
            return meaning(got)

        def meaning(got):
            if got[0] == "function":
                s, bad = p.signature(got[1], got[2])
                return "function", unit_name(got[1], got[2]), s, bad and f"in line {bad.at[0]}: {bad.why}"
            return got if got[0] == "constant" else ("other",)

        def dotted(x, env, f=f, local=local):
            b = x
            while isinstance(b, ast.Attribute):
                b = b.value
            if not isinstance(b, ast.Name) or b.id in local or b.id in env:
                return None
            got = p.dotted(f, x)
            return meaning(got) if got and got[0] != "module" else ("other",) if got or p.named(f, b.id) else None

        got, bad = Reader(n, sig, names, lambda a, f=f: p.type_of(f, a), dotted).read(name)
        if u.weak:
            if got is not None:                                # all of it is read, so the tree of a covered function says more
                u.tree, u.notes, u.always = got, (), ()
                check_made(u, whole=True)
            else:
                u.always += tuple((x.lineno, x.col_offset + 1, f"{ast.unparse(x)[:50]} is promised here, and that takes full cover: the checker does not read all of {u.short}") for x in promised)
            continue
        u.tree, bad = got, sorted(set(bad))
        u.why = tuple(f"line {at[0]}: {what}" for at, what in bad[:6]) + ((f"and {len(bad) - 6} more",) if len(bad) > 6 else ())
        if u.tree is not None:
            check_made(u, whole=True)
    weak_notes(p, units, asked)
    left = [u for u in units.values() if u.trust or u.weak or u.name in asked or u.makes or u.always]
    outside = {f.path for f in p.files.values() if not f.given}
    out += [x for x in cover.problems(left, lambda u, tree: findings(u, tree, antt), WORDS, facts["warnings"]) if x[0] not in outside]
    facts["warnings"] = [x for x in facts["warnings"] if x[0] not in outside]
    facts["weak"] = sum(1 for u in units.values() if u.weak and u.file not in outside)
    facts["covered"] = sum(1 for u in units.values() if u.name in asked and u.file not in outside)
    return sorted(set(out)), facts


def unit_name(f, n):
    return f"{f.short}.{n.name}@{f.name}" if n.name else f.name


def check_made(u, whole=False):
    """What the scan has and the tree has not is said: a gap in a reader must not be a gap in the check."""
    have = {x.at[:2] for x in T.walk(u.tree.body) if isinstance(x, refine.Meets)}
    if whole:                                                  # strict.py knows types: a value that is of the type already needs no test
        have |= {x.at[:2] for x in T.walk(u.tree.body) if isinstance(x, (refine.Known, T.Name, T.Call))}
    u.always += tuple((l, c, f"{what}: the checker did not read this place") for l, c, what in u.makes if (l, c - 1) not in have)


def judge(p, f, out, units, readers, facts, declared_only=False):
    """The units of one file, and what is wrong in it whatever its functions do."""
    say = lambda n, what: out.append((f.path, getattr(n, "lineno", 0), getattr(n, "col_offset", 0) + 1, what))
    out += [(f.path, *x) for x in f.bad]
    uses = p.scan(f)
    makes, calls, names_type = {}, {}, {}
    for n, got, scope in uses:
        call = f.parents.get(n)
        called = isinstance(call, ast.Call) and call.func is n
        if got[0] == "twice":
            if p.ours(got):
                say(n, f"{ast.unparse(n)} is bound more than once, so nobody can tell whether it is the one with the condition")
            continue
        if got[0] == "alias":
            if p.alias_has(got[1], got[2]):
                names_type.setdefault(scope, ast.unparse(n))
            continue
        target = unit_name(got[1], got[2])
        calls.setdefault(scope, {})[target] = None
        if not p.conditions(got[1], got[2]):
            continue
        if not called:
            say(n, f"{ast.unparse(n)} has a Rattle type and is used as a value here, so its calls cannot be followed: call it by its name")
            continue
        sig, _ = p.signature(got[1], got[2])
        if sig is None:
            continue                                           # said at its definition
        try:
            pairs = sig.match(call)
        except Refused as e:
            say(call, f"{e.why}, and {ast.unparse(n)} has a Rattle type")
            continue
        for name, t, x in pairs:
            inner = t[1] if t[0] == "opt" else t
            for x in branches(x) if inner[0] == "must" else ():
                if not (t[0] == "opt" and isinstance(x, ast.Constant) and x.value is None):
                    makes.setdefault(scope, []).append((x.lineno, x.col_offset + 1, f"{inner[1]} is made here: it needs {refine.shown(inner[2])}"))
    top = {id(n) for n in f.functions.values()}
    for name, n in f.functions.items():
        ours, name = p.conditions(f, n), unit_name(f, n)
        inner = [x for s, x in names_type.items() if s is n]
        written = any(p.condition_text(f, x) for x in ast.walk(n))
        why = "has a Rattle type in its signature" if ours else f"uses the Rattle type {inner[0]}" if inner else "uses a Rattle type" if written else "is marked # rattle:safe" if n in f.safe else "is marked # rattle:weak" if n in f.weak else ""
        sig, bad = p.signature(f, n) if why or not f.given else (None, None)
        if ours and not f.once(n.name):
            say(n, f"{n.name} has a Rattle type and is bound more than once")
        if ours and bad and (n in f.trust or n in f.weak or declared_only):
            say(n, f"the signature of {n.name} is not understood: line {bad.at[0]}: {bad.why}")
        if n in f.trust:
            facts["trusted"].append((f.path, n.lineno, n.name, f.trust[n]))
        units[name] = cover.Unit(name, n.name, f.path, n.lineno, None, (), why, n in f.trust, calls=calls.get(n, {}), makes=tuple(makes.get(n, ())), weak=n in f.weak and n not in f.trust)
        readers[name] = f, n, sig, bad
    for name, (g, n, sig, bad) in list(readers.items()):       # a callee without annotations is read when it turns out to be covered
        if g is f and sig is None and bad is None:
            readers[name] = g, n, *p.signature(f, n)
    facts["functions"] += sum(isinstance(n, FUNCS) for n in ast.walk(f.tree))
    # every other scope that calls one of ours: methods, nested functions, lambdas, class bodies and the module itself
    for scope, places in {**{n: () for n in f.weak if n not in f.trust}, **makes}.items():
        in_top, weak = id(scope) in top, scope in f.weak
        if in_top and units[unit_name(f, scope)].asks and not weak:
            continue
        t = Giving(f.module)
        t.program, t.file, t.top = p, f, scope is f.tree
        t.params = {a.arg for a in ast.walk(scope.args) if isinstance(a, ast.arg)} if isinstance(scope, (*FUNCS, ast.Lambda)) else set()
        around, x = set(), scope
        while x is not f.tree:
            x = f.scope_of(x)
            around |= p.locals_of(x)
        if weak and in_top and (sig := p.signature(f, scope)[0]):
            stored = {x.id for x in ast.walk(scope) if isinstance(x, ast.Name) and not isinstance(x.ctx, ast.Load)} | {x for y in ast.walk(scope) if isinstance(y, ast.Nonlocal) for x in y.names} \
                | {y.name for y in ast.walk(scope) if y is not scope and isinstance(getattr(y, "name", None), str)} | {(a.asname or a.name).split(".")[0] for a in ast.walk(scope) if isinstance(a, ast.alias)}
            plain = [(x, t_[1] if t_[0] == "opt" else t_) for x, t_, *_ in sig.params]
            t.known = {x: t_[1:3] for x, t_ in plain if t_[0] == "must" and x not in stored}
        if isinstance(scope, (*FUNCS, ast.Lambda)):
            tree = t.function(scope, "f", around)
            if t.known:                                        # the alias is no word that it knows, and what it stands for is an int
                whole = {x for x, t_, *_ in sig.params if t_[0] == "must"}
                tree = replace(tree, params=tuple((x, "int" if x in t.known and x in whole else kind, how) for x, kind, how in tree.params))
        else:
            body = [s for s in scope.body if not isinstance(s, (*FUNCS, ast.ClassDef))]
            fake = ast.FunctionDef(name="top", args=ast.arguments([], [], None, [], [], None, []), body=body or [ast.Pass()], decorator_list=[], returns=None, lineno=1, col_offset=0,
                                   end_lineno=1, end_col_offset=0)
            tree = t.function(fake, "top", around)
            tree.shared = frozenset(t.local)                   # other code may set a module's or a class's names at any time
        if in_top:
            u = units[unit_name(f, scope)]
            u.loose = tree
            u.tree = tree
        else:
            name = f"{f.name}:{getattr(scope, 'lineno', 0)}:{getattr(scope, 'col_offset', 0)}"
            short = getattr(scope, "name", None) or ("a lambda" if isinstance(scope, ast.Lambda) else "the top level of the module")
            trusted = scope in f.trust
            u = units[name] = cover.Unit(name, short, f.path, getattr(scope, "lineno", 1), tree, (), "", trusted, makes=tuple(places), weak=weak and not trusted)
        u.scope, u.loose = (f, scope), tree
        check_made(u)
    for n, why in f.trust.items():
        if id(n) not in top:
            facts["trusted"].append((f.path, n.lineno, n.name, why))
    for n in f.safe:
        if id(n) not in top:
            say(n, f"{n.name} is marked # rattle:safe, and only a function at the top level of a module can be covered")
    ends(p, f, uses, say, top)


QUIET = {"isinstance", "callable", "id"}                      # what cannot raise, whatever it is given


def weak_notes(p, units, asked):
    """What a weakly covered function does that nobody follows, one warning for each line. An operator or a text of a value of the wrong type is
    not among it: that is what mypy and Pyright are for."""
    for u in units.values():
        if not u.weak or u.notes or not hasattr(u, "scope") or isinstance(u.tree, T.Function) and u.tree is not u.loose:
            continue
        f, n = u.scope
        local, places = p.locals_of(n), {}
        note = lambda x, what, kind="": places.setdefault((x.lineno, kind and (x.col_offset, kind)), []).append((x.col_offset + 1, what))
        lists = made_lists(n) & local
        for x in own(n):
            up_ = f.parents.get(x)
            if isinstance(x, ast.Call):
                root = x.func
                while isinstance(root, ast.Attribute):
                    root = root.value
                got = p.dotted(f, x.func) if isinstance(root, ast.Name) and root.id not in local else None
                if got and got[0] == "function" and ((v := units.get(unit_name(got[1], got[2]))) and (v.trust or v.name in asked)):
                    continue
                if got is None and isinstance(x.func, ast.Name) and x.func.id in QUIET and x.func.id not in local and f.module.builtin(x.func.id):
                    continue
                if isinstance(x.func, ast.Attribute) and x.func.attr in ("append", "extend", "reverse", "copy") and isinstance(x.func.value, ast.Name) and x.func.value.id in lists \
                        and (x.func.attr != "extend" or isinstance(x.args[0] if x.args else None, (ast.List, ast.ListComp))) and len(x.args) == (x.func.attr in ("append", "extend")) and not x.keywords:
                    continue
                chain = isinstance(x.func, ast.Attribute) and any(isinstance(y, ast.Call) for y in ast.walk(x.func.value))
                note(x, f"{'...' + x.func.attr if chain else ast.unparse(x.func)[:50]}()")
            elif isinstance(x, ast.Attribute) and not (isinstance(up_, ast.Attribute) or isinstance(up_, ast.Call) and up_.func is x):
                note(x, ast.unparse(x)[:50])
            elif isinstance(x, ast.Subscript):
                note(x, ast.unparse(x)[:50], "index")
            elif isinstance(x, (ast.For, ast.AsyncFor, ast.comprehension)) and not isinstance(x.iter, ast.Call):
                note(x.iter, f"a loop over {ast.unparse(x.iter)[:40]}")
            elif isinstance(x, (ast.With, ast.AsyncWith)):
                note(x, "what `with` runs")
            elif isinstance(x, (ast.Yield, ast.YieldFrom, ast.Await)):
                note(x, "what happens while it waits")
            elif isinstance(x, (ast.Import, ast.ImportFrom)):
                note(x, "an import")
            elif isinstance(x, (ast.Assert, ast.Delete, ast.Match)):
                note(x, type(x).__name__.lower())
            elif isinstance(x, (ast.Tuple, ast.List)) and isinstance(x.ctx, ast.Store):
                note(x, f"an assignment to {ast.unparse(x)[:40]}")
            elif isinstance(x, (*FUNCS, ast.Lambda, ast.ClassDef)):
                note(x, f"what is in {getattr(x, 'name', 'a lambda')}")
        for x in unset(n, local):
            note(x, f"{x.id}, which may not be set here")
        u.notes = tuple((line, min(got)[0], kind and kind[1], "not followed: " + ", ".join(dict.fromkeys(what for _, what in sorted(got)))) for (line, kind), got in places.items())


def made_lists(n):
    """The names of n that are only ever set to a list that is made there, and never by anybody else."""
    good, other = set(), {a.arg for a in ast.walk(n.args) if isinstance(a, ast.arg)} | {x for y in ast.walk(n) if isinstance(y, (ast.Nonlocal, ast.Global)) for x in y.names}
    plain = [x for x in own(n) if isinstance(x, ast.Assign) and len(x.targets) == 1 and isinstance(x.targets[0], ast.Name) and isinstance(x.value, (ast.List, ast.ListComp))]
    mine = {id(x.targets[0]) for x in plain}
    for x in ast.walk(n):
        if isinstance(x, ast.Name) and not isinstance(x.ctx, ast.Load):
            (good if id(x) in mine else other).add(x.id)
        elif x is not n and isinstance(getattr(x, "name", None), str):
            other.add(x.name)
        elif isinstance(x, ast.alias):
            other.add((x.asname or x.name).split(".")[0])
    return good - other


def unset(n, local):
    """Reads of n's own names that may come before the name is set. When in doubt, it is one."""
    out, a = [], n.args
    given = {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if x}
    mine = {x.id for x in own(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)} & local - given

    def reads(x, have):
        for y in own(ast.Module([x], [])):
            if isinstance(y, ast.Name) and y.id in mine and y.id not in have and isinstance(y.ctx, (ast.Load, ast.Del)):
                out.append(y)

    def names(x):
        return {y.id for y in ast.walk(x) if isinstance(y, ast.Name) and isinstance(y.ctx, ast.Store)}

    def run(body, have):
        """The names that are surely set after the body; None if its end is not reached."""
        have = set(have)
        for s in body:
            if isinstance(s, ast.If):
                reads(s.test, have)
                ends = [e for e in (run(s.body, have), run(s.orelse, have)) if e is not None]
                if not ends:
                    return None
                have = set.intersection(*ends)
            elif isinstance(s, (ast.For, ast.AsyncFor, ast.While)):
                reads(s.test if isinstance(s, ast.While) else s.iter, have)
                run(s.body, have | (set() if isinstance(s, ast.While) else names(s.target)))
                run(s.orelse, have)
            elif isinstance(s, (ast.With, ast.AsyncWith)):
                for i in s.items:
                    reads(i.context_expr, have)
                    have |= names(i.optional_vars) if i.optional_vars else set()
                run(s.body, have)                              # `with` may swallow an exception, so nothing in it is sure
            elif isinstance(s, (ast.Try, getattr(ast, "TryStar", ast.Try))):
                done = run(s.body, have)
                ends = [run(s.orelse, done)] if done is not None else []
                ends += [run(h.body, have) for h in s.handlers]
                ends = [e for e in ends if e is not None]
                last = run(s.finalbody, have)
                if not ends or last is None:
                    return None
                have = set.intersection(*ends) | last
            elif isinstance(s, ast.Match):
                reads(s.subject, have)
                for c in s.cases:
                    run(c.body, have)
            else:
                reads(s, have)
                if isinstance(s, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                    return None
                if isinstance(s, ast.Delete):
                    have -= {y.id for y in ast.walk(s) if isinstance(y, ast.Name)}
                elif isinstance(s, (ast.Assign, ast.AnnAssign)) and s.value:
                    have |= {y.id for t in (s.targets if isinstance(s, ast.Assign) else [s.target]) for y in ast.walk(t) if isinstance(y, ast.Name) and isinstance(y.ctx, ast.Store)}
        return have

    run(n.body, set())
    return out


def own(n):
    """The nodes that run as part of n: not its decorators, defaults and annotations, nor what is inside another function or class in it."""
    todo = list(n.body)
    while todo:
        x = todo.pop()
        yield x
        if isinstance(x, (*FUNCS, ast.ClassDef)):
            todo += x.decorator_list
        elif isinstance(x, ast.AnnAssign):
            todo += [y for y in (x.target, x.value) if y]
        elif not isinstance(x, ast.Lambda):
            todo += ast.iter_child_nodes(x)


def ends(p, f, uses, say, top):
    """Conditions and types with conditions that no rule above has taken up: an annotation that nobody checks would look like a promise."""
    for name in {**f.aliases, **f.values}:
        got = p.named(f, name)
        if got and got[0] == "alias" and p.alias_has(f, name):
            try:
                p.type_of(f, f.aliases.get(name, f.values.get(name)), ((f.name, name),))
            except Refused as e:
                say(f.aliases.get(name, f.values.get(name)), f"{name}: {e.why}")
                p.used.update(id(x) for x in ast.walk(f.aliases.get(name, f.values.get(name))))
    for n in ast.walk(f.tree):
        if isinstance(n, ast.AnnAssign) and p.mentions(f, n.annotation):
            scope = f.scope_of(n)
            if scope is f.tree and p.typing(f, n.annotation) != "TypeAlias":
                try:
                    t = p.type_of(f, n.annotation)
                    if n.value is None or not isinstance(n.target, ast.Name) or not f.once(n.target.id):
                        raise Refused(n, "a module-level name with a Rattle type must be set once, where it is declared")
                    p.default(n.target.id, t, n.value)
                except Refused as e:
                    say(n, e.why.replace("the default of", "the value of"))
    inside = lambda n: any(id(x) in top for x in up(f, n))
    for n, got, scope in uses:
        if got[0] == "alias" and p.alias_has(got[1], got[2]) and id(n) not in p.used and not (id(scope) in top) and not inside(n):
            say(n, f"{ast.unparse(n)} has a condition that is not checked here: use it in the signature or the body of a function at the top level of a module")
        if got[0] == "alias" and p.alias_has(got[1], got[2]) and id(scope) in top and not annotation(f, n):
            say(n, f"{ast.unparse(n)} is used as a value here: nothing is tested by that. Its place is in an annotation")
    for n in ast.walk(f.tree):
        if p.condition_text(f, n) and id(n) not in p.used and not inside(n):
            say(n, "a condition that is not checked here: put it in a type at the top level of the module, or in the signature of a function there")
        if isinstance(n, ast.arg) and isinstance(n.annotation, ast.Constant) or isinstance(n, FUNCS) and isinstance(n.returns, ast.Constant) or isinstance(n, ast.AnnAssign) and isinstance(n.annotation, ast.Constant):
            a = n.returns if isinstance(n, FUNCS) else n.annotation
            if isinstance(a.value, str) and p.mentions(f, a) and not inside(a) and f.scope_of(n) is not f.tree:
                say(a, f"{a.value} has a condition that is not checked here: use it in a function at the top level of a module")
        if isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del)):
            got = p.dotted(f, n.value)
            if got and got[0] == "module" and got[1] is not None:
                x = p.named(got[1], n.attr)
                if x and x[0] in ("function", "constant", "alias", "twice"):
                    say(n, f"{ast.unparse(n)} is changed from outside its module")
    for n in f.nested_imports:
        for a in n.names:
            g = p.find(f, getattr(n, "level", 0), (n.module or "") if isinstance(n, ast.ImportFrom) else a.name)
            xs = [] if g is None else [p.named(g, a.name)] if isinstance(n, ast.ImportFrom) and a.name != "*" else [p.named(g, x) for x in {**g.functions, **g.aliases, **g.values}]
            if any(p.ours(x) for x in xs):
                say(n, "an import inside a function or class of something with Rattle types: put it at the top of the module")


def up(f, n):
    while n in f.parents:
        n = f.parents[n]
        yield n


def annotation(f, n):
    """Does n stand in an annotation?"""
    child = n
    for x in up(f, n):
        if isinstance(x, ast.arg) or isinstance(x, ast.AnnAssign) and x.annotation is child or isinstance(x, FUNCS) and x.returns is child:
            return True
        if isinstance(x, ast.stmt):
            return False
        child = x
    return False

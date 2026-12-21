"""Python to the checking tree (shared/tree.py). Every function gets a tree; nothing is rejected.

Nothing here approximates in silence. What this module does not know becomes `Unknown(reads, why)`: its known parts
are evaluated, in order, and then anything may have happened.
"""
import ast
import builtins
from shared.tree import (Apply, Assign, Attr, Aug, Break, Call, Cases, Choose, Cmp, Comp, Const, Continue, Cut, Delete, Do, For,
                         Function, If, IsKind, Item, Later, Logic, Make, Method, Name, Op, Prim, Raise, Return, Sig, Star,
                         Try, Typed, Un, Unknown, UnknownStmt, Walrus, While, With)
from shared import demand, prove
from . import refute
from .lang import EAGER, FUNCTIONS, KIND, PYTHON, kind_of

OPS = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.Div: "truediv", ast.FloorDiv: "floordiv", ast.Mod: "floormod",
       ast.Pow: "pow", ast.LShift: "shl", ast.RShift: "ashr", ast.BitAnd: "bitand", ast.BitOr: "bitor",
       ast.BitXor: "bitxor", ast.MatMult: "matmul"}
CMPS = {ast.Eq: "eq", ast.NotEq: "ne", ast.Lt: "lt", ast.LtE: "le", ast.Gt: "gt", ast.GtE: "ge", ast.Is: "same",
        ast.IsNot: "notsame", ast.In: "in", ast.NotIn: "notin"}
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
TRYSTAR = getattr(ast, "TryStar", ast.Try)          # try/except*, from Python 3.11; on 3.10 the pattern is ast.Try again
SCOPES = (*FUNCS, ast.Lambda, ast.ClassDef)


def own(n):
    """The nodes of a function that belong to its own scope; a nested function or class is given but not entered."""
    todo = list(ast.iter_child_nodes(n))
    while todo:
        x = todo.pop()
        yield x
        if isinstance(x, SCOPES):
            todo += x.decorator_list if not isinstance(x, ast.Lambda) else []
            todo += x.args.defaults + [d for d in x.args.kw_defaults if d] if not isinstance(x, ast.ClassDef) else x.bases
        else:
            todo += ast.iter_child_nodes(x)


def stored(nodes):
    """The names that these statements bind in their own scope, comprehensions' variables too."""
    out = set()
    for top in nodes:
        for x in [top, *own(top)] if not isinstance(top, SCOPES) else [top]:
            if isinstance(x, ast.Name) and isinstance(x.ctx, (ast.Store, ast.Del)):
                out.add(x.id)
            elif isinstance(x, (*FUNCS, ast.ClassDef)):
                out.add(x.name)
            elif isinstance(x, (ast.Import, ast.ImportFrom)):
                out |= {(a.asname or a.name).split(".")[0] for a in x.names}
            elif isinstance(x, ast.ExceptHandler) and x.name:
                out.add(x.name)
            elif isinstance(x, (ast.MatchAs, ast.MatchStar)) and x.name:
                out.add(x.name)
            elif isinstance(x, ast.MatchMapping) and x.rest:
                out.add(x.rest)
    return out


class Module:
    """What a module's text says of its names: how often each is bound, and to which constant if only once."""

    def __init__(self, tree):
        self.bound, self.value, self.star, self.rebound, self.known = {}, {}, False, set(), None
        self.scan(tree.body)
        for n in ast.walk(tree):
            if isinstance(n, ast.Global):
                self.rebound |= set(n.names)

    def bind(self, name, value=None):
        self.bound[name] = self.bound.get(name, 0) + 1
        self.value[name] = value

    def scan(self, body, sure=True):
        for n in body:
            if isinstance(n, ast.ImportFrom) and n.names[0].name == "*":
                self.star = True
            elif sure and isinstance(n, ast.Assign) and all(isinstance(t, ast.Name) for t in n.targets):
                for t in n.targets:
                    self.bind(t.id, n.value)
            elif sure and isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value:
                self.bind(n.target.id, n.value)
            elif isinstance(n, SCOPES):
                self.bind(n.name)
            else:
                for name in stored([n]):
                    self.bind(name)

    def once(self, name):
        return self.bound.get(name) == 1 and name not in self.rebound and not self.star

    def constants(self):
        """The module-level names that are bound once, to a literal."""
        if self.known is None:
            self.known = {}
            for name, n in self.value.items():
                try:
                    v = ast.literal_eval(n) if n is not None and self.once(name) else None
                except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
                    if not (isinstance(n, (ast.List, ast.Tuple)) and not any(isinstance(x, ast.Starred) for x in n.elts)):
                        continue
                    v = [0] * len(n.elts) if isinstance(n, ast.List) else (0,) * len(n.elts)
                kind = KIND.get(type(v).__name__)
                if v is not None and kind:
                    self.known[name] = kind, v if kind in ("int", "float", "bool") else len(v)
        return self.known

    def builtin(self, name):
        return hasattr(builtins, name) and name not in self.bound and name not in self.rebound and not self.star


class Translate:
    resolve = None          # (function expression, local names) -> the unit of the project that a call reaches, or None
    claims = None           # declared.Unit: what annotations and stubs say of calls, values and annotated names, or None

    def __init__(self, module):
        self.m = module

    # ---- functions
    def function(self, n, name, outer=()):
        a = n.args
        ps = [(x.arg, kind_of(x.annotation), "plain") for x in a.posonlyargs + a.args + a.kwonlyargs]
        ps += [(x.arg, None, how) for x, how in ((a.vararg, "star"), (a.kwarg, "kwstar")) if x]
        inner = list(own(n))
        away = {x for g in inner if isinstance(g, (ast.Global, ast.Nonlocal)) for x in g.names}
        body = n.body if isinstance(n.body, list) else [ast.Return(n.body, lineno=n.body.lineno, col_offset=n.body.col_offset)]
        self.local = (stored(body) | {p[0] for p in ps}) - away
        self.free = set(outer)                             # names of functions around this one
        self.shared = set()
        for x in inner:
            if isinstance(x, SCOPES):
                for y in ast.walk(x):
                    if isinstance(y, ast.Nonlocal):
                        self.shared |= set(y.names)
        self.shared &= self.local
        gen = isinstance(n, ast.AsyncFunctionDef) or any(isinstance(x, (ast.Yield, ast.YieldFrom)) for x in inner)
        return Function(name, tuple(ps), self.block(body), gen, frozenset(self.shared), self.m.constants(), at=self.at(n), claims=self.claims)

    def at(self, n):
        return tuple(getattr(n, f, 0) for f in ("lineno", "col_offset", "end_lineno", "end_col_offset"))

    def block(self, body):
        return tuple(x for s in body for x in self.stmt(s))

    # ---- statements
    def stmt(self, n):
        at = self.at(n)
        ex, many = self.expr, lambda xs: tuple(self.expr(x) for x in xs)
        match n:
            case ast.Expr(value=ast.Constant()) | ast.Pass() | ast.Global() | ast.Nonlocal():
                return []
            case ast.Expr(value=v):
                return [Do(ex(v), at=at)]
            case ast.Assign(targets=ts, value=v):
                return [Assign(many(ts), ex(v), at=at)]
            case ast.AnnAssign(target=t, value=v):
                claim = self.claims.ann(n.annotation, t) if v and self.claims else None
                return [Assign((ex(t),), Typed(ex(v), claim, at=at) if claim else ex(v), at=at)] if v else []
            case ast.AugAssign(target=t, op=op, value=v):
                return [Aug(ex(t), OPS[type(op)], ex(v), at=at)]
            case ast.Delete(targets=ts):
                return [Delete(many(ts), at=at)]
            case ast.If(test=c, body=a, orelse=b):
                return [If(self.test(c), self.block(a), self.block(b), at=at)]
            case ast.While(test=c, body=a, orelse=b):
                return [While(self.test(c), self.block(a), self.block(b), at=at)]
            case ast.For(target=t, iter=i, body=a, orelse=b):
                return [For(ex(t), ex(i), self.block(a), self.block(b), at=at)]
            case ast.AsyncFor(target=t, iter=i, body=a, orelse=b):
                return [For(ex(t), Unknown((ex(i),), "async for", at=at), (Do(Unknown((), "async for", at=at), at=at), *self.block(a)),
                            self.block(b), at=at)]
            case ast.Return(value=v):
                return [Return(ex(v) if v else Const(None, at=at), at=at)]
            case ast.Raise(exc=e, cause=c):
                return [Raise(many([x for x in (e, c) if x]), at=at)]
            case ast.Assert(test=c, msg=m):                # python -O leaves it out, so nothing follows from it
                say = (Raise(many([m] if m else []), at=at),)
                return [Cases(Const(None, at=at), (((), None, ()), ((), None, (If(self.test(c), (), say, at=at),))), at=at)]
            case ast.Break():
                return [Break(at=at)]
            case ast.Continue():
                return [Continue(at=at)]
            case ast.Try(body=b, handlers=hs, orelse=o, finalbody=f) | TRYSTAR(body=b, handlers=hs, orelse=o, finalbody=f):
                return [Try(self.block(b), tuple((many([h.type] if h.type else []), h.name, self.block(h.body)) for h in hs),
                            self.block(o), self.block(f), at=at)]
            case ast.With(items=items, body=b) | ast.AsyncWith(items=items, body=b):
                return [With(many([i.context_expr for i in items]), many([i.optional_vars for i in items if i.optional_vars]),
                             self.block(b), at=at)]
            case ast.Match(subject=e, cases=cs):
                return [Cases(ex(e), tuple((tuple(sorted(stored([c.pattern]))), self.test(c.guard) if c.guard else None, self.block(c.body))
                                           for c in cs) + (((), None, ()),), at=at)]
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return [Assign((self.name(n.name, at),), self.later(n), at=at)]
            case ast.Import(names=ns) | ast.ImportFrom(names=ns):
                return [UnknownStmt((), tuple((a.asname or a.name).split(".")[0] for a in ns), "import inside a function", at=at)]
            case ast.ClassDef():
                return [UnknownStmt(many(n.decorator_list + n.bases + [k.value for k in n.keywords]), (n.name,),
                                    "class inside a function", at=at)]
        known = [x for x in ast.iter_child_nodes(n) if isinstance(x, ast.expr)]
        return [UnknownStmt(many(known), tuple(sorted(stored([n]))), f"statement {type(n).__name__}", at=at)]

    # ---- expressions
    def test(self, n):
        """A condition: what Python's bool() says of the value, unless it is a bool already."""
        e = self.expr(n)
        logic = isinstance(e, (Cmp, IsKind)) or isinstance(e, Un) and e.op == "not" or isinstance(e, Const) and isinstance(e.v, bool)
        return e if logic else Prim("truth", (e,), at=e.at)

    def name(self, id, at):
        where = "shared" if id in self.shared else "local" if id in self.local else "shared" if id in self.free else \
            "builtin" if self.m.builtin(id) else "global"
        return Name(id, where, at=at)

    def later(self, n, body=None):
        """A nested function. Its own sites are found in its own tree."""
        a = n.args if hasattr(n, "args") else None
        reads = list(getattr(n, "decorator_list", [])) + (a.defaults + [d for d in a.kw_defaults if d] if a else [])
        names = tuple(sorted({x.id for x in ast.walk(n) if isinstance(x, ast.Name)} & self.local))
        if a:
            inner = Translate(self.m)
            inner.resolve, inner.claims = self.resolve, self.claims and self.claims.inner()
            f = inner.function(n, getattr(n, "name", "<lambda>"), self.local | self.free)
            params, code = f.params, f.body
        else:
            params, code = (), body
        return Later(params, code, tuple(self.expr(x) for x in reads), names, at=self.at(n))

    def comp(self, n, kind, items):
        gens = tuple((self.expr(g.target), Unknown((self.expr(g.iter),), "async for", at=self.at(n)) if g.is_async else self.expr(g.iter),
                      tuple(map(self.test, g.ifs))) for g in n.generators)
        return Comp(kind, gens, tuple(map(self.expr, items)), at=self.at(n))

    def expr(self, n):
        at, ex = self.at(n), self.expr
        many = lambda xs: tuple(self.expr(x) for x in xs)
        match n:
            case ast.Constant(value=v):
                return Const(v, at=at)
            case ast.Name(id=id):
                node = self.name(id, at)
                claim = self.claims.value(n, self.local | self.free) if self.claims and node.where == "global" and isinstance(n.ctx, ast.Load) else None
                return Typed(node, claim, at=at) if claim else node
            case ast.BinOp(left=l, op=op, right=r):
                return Op(OPS[type(op)], ex(l), ex(r), at=at)
            case ast.UnaryOp(op=op, operand=e):
                return Un({ast.USub: "neg", ast.UAdd: "pos", ast.Invert: "inv", ast.Not: "not"}[type(op)],
                          (self.test if isinstance(op, ast.Not) else ex)(e), at=at)
            case ast.Compare(left=l, ops=ops, comparators=rs):
                return Cmp(ex(l), tuple(CMPS[type(o)] for o in ops), many(rs), at=at)
            case ast.BoolOp(op=op, values=vs):
                return Logic("and_value" if isinstance(op, ast.And) else "or_value", many(vs), at=at)
            case ast.IfExp(test=c, body=a, orelse=b):
                return Choose(self.test(c), ex(a), ex(b), at=at)
            case ast.Subscript(value=s, slice=ast.Slice(lower=a, upper=b, step=c)):
                return Cut(ex(s), tuple(ex(x) if x else None for x in (a, b, c)), at=at)
            case ast.Subscript(value=s, slice=i):
                return Item(ex(s), ex(i), at=at)
            case ast.List(elts=xs) | ast.Tuple(elts=xs) | ast.Set(elts=xs):
                return Make(type(n).__name__.lower(), many(xs), at=at)
            case ast.Dict(keys=ks, values=vs):
                return Make("map", tuple(y for k, v in zip(ks, vs) for y in ((ex(k), ex(v)) if k else (Star(ex(v), at=at),))), at=at)
            case ast.Starred(value=e):
                return Star(ex(e), at=at)
            case ast.Attribute(value=e, attr=a):
                claim = self.claims.value(n, self.local | self.free) if self.claims and isinstance(n.ctx, ast.Load) else None
                return Typed(Attr(ex(e), a, at=at), claim, at=at) if claim else Attr(ex(e), a, at=at)
            case ast.NamedExpr(target=t, value=e):
                return Walrus(t.id, ex(e), at=at)
            case ast.ListComp(elt=e) | ast.SetComp(elt=e):
                return self.comp(n, type(n).__name__[:-4].lower(), [e])
            case ast.DictComp(key=k, value=v):
                return self.comp(n, "map", [k, v])
            case ast.GeneratorExp(elt=e):                   # lazy; only its first iterable is evaluated here
                inner = self.comp(n, "now", [e])
                inner.gens = ((inner.gens[0][0], Unknown((), "an iterator made earlier", at=at), inner.gens[0][2]), *inner.gens[1:])
                names = tuple(sorted({x.id for x in ast.walk(n) if isinstance(x, ast.Name)} & self.local))
                return Later((), (Do(inner, at=at),), (ex(n.generators[0].iter),), names, at=at)
            case ast.JoinedStr(values=vs):
                return Make("text", tuple(ex(v.value) for v in vs if isinstance(v, ast.FormattedValue))
                            + tuple(ex(w.value) for v in vs if isinstance(v, ast.FormattedValue) and v.format_spec
                                    for w in v.format_spec.values if isinstance(w, ast.FormattedValue)), at=at)
            case ast.Lambda():
                return self.later(n)
            case ast.Call(func=f, args=xs, keywords=ks):
                return self.call(n, f, xs, ks, at)
        reads = many([x for x in ast.iter_child_nodes(n) if isinstance(x, ast.expr)])
        return Unknown(reads, {"Yield": "yield", "YieldFrom": "yield", "Await": "await"}.get(type(n).__name__, type(n).__name__), at=at)

    def call(self, n, f, xs, ks, at):
        plain = not ks and not any(isinstance(x, ast.Starred) for x in xs)
        named = isinstance(f, ast.Name) and self.name(f.id, at).where
        arg = lambda x: self.expr(x.value if isinstance(x, ast.Starred) else x)
        at_once = len(xs) == 1 and isinstance(xs[0], ast.GeneratorExp)      # used up before the call returns?
        if named == "builtin" and f.id == "dict" and not xs and ks and all(k.arg for k in ks):      # dict(a=1): a new map, these keys
            return Make("map", tuple(y for k in ks for y in (Const(k.arg, at=at), self.expr(k.value))), at=at)
        if plain and named == "builtin" and f.id in FUNCTIONS:
            got = (self.comp(xs[0], "now", [xs[0].elt]),) if at_once and f.id in EAGER else tuple(map(self.expr, xs))
            made = self.builtin(f.id, xs, got, at)
            if made:
                return made
        got = self.resolve(f, self.local | self.free) if self.resolve else None
        claim = self.claims.call(f, xs, ks, self.local | self.free) if self.claims else None
        if got:
            reads = tuple(map(arg, xs)) + tuple(self.expr(k.value) for k in ks)
            if isinstance(f, ast.Attribute) and not isinstance(f.value, ast.Name):
                reads = (self.expr(f.value), *reads)
            return Call(got[0], reads, "call of a function of the project", f"the result of {ast.unparse(f)[:60]}()", assumes=got[1], claim=claim, at=at)
        if claim and isinstance(f, ast.Attribute):          # a function of a module, by its declaration: effects unknown, result declared
            reads = (self.expr(f.value), *map(arg, xs), *(self.expr(k.value) for k in ks))
            return Unknown(reads, "call of a declared function", f"the result of {ast.unparse(f)[:60]}()", claim=claim, at=at)
        if plain and isinstance(f, ast.Attribute):
            at_once = at_once and f.attr == "join" and isinstance(f.value, ast.Constant)
            got = (self.comp(xs[0], "now", [xs[0].elt]),) if at_once else tuple(map(self.expr, xs))
            by = f.attr in ("split", "rsplit") and xs and isinstance(xs[0], ast.Constant) and isinstance(xs[0].value, (str, bytes)) and xs[0].value
            return Method(self.expr(f.value), f.attr + " by a literal" * bool(by), got, at=at)
        reads = tuple(map(arg, xs)) + tuple(self.expr(k.value) for k in ks)
        shown = f"the result of {ast.unparse(f)[:60]}()"
        if isinstance(f, ast.Attribute):
            return Unknown((self.expr(f.value), *reads), "method called with keywords or *", shown, claim=("member", f.attr) if self.claims else None, at=at)
        if not named:
            return Unknown((self.expr(f), *reads), "call of a computed function", shown, at=at)
        why = {"builtin": f"builtin {f.id}", "global": "call of a module-level function or class",
               "local": "call of a local value", "shared": "call of a local value"}[named]
        return Unknown(reads, why, shown, claim=claim, at=at)

    def builtin(self, fn, xs, got, at):
        """The node for a builtin, or None if it is called in a way that the list does not cover."""
        how, n = FUNCTIONS[fn], len(got)
        if fn == "isinstance" and n == 2:
            names = xs[1].elts if isinstance(xs[1], ast.Tuple) else [xs[1]]
            kinds = [KIND.get(x.id) if isinstance(x, ast.Name) and self.m.builtin(x.id) else None for x in names]
            return IsKind(got[0], tuple(kinds) if all(kinds) else (), at=at) if all(kinds) else Apply(Sig("bool"), got, "isinstance()", at=at)
        if isinstance(how, Sig):
            return Apply(how, got, f"the result of {fn}()", at=at)
        low, high, op, data = how
        if not low <= n <= high:
            return None
        return Prim(op, got, data, at=at)


def function(module, n, name, resolve=None):
    """The checking tree of one function or method. It never rejects."""
    t = Translate(module)
    t.resolve = resolve
    return t.function(n, name)


def results(module, n, name, lines, antt, folder_module, project=None, unit=None, **steps):
    """The results of all obligations of a function, with the inputs that break one: shared/demand.py and refute.py.
    project: pyport.project.Modules, whose interfaces the calls of the function `unit` then use.
    steps: bank, similar, suggestions for the later steps of demand.results."""
    if project is not None:
        from .project import translate
        f = translate(project, project.info(unit.partition(":")[0]), n, name)
        context = project.project.context(unit)
    else:
        f, context = function(module, n, name), None
    plans, run, planner, yes = demand.results(f, PYTHON, antt, folder_module, context, unit=unit or name, **steps)
    for key, args in refute.inputs(module, n, lines).items():
        r = plans.get(key)
        if r is None or r.status in ("proved", "none"):
            raise AssertionError(f"{name} {key}: {r and r.status}, but it fails with {args}")     # the checker is wrong
        r.status, r.example, r.theorems, r.reason, r.preconditions = "refuted", args, (), "", ()
        r.assumptions = tuple(a for a in r.assumptions if a[0] == "declared")
    return plans, run, planner, yes

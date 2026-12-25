"""How much of the installed standard library the front end covers, and what stands in the way.

Reads source files as text. Nothing is imported or executed, and no library source is written anywhere.
  blockers   every construct of a function that front.py rejects (front.py itself stops at the first)
  front end  the real `forward`, on each function's own text, to check the blockers against
  calls      resolved only where the source makes the target clear; the rest is counted by group
Usage: survey.py [DIRECTORY]   (the table goes to standard output, progress to standard error)
"""
import ast
import builtins
import itertools
import os
import sys
import sysconfig
import textwrap
import time
from collections import Counter, defaultdict
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from pyport import core as C, forward

SKIP = {"test", "tests", "idle_test", "site-packages", "__pycache__", "lib-dynload"}
SUBSET = {"len", "int", "bool", "bytes", "list", "min", "max", "abs", "range"}
BUILTIN = set(dir(builtins))
NO_TYPES = "no type annotations"
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


class Module:
    def __init__(self, name, path, tree, package):
        self.name, self.path, self.tree, self.package = name, path, tree, package
        self.bind, self.star = defaultdict(list), False
        self.scan(tree.body)

    def scan(self, body):
        for n in body:
            if isinstance(n, DEFS):
                self.bind[n.name].append(("def", None))
            elif isinstance(n, ast.ClassDef):
                self.bind[n.name].append(("class", None))
            elif isinstance(n, ast.Import):
                for a in n.names:
                    self.bind[a.asname or a.name.split(".")[0]].append(("module", a.name if a.asname else a.name.split(".")[0]))
            elif isinstance(n, ast.ImportFrom):
                base = self.absolute(n)
                for a in n.names:
                    if a.name == "*":
                        self.star = True
                    else:
                        self.bind[a.asname or a.name].append(("from", (base, a.name)))
            else:
                for x in ast.walk(n) if not any(hasattr(n, f) for f in ("body", "cases")) else []:
                    if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                        self.bind[x.id].append(("value", None))
                for f in ("body", "orelse", "finalbody"):
                    self.scan(getattr(n, f, []))
                for h in getattr(n, "handlers", []):
                    self.scan(h.body)

    def absolute(self, n):
        if not n.level:
            return n.module
        parts = self.name.split(".")
        parts = parts[:len(parts) - n.level + self.package]
        return ".".join(parts + ([n.module] if n.module else []))


class Library:
    def __init__(self, root):
        self.mods, self.failed = {}, []
        for d, dirs, files in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x not in SKIP and not x.startswith("config-"))
            for f in sorted(files):
                if not f.endswith(".py"):
                    continue
                path = os.path.join(d, f)
                parts = os.path.relpath(path, root)[:-3].split(os.sep)
                package = parts[-1] == "__init__"
                name = ".".join(parts[:-1] if package else parts)
                try:
                    with open(path, "rb") as h:
                        src = h.read()
                    self.mods[name] = Module(name, path, ast.parse(src), package)
                    self.mods[name].lines = src.decode("utf-8", "replace").split("\n")
                except (SyntaxError, ValueError):
                    self.failed.append(name)

    def resolve(self, mod, name, depth=0):
        """(kind, name): py, class, c, builtin, or unresolved with the group it belongs to."""
        m = self.mods.get(mod)
        if m is None:
            return ("c", f"{mod}.{name}") if mod and mod.split(".")[0] in sys.stdlib_module_names \
                else ("unresolved", "a module that is not in the library")
        b = m.bind.get(name, [])
        if len(b) > 1 or b and m.star:
            return "unresolved", "a name bound more than once, as by a C version"
        if not b:
            if name in BUILTIN and not m.star:
                return "builtin", name
            return "unresolved", "a name that the module does not bind (star import, submodule)"
        kind, data = b[0]
        if kind == "def":
            return "py", f"{mod}:{name}"
        if kind == "class":
            return "class", f"{mod}:{name}"
        if kind == "from" and depth < 6:
            return self.resolve(data[0], data[1], depth + 1)
        return "unresolved", "a value held by a module-level name"


class Look(ast.NodeVisitor):
    """The blockers, callees and obligations of one function."""

    def __init__(self, lib, mod, fn, method):
        self.lib, self.mod, self.why, self.calls, self.sites = lib, mod, set(), set(), Counter()
        a = fn.args
        ps = a.posonlyargs + a.args + a.kwonlyargs
        self.local = {x.arg for x in ps + [y for y in (a.vararg, a.kwarg) if y]}
        self.outer = set()
        for n in ast.walk(fn):
            if isinstance(n, (ast.Global, ast.Nonlocal)):
                self.outer |= set(n.names)
            elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                self.local.add(n.id)
            elif n is not fn and isinstance(n, (*DEFS, ast.ClassDef)):
                self.local.add(n.name)
            elif isinstance(n, ast.arg):
                self.local.add(n.arg)
            elif isinstance(n, ast.ExceptHandler) and n.name:
                self.local.add(n.name)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                self.local |= {(x.asname or x.name).split(".")[0] for x in n.names}
        self.local -= self.outer
        static = any(isinstance(d, ast.Name) and d.id == "staticmethod" for d in fn.decorator_list)
        self.me = ps[0].arg if method and ps and not static else None
        if self.me:
            self.add("self or cls: objects")
        self.signature(fn, skip=self.me)
        body = fn.body
        if isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            body = body[1:]
        for s in body:
            self.visit(s)
        if falls(fn.body):
            self.add("None")

    def add(self, why):
        self.why.add(why)

    def signature(self, fn, skip=None):
        a = fn.args
        if fn.decorator_list:
            self.add("decorators")
        if isinstance(fn, ast.AsyncFunctionDef):
            self.add("async")
        if a.vararg or a.kwarg:
            self.add("*args or **kwargs parameters")
        if a.kwonlyargs or a.posonlyargs or a.defaults:
            self.add("default, keyword-only or positional-only parameters")
        types = [x.annotation for x in a.posonlyargs + a.args + a.kwonlyargs if x.arg != skip] + [fn.returns]
        if any(t is None for t in types):
            self.add(NO_TYPES)
        if any(t is not None and ast.unparse(t) not in C.TYPES for t in types):
            self.add("annotated with a type outside the subset")

    # ---- calls
    def target(self, f):
        if isinstance(f, ast.Name):
            if f.id in self.local:
                return "unresolved", "a local value or parameter (callback, nested function)"
            return self.lib.resolve(self.mod, f.id)
        if isinstance(f, ast.Attribute):
            chain, x = [f.attr], f.value
            while isinstance(x, ast.Attribute):
                chain.append(x.attr)
                x = x.value
            if isinstance(x, ast.Name) and x.id not in self.local:
                b = self.lib.mods[self.mod].bind.get(x.id, [])
                if len(b) == 1 and b[0][0] in ("module", "from"):
                    base = b[0][1] if b[0][0] == "module" else ".".join(b[0][1])
                    for name in reversed(chain[1:]):
                        base += "." + name
                    if base in self.lib.mods or len(chain) == 1 and b[0][0] == "module":
                        return self.lib.resolve(base, f.attr)
            if isinstance(x, ast.Name) and x.id == self.me and len(chain) == 1 or \
                    isinstance(f.value, ast.Call) and isinstance(f.value.func, ast.Name) and f.value.func.id == "super":
                return "unresolved", "a method of self, cls or super(), which a subclass may replace"
            return "unresolved", "a method of a value whose type is not known"
        return "unresolved", "the result of an expression"

    def visit_Call(self, n, raising=False):
        kind, name = self.target(n.func)
        self.calls.add((kind, name))
        if not raising:
            why = {"py": None, "builtin": None if name in SUBSET else "builtins outside the subset",
                   "c": "calls to C functions", "class": "making objects of Python classes"}.get(kind, "calls to " + name)
            if why:
                self.add(why)
        if n.keywords or any(isinstance(x, ast.Starred) for x in n.args):
            self.add("keyword or * arguments in calls")
        if isinstance(n.func, ast.Attribute):
            if not isinstance(n.func.value, ast.Name):
                self.visit(n.func.value)
        elif not isinstance(n.func, ast.Name):
            self.visit(n.func)
        for x in n.args:
            self.visit(x.value if isinstance(x, ast.Starred) else x)
        for k in n.keywords:
            self.visit(k.value)

    # ---- statements
    def visit_Expr(self, n):
        v = n.value
        if isinstance(v, ast.Call):
            if isinstance(v.func, ast.Attribute) and v.func.attr == "append" and isinstance(v.func.value, ast.Name) \
                    and v.func.value.id in self.local and len(v.args) == 1 and not v.keywords:
                self.visit(v.args[0])
                return
            self.add("calls for their effect")
        elif not isinstance(v, (ast.Yield, ast.YieldFrom, ast.Await, ast.Constant)):
            self.add("other expression statements")
        if not isinstance(v, ast.Constant):
            self.visit(v)

    def visit_Assign(self, n):
        if len(n.targets) > 1:
            self.add("chained assignment")
        for t in n.targets:
            self.store(t)
        self.visit(n.value)

    def visit_AugAssign(self, n):
        self.store(n.target)
        self.arith(n.op, n.value)
        self.visit(n.value)

    def visit_AnnAssign(self, n):
        self.store(n.target)
        if ast.unparse(n.annotation) not in C.TYPES:
            self.add("annotated with a type outside the subset")
        if n.value:
            self.visit(n.value)
        else:
            self.add("declarations without a value")

    def store(self, t):
        if isinstance(t, ast.Name):
            return
        if isinstance(t, (ast.Tuple, ast.List)):
            self.add("tuples")
            for x in t.elts:
                self.store(x.value if isinstance(x, ast.Starred) else x)
        elif isinstance(t, ast.Attribute):
            self.add("attribute writes")
            self.visit(t.value)
        elif isinstance(t, ast.Subscript):
            if not isinstance(t.value, ast.Name) or isinstance(t.slice, ast.Slice):
                self.add("item writes other than name[i] = x")
                self.visit(t.value)
            self.sites["index"] += 1
            self.visit(t.slice)

    def visit_For(self, n):
        self.store(n.target)
        if n.orelse:
            self.add("else on a loop")
        for x in [n.iter] + n.body + n.orelse:
            self.visit(x)

    def visit_While(self, n):
        if n.orelse:
            self.add("else on a loop")
        self.generic_visit(n)

    def visit_Return(self, n):
        if n.value is None:
            self.add("None")
        else:
            self.visit(n.value)

    def visit_Raise(self, n):
        x = n.exc
        f = x.func if isinstance(x, ast.Call) else x
        args = x.args if isinstance(x, ast.Call) else []
        plain = isinstance(f, ast.Name) and f.id in C.ERRORS and f.id not in self.local and n.cause is None and \
            len(args) <= 1 and all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in args)
        if not plain:
            self.add("raise of other errors, or with a computed message")
            if isinstance(x, ast.Call):
                self.visit_Call(x, raising=True)
            elif x is not None and not isinstance(x, ast.Name):
                self.visit(x)

    def simple(why):
        def visit(self, n):
            self.add(why)
            self.generic_visit(n)
        return visit

    visit_Try = visit_TryStar = simple("try")
    visit_With = visit_AsyncWith = simple("with")
    visit_Assert = simple("assert")
    visit_Import = visit_ImportFrom = simple("import inside a function")
    visit_Global = visit_Nonlocal = simple("global or nonlocal")
    visit_Delete = simple("del")
    visit_Match = simple("match")
    visit_ClassDef = simple("a class inside a function")
    visit_AsyncFor = visit_Await = simple("async")
    visit_Yield = visit_YieldFrom = simple("generators (yield)")
    visit_NamedExpr = simple("the walrus operator")
    visit_JoinedStr = visit_TemplateStr = simple("str")
    visit_Tuple = simple("tuples")
    visit_Dict = visit_Set = simple("dict and set displays")
    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = simple("comprehensions")
    visit_Lambda = simple("lambda or a nested function")
    visit_Starred = simple("keyword or * arguments in calls")

    def visit_FunctionDef(self, n):
        self.add("lambda or a nested function")
        for x in n.decorator_list + n.body:
            self.visit(x)
    visit_AsyncFunctionDef = visit_FunctionDef

    # ---- expressions
    def visit_Constant(self, n):
        v = n.value
        if isinstance(v, str):
            self.add("str")
        elif v is None:
            self.add("None")
        elif isinstance(v, (float, complex)) or v is Ellipsis:
            self.add("float, complex or Ellipsis")

    def visit_Name(self, n):
        if n.id not in self.local:
            self.add("module-level names or functions read as values")

    def visit_Attribute(self, n):
        self.add("attribute reads")
        if not isinstance(n.value, ast.Name):
            self.visit(n.value)

    def arith(self, op, right):
        if isinstance(op, ast.Div):
            self.add("true division")
        if isinstance(op, ast.MatMult):
            self.add("rare operators (@, unary +)")
        if isinstance(op, ast.Pow) and not (isinstance(right, ast.Constant) and type(right.value) is int):
            self.add("** with a computed exponent")
        if isinstance(op, (ast.Div, ast.FloorDiv, ast.Mod)) and not (isinstance(right, ast.Constant)):
            self.sites["division"] += 1
        if isinstance(op, (ast.LShift, ast.RShift)) and not isinstance(right, ast.Constant):
            self.sites["shift"] += 1

    def visit_BinOp(self, n):
        self.arith(n.op, n.right)
        self.visit(n.left)
        self.visit(n.right)

    def visit_UnaryOp(self, n):
        if isinstance(n.op, ast.UAdd):
            self.add("rare operators (@, unary +)")
        self.visit(n.operand)

    def visit_Compare(self, n):
        sides = [n.left] + n.comparators
        for op, l, r in zip(n.ops, sides, sides[1:]):
            none = any(isinstance(x, ast.Constant) and x.value is None for x in (l, r))
            if isinstance(op, (ast.Is, ast.IsNot)):
                self.add("None" if none else "is, other than with None")
            if isinstance(op, (ast.In, ast.NotIn)):
                self.add("in, not in")
        for x in sides:
            self.visit(x)

    def visit_Subscript(self, n):
        if isinstance(n.slice, ast.Slice):
            if n.slice.step:
                self.add("slices with a step")
        else:
            self.sites["index"] += 1
        self.visit(n.value)
        self.visit(n.slice)


def falls(body):
    """Whether control can reach the end, as check.py sees it."""
    for s in body:
        if isinstance(s, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
            return False
        if isinstance(s, ast.If) and s.orelse and not falls(s.body) and not falls(s.orelse):
            return False
        if isinstance(s, ast.While) and isinstance(s.test, ast.Constant) and s.test.value is True and \
                not any(isinstance(x, ast.Break) for x in ast.walk(s)):
            return False
        if isinstance(s, (ast.With, ast.Try)) and not falls(s.body) and all(not falls(h.body) for h in getattr(s, "handlers", [])):
            return False
    return True


def units(m):
    """Functions and methods; those inside functions are only counted, since they belong to the outer one."""
    def walk(body, prefix, method):
        for n in body:
            if isinstance(n, DEFS):
                yield prefix + n.name, n, method
            elif isinstance(n, ast.ClassDef):
                yield from walk(n.body, prefix + n.name + ".", True)
            else:
                for f in ("body", "orelse", "finalbody"):
                    yield from walk(getattr(n, f, []), prefix, method)
                for h in getattr(n, "handlers", []):
                    yield from walk(h.body, prefix, method)
    yield from walk(m.tree.body, "", False)


def own_text(m, n):
    first = min([n.lineno] + [d.lineno for d in n.decorator_list])
    return textwrap.dedent("\n".join(m.lines[first - 1:n.end_lineno]) + "\n")


TRIED = ("int", "bytes", "list[int]", "bool")


def some_typing(n, limit=256):
    """Whether forward accepts the function under SOME choice of these types."""
    ps = n.args.args
    if len(TRIED) ** (len(ps) + 1) > limit:
        return None
    for ts in itertools.product(TRIED, repeat=len(ps) + 1):
        for x, t in zip(ps, ts):
            x.annotation = ast.Name(t, ast.Load())
        n.returns = ast.Name(ts[-1], ast.Load())
        try:
            forward(ast.unparse(n))
            return True
        except C.Reject:
            pass
    return False


def order(sets, features):
    """Two greedy orders of support: forward by gain, and backward by least loss. The better curve is kept."""
    bit = {f: 1 << i for i, f in enumerate(features)}
    rows = [(sum(bit[f] for f in s), n) for s, n in sets.items()]

    def score(have):
        """How many functions need nothing else, then how near the others are."""
        done, near = 0, 0.0
        for s, n in rows:
            rest = (s & ~have).bit_count()
            near += n * 4.0 ** -rest
            if not rest:
                done += n
        return done, near
    names, full = sorted(features), sum(bit.values())
    fw, bw, have, keep = [], [], 0, full
    while len(fw) < len(names):
        f = max((f for f in names if not have & bit[f]), key=lambda f: score(have | bit[f]))
        fw.append(f)
        have |= bit[f]
        f = max((f for f in names if keep & bit[f]), key=lambda f: score(keep & ~bit[f]))
        bw.append(f)
        keep &= ~bit[f]

    def curve(seq):
        masks = itertools.accumulate((bit[f] for f in seq), lambda x, y: x | y)
        return [score(m)[0] for m in masks]
    return max(((sum(curve(q)), q, curve(q)) for q in (fw, bw[::-1])), key=lambda t: t[0])[1:]


def self_test(lib):
    """The blockers must find nothing in the samples, which forward accepts."""
    import glob
    for p in glob.glob(HERE + "/../samples/*.py"):
        with open(p, "rb") as h:
            m = Module("sample", p, ast.parse(h.read()), False)
        lib.mods["sample"] = m
        for name, n, meth in units(m):
            assert not Look(lib, "sample", n, meth).why, (p, name, Look(lib, "sample", n, meth).why)
        del lib.mods["sample"]


def main():
    t0 = time.time()
    sys.stdout.reconfigure(line_buffering=True)
    phase = lambda what: print(f"{time.time() - t0:6.1f} s  {what}", file=sys.stderr, flush=True)
    root = next((a for a in sys.argv[1:] if not a.startswith("-")), sysconfig.get_path("stdlib"))
    lib = Library(root)
    self_test(lib)
    U, accepted, odd, nested = {}, set(), Counter(), 0
    for m in lib.mods.values():
        nested += sum(isinstance(x, DEFS) for x in ast.walk(m.tree))
        for name, n, meth in units(m):
            key = f"{m.name}:{name}"
            if key in U:
                key += f"@{n.lineno}"
            look = U[key] = Look(lib, m.name, n, meth)
            look.node, look.method = n, meth
            try:
                forward(own_text(m, n))
                accepted.add(key)
                if look.why:
                    odd["accepted by forward, but with a blocker"] += 1
            except C.Reject as x:
                if not look.why and not any(k == "py" for k, _ in look.calls):
                    odd["no blocker, but forward says: " + x.msg] += 1
    total = len(U)
    nested -= total
    phase("looked at every function")
    pct = lambda n: f"{n:6} {100 * n / total:5.1f}%"
    print(f"Python {sys.version.split()[0]}, {len(lib.mods)} modules (without test suites), {len(lib.failed)} unreadable")
    print(f"functions and methods          {total:6}   of them methods {sum(u.method for u in U.values())}; "
          f"{nested} more inside functions are counted with those")
    full = [u for u in U.values() if NO_TYPES not in u.why]
    some = [u for u in U.values() if any(x.annotation for x in u.node.args.args + u.node.args.kwonlyargs) or u.node.returns]
    print(f"accepted whole by the front end{pct(len(accepted))}")
    print(f"fully annotated (but for self) {pct(len(full))}\nwith any annotation            {pct(len(some))}")
    print(f"with an obligation in the body {pct(sum(bool(u.sites) for u in U.values()))}   " +
          ", ".join(f"{k} {sum(bool(u.sites[k]) for u in U.values())}" for k in ("index", "division", "shift")))
    bare = {k: u for k, u in U.items() if u.why <= {NO_TYPES}}
    print(f"blocked by missing types alone {pct(len(bare))}")
    leaf = [(k, u) for k, u in bare.items() if not any(x == "py" for x, _ in u.calls)]
    tried = [some_typing(u.node) for _, u in leaf]
    print(f"   of these, {len(leaf)} call no other function; forward accepts {tried.count(True)} of them under some typing "
          f"with int, bool, bytes and list[int], {tried.count(False)} under none, {tried.count(None)} not tried (many parameters)")
    phase("tried types")
    for k, n in odd.most_common(8):
        print(f"   check: {n} x {k}")

    for title, drop in (("as the front end is", set()), ("if every function had types (the type layer's case)", {NO_TYPES, "annotated with a type outside the subset"})):
        sets = Counter(frozenset(u.why - drop) for u in U.values())
        blocks = Counter(f for u in U.values() for f in u.why - drop)
        alone = Counter(next(iter(u.why - drop)) for u in U.values() if len(u.why - drop) == 1)
        seq, curve = order(sets, list(blocks))
        place = {f: i for i, f in enumerate(seq)}
        print(f"\nReasons for rejection, {title}: {sets[frozenset()]} functions have none")
        print(f"{'reason':62}{'blocks':>8}{'alone':>7}   best order: accepted after this step")
        for f, n in blocks.most_common(28):
            print(f"{f:62}{n:8}{alone[f]:7}   {place[f] + 1:3}. {curve[place[f]]:6} {100 * curve[place[f]] / total:5.1f}%")
        print("best order: " + "; ".join(f"{f} {c}" for f, c in list(zip(seq, curve))[:16]))

    phase("ordered the reasons")
    subtrees(U, total, pct)
    phase("done")


def subtrees(U, total, pct):
    """Reachability over the resolved calls. A set of functions is an int with a bit for each."""
    names = list(U)
    bit = {k: i for i, k in enumerate(names)}
    succ = [{bit[n] for k, n in U[x].calls if k == "py" and n in bit} for x in names]
    reach = [1 << i for i in range(total)]
    changed = True
    while changed:                                     # a fixpoint, so cycles need no special care
        changed = False
        for i in range(total - 1, -1, -1):
            r = reach[i]
            for j in succ[i]:
                r |= reach[j]
            if r != reach[i]:
                reach[i], changed = r, True
    types = {NO_TYPES, "annotated with a type outside the subset"}
    calls_b, calls_c = {"builtins outside the subset"}, {"calls to C functions"}

    def inside(free):
        ok = sum(1 << i for i, x in enumerate(names) if U[x].why <= free)
        return [i for i in range(total) if reach[i] & ~ok == 0]
    print("\nWhole call subtrees")
    print(f"functions that call some other Python function, resolved {pct(sum(bool(s) for s in succ))}")
    for text, free in (("inside the subset, types and all", set()), ("inside, if every function had types", types),
                       ("  and every builtin had a hand-written type", types | calls_b),
                       ("  and every C function too", types | calls_b | calls_c)):
        got = inside(free)
        print(f"{text:56} {pct(len(got))}   of them {sum(bool(succ[i]) for i in got)} call another function")
    loose = sum(1 << i for i, x in enumerate(names) if any(k == "unresolved" for k, _ in U[x].calls))
    made = sum(1 << i for i, x in enumerate(names) if any(k == "class" for k, _ in U[x].calls))
    print(f"every call below is resolved, whatever the syntax        {pct(sum(not r & loose for r in reach))}")
    print(f"  and none of them makes an object of a Python class     {pct(sum(not r & (loose | made) for r in reach))}")

    def rank(kind, title, count=10):
        who = defaultdict(int)
        for i, x in enumerate(names):
            for k, n in U[x].calls:
                if k == kind and not (k == "builtin" and n in SUBSET):
                    who[n] |= 1 << i
        rows = [(sum(1 for r in reach if r & mask), bin(mask).count("1"), n) for n, mask in who.items()]
        print(f"\n{title}: subtrees that reach it, functions that call it")
        for a, b, n in sorted(rows, reverse=True)[:count]:
            print(f"  {a:6} {b:6}  {n}")
    rank("unresolved", "Calls whose target is not clear, by group", 12)
    rank("builtin", "Builtins outside the subset", 14)
    rank("c", "C functions")
    rank("class", "Python classes that are instantiated", 6)
    own_bad = [i for i, x in enumerate(names) if U[x].why - types]
    above = Counter()
    bad = sum(1 << i for i in own_bad)
    for j, r in enumerate(reach):
        x = r & bad & ~(1 << j)
        while x:                                       # one turn for each bit that is set
            low = x & -x
            above[names[low.bit_length() - 1]] += 1
            x ^= low
    print("\nPython callees that are themselves outside the subset: subtrees above them that they block")
    for n, c in above.most_common(12):
        print(f"  {c:6}  {n}")
    sole = Counter()
    for j, r in enumerate(reach):
        x = r & bad
        if x and not x & (x - 1) and not x >> j & 1:
            sole[names[x.bit_length() - 1]] += 1
    print(f"functions whose only obstacle is ONE callee: {sum(sole.values())}; " + ", ".join(f"{n} {c}" for n, c in sole.most_common(6)))
    sizes = sorted(bin(r).count("1") for r in reach)
    print(f"size of a subtree (resolved part): median {sizes[total // 2]}, 90% under {sizes[total * 9 // 10]}, largest {sizes[-1]}")


if __name__ == "__main__":
    main()

"""The checking path: forget, the hypotheses, the trusted lists. Against CPython, on our own code only.

What counts as `proved` here is the helper's opinion, which is more than AnTT accepts. So these tests are harder on the
part that is trusted (which goals there are, and what is known on each path) than the results need.
"""
import ast
import atexit
import os
import random
import re
import shutil
from pyport import core as C, lang, loose
from shared import check as K, linear, prove as P, tree as T

HERE = os.path.dirname(os.path.abspath(__file__))


def plans(src, only=None):
    """{function: ({(kind, place): Result}, run)} by the helper's opinion."""
    tree, out = ast.parse(src), {}
    m = loose.Module(tree)
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and (only is None or n.name in only):
            run = K.check(loose.function(m, n, n.name), lang.PYTHON)
            p = P.Planner(run)
            out[n.name] = {key: p.plan(s) for key, s in run.sites.items()}, run
    return out


# ---- what forget must lose. `f` is safe without the call in the middle, and fails with it
HELP = """
class Box:
    def __init__(self): self.n, self.xs, self.d = 3, [1, 2, 3], {'k': 1}
    def touch(self): self.n, self.xs, self.d = 0, [], {}
    def __enter__(self): return self
    def __exit__(self, *a): return True
kept, G, N = [], [1, 2, 3], 3
def clear(x): x.clear()
def keep(x): kept.append(x)
def clear_kept():
    for x in kept: x.clear()
def rebind():
    global G, N
    G, N = [], 0
def boom(): raise KeyError
def call(g): g()
"""
# Where an object is given away first, its length is tested again after that: else the giving loses it, and the step that
# the case is about has nothing left to forget.
CASES = [  # (what is changed, the body of f, its arguments, may it be proved under a listed assumption of this class?)
    ("a call's value", "n = 3\n n = boom2()\n return 7 // n", "", ""),
    ("a list that is an argument of the call", "xs = [1, 2]\n clear(xs)\n return xs[0]", "", ""),
    ("a parameter", "if len(p) < 1: return\n clear(p)\n return p[0]", "[1]", "fixed"),
    ("a list that was given away earlier", "xs = [1, 2]\n keep(xs)\n if len(xs) != 2: return\n clear_kept()\n return xs[0]", "", ""),
    ("a list inside a list that is given away", "xs = [1, 2]\n ys = [xs]\n keep2(ys)\n return xs[0]", "", ""),
    ("a list inside a tuple that is given away", "xs = [1, 2]\n t = (xs, 1)\n keep2(t)\n return xs[0]", "", ""),
    ("a list stored in an attribute", "xs = [1, 2]\n p.xs = xs\n clear(p.xs)\n return xs[0]", "Box()", ""),
    ("a list held by a map", "xs = [1, 2]\n d = {1: xs}\n clear_values(d)\n return xs[0]", "", ""),
    ("a list that a nested function holds", "xs = [1, 2]\n def g(): xs.clear()\n call(g)\n return xs[0]", "", ""),
    ("a list bound to a name that a nested function reads, after the function was made", "xs = [0]\n def g(): xs.clear()\n xs = [1, 2]\n call(g)\n return xs[0]", "", ""),
    ("the same, with the function given away before", "xs = [0]\n def g(): xs.clear()\n keep(g)\n xs = [1, 2]\n boom2()\n for h in kept: h() if callable(h) else 0\n return xs[0]", "", ""),
    ("a name that a nested function rebinds", "n = 3\n def g():\n  nonlocal n\n  n = 0\n call(g)\n return 7 // n", "", ""),
    ("another name of the same list, by a call", "xs = [1, 2]\n ys = xs\n clear(ys)\n return xs[0]", "", ""),
    ("another name of the same list, by a method", "xs = [1]\n ys = xs\n ys.pop()\n return xs[0]", "", ""),
    ("another name that only the caller knows", "if len(p) != 1 or len(q) != 1: return\n p.append(5)\n return 7 // (2 - len(q))", "*[[1]] * 2", "alias"),
    ("an attribute", "if p.n == 0: return\n p.touch()\n return 7 // p.n", "Box()", ""),
    ("an attribute's list", "if len(p.xs) < 1: return\n p.touch()\n return p.xs[0]", "Box()", "fixed"),
    ("an attribute of another name of the object", "if p.n == 0: return\n q.n = 0\n return 7 // p.n", "*[Box()] * 2", ""),
    ("a module-level name", "if N == 0: return\n rebind()\n return 7 // N", "", "name"),
    ("a module-level list", "if len(G) < 1: return\n rebind()\n return G[0]", "", "fixed"),
    ("the keys of a map", "d = {'k': 1}\n clear(d)\n return d['k']", "", ""),
    ("the keys of a map, by deletion", "d = {'k': 1}\n del d['k']\n return d['k']", "", ""),
    ("a key that a test has seen", "if 'k' not in p: return\n clear(p)\n return p['k']", "{'k': 1}", ""),
    ("a block that an error cuts short", "n = 3\n try:\n  n = 0\n  boom()\n  n = 3\n except KeyError: pass\n return 7 // n", "", ""),
    ("a list, in a block that an error cuts short", "xs = [1]\n try:\n  xs.pop()\n  boom()\n  xs.append(1)\n except KeyError: pass\n return xs[0]", "", ""),
    ("a block whose error the context swallows", "n = 0\n with p:\n  boom()\n  n = 3\n return 7 // n", "Box()", ""),
    ("finally, after an error", "n = 0\n try:\n  boom()\n  n = 3\n finally:\n  7 // n", "", ""),
    ("a number that a loop changes", "n = 3\n for i in range(3): n -= 1\n return 7 // n", "", ""),
    ("a list that a loop empties", "xs = [1, 2]\n while xs: xs.pop()\n return xs[0]", "", ""),
    ("a list that a later turn has given away", "xs = [1, 2]\n for i in range(2):\n  clear_kept()\n  xs[0]\n  keep(xs)", "", ""),
    ("a number in the else of a loop", "n = 3\n for i in range(2): n = 0\n else: return 7 // n", "", ""),
    ("a name that a pattern binds", "n = 3\n match p:\n  case [n]: pass\n return 7 // n", "[0]", ""),
    ("a name that an import binds", "n = 3\n import zero as n\n return 7 // n", "", ""),
    ("a deleted item", "xs = [1]\n del xs[0]\n return xs[0]", "", ""),
    ("a slice that is stored", "xs = [1, 2]\n xs[:] = []\n return xs[0]", "", ""),
    ("a spread target", "n = 3\n n, *r = p\n return 7 // n", "[0]", ""),
    ("the walrus", "n = 3\n if (n := p): pass\n return 7 // n", "0", "moved"),
    ("a comprehension's calls", "xs = [1, 2]\n [clear(xs) for i in range(1)]\n return xs[0]", "", ""),
    ("a lazy generator that runs late", "n = 3\n g = (7 // n for i in range(1))\n n = 0\n return list(g)", "", ""),
    ("iteration that runs code", "xs = [1, 2]\n for i in clearing(xs): pass\n return xs[0]", "", ""),
    ("a yield", "xs = [1, 2]\n keep(xs)\n if len(xs) != 2: return\n yield 1\n return xs[0]", "", ""),
    ("an operator that runs code", "xs = [1, 2]\n keep(xs)\n if len(xs) != 2: return\n p + 1\n return xs[0]", "Evil()", "operators"),
    ("a test that runs code", "xs = [1, 2]\n keep(xs)\n if len(xs) != 2: return\n if p: pass\n return xs[0]", "Evil()", "operators"),
    ("an attribute read that runs code", "xs = [1, 2]\n keep(xs)\n if len(xs) != 2: return\n p.n\n return xs[0]", "Evil()", "operators"),
    ("a method of an object", "xs = [1, 2]\n keep(xs)\n if len(xs) != 2: return\n p.run()\n return xs[0]", "Evil()", ""),
    ("the list that a list method changes while a map is read", "if len(p) != 2: return\n q.insert(0, 1)\n return 7 // (3 - len(p))", "*[[1, 2]] * 2", "alias"),
]
MORE = """
def boom2(): return 0
def keep2(ys): ys[0].clear()
def clear_values(d):
    for x in d.values(): x.clear()
def clearing(xs):
    xs.clear()
    return [1]
class Evil:
    def __add__(self, o): clear_kept()
    def __bool__(self): clear_kept(); return True
    def __getattr__(self, n): clear_kept()
    def run(self): clear_kept()
"""
SAFE = [  # what must be kept: (why, the body). Each is proved, with no assumption
    ("a number, over a call", "n = 3\n boom2()\n return 7 // n"),
    ("a list that nobody else has, over a call", "xs = [1, 2]\n boom2()\n return xs[0]"),
    ("a tuple that is given away", "xs = (1, 2)\n keep(xs)\n return xs[0]"),
    ("a text that is given away", "xs = 'ab'\n keep(xs)\n return xs[1]"),
    ("a list that is given away only later", "xs = [1, 2]\n n = xs[0]\n keep(xs)\n return 1 // 1"),
    ("a key of a map that nobody else has", "d = {'k': 1}\n boom2()\n return d['k']"),
    ("a list that grows in a loop", "xs = [1]\n for i in range(5): xs.append(i)\n return xs[0]"),
    ("a copy of what may be an iterator", "xs = list(map(str, G))\n for i in range(len(xs)): xs[i]"),
    ("an early return", "n = len('abc' * 2)\n if n == 0: return\n return 7 % n"),
    ("a loop over the range of a length", "xs = [0] * 5\n for i in range(len(xs)): xs[i] = 1 << i"),
    ("a loop by hand", "xs = [0] * 9\n i = 0\n while i < len(xs):\n  xs[i] = i\n  i += 2"),
    ("counting in step", "xs = [0] * 5\n ys = []\n for i in range(len(xs)):\n  ys.append(i)\n  ys[i]"),
    ("the other branch", "n = len('ab')\n xs = [0] * 3\n return xs[n - 1] if n else xs[-1]"),
    ("both sides of and", "xs = list('abc')\n i = len('xy')\n return i < len(xs) and xs[i]"),
    ("the last item under a test", "xs = list('abc')\n while xs:\n  xs[-1]\n  xs.pop()"),
    ("floor division of a middle", "xs = [0] * 9\n lo, hi = 0, len(xs)\n while lo < hi:\n  m = (lo + hi) // 2\n  if xs[m]: hi = m\n  else: lo = m + 1"),
    ("a remainder as an index", "xs = [0] * 8\n for i in range(100): xs[i % len(xs)]"),
    ("a mask as an index", "xs = [0] * 256\n for i in range(1000): xs[i & 255]"),
]


def planted(need):
    n = 0
    for what, body, args, excuse in CASES:
        ps = "" if not args else "p, q" if args.startswith("*") else "p"
        src = f"{HELP}{MORE}\ndef f({ps}):\n {body}\n"
        env = {}
        exec(compile(src, "<planted>", "exec"), env)
        import sys
        import types
        sys.modules["zero"] = type("Zero", (types.ModuleType,), {"__rfloordiv__": lambda s, o: o // 0})("zero")
        try:
            got = eval(f"f({args})", env)
            for _ in got if hasattr(got, "__next__") else ():
                env["clear_kept"]()                             # the caller runs between two items
            failed = False
        except (ZeroDivisionError, IndexError, KeyError):
            failed = True
        need(failed, what, "does not fail in CPython, so it shows nothing")
        rs, _ = plans(src, {"f"})["f"]
        last = max(rs, key=lambda k: k[1]) if "later turn" not in what and "lazy" not in what else min(rs, key=lambda k: k[1])
        r = rs[last]
        classes = {c for c, _ in r.assumptions}
        need(r.status != "proved" or excuse and excuse in classes, what, f"still proved: {r}")
        need(r.status != "moved" or excuse == "moved" or excuse and excuse in classes, what, f"moved: {r}")
        n += 1
    # what is easy must be called so, or it would make the numbers look better than they are
    rs, _ = plans("def f(m, n):\n xs = list(m)\n if xs: xs[0]; xs[0]\n 7 // n; 8 % n; 9 / 2\n", {"f"})["f"]
    flags = ["trivial" if x.trivial else "repeat" if x.repeat else x.status for _, x in sorted(rs.items(), key=lambda kv: kv[0][1])]
    need(flags == ["proved", "repeat", "moved", "repeat", "trivial"], "easy obligations are not told apart", flags)
    n += 1
    rs, _ = plans("def f(k):\n d = {}\n d['k'] = 1\n d[k] = 2\n return d['k'], d[k]\n", {"f"})["f"]
    got = [x.status for _, x in sorted(rs.items(), key=lambda kv: kv[0][1])]
    need(got == ["none", "none", "proved", "proved"], "a store into a map, and what it keeps", got)
    n += 1
    for what, body in SAFE:
        rs, _ = plans(f"{HELP}{MORE}\ndef f():\n {body}\n", {"f"})["f"]
        need(rs and all(r.status == "proved" for r in rs.values()), what, rs)
        need(not any(c in ("fixed", "alias", "declared") for r in rs.values() for c, _ in r.assumptions), what, rs)
        n += 1
    return n


# ---- random programs, run in CPython with every obligation watched
class Watched(ast.NodeTransformer):
    """The same program, where each operation with an obligation reports its failure with its place."""

    def key(self, kind, n):
        return ast.Constant((kind, (n.lineno, n.col_offset, n.end_lineno, n.end_col_offset)))

    def call(self, fn, *args):
        return ast.Call(ast.Name(fn, ast.Load()), list(args), [])

    def visit_BinOp(self, n):
        op = {ast.FloorDiv: "//", ast.Mod: "%", ast.Div: "/", ast.LShift: "<<", ast.RShift: ">>"}.get(type(n.op))
        kind = "shift" if op in ("<<", ">>") else "divisor"
        l, r = self.visit(n.left), self.visit(n.right)
        return self.call("_op", self.key(kind, n), ast.Constant(op), l, r) if op else ast.BinOp(l, n.op, r)

    def visit_Subscript(self, n):
        if isinstance(n.ctx, ast.Load) and not isinstance(n.slice, ast.Slice):
            return self.call("_get", self.key("index", n), self.visit(n.value), self.visit(n.slice))
        return self.generic_visit(n)

    def visit_Assign(self, n):
        t = n.targets[0]
        if isinstance(t, ast.Subscript) and not isinstance(t.slice, ast.Slice):
            return ast.Expr(self.call("_set", self.key("index", t), self.visit(n.value), self.visit(t.value), self.visit(t.slice)))
        return self.generic_visit(n)


HELPERS = """
GL = [1, 2, 3]
def two(): return [1, 2]
def pair(a): return (a, a)
def text(): return 'abc'
def held(): return GL
def made_kept():
    ys = [1, 2]
    keep(ys)
    return ys
def some_list(i):
    if i > 0: return [1, 2, 3]
    return []
def down(n):
    if n <= 0: return [1]
    return down(n - 1) + []
class KBase:
    size = (1, 2)
    def __init__(self):
        self.t = (1, 2)
        self.xs = [1, 2]
        self.d = {'k': 1}
        self.n = 3
    def h(self): return (1, 2)
    def wipe(self): self.xs = []
    def other(self): pass
"""


class Programs:
    """Functions on ints i.., lists xs.., and a map d, where calls in between change what they can reach. With
    project: also calls of the program's own functions, whose results the checker takes from their interfaces, and
    half of the time f is a method, whose receiver's attributes the class describes."""

    def __init__(self, r, project=False):
        self.r, self.project, self.method = r, project, project and r.random() < .5

    def make(self):
        r = self.r
        self.ints, self.lists, self.n = ["i1", "i2"], ["xs", "ys"], 0
        if not self.project:
            body = self.block(1, r.randint(3, 7), False)
            return f"def f(i1, i2, xs, ys, o):\n{body}\n"
        head = self.text = HELPERS
        if r.random() < .3:                       # an assignment in the class that changes what the attributes hold
            head = head.replace("    def other(self): pass", r.choice(["    def other(self): self.t = (0,)", "    def other(self): self.xs = ()", "    def other(self): self.t = []"]))
        if r.random() < .2:
            head += r.choice(["def spoil(b): b.t = ()\n", "def spoil(b): b.xs = 0\n", "two = some_list\n"])
        self.text = head
        if self.method:
            body = "\n".join("    " + x for x in self.block(1, r.randint(3, 7), False).split("\n"))
            return f"{head}\nclass K(KBase):\n    def f(self, i1, i2, xs, ys, o):\n{body}\n"
        body = self.block(1, r.randint(3, 7), False)
        return f"{head}\ndef f(i1, i2, xs, ys, o):\n{body}\n"

    def int(self, d=2):
        r = self.r
        k = r.randint(0, 11) if d else r.randint(0, 3)
        sub = lambda: self.int(d - 1)
        if k < 2:
            return str(r.randint(-3, 5))
        if k < 4:
            return r.choice(self.ints)
        if k < 6:
            return f"len({r.choice(self.lists)})"
        return [lambda: f"({sub()} + {sub()})", lambda: f"({sub()} - {sub()})", lambda: f"({sub()} // {r.choice(['2', '3', sub()])})",
                lambda: f"({sub()} % {r.choice(['4', f'len({r.choice(self.lists)})', sub()])})", lambda: f"min({sub()}, {sub()})",
                lambda: f"({sub()} & {r.choice([1, 3, 7])})"][k - 6]()

    def test(self, d=2):
        r, i = self.r, self.int(1)
        return r.choice([f"{i} {r.choice(['<', '<=', '==', '!=', '>', '>='])} {self.int(1)}", f"0 <= {i} < len({r.choice(self.lists)})",
                         r.choice(self.lists), f"not {r.choice(self.lists)}", r.choice(self.ints), f"{r.choice(self.ints)} in range({self.int(1)})"]
                        + ([f"({self.test(d - 1)} and {self.test(d - 1)})", f"({self.test(d - 1)} or {self.test(d - 1)})"] if d else []))

    def block(self, depth, n, loop):
        keep = list(self.ints), list(self.lists)
        out = "\n".join(self.stmt(depth, loop) for _ in range(n))
        self.ints, self.lists = keep
        return out

    def stmt(self, depth, loop):
        r, pad, xs = self.r, " " * depth, self.r.choice(self.lists)
        k = r.choice(["int", "int", "get", "get", "get", "set", "append", "pop", "new", "alias", "call", "slice", "attr", "divide", "shift", "keys", "guard"]
                     + ["result", "result", "mine"] * self.project
                     + ["if", "if", "for", "while", "each", "try", "nested", "comp"] * (depth < 4) + ["jump"] * loop)
        inner = lambda m=2: self.block(depth + 1, r.randint(1, m), loop)
        turn = lambda m=3: self.block(depth + 1, r.randint(1, m), True)
        if k == "int":
            v = r.choice(self.ints + ["j"])
            s = f"{pad}{v} = {self.int()}" if r.random() < .7 or v == "j" else f"{pad}{v} {r.choice(['+=', '-='])} {self.int(1)}"
            self.ints += [v] if v not in self.ints else []
            return s
        if k == "result":                         # a list or tuple from a function of the program
            v = r.choice(["xs", "ys", "zs"])
            self.lists += [v] if v not in self.lists else []
            between = r.choice(["", "", f"{pad}shrink_kept()\n", f"{pad}keep({v})\n", f"{pad}GL.clear()\n", f"{pad}o.touch()\n"])
            return f"{pad}{v} = {r.choice(['two()', 'some_list(i1)', 'pair(i2)', 'held()', 'made_kept()', 'down(i1)', 'text()'])}\n{between}{pad}{v}[{r.choice(['0', '1', '-1', '2'])}]"
        if k == "mine":
            me = "self" if self.method else "o2"
            pre = "" if self.method else f"{pad}o2 = KBase()\n"
            return pre + pad + r.choice([f"{me}.t[{r.choice(['0', '1', '-1', self.int(1)])}]", f"{me}.xs[{r.choice(['0', '1', self.int(1)])}]",
                                         f"if len({me}.xs) > 1: {me}.xs[1]", f"{me}.xs = []", f"{me}.xs.pop()", f"{me}.wipe()", f"{me}.other()",
                                         f"poke({me})", f"spoil({me})" if "spoil" in self.text else f"{me}.n = 0", f"7 // {me}.n", f"{me}.h()[1]",
                                         f"{me}.d['k']", f"del {me}.d['k']", f"{me}.d.clear()", f"{me}.size[1]"])
        if k == "get":
            return f"{pad}{xs}[{r.choice([self.int(), self.int(1), '0', '-1'])}]"
        if k == "set":
            return f"{pad}{xs}[{self.int(1)}] = {self.int(1)}"
        if k == "append":
            return f"{pad}{xs}.append({self.int(1)})"
        if k == "pop":
            return f"{pad}if {xs}: {xs}.pop()"
        if k in ("new", "alias", "slice"):
            v = r.choice(["xs", "ys", "zs"])
            s = {"new": r.choice([f"[0] * {self.int(1)}", "[1, 2, 3]", "[]", f"{xs} + [4]", f"list({xs})"]), "alias": xs,
                 "slice": f"{xs}[{r.choice(['', '1', '-2', self.int(1)])}:{r.choice(['', '3', '-1', self.int(1)])}]"}[k]
            self.lists += [v] if v not in self.lists else []
            return f"{pad}{v} = {s}"
        if k == "call":
            return pad + r.choice([f"shrink({xs})", "o.touch()", f"keep({xs})", "shrink_kept()", f"i1 = some({self.int(1)})"])
        if k == "attr":
            return pad + r.choice([f"o.n = {self.int(1)}", f"if o.n: {self.int(1)} // o.n", f"o.xs = {xs}", f"if len(o.xs) > 1: o.xs[1]", "7 % (o.n or 3)"])
        if k == "divide":
            return f"{pad}{self.int(1)} {r.choice(['//', '%', '/'])} {self.int(1)}"
        if k == "shift":
            return f"{pad}1 {r.choice(['<<', '>>'])} {self.int(1)}"
        if k == "guard":
            return f"{pad}if {self.test()}: return"
        if k == "keys":
            return f"{pad}d = {{1: 2}}\n" + pad + r.choice(["d[1]", "d[i1] = 3; d[i1]", f"if {self.int(1)} in d: d[1]", "del d[1]; d[1]"])
        if k == "jump":
            return f"{pad}if {self.test(1)}: {r.choice(['break', 'continue', 'return'])}"
        if k == "if":
            return f"{pad}if {self.test()}:\n{inner()}" + (f"\n{pad}else:\n{inner()}" if r.random() < .5 else "")
        self.n += 1
        v = f"k{self.n}"
        if k == "for":
            head = r.choice([f"range(len({xs}))", f"range({self.int(1)}, {self.int(1)})", f"range(len({xs}) - 1, -1, -1)", f"range(0, len({xs}), 2)"])
            self.ints.append(v)
            return f"{pad}for {v} in {head}:\n{turn()}\n{pad} if tick(): return"
        if k == "each":
            self.ints.append(v)
            return f"{pad}for {v}, e in enumerate({xs}):\n{turn()}\n{pad} if tick(): return"
        if k == "while":
            return f"{pad}while {self.test(1)}:\n{turn()}\n{pad} if tick(): return"
        if k == "try":
            return f"{pad}try:\n{inner(3)}\n{pad}except {r.choice(['KeyError', 'IndexError', 'Exception'])}:\n{inner()}" + (f"\n{pad}finally:\n{inner(1)}" if r.random() < .3 else "")
        if k == "comp":
            return f"{pad}[{xs}[{v}] for {v} in range({self.int(1)}) if {v} < len({xs})]"
        w = r.choice(self.ints)
        return f"{pad}def g{self.n}():\n{pad} {xs}.clear()\n{pad}keep(g{self.n})\n{pad}o.touch()"


def asked(precondition, given):
    """Does this call keep the precondition? It reads `P and ..`, or `if Q and ..: P and ..`."""
    precondition = re.sub(r"the length of ([\w.]+)", r"len(\1)", precondition)
    when, _, then = precondition.removeprefix("if ").partition(": ") if precondition.startswith("if ") else ("True", "", precondition)
    try:
        return not eval(when, {}, given) or eval(then, {}, given)
    except (ArithmeticError, TypeError, ValueError, LookupError):
        return False                              # a precondition that cannot be worked out for these arguments does not hold


def world(failed):
    """The functions that the random programs call, and the operations that report failures."""
    kept, left = [], [60]

    class Box:
        n, xs = 2, [1, 2]

        def touch(self):
            self.n, self.xs = 0, []
            for x in kept:
                x() if callable(x) else x.clear()

    def op(key, how, a, b):
        try:
            return {"//": lambda: a // b, "%": lambda: a % b, "/": lambda: a / b, "<<": lambda: a << b if b < 10_000 else 0, ">>": lambda: a >> b}[how]()
        except (ZeroDivisionError, ValueError):
            failed.add(key)
            raise

    def get(key, o, i):
        try:
            return o[i]
        except (IndexError, KeyError):
            failed.add(key)
            raise

    def put(key, v, o, i):
        try:
            o[i] = v
        except IndexError:
            failed.add(key)
            raise

    def tick():
        left[0] -= 1
        return left[0] < 0

    def shrink(xs):
        del xs[1:]
    def poke(x):                                  # outside the program: the project cannot see this
        x.t, x.xs = (), []
    return {"_op": op, "_get": get, "_set": put, "tick": tick, "shrink": shrink, "keep": kept.append, "some": lambda i: i - 1, "poke": poke,
            "shrink_kept": lambda: [x() if callable(x) else x.clear() for x in kept]}, Box


SEEN, SEEN_B = {}, {}


def project_plans(src, unit):
    from pyport.project import Modules, translate
    mods = Modules({"m": (ast.parse(src), src.split("\n"), False)})
    info, n = mods.node(unit)
    run = K.check(translate(mods, info, n, unit.partition(":")[2]), lang.PYTHON, mods.project.context(unit))
    p = P.Planner(run)
    return {key: p.plan(s) for key, s in run.sites.items()}, run


def programs(need, r, size, project=False):
    """No site that the checker would prove may fail in a run in which its assumptions hold. With project: the
    program has functions and a class of its own, whose interfaces and attributes the checker uses."""
    seen = SEEN if not project else SEEN_B
    seen.clear()
    seen.update({"sites": 0, "proved": 0, "moved": 0, "runs": 0, "failures": 0, "moved failures": 0, "excused": 0, "with a fact": 0, "not tried": 0})      # with a fact: proved, and not without the project
    for _ in range(size):
        prog = Programs(r, project)
        src = prog.make()
        if project:
            rs, run = project_plans(src, "m:K.f" if prog.method else "m:f")
            tree = ast.parse(src)
            node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "f")
            alone = K.check(loose.function(loose.Module(tree), node, "f"), lang.PYTHON)       # the same, as milestone A sees it
            pa = P.Planner(alone)
            seen["with a fact"] += sum(x.status == "proved" and (k not in alone.sites or pa.plan(alone.sites[k]).status != "proved") for k, x in rs.items())
        else:
            rs, run = plans(src)["f"]
        tried = not getattr(run, "too_large", False)      # over the checker's budget: no result, nothing claimed ("not tried")
        seen["not tried"] += not tried
        code = compile(ast.fix_missing_locations(Watched().visit(ast.parse(src))), "<random>", "exec")
        seen["sites"] += len(rs)
        seen["proved"] += sum(x.status == "proved" for x in rs.values())
        seen["moved"] += sum(x.status == "moved" for x in rs.values())
        for _ in range(12):
            failed = set()
            env, Box = world(failed)
            xs = [r.randint(-3, 5) for _ in range(r.choice([0, 1, 2, 3, 6]))]
            same = r.random() < .2
            args = [r.randint(-3, 6), r.randint(-3, 6), xs, xs if same else [1] * r.randint(0, 4), Box()]
            given = {"i1": args[0], "i2": args[1], "xs": list(xs), "ys": list(args[3]), "o": world(set())[1]()}      # as at the call
            try:
                exec(code, env)
                (env["K"]().f if project and prog.method else env["f"])(*args)
            except (ZeroDivisionError, IndexError, KeyError, ValueError, TypeError, AttributeError, OverflowError, MemoryError, UnboundLocalError, NameError):
                pass
            seen["runs"] += 1
            seen["failures"] += len(failed)
            for key in failed if tried else ():
                x = rs.get(key)
                need(x is not None, "a site without a result", key, src)
                if x.status == "moved":
                    seen["moved failures"] += 1
                    if not all(asked(p, given) for p in x.preconditions):
                        continue                              # the caller broke it
                elif x.status != "proved":
                    continue
                classes = {c for c, _ in x.assumptions}
                if classes & {"fixed", "alias"} or project and "closed" in classes:      # these arguments are lists, and may
                    seen["excused"] += 1                  # be one; poke() sets attributes where the project cannot see
                    continue
                need(False, x.status, "and it failed in CPython", key, x, args, "\n" + src)
    return seen["runs"]


# ---- the trusted lists, against CPython
def samples_of(kind, r):
    text = lambda: "".join(r.choice("ab ,x1\n") for _ in range(r.choice([0, 1, 2, 5])))
    return {"text": text, "bytes": lambda: text().encode(), "list": lambda: [r.randint(0, 3) for _ in range(r.choice([0, 1, 3]))],
            "tuple": lambda: tuple(r.randint(0, 3) for _ in range(r.choice([0, 1, 3]))), "int": lambda: r.randint(-5, 300),
            "map": lambda: {r.randint(0, 3): 1 for _ in range(r.choice([0, 1, 3]))}, "set": lambda: {r.randint(0, 3) for _ in range(3)},
            "float": lambda: r.random() * 9 - 4, "bool": lambda: r.random() < .5, "none": lambda: None}[kind]()


PY = {"text": str, "bytes": bytes, "list": list, "tuple": tuple, "map": dict, "set": (set, frozenset), "int": int, "bool": bool, "float": float, "none": type(None)}


def fits(sig, out, size):
    lim = lambda x: size if x == "self" else x
    if sig.result in PY and not isinstance(out, PY[sig.result]):
        return False
    low, high = map(lim, sig.value if sig.result == "int" else sig.length)
    n = out if sig.result == "int" else len(out) if hasattr(out, "__len__") and not isinstance(out, type) else None
    return n is None or (low is None or n >= low) and (high is None or n <= high)


def trusted(need, r, size):
    n, untried = 0, []
    kinds = ("text", "bytes", "list", "tuple", "int", "map", "set", "float", "bool", "none")
    for (kind, name), sig in lang.PYTHON.methods.items():
        worked, literal = 0, name.endswith(" by a literal")
        for _ in range(size):
            me = samples_of(kind, r)
            args = [samples_of(r.choice([kind, "int", *kinds]), r) for _ in range(r.choice([0, 1, 1, 2, 3]))]
            if literal:
                args = [samples_of(kind, r), *args[1:]]
                if not args[0]:
                    continue
            before = len(me)
            try:
                out = getattr(me, name.removesuffix(" by a literal"))(*args)
            except (TypeError, ValueError, KeyError, IndexError, LookupError, UnicodeError):
                continue
            worked += 1
            need(fits(sig, out, before), "a trusted method", kind, name, args, out)
            after, c = len(me), sig.change
            need(after == before if c is None else after == before + c[1] if c[0] == "by" else after == c[1] if c[0] == "to" else after >= before if c[0] == "more" else True,
                 "a trusted method's change", kind, name, before, after)
            need(not sig.key or args[0] in me, "a trusted method's key", kind, name, args, me)
        n += worked
        untried += [f"{kind}.{name}"] * (not worked)
    for name, sig in lang.FUNCTIONS.items():
        if not isinstance(sig, T.Sig):
            continue
        worked, fn = 0, __builtins__[name] if isinstance(__builtins__, dict) else getattr(__builtins__, name)
        for _ in range(size * 2):
            args = [samples_of(r.choice(kinds), r) for _ in range(r.choice([0, 1, 1, 2]))]
            if name in ("isinstance", "issubclass"):
                args = [samples_of(r.choice(kinds), r), int] if name == "isinstance" else [bool, int]
            try:
                out = fn(*args)
            except (TypeError, ValueError, ArithmeticError, LookupError):
                continue
            worked += 1
            need(fits(sig, out, len(args[0]) if args and hasattr(args[0], "__len__") else None), "a trusted function", name, args, out)
        n += worked
        untried += [name] * (not worked)
    need(not untried, "entries that no test reached", untried)
    for name, kinds in lang.ONLY.items():                       # a method that only these kinds have
        for k, t in PY.items():
            if hasattr(t if isinstance(t, type) else t[0], name.removesuffix(" by a literal")):
                need(k in kinds, "a method name suggests too few kinds", name, k)
        n += 1
    return n


# ---- the line between the shared part and the adapter
def border(need):
    n, home = 0, os.path.dirname(HERE)
    for name in sorted(os.listdir(os.path.join(home, "shared"))):
        if not name.endswith(".py"):
            continue
        with open(os.path.join(home, "shared", name), encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src)
        for x in ast.walk(tree):
            names = [a.name for a in x.names] if isinstance(x, ast.Import) else [x.module or ""] if isinstance(x, ast.ImportFrom) and not x.level else []
            need(not any(m.split(".")[0] in ("ast", "pyport", "tokenize", "builtins") for m in names), "the shared part imports an adapter", name, names)
            n += bool(names)
    # no porting tree can hold a node of the checking path, wherever it is put
    bad = T.Unknown((), "a call")
    for make in (lambda: C.Return(bad), lambda: C.Bin("add", C.Int(1), bad), lambda: C.Return(C.Neg(bad)), lambda: C.Call("f", (C.Int(1), bad)),
                 lambda: C.Func("f", (), "int", (T.Return(T.Const(1)),)), lambda: C.Module((T.Function("f", (), (), False, frozenset(), {}),)),
                 lambda: C.If(C.Bool(True), ((C.Pass(), bad),), ())):
        try:
            make()
        except TypeError as x:
            need("no node of the porting core" in str(x), "another error", x)
        else:
            need(False, "a porting tree holds a node of the checking path")
        n += 1
    for what, value in (("ints", "wrap64"), ("ints", "trap64"), ("index", "from_middle"), ("text_mod", "unknown"), ("division", "round"), ("errors", {})):
        import dataclasses
        try:
            dataclasses.replace(lang.PYTHON, **{what: value}).check()
        except T.Unsupported:
            n += 1
        else:
            need(False, "a rule that is not implemented is taken", what, value)
    tree = T.Function("f", (("a", "int", "plain"),), (T.Return(T.Op("truncdiv", T.Name("a", "local"), T.Const(2))),), False, frozenset(), {})
    try:
        K.check(tree, lang.PYTHON)
    except T.Unsupported:
        return n + 1
    need(False, "a truncating division is taken for another one")


def arithmetic(need, r, size):
    """The helper never says that formulas clash when small numbers satisfy them."""
    import itertools
    a, b, c = linear.atom("z", 1), linear.atom("z", 2), linear.atom("n", 3)
    L, yes = linear.Lin, 0

    def term():
        t = L(r.randint(-4, 4))
        for x in (a, b, c):
            if r.random() < .6:
                t += x * r.choice([1, -1, 2, -1, 1, 3])
        k = r.random()
        if k < .2:
            t += linear.make("quot", r.choice([a, b, a + b, c]), L(r.choice([2, 3, -2])))
        elif k < .35:
            t += linear.make("rem", r.choice([a, b, a + b]), L(r.choice([2, 5, -3])))
        elif k < .45:
            t += linear.make("rem", a, r.choice([b, c + 1]))
        elif k < .55:
            t += linear.make("and", a, L(r.choice([1, 7, 6])))
        return t
    box = [dict(zip((("z", 1), ("z", 2), ("n", 3)), v)) for v in itertools.product(range(-5, 6), range(-5, 6), range(6))]
    for _ in range(size):
        fs = [(r.choice(["le", "le", "eq", "ne"]), term()) for _ in range(r.randint(2, 5))]
        if linear.clash(fs):
            yes += 1
            need(not any(all(P.holds(f, e) for f in fs) for e in box), "the helper sees a clash where there is none", fs)
    need(yes > size // 10, "too few clashes to mean anything", yes)
    return size


# ---- through AnTT: nothing is proved unless the kernel admits it
END = """
def mid(xs: list, lo: int, hi: int):
    if 0 <= lo < hi <= len(xs): return xs[(lo + hi) // 2]
def wrap(xs: list, i: int):
    if xs: return xs[i % len(xs)]
def mask(t: bytes, x: int):
    if len(t) == 256: return t[x & 255]
def scan(xs: list):
    ys = []
    for i in range(len(xs)):
        ys.append(i)
        ys[i]
def key(d: dict, k: str):
    if k in d: return d[k]
def away(n: int): return 7 // n
def bad(xs: list[int], i: int) -> int:
    return xs[i]
def negative(n: int) -> int:
    return 1 << n if n < 5 else n // (n - 7)
def lost(xs: list, g):
    g(xs)
    return xs[0]
"""
WANT = {"mid": {"proved"}, "wrap": {"proved"}, "mask": {"proved"}, "scan": {"proved"}, "key": {"proved"}, "away": {"moved"},
        "bad": {"refuted"}, "negative": {"refuted"}, "lost": {"unknown"}}


def antt(low=()):
    home = os.path.dirname(HERE)
    folder = os.path.join(home, "scratch", f"tests-{os.getpid()}")                     # two runs may go at once
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    return P.Antt(folder, home, low=low)


def end_to_end(need, low):
    """Skipped, and said so, where there is no AnTT."""
    a = antt(low)
    if not os.path.exists(a.antt):
        end_to_end.seen = "SKIPPED: no AnTT"
        return 0
    tree, n, lines = ast.parse(END), 0, END.split("\n")
    m = loose.Module(tree)
    for f in tree.body:
        rs, _, planner, yes = loose.results(m, f, f.name, lines, a, "Test")
        got = {r.status for r in rs.values()}
        need(got == WANT[f.name], f.name, got, "not", WANT[f.name], rs)
        for r in rs.values():
            need(r.status not in ("proved", "moved") or r.theorems and r.attempts and r.attempts[-1][2] and r.attempts[-1][0] != "search", "a result without AnTT's yes", r)
        n += len(rs)
    # false statements that the planner's own form could have: every one must be refused
    z, k = linear.atom("z", 1), linear.atom("n", 2)
    false = [([], [("ne", z)]), ([("le", -k)], [("le", -k + 1)]), ([("le", z - k)], [("le", -z - k), ("le", z - k + 1)]),
             ([("ne", k)], [("le", linear.make("rem", z, k) - k + 2)]), ([], [("le", linear.make("quot", z, linear.Lin(2)) - z)]),
             ([], [("le", linear.make("and", z, linear.Lin(7)) - 6)]), ([], [("ne", linear.Lin(0))])]
    texts = dict(P.theorem(h, g) for h, g in false)
    need(not a.accepted("Test", texts), "AnTT's yes to a false statement is reported", a.times)
    need(len(a.times) == len(false), "a statement is missing from the report")
    end_to_end.seen = f"{n} obligations, {len(false)} false statements refused"
    return n + len(false)


end_to_end.seen = ""


# ---- equal code, equal theorems, in every process: else no stored result could ever be found again
SAME = """
import glob, json, sys
from pyport import lock as K
for p in sorted(glob.glob("samples/*.py")):
    f = K.File(open(p, "rb").read())
    for n in f.units:
        print(p, n, json.dumps([{k: v for k, v in o.items() if k != "attempts"} for o in K.decide(f, n, None)], sort_keys=True))
"""


def same_everywhere(need, low):
    import subprocess
    import sys
    home, outs = os.path.dirname(HERE), []
    for seed in ("1", "2"):                                       # one after the other: a run beside may use the second slot
        outs.append(subprocess.run([*low, sys.executable, "-B", "-c", SAME], cwd=home, capture_output=True,
                                   env={**os.environ, "PYTHONHASHSEED": seed}).stdout.decode().splitlines())
    a, b = outs
    need(a and a == b, "the obligations depend on the order of a set", next((x, y) for x, y in zip(a, b) if x != y) if a != b else "")
    return len(a)

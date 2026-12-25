"""Milestone B: facts across functions and modules. Call results, receivers and attributes, map keys, gateways, the
lock file across files, and the hashes of trees. Every planted case is run in CPython first: it must fail there."""
import ast
import json
import sys
import types
from pyport import lang, lock, loose
from pyport.project import Modules, translate
from shared import check as K, hashing, prove as P

# The facts are taken from these helpers. f is safe without the change in the middle, and fails with it.
HELP = """
kept, G = [], [1, 2, 3]
def keep(x): kept.append(x)
def clear_kept():
    for x in kept: x.clear()
def shrink_G(): G.clear()
def two(): return [1, 2]
def pair(a): return (a, a)
def text(): return 'abc'
def held(): return G
def made_kept():
    ys = [1]
    kept.append(ys)
    return ys
def some(i):
    if i: return [1, 2, 3]
    return []
def down(n):
    if n <= 0: return []
    return down(n - 1)
class Box:
    size = (1, 2)
    def __init__(self):
        self.t = (1, 2)
        self.xs = [1, 2]
        self.d = {'k': 1}
        self.n = 3
    def h(self): return (1, 2)
    def wipe(self): self.xs = []
"""
CASES = [  # (what, extra module text, the body of f, its arguments, an assumption class that excuses a proof)
    ("a result that others hold", "", "xs = held()\n shrink_G()\n return xs[0]", "", ""),
    ("a result that the callee keeps", "", "xs = made_kept()\n clear_kept()\n return xs[0]", "", ""),
    ("a result that is given away later", "", "xs = two()\n keep(xs)\n clear_kept()\n return xs[1]", "", ""),
    ("a result whose length differs between returns", "", "return some(0)[0]", "", ""),
    ("a recursive call", "", "return down(3)[0]", "", ""),
    ("a function bound again", "two = lambda: []\n", "return two()[1]", "", ""),
    ("a function rebound by global", "def swap():\n    global two\n    two = lambda: []\n", "swap()\n return two()[1]", "", ""),
    ("a decorated function", "def deco(g): return lambda: []\n@deco\ndef three(): return [1, 2, 3]\n", "return three()[2]", "", ""),
    ("a function patched by another module", "", "import other\n other.patch()\n return two()[1]", "", ""),
    ("an attribute set from outside", "def spoil(b): b.t = ()\n", "spoil(p)\n return p.t[1]", "Box()", ""),
    ("an attribute set from outside, then read in a method", "def spoil(b): b.t = ()\nclass Two(Box):\n    def m(self):\n        spoil(self)\n        return self.t[1]\n", "return Two().m()", "", ""),
    ("an attribute set in a subclass", "class Sub(Box):\n    def __init__(self): self.t = ()\n    def m(self): return self.t[1]\n", "return Sub().m()", "", ""),
    ("an attribute that a method changes", "class Sub(Box):\n    def m(self):\n        if len(self.xs) < 2: return\n        self.wipe()\n        return self.xs[1]\n", "return Sub().m()", "", ""),
    ("an attribute deleted, so the class's own is read", "class Sub(Box):\n    t = ()\n    def m(self):\n        self.t = (1, 2)\n        del self.t\n        return self.t[1]\n", "return Sub().m()", "", ""),
    ("a method that a subclass replaces", "class Sub(Box):\n    def m(self): return self.h()[1]\nclass Low(Sub):\n    def h(self): return ()\n", "return Low().m()", "", ""),
    ("a method that a mixin of a subclass replaces", "class Mix:\n    def h(self): return ()\nclass Sub(Box):\n    def m(self): return self.h()[1]\nclass Low(Mix, Sub): pass\n", "return Low().m()", "", ""),
    ("a property in a subclass", "class Sub(Box):\n    def m(self): return self.t[1]\nclass Low(Sub):\n    @property\n    def t(self): return ()\n    @t.setter\n    def t(self, v): pass\n", "return Low().m()", "", ""),
    ("an attribute through __getattr__", "class Sub(Box):\n    def __init__(self): pass\n    def __getattr__(self, n): return ()\n    def m(self): return self.t[1]\n", "return Sub().m()", "", ""),
    ("a receiver that is not an instance", "class Sub(Box):\n    def m(self): return self.t[1]\nclass Fake:\n    t = ()\n", "return Sub.m(Fake())", "", "self"),
    ("an attribute set where the project cannot see", "class Sub(Box):\n    def m(self):\n        hidden(self)\n        return self.t[1]\n", "return Sub().m()", "", "closed"),
    ("an attribute set by a base that the project does not show", "from hide import hidden as spoil\nSpoiler = type('Spoiler', (), {'spoil': spoil})\nclass Sub(Box, Spoiler):\n    def m(self):\n        self.spoil()\n        return self.t[1]\n", "return Sub().m()", "", ""),
    ("a result that the callee stored in a module-level name", "def stash():\n    global GS\n    xs = [1, 2]\n    GS = xs\n    return xs\n",
     "ys = stash()\n GS.clear()\n return ys[1]", "", ""),
    ("a list stored in a module-level name", "", "global GS\n xs = [1, 2]\n GS = xs\n GS.clear()\n return xs[1]", "", ""),
    ("a method bound again in its class", "class Sub(Box):\n    def h(self): return (1, 2)\n    h = lambda self: ()\n    def m(self): return self.h()[1]\n", "return Sub().m()", "", ""),
    ("a key of an unknown map, deleted", "", "p['k'] = 1\n del p['k']\n return p['k']", "{}", ""),
    ("a key of an unknown map, cleared by a call", "def wipe_map(m): m.clear()\n", "p['k'] = 1\n wipe_map(p)\n return p['k']", "{}", ""),
    ("a key of a map that is given away", "", "d = {'k': 1}\n keep(d)\n clear_kept()\n return d['k']", "", ""),
    ("a key that setdefault set, then popped", "", "d = {}\n d.setdefault('k', 1)\n d.pop('k')\n return d['k']", "", ""),
    ("a key of dict() that is deleted", "", "d = dict(k=1)\n del d['k']\n return d['k']", "", ""),
]
OTHER = "import m\ndef patch(): m.two = lambda: []\n"
HIDDEN = "def hidden(b): setattr(b, 't' + '', ())\n"
SAFE = [  # (why, extra text, the body), each proved; the classes of assumption that are allowed
    ("a fresh list from a call", "", "xs = two()\n return xs[1]", set()),
    ("a fresh tuple from a call", "", "t = pair(1)\n return t[1]", set()),
    ("a text from a call", "", "return text()[2]", set()),
    ("a fresh list over an unknown call", "", "xs = two()\n clear_kept()\n return xs[1]", set()),
    ("an attribute that only the class sets", "class Sub(Box):\n    def m(self): return self.t[1]\n", "return Sub().m()", {"self", "closed"}),
    ("a class-level tuple", "class Sub(Box):\n    def m(self): return self.size[1]\n", "return Sub().m()", {"self", "closed"}),
    ("a method's result", "class Sub(Box):\n    def m(self): return self.h()[1]\n", "return Sub().m()", {"self", "closed"}),
    ("a key stored in an unknown map", "", "p['k'] = 1\n return p['k']", {"guess", "operators"}),      # the store itself stays unknown
    ("a key of dict()", "", "d = dict(k=1)\n return d['k']", set()),
    ("a key after setdefault", "", "d = {}\n d.setdefault('k', 1)\n return d['k']", set()),
    ("a key after a spread", "", "d = {**G2, 'k': 1}\n return d['k']", set()),
]


def project(sources):
    return Modules({m: (ast.parse(src), src.split("\n"), False) for m, src in sources.items()})


def plans(sources, unit):
    """{(kind, place): Result} of one unit, by the helper's opinion, with the project's facts."""
    mods = project(sources)
    info, n = mods.node(unit)
    f = translate(mods, info, n, unit.partition(":")[2])
    run = K.check(f, lang.PYTHON, mods.project.context(unit))
    p = P.Planner(run)
    return {key: p.plan(s) for key, s in run.sites.items()}


def run_in_cpython(sources, call):
    """Run `call` in module m of these sources, as real modules. True if it failed with an obligation's error."""
    old = {k: sys.modules.get(k) for k in sources}
    try:
        for name in sources:
            sys.modules[name] = types.ModuleType(name)
        for name, src in sorted(sources.items(), key=lambda kv: kv[0] == "m"):      # m imports the others
            exec(compile(src, f"<{name}>", "exec"), sys.modules[name].__dict__)
        try:
            eval(call, sys.modules["m"].__dict__)
        except (ZeroDivisionError, IndexError, KeyError, ValueError):
            return True
        return False
    finally:
        for k, v in old.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def facts(need):
    n = 0
    for what, extra, body, args, excuse in CASES:
        ps = "p" if args else ""
        src = f"{HELP}G2 = {{}}\n{extra}\ndef f({ps}):\n {body}\n"
        sources = {"m": src, "other": OTHER, "hide": HIDDEN}
        src = src.replace("\ndef f(", "\nfrom hide import hidden\ndef f(", 1)
        sources["m"] = src
        need(run_in_cpython(sources, f"f({args})"), what, "does not fail in CPython, so it shows nothing")
        rs = plans(sources, "m:f")
        unit = "m:f"
        for line in extra.split("\n"):                 # the method that the case is about, if there is one
            if line.strip().startswith("def m("):
                cls = [x for x in extra.split("\n") if x.startswith("class ")]
                owner = next(c for c in reversed(cls) if extra.index(c) < extra.index(line))
                unit = f"m:{owner.split()[1].split('(')[0].rstrip(':')}.m"
        if unit != "m:f":
            rs = plans(sources, unit)
        need(rs, what, "no obligation")
        last = max(rs, key=lambda k: k[1])
        r = rs[last]
        classes = {c for c, _ in r.assumptions}
        need(r.status != "proved" or excuse and excuse in classes, what, f"still proved: {r}")
        need(r.status != "moved", what, f"moved: {r}")
        n += 1
    for what, extra, body, allowed in SAFE:
        src = f"{HELP}G2 = {{}}\n{extra}\ndef f(p={{}}):\n {body}\n"
        need(not run_in_cpython({"m": src}, "f({})"), what, "fails in CPython")
        unit = f"m:Sub.m" if "class Sub" in extra else "m:f"
        rs = plans({"m": src}, unit)
        need(rs, what, "no obligation")
        r = rs[max(rs, key=lambda k: k[1])]                 # the read that the case is about
        need(r.status == "proved", what, r)
        got = {c for c, _ in r.assumptions}
        need(got <= allowed, what, "rests on", got - allowed)
        n += 1
    return n


# ---- gateways and the lock file across files
LOW = """import os

def size():
    return (1, 2)

def other():
    return 3

LIMIT = 3

def defaults(a=len("ab")):
    return a
"""
HIGH = """
from low import size, LIMIT
import low

def first():
    return size()[1]

def second():
    return low.other() // 1

def third():
    return 1
"""
GATES = [  # (what, the edit of low.py, does low's gateway change, what in high.py must be proved again)
    ("nothing", lambda s: s, False, ""),
    ("a body, with the same result", lambda s: s.replace("return (1, 2)", "x = 1\n    return (x, 2)"), False, ""),
    ("a result of another length", lambda s: s.replace("return (1, 2)", "return (1,)"), True, "first"),
    ("a result of another kind", lambda s: s.replace("return 3", "return 'a'"), True, "second"),
    ("a function that nobody uses outside", lambda s: s + "\ndef unused():\n    return 1\n", False, ""),
    ("a name bound again", lambda s: s + "\nsize = other\n", True, "first"),
    ("a name rebound by global", lambda s: s + "\ndef swap():\n    global size\n    size = other\n", True, "first"),
    ("a star import", lambda s: "from os import *\n" + s, True, "first second"),
    ("globals()", lambda s: s + "\nglobals()['size'] = other\n", True, "first second"),
    ("a name opened by a store from inside a function", lambda s: s + "\ndef patch():\n    import low\n    low.other = size\n", True, "second"),
    ("an imported constant opened the same way, the only change", lambda s: s + "\ndef patch():\n    import low\n    low.LIMIT = 4\n", True, ""),
    ("top-level code that does more than define names", lambda s: s + "\nprint('imported')\n", True, ""),
    ("an imported constant", lambda s: s.replace("LIMIT = 3", "LIMIT = 4"), True, ""),
    ("the body of a function whose defaults run on import", lambda s: s.replace("    return a\n", "    return a + 0\n"), False, ""),
    ("a default value, which runs on import", lambda s: s.replace('len("ab")', 'print("ab")'), True, ""),
    ("a decorator on a method, which runs on import", lambda s: s + "\nclass C:\n    def m(self):\n        return 1\n", False, ""),
    ("the same, decorated", lambda s: s + "\nclass C:\n    @staticmethod\n    def m():\n        return 1\n", True, ""),
] + ([("an import made lazy", lambda s: s.replace("import os", "lazy import os"), True, "")] if sys.version_info >= (3, 15) else [])


def gateways(need):
    n = 0
    old = lock.make({"low.py": LOW.encode(), "high.py": HIGH.encode()})
    need(old["files"]["high.py"]["first"]["uses"] and "low:size" in old["files"]["high.py"]["first"]["uses"], "a use across files is not kept", old["files"]["high.py"])
    need(not lock.compare(json.loads(json.dumps(old)), old) or all(r[2] == "unchanged" for r in lock.compare(json.loads(json.dumps(old)), old)), "a lock differs from itself")
    rs = plans({"low": LOW, "high": HIGH}, "high:first")
    need(rs and all(r.status == "proved" and {c for c, _ in r.assumptions} == {"library"} for r in rs.values()), "a result across files, which rests on the library alone", rs)
    strict = Modules({m: (ast.parse(src), src.split("\n"), False) for m, src in {"low": LOW, "high": HIGH}.items()}, strict=True)
    info, node = strict.node("high:first")
    run = K.check(translate(strict, info, node, "first"), lang.PYTHON, strict.project.context("high:first"))
    need(all(P.Planner(run).plan(x).status != "proved" for x in run.sites.values()), "strict mode takes a library that is not verified")
    for what, f, changes, again in GATES:
        new = {"low.py": f(LOW).encode(), "high.py": HIGH.encode()}
        now = lock.make(new)
        same = old["modules"]["low.py"]["gateway"] == now["modules"]["low.py"]["gateway"]
        need(same != changes, what, "gateway", "unchanged" if same else "changed", old["modules"]["low.py"], now["modules"]["low.py"])
        rows = lock.compare(json.loads(json.dumps(old)), now)
        got = {x for p, x, t, _ in rows if p == "high.py" and t == "prove"}
        need(got == set(again.split()), what, "proved again in high.py:", got, rows)
        n += 1
    return n


# ---- hashes of trees
def hashes(need):
    n = 0
    tr = lambda src: loose.function(loose.Module(ast.parse(src)), ast.parse(src).body[0], "f")
    a = tr("def f(a, b):\n    c = a - b\n    return c\n")
    renamed = tr("def f(x, y):\n    z = x - y\n    return z\n")
    swapped = tr("def f(a, b):\n    c = b - a\n    return c\n")
    other_global = tr("def f(a, b):\n    c = a - B\n    return c\n")
    need(hashing.shape(a) == hashing.shape(renamed), "a pure rename changes the shape")
    need(hashing.exact(a) != hashing.exact(renamed), "a rename keeps the exact hash")
    need(hashing.shape(a) != hashing.shape(swapped), "a - b and b - a have one shape")
    need(hashing.shape(a) != hashing.shape(other_global), "a global is taken for a local")
    st = hashing.Store()
    st.add(a.body)
    st.add(renamed.body)
    st.add(a.body)
    need(len(st.kept) < st.seen, "equal subtrees are not stored once", len(st.kept), st.seen)
    ctx = lambda used: hashing.reuse_key(a, used, lang.PYTHON)
    need(ctx({"m:g": "1"}) != ctx({"m:g": "2"}), "a reuse key without the callees' interfaces")
    need(hashing.reuse_key(a, {}, lang.PYTHON) == hashing.reuse_key(renamed, {}, lang.PYTHON), "a rename changes the reuse key")
    return n + 7

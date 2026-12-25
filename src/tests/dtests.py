"""Milestone D: what a function asks of its callers. Requirements that are moved to the callers, declared types at the
calls and at the returns, and when a declared type counts as checked (the border, shared/project.py, DESIGN.md section 11.6).

Every planted case is run in CPython first: it must fail there. The checker must then not say that it is safe: the
site in the callee is not proved, and if it is moved, some call that the project shows is not proved to meet it; a
declaration that a run breaks is never `checked`."""
import ast
import sys
import types
import ctests
from pyport import declared as D, lang, lock
from pyport.project import Modules, translate
from shared import assume, project as B, check as K, prove as P

ERRORS = (ZeroDivisionError, IndexError, KeyError, ValueError, TypeError)
OWN = ("index", "divisor", "shift")


class Whole:
    """Every unit of a small project, by the helper's opinion (prove.Planner), and the ledger over all of them."""

    def __init__(self, sources, typed=True):
        said = (lambda ms: D.Declared(ms, texts=ctests.STUBS)) if typed else None
        self.sources = sources
        self.mods = Modules({m: (ast.parse(src), src.split("\n"), False) for m, src in sources.items()}, declared=said)
        self.ledger, self.plans, self.runs = B.Ledger(self.mods.project), {}, {}
        for m, info in sorted(self.mods.infos.items()):
            for q, n in info.defs.items():
                if n is None:
                    continue
                unit = f"{m}:{q}"
                run = K.check(translate(self.mods, info, n, q), lang.PYTHON, self.mods.project.context(unit), {"templates": True})
                p = P.Planner(run)
                self.plans[unit], self.runs[unit] = {key: p.plan(s) for key, s in run.sites.items()}, run
                self.ledger.add(unit, self.plans[unit])
        self.ledger.settle(self.plans)

    def of(self, unit, *kinds):
        """The results of a unit of these kinds, in the order of the text."""
        return [r for (k, at), r in sorted(self.plans[unit].items(), key=lambda x: (x[0][1][:4], str(x[0][1][4:]), x[0][0])) if k in kinds]

    def requires(self, unit):
        return self.mods.project.requirements(unit) or {}

    def met(self, unit, r):
        """Is every requirement of the moved result r of `unit` proved at every call, with no call unseen?"""
        return bool(r.requires) and all(self.ledger.met(self.ledger.count(unit, "requirement", q.key())) for q in r.requires)

    def safe(self, unit, r):
        """Does the checker say that the site cannot fail, as far as the project goes?"""
        return r.status == "proved" or r.status == "moved" and self.met(unit, r)

    def classes(self, r):
        return {c for c, _ in r.assumptions}


def fails(sources, call, errors=ERRORS):
    """Run `call` in module m of these sources, as real modules. True if it failed with one of the errors."""
    old = {k: sys.modules.get(k) for k in sources}
    try:
        for name in sources:
            sys.modules[name] = types.ModuleType(name)
        for name, src in sorted(sources.items(), key=lambda kv: (kv[0] != "hide", kv[0] != "m")):      # the others import m
            exec(compile(src, f"<{name}>", "exec"), sys.modules[name].__dict__)
        try:
            eval(call, sys.modules["m"].__dict__)
        except errors:
            return True
        return False
    finally:
        for k, v in old.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


HELP = """
from typing import Optional, TypedDict
from hide import hidden
def at(xs, i): return xs[i]
def need_a(d): return d['a']
def look(d: dict, k: str): return d[k]
def div(a: int, b: int) -> int: return a // b
def first(t: tuple[int, int]) -> int: return t[0]
def opt(a) -> tuple[int, int] | None: return (a, a) if a > 0 else None
def tup(a: int) -> tuple[int, int]: return (a, a)
"""
HIDE = "def hidden(x): x.clear()\n"
ok_first = "def ok1(): return first((1, 2))\n"

# (what, extra text of m, other modules, the call that fails, unit -> the reads of it that must not count as safe,
#  units whose results must not rest on a `checked` declaration)
PLANTED = [
    ("the callee removes the key before it reads it", "def take(d, k):\n    d.pop(k, None)\n    return d[k]\ndef f(): return take({'a': 1}, 'a')\n", {}, "f()", ["m:take"], []),
    ("the callee clears the map before it reads it", "def take(d):\n    d.clear()\n    return d['a']\ndef f(): return take({'a': 1})\n", {}, "f()", ["m:take"], []),
    ("the callee deletes the key under another name", "def take(d):\n    e = d\n    del e['a']\n    return d['a']\ndef f(): return take({'a': 1})\n", {}, "f()", ["m:take"], []),
    ("the callee gives the map to unknown code first", "def take(d):\n    hidden(d)\n    return d['a']\ndef f(): return take({'a': 1})\n", {}, "f()", ["m:take"], []),
    ("the callee clears another parameter, which is the same map", "def take(d, e):\n    e.clear()\n    return d['a']\ndef f():\n    x = {'a': 1}\n    return take(x, x)\n", {}, "f()", ["m:take"], []),
    ("the callee binds the key's name again", "def take(d: dict, k: str):\n    k = k + 'b'\n    return d[k]\ndef f(): return take({'a': 1}, 'a')\n", {}, "f()", ["m:take"], []),
    ("the callee loses the key in a loop", "def take(d, n):\n    for i in range(n):\n        d['a']\n        d.clear()\n    return 0\ndef f(): return take({'a': 1}, 2)\n", {}, "f()", ["m:take"], []),
    ("the callee shortens the list before it reads it", "def take(xs: list, i: int):\n    xs.pop()\n    return xs[i]\ndef f(): return take([1], 0)\n", {}, "f()", ["m:take"], []),
    ("the callee changes the index before it reads it", "def take(xs: list, i: int):\n    i += 1\n    return xs[i]\ndef f(): return take([1], 0)\n", {}, "f()", ["m:take"], []),
    ("the caller gives the map to unknown code before the call", "def f():\n    e = {'a': 1}\n    hidden(e)\n    return need_a(e)\n", {}, "f()", ["m:need_a"], []),
    ("the caller pops the key before the call", "def f():\n    e = {'a': 1}\n    e.pop('a')\n    return need_a(e)\n", {}, "f()", ["m:need_a"], []),
    ("the caller's test of the key is of another map", "def f(k):\n    e, g = {}, {'a': 1}\n    if k in g:\n        return look(e, k)\n", {}, "f('a')", ["m:look"], []),
    ("a module-level map that is given to the callee, and cleared elsewhere", "GD = {'a': 1}\ndef wipe(): GD.clear()\ndef f():\n    wipe()\n    return need_a(GD)\n", {}, "f()", ["m:need_a"], []),
    ("the caller stores another key", "def f():\n    e = {}\n    e['b'] = 1\n    return need_a(e)\n", {}, "f()", ["m:need_a"], []),
    ("a call between the store and the call may delete the key", "kept = []\ndef wipe():\n    for x in kept: x.clear()\ndef f():\n    e = {}\n    kept.append(e)\n    e['a'] = 1\n    wipe()\n    return need_a(e)\n", {}, "f()", ["m:need_a"], []),
    ("a requirement that a caller moves on, and its caller breaks", "def mid(d): return need_a(d)\ndef f(): return mid({'b': 1})\n", {}, "f()", ["m:need_a", "m:mid"], []),
    ("a caller that removes the key and then moves the requirement on", "def mid(d):\n    d.pop('a', None)\n    return need_a(d)\ndef f(): return mid({'a': 1})\n", {}, "f()", ["m:need_a", "m:mid"], []),
    ("an index that the caller gets wrong", "def f(): return at([1, 2, 3], 3)\n", {}, "f()", ["m:at"], []),
    ("a divisor that the caller gets wrong", "def f(): return div(1, 0)\n", {}, "f()", ["m:div"], []),
    ("a requirement on one path only", "def pick(xs, i, how):\n    if how:\n        return xs[i]\n    return 0\ndef f(): return pick([], 0, 1)\n", {}, "f()", ["m:pick"], []),
    ("arguments by keyword, in another order", "def sub(a, b): return [1, 2, 3][a - b]\ndef f(): return sub(b=2, a=5)\n", {}, "f()", ["m:sub"], []),
    ("a default that breaks the requirement", "def part(a, b=0): return a // b\ndef f(): return part(1)\n", {}, "f()", ["m:part"], []),
    ("a default that is computed", "def cut(i, xs=(1,) * 1): return xs[i]\ndef f(): return cut(1)\n", {}, "f()", ["m:cut"], []),
    ("arguments behind a star", "def f(t): return at(*t)\n", {}, "f(([1], 3))", ["m:at"], []),
    ("a call from another module", "", {"u": "import m\ndef g(): return m.need_a({})\n"}, "__import__('u').g()", ["m:need_a"], []),
    ("a call from another module, after a good one here", "def ok(): return need_a({'a': 1})\n", {"u": "from m import need_a\ndef g(): return need_a({})\n"}, "__import__('u').g()", ["m:need_a"], []),
    ("a pair that calls each other", "def a(xs, i): return b(xs, i)\ndef b(xs, i):\n    if i == 99: return a(xs, i)\n    return xs[i]\ndef f(): return a([1], 3)\n", {}, "f()", ["m:b", "m:a"], []),
    ("a function that calls itself with a smaller index", "def g(xs, i):\n    if i > 0: return g(xs, i - 3)\n    return xs[i]\ndef f(): return g([1], 4)\n", {}, "f()", ["m:g"], []),
    ("a pair that hands the index round", "def a(xs, i):\n    if i > 7: return xs[i]\n    return b(xs, i + 1)\ndef b(xs, i): return a(xs, i + 1)\ndef f(): return b([1, 2, 3], 0)\n", {}, "f()", ["m:a", "m:b"], []),
    # declared types
    ("an Optional result given where its value is declared", "def f(): return first(opt(0))\n", {}, "f()", [], ["m:first"]),
    ("an Optional parameter given where its value is declared", "def f(v: Optional[tuple[int, int]]): return first(v)\n", {}, "f(None)", [], ["m:first"]),
    ("none given where a value is declared", ok_first + "def f(): return first(None)\n", {}, "f()", [], ["m:first"]),
    ("an argument of unknown type", ok_first + "def f(v): return first(v)\n", {}, "f(())", [], ["m:first"]),
    ("a tuple of another length", ok_first + "def f(): return first(())\n", {}, "f()", [], ["m:first"]),
    ("another kind", "def f(): return div('a', 1)\n", {}, "f()", [], ["m:div|a: int"]),
    ("the function passed as a value, and called there", ok_first + "def apply(g, v): return g(v)\ndef f(): return apply(first, ())\n", {}, "f()", [], ["m:first"]),
    ("the function stored under another name", ok_first + "def f():\n    g = first\n    return g(())\n", {}, "f()", [], ["m:first"]),
    ("the function reached through globals()", ok_first + "def f(): return globals()['first'](())\n", {}, "f()", [], ["m:first"]),
    ("the function reached by its name as a text", ok_first + "import sys\ndef f(): return getattr(sys.modules['m'], 'first')(())\n", {}, "f()", [], ["m:first"]),
    ("the function called by top-level code of another module", ok_first, {"u": "import m\ntry:\n    m.first(())\nexcept IndexError:\n    bad = True\n"}, "1 // (0 if __import__('u').bad else 1)", [], ["m:first"]),
    ("the function called from another module", ok_first, {"u": "import m\ndef g(): return m.first(())\n"}, "__import__('u').g()", [], ["m:first"]),
    ("a method called on a receiver that is not known", "class C:\n    def m(self, t: tuple[int, int]): return t[0]\n    def ok(self): return self.m((1, 2))\ndef f(o): return o.m(())\n", {}, "f(C())", [], ["m:C.m"]),
    ("a method that a subclass's caller reaches", "class C:\n    def m(self, t: tuple[int, int]): return t[0]\n    def ok(self): return self.m((1, 2))\nclass E(C):\n    def bad(self): return self.m(())\n", {}, "E().bad()", [], ["m:C.m"]),
    ("a function with no caller in the project", "", {}, "first(())", [], ["m:first"]),
    ("a result that falls off the end", "def size(n: int) -> int:\n    if n > 0:\n        return n\ndef f(): return [1, 2][size(0) * 0]\n", {}, "f()", [], ["m:f"]),
    ("a result of another length than declared", "def two(a: int) -> tuple[int, int]:\n    if a: return (a, a)\n    return (a,)\ndef f(): return two(0)[1]\n", {}, "f()", [], ["m:f"]),
    ("an Optional returned where its value is declared", "def sure(a: int) -> tuple[int, int]: return opt(a)\ndef f(): return sure(0)[1]\n", {}, "f()", [], ["m:f"]),
    ("a result whose type is not known", "def sure(v) -> tuple[int, int]: return v\ndef f(): return sure(())[1]\n", {}, "f()", [], ["m:f"]),
    ("a declared result behind a name that is bound again", "def real(a: int) -> tuple[int, int]: return (a, a)\ndef fake(a): return ()\nreal = fake\ndef f(): return real(0)[1]\n", {}, "f()", [], ["m:f"]),
    ("a list whose items are declared, changed after the call's check", "kept = []\ndef spoil():\n    for x in kept: x[0] = ()\ndef head(ts: list[tuple[int, int]]) -> int:\n    spoil()\n    return ts[0][1]\ndef f():\n    ts: list[tuple[int, int]] = [(1, 2)]\n    kept.append(ts)\n    return head(ts)\n", {}, "f()", [], ["m:head"]),
    ("a local annotation that reads like the parameter's", ok_first + "def odd(t: tuple[int, int], c: bool) -> int:\n    if c:\n        t: tuple[int, int] = [()][0]\n    return t[0]\ndef g(): return odd((1, 2), True)\n", {}, "g()", [], ["m:odd"]),
]

# (what, extra text, unit, kinds of the sites meant, the status of each, assumption classes allowed)
SAFE = [
    ("a key of a literal map", "def f(): return need_a({'a': 1})\n", "m:f", ("requires",), ["proved"], set()),
    ("a key that was tested", "def f(e: dict, k: str):\n    if k in e:\n        return look(e, k)\n", "m:f", ("requires",), ["proved"], {"declared"}),
    ("a key that was stored", "def f():\n    e = {}\n    e['a'] = 1\n    return need_a(e)\n", "m:f", ("requires",), ["proved"], set()),
    ("a key that was stored, with a call that cannot reach the map in between", "def f():\n    e = {}\n    e['a'] = 1\n    hidden([])\n    return need_a(e)\n", "m:f", ("requires",), ["proved"], set()),
    ("a key that a typed map always has", "class TD(TypedDict):\n    a: int\ndef f(d: TD): return need_a(d)\n", "m:f", ("requires",), ["proved"], {"declared"}),
    ("an index within a literal list", "def f(): return at([1, 2, 3], 2)\n", "m:f", ("requires",), ["proved"], set()),
    ("an index that was tested", "def f(xs: list, i: int):\n    if 0 <= i < len(xs):\n        return at(xs, i)\n", "m:f", ("requires",), ["proved"], {"declared"}),
    ("a divisor that is a constant", "def f(): return div(4, 2)\n", "m:f", ("requires", "type"), ["proved"] * 3, set()),
    ("arguments by keyword", "def sub(a, b): return [1, 2, 3][a - b]\ndef f(): return sub(b=2, a=3)\n", "m:f", ("requires",), ["proved"], set()),
    ("a default that meets the requirement", "def part(a, b=2): return a // b\ndef f(): return part(1)\n", "m:f", ("requires",), ["proved"], set()),
    ("a requirement that is moved on", "def mid(d): return need_a(d)\ndef f(): return mid({'a': 1})\n", "m:mid", ("requires",), ["moved"], {"guess"}),
    ("a requirement that was moved on, met at the top", "def mid(d): return need_a(d)\ndef f(): return mid({'a': 1})\n", "m:f", ("requires",), ["proved"], set()),
    ("an index that is moved on", "def mid(ys, j): return at(ys, j + 1)\ndef f(): return mid([1, 2, 3], 1)\n", "m:f", ("requires",), ["proved"], set()),
    ("a tuple where one of its shape is declared", "def f(): return first((1, 2))\n", "m:f", ("type",), ["proved"], set()),
    ("a declared result where it is declared", "def f(): return first(tup(1))\n", "m:f", ("type",), ["proved", "proved"], {"checked", "closed"}),
    ("none where the declaration allows it", "def size(v: Optional[int]) -> int:\n    if v is None:\n        return 0\n    return v\ndef f(): return size(None) + size(3)\n", "m:f", ("type",), ["proved", "proved"], set()),
    ("an Optional after its test", "def f(a: int):\n    r = opt(a)\n    if r is not None:\n        return first(r)\n", "m:f", ("type",), ["proved"], {"declared"}),
    ("the returns of a declared result", "def size(v: Optional[int]) -> int:\n    if v is None:\n        return 0\n    return v\n", "m:size", ("type",), ["proved", "proved"], {"declared"}),
    ("a requirement of a function that calls itself, met from outside", "def g(xs, i):\n    if i > 0: return g(xs, i - 3)\n    return xs[i]\ndef f(): return g([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], 0)\n", "m:f", ("requires",), ["proved"] * 4, set()),
]


def boundary(need):
    n = 0
    for what, extra, others, call, units, unchecked in PLANTED:
        sources = {"m": HELP + extra, "hide": HIDE, **others}
        need(fails(sources, call), what, "does not fail in CPython, so it shows nothing")
        w = Whole(sources)
        for unit in units:
            chain = w.of(unit, *OWN, "requires")
            need(chain, what, "no obligation in", unit)
            last = chain[-1]                       # the read that the case is about
            need(not w.safe(unit, last), what, f"counts as safe in {unit}:", (last.status, last.preconditions))
        for unit in unchecked:                     # unit, or unit|the declaration that is meant
            unit, _, which = unit.partition("|")
            rs = [r for r in w.plans[unit].values() if any(c == "checked" and which in t for c, t in r.assumptions)]
            need(not rs, what, f"a result of {unit} rests on a declaration as checked:", rs[:1])
        n += 1
    for what, extra, unit, kinds, statuses, allowed in SAFE:
        sources = {"m": HELP + extra, "hide": HIDE}
        w = Whole(sources)
        rs = w.of(unit, *kinds)
        need([r.status for r in rs] == statuses, what, [(r.status, r.reason) for r in rs])
        got = set().union(*(w.classes(r) for r in rs))
        need(got <= allowed, what, "rests on", got - allowed)
        n += 1
    return n + moved(need) + grades(need) + hashes(need)


def moved(need):
    """What is moved, and to whom: the interface states it, every call that the project shows is charged, and a
    function that nothing in the project calls is told apart."""
    n = 0
    w = Whole({"hide": HIDE, "m": HELP + "def f(): return need_a({'a': 1})\ndef g(e): return need_a(e)\ndef top(xs): return at(xs, 0)\n", "u": "import m\ndef h(): return m.need_a({'a': 2})\n"})
    r = w.of("m:need_a", "index")[0]
    need(r.status == "moved" and list(r.preconditions) == ["'a' in d"] and [q.text for q in w.requires("m:need_a").values()] == ["'a' in d"], "a key that is read from a parameter is not moved", r)
    c = w.ledger.count("m:need_a", "requirement", r.requires[0].key())
    need((c["calls"], c["proved"], c["moved"], c["open"]) == (3, 2, 1, False), "the calls that are charged", c)
    need(not w.met("m:need_a", r), "met, though one caller only moves it on")
    q = w.of("m:g", "requires")[0]
    need(q.status == "moved" and w.ledger.count("m:g", "requirement", q.requires[0].key())["calls"] == 0, "a function without callers", q)
    need([x.status for x in w.of("m:top", "requires")] == ["moved"] and w.requires("m:top"), "an index at 0 that is moved on", w.of("m:top", "requires"))
    n += 5
    # a chain that is longer than the bound: the requirement stops, and the site there is unknown
    text = "def h0(xs, i): return xs[i]\n" + "".join(f"def h{k}(xs, i): return h{k - 1}(xs, i)\n" for k in range(1, B.CHAIN + 3)) + f"def f(): return h{B.CHAIN + 2}([1], 0)\n"
    w = Whole({"m": text})
    got = [(k, [r.status for r in w.of(f"m:h{k}", "requires")]) for k in range(1, B.CHAIN + 3)]
    need(got == [(k, ["moved"] if k <= B.CHAIN else ["unknown"] if k == B.CHAIN + 1 else []) for k in range(1, B.CHAIN + 3)], "the bound of a chain", got)
    need("moved through" in w.of(f"m:h{B.CHAIN + 1}", "requires")[0].reason and not w.of("m:f", "requires"), "the reason at the end of a chain")
    n += 2
    # a moved result that the interface does not state is not moved: the callers would never hear of it
    w = Whole({"m": "def a(xs: list, i: int): return b(xs, i)\ndef b(xs: list, i: int):\n    if i == 99: return a(xs, i)\n    return xs[i]\ndef f(): return a([1, 2], 1)\n"})
    for unit in ("m:a", "m:b"):
        for r in w.of(unit, *OWN, "requires"):
            need(r.status != "moved" or {q.key() for q in r.requires} <= set(w.requires(unit)), "moved, and not in the interface", unit, r)
    need([r.status for r in w.of("m:f", "requires")] == ["proved"], "a cycle's requirement, met from outside", w.of("m:f", "requires"))
    need(w.of("m:a", "requires")[0].status == "moved" and all(r.status in ("proved", "moved") for r in w.of("m:b", "requires")), "inside the cycle", w.of("m:a", "requires"), w.of("m:b", "requires"))
    n += 3
    return n


def grades(need):
    """checked: only where every call that the project shows was proved, and it shows them all."""
    n = 0
    w = Whole({"hide": HIDE, "m": HELP + "def f(): return first((1, 2))\ndef g(): return first(tup(3))\ndef h(): return tup(1)[1]\n"})
    r = w.of("m:first", "index")[0]
    need(r.status == "proved" and w.classes(r) == {"checked", "closed"}, "a parameter's type that every call meets", r)
    need(assume.grade(r.assumptions) == "declared" and assume.standing(r.assumptions) == "checked", "its grade", r)
    need(any("each of the 2 calls" in t for _, t in r.assumptions), "what it says", r.assumptions)
    r = w.of("m:g", "type")[0]
    need(r.status == "proved" and assume.standing(r.assumptions) == "checked" and any("returns of m:tup" in t for _, t in r.assumptions), "a result's type that every return meets", r)
    r = w.of("m:h", "index")[0]
    need(r.status == "proved" and not r.assumptions, "a result that the interface knows needs no declaration", r)
    need(assume.grade([("checked", "")]) == "declared" and assume.standing([("checked", ""), ("declared", "")]) == "declared" and assume.standing([("checked", ""), ("guess", "")]) == "guessed"
         and assume.standing(()) == "none" and assume.standing([("closed", "")]) == "declared", "the grades")
    n += 6
    # one call that is not proved: the declaration stays a claim, for every result of the callee
    w = Whole({"hide": HIDE, "m": HELP + "def f(): return first((1, 2))\ndef g(v): return first(v)\n"})
    r = w.of("m:first", "index")[0]
    need(r.status == "proved" and w.classes(r) == {"declared"}, "a parameter's type that one call does not meet", r)
    need([x.status for x in w.of("m:g", "type")] == ["unknown"] and "not known" in w.of("m:g", "type")[0].reason, "an argument of unknown type", w.of("m:g", "type"))
    w = Whole({"hide": HIDE, "m": HELP + "def f(): return first(opt(1))\n"})
    r = w.of("m:f", "type")[0]
    need(r.status == "unknown" and "may be none" in r.reason and r.reason.startswith("a mismatch"), "the reason for an Optional", r)
    n += 3
    # without declarations nothing of this is said, and without a project nothing is charged
    w = Whole({"hide": HIDE, "m": HELP + "def f(): return first((1, 2))\n"}, typed=False)
    need(not w.of("m:f", "type") and not w.of("m:first", "type"), "type obligations without declarations", w.plans)
    return n + 1


def hashes(need):
    """The hash that a caller's key holds of a callee covers what the callee asks: a changed requirement or a changed
    declared type makes the caller's results stale, though the callee's result is the same."""
    n = 0
    low = "def get(xs, i):\n    return xs[i]\n"
    high = "from low import get\n\ndef f():\n    return get([1, 2, 3], 1)\n\ndef g():\n    return 1\n"
    old = lock.make({"low.py": low.encode(), "high.py": high.encode()})
    for what, change, units in (("the same", lambda s: s, ""), ("a body with the same requirement", lambda s: s.replace("return xs[i]", "j = i\n    return xs[j]"), ""),
                                ("another requirement", lambda s: s.replace("xs[i]", "xs[i + 1]"), "f"), ("no requirement", lambda s: s.replace("xs[i]", "0"), "f")):
        now = lock.make({"low.py": change(low).encode(), "high.py": high.encode()})
        got = " ".join(sorted(n_ for f_, n_, state, _ in lock.compare(old, now) if f_ == "high.py" and state not in ("unchanged", "below")))
        need(got == units, "the caller's key after", what, "in the callee:", got or "nothing", "changes, not", units or "nothing")
        n += 1
    faces = {}
    for what, text in (("two", "def typed(a: tuple[int, int]):\n    return 0\n"), ("one", "def typed(a: tuple[int]):\n    return 0\n"), ("two again", "def typed(a: tuple[int, int]):\n    return 0 + 0\n")):
        w = Whole({"m": text + "def f(): return typed((1, 2))\n"})
        faces[what] = w.mods.project.contract("m:typed"), w.runs["m:f"].context.used.get("m:typed"), w.mods.project.interface("m:typed").digest()
    need(faces["two"][0] != faces["one"][0] and faces["two"][0] == faces["two again"][0], "the contract and a declared type", faces)
    need(all(x[0] == x[1] for x in faces.values()) and len({x[2] for x in faces.values()}) == 1, "what the caller's check holds of the callee", faces)
    return n + 2

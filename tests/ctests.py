"""Milestone C: declared types (annotations and stubs), maps that nothing changes, proofs on demand (loop templates,
borrowed proofs, suggestions), and the budgets. Every planted case is run in CPython first: a case that must not be
proved has to fail there, and a case that is proved must not.

A stub or an annotation is a claim. So there are three kinds of case: the claim is true and the result is proved,
listing the claim; the claim is WRONG ON PURPOSE, the program fails in CPython, and the result is still proved, but
lists the claim that was wrong (that is all a claim can give); and what must never be proved, whatever is declared.
"""
import ast
import copy
import sys
import types
import faults
import looser
from pyport import declared as D, lang, loose
from pyport.project import Modules, translate
from shared import assume, borrow, boundary as B, check as K, demand, formulas, prove as P

LIB = """
def unknown(): pass
def pair(): return (1, 2)
def short(): return ()
def maybe(x): return (1, 2) if x else None
def get(x): return (1, 2) if isinstance(x, int) else ()
def old(): return ()
def many(): return ()
def span(): return (1, 2)
class Rec:
    size = (1, 2)
    def __init__(self):
        self.t = ()
    def two(self): return (1, 2)
    def none(self): return ()
N = 0
"""
STUB = """
import sys
from typing import NamedTuple, Optional, overload
def pair() -> tuple[int, int]: ...
def short() -> tuple[int, int]: ...
def maybe(x: int) -> Optional[tuple[int, int]]: ...
@overload
def get(x: int) -> tuple[int, int]: ...
@overload
def get(x: str) -> tuple[()]: ...
if sys.version_info >= (3, 99):
    def old() -> tuple[int, int]: ...
else:
    def old() -> tuple[()]: ...
def many() -> tuple[int, ...]: ...
class Span(NamedTuple):
    lo: int
    hi: int
def span() -> Span: ...
class Rec:
    size: tuple[int, int]
    t: tuple[int, int]
    def two(self) -> tuple[int, int]: ...
    def none(self) -> tuple[int, int]: ...
N: int
"""
BUILTINS = "".join(f"class {n}: ...\n" for n in ("object", "int", "float", "str", "bytes", "list", "tuple", "dict", "set", "frozenset")) + "class bool(int): ...\n"
STUBS = {"lib": STUB, "builtins": BUILTINS}          # the tests read no file of typeshed
HEAD = "import lib\nfrom dataclasses import dataclass\nfrom typing import Optional\n"
POINT = "@dataclass\nclass P:\n    xy: tuple[int, int]\n"
G = "def g(x) -> tuple[int, int]: return x\n"
TRUE = [  # (what, more module text, f's parameters, its body, the arguments, the class of assumption that the result lists)
    ("a stub's result", "", "", "return lib.pair()[1]", "", "stub"),
    ("a stub's named tuple", "", "", "return lib.span()[1]", "", "stub"),
    ("an annotated parameter", "", "t: tuple[int, int]", "return t[1]", "(1, 2)", "declared"),
    ("the items of an annotated list", "", "ts: list[tuple[int, int]]", "for t in ts:\n  t[1]", "[(1, 2)]", "declared"),
    ("an optional result, after a test", "", "", "r = lib.maybe(1)\n if r is not None:\n  return r[1]", "", "stub"),
    ("an optional result, after a truth test", "", "", "r = lib.maybe(1)\n if r:\n  return r[1]", "", "stub"),
    ("an overload chosen by a literal", "", "", "return lib.get(1)[1]", "", "stub"),
    ("an attribute of a stub's class", "", "r: lib.Rec", "return r.size[1]", "lib.Rec()", "stub"),
    ("a method of a stub's class", "", "r: lib.Rec", "return r.two()[1]", "lib.Rec()", "stub"),
    ("a field of a dataclass", POINT, "p: P", "return p.xy[1]", "P((1, 2))", "declared"),
    ("a declared result of the project's own function", G, "", "return g((1, 2))[1]", "", "declared"),
    ("a declaration behind a flag that is true", "FAST = True\nif FAST:\n    T = tuple[int, int]\nelse:\n    T = tuple[()]\ndef make(): return eval('(1, 2)')\n", "", "q: T = make()\n return q[1]", "", "declared"),
    ("a typed map's key", "from typing import TypedDict\nclass TD(TypedDict):\n    k: int\n", "d: TD", "lib.unknown()\n return d['k']", "{'k': 1}", "declared"),
    ("a key that every member of a union of typed maps has", "from typing import Required, TypedDict, Union\nclass A(TypedDict, total=False):\n    k: Required[int]\n    a: int\nclass B(A):\n    b: int\nclass C(TypedDict):\n    k: str\nU = Union[B, C]\n", "d: U", "return d['k']", "{'k': 1}", "declared"),
    ("an annotated local", "def make(): return eval('(1, 2)')\n", "", "q: tuple[int, int] = make()\n return q[1]", "", "declared"),
]
WRONG = [  # the claim is wrong on purpose: it fails in CPython, and the result is proved, resting on the claim
    ("a stub that is wrong", "", "", "return lib.short()[1]", "", "stub"),
    ("an annotation that the caller breaks", "", "t: tuple[int, int]", "return t[1]", "()", "declared"),
    ("a stub's attribute that is wrong", "", "r: lib.Rec", "return r.t[1]", "lib.Rec()", "stub"),
    ("a stub's method that is wrong", "", "r: lib.Rec", "return r.none()[1]", "lib.Rec()", "stub"),
    ("a declared result that is wrong", G, "", "return g(())[1]", "", "declared"),
    ("a typed map that the caller gives without its key", "from typing import TypedDict\nclass TD(TypedDict):\n    k: int\n", "d: TD", "return d['k']", "{}", "declared"),
    ("a dataclass field that is wrong", POINT, "p: P", "return p.xy[1]", "P(())", "declared"),
]
EXCUSED = [  # it fails in CPython; if it is proved at all, then only resting on the claim
    ("a library that is patched", "", "", "lib.pair = lambda: ()\n return lib.pair()[1]", "", "stub"),
]
NEVER = [  # it fails in CPython, and no declaration may prove it
    ("an optional result that is not tested", "", "", "return lib.maybe(0)[1]", ""),
    ("an optional result, used where the test failed", "", "", "r = lib.maybe(0)\n if r is not None:\n  return 0\n return r[1]", ""),
    ("an optional result, tested before it changed", "", "", "r = lib.maybe(1)\n if r is not None:\n  r = lib.maybe(0)\n  return r[1]", ""),
    ("an overload for another argument", "", "", "return lib.get('a')[0]", ""),
    ("an overload for an unknown argument", "", "p", "return lib.get(p)[0]", "'a'"),
    ("a version of the library that is not this one", "", "", "return lib.old()[0]", ""),
    ("a tuple of any length", "", "", "return lib.many()[0]", ""),
    ("an annotated parameter that is assigned", "", "t: tuple[int, int]", "t = ()\n return t[1]", "(1, 2)"),
    ("a library's name that a parameter hides", "class Fake:\n    def pair(self): return ()\n", "lib", "return lib.pair()[1]", "Fake()"),
    ("a library's function that the module binds again", "from lib import pair\npair = lambda: ()\n", "", "return pair()[1]", ""),
    ("a declared function that is bound again", "def g() -> tuple[int, int]: return (1, 2)\ng = lambda: ()\n", "", "return g()[1]", ""),
    ("a declared function behind a decorator", "def deco(h): return lambda: ()\n@deco\ndef g() -> tuple[int, int]: return (1, 2)\n", "", "return g()[1]", ""),
    ("an attribute of a stub's class that is assigned here", "", "r: lib.Rec", "r.size = ()\n return r.size[1]", "lib.Rec()"),
    ("a generator that is declared by its item", "def g() -> tuple[int, int]:\n    yield 1\n", "", "return g()[1]", ""),
    ("a key that a typed map need not have", "from typing import NotRequired, TypedDict\nclass TD(TypedDict):\n    k: NotRequired[int]\n", "d: TD", "return d['k']", "{}"),
    ("a key of a typed map that is not total", "from typing import TypedDict\nclass TD(TypedDict, total=False):\n    k: int\n", "d: TD", "return d['k']", "{}"),
    ("a key that one member of a union lacks", "from typing import TypedDict, Union\nclass A(TypedDict):\n    k: int\nclass B(TypedDict):\n    j: int\nU = Union[A, B]\n", "d: U", "return d['k']", "{'j': 1}"),
    ("a key of a typed map that is deleted here", "from typing import TypedDict\nclass TD(TypedDict):\n    k: int\n", "d: TD", "del d['k']\n lib.unknown()\n return d['k']", "{'k': 1}"),
    ("a key of a typed map that is popped here", "from typing import TypedDict\nclass TD(TypedDict):\n    k: int\n", "d: TD", "d.pop('k')\n lib.unknown()\n return d['k']", "{'k': 1}"),
    ("a key of a typed map that is deleted on one path", "from typing import TypedDict\nclass TD(TypedDict):\n    k: int\n", "d: TD", "if len(d) < 3:\n  del d['k']\n lib.unknown()\n return d['k']", "{'k': 1}"),
    ("a key of a typed map that is deleted in a loop", "from typing import TypedDict\nclass TD(TypedDict):\n    k: int\n", "d: TD", "for i in range(2):\n  lib.unknown()\n  d['k']\n  d.clear()\n return 0", "{'k': 1}"),
    ("a key of a typed map that is cleared under another name", "from typing import TypedDict\nclass TD(TypedDict):\n    k: int\n", "d: TD", "e = d\n e.clear()\n lib.unknown()\n return d['k']", "{'k': 1}"),
    ("an annotated local that is assigned again", "", "", "q: tuple[int, int] = (1, 2)\n q = ()\n return q[1]", ""),
    ("a declaration behind a flag that is false", "FAST = False\nif FAST:\n    T = tuple[int, int]\nelse:\n    T = tuple[()]\ndef make(): return eval('()')\n", "", "q: T = make()\n return q[0]", ""),
    ("a declaration behind a flag that is set twice", "FAST = True\nFAST = False\nif FAST:\n    T = tuple[int, int]\nelse:\n    T = tuple[()]\ndef make(): return eval('()')\n", "", "q: T = make()\n return q[0]", ""),
    ("a declaration behind a flag that a function sets", "FAST = True\ndef slow():\n    global FAST\n    FAST = False\nslow()\nif FAST:\n    T = tuple[int, int]\nelse:\n    T = tuple[()]\ndef make(): return eval('()')\n", "", "q: T = make()\n return q[0]", ""),
    ("a class of the module with a declared attribute that an instance replaces", POINT, "p: P", "p.xy = ()\n return p.xy[1]", "P((1, 2))"),
]
ERRORS = (ZeroDivisionError, IndexError, KeyError, ValueError, TypeError)


def project(sources, stubs=None, use=("annotations", "stubs")):
    said = (lambda ms: D.Declared(ms, texts=stubs, use=use)) if stubs is not None else None      # None: as milestone B
    return Modules({m: (ast.parse(src), src.split("\n"), False) for m, src in sources.items()}, declared=said)


def plans(sources, unit, stubs=None, extra=None, use=("annotations", "stubs")):
    """{(kind, place): Result} of one unit by the helper's opinion, and the run."""
    mods = project(sources, stubs, use)
    info, n = mods.node(unit)
    run = K.check(translate(mods, info, n, unit.partition(":")[2]), lang.PYTHON, mods.project.context(unit), extra)
    p = P.Planner(run)
    return {key: p.plan(s) for key, s in run.sites.items()}, run


def fails(sources, call, errors=ERRORS):
    """Run `call` in module m of these sources, as real modules. True if it failed with one of the errors."""
    old = {k: sys.modules.get(k) for k in sources}
    try:
        for name in sources:
            sys.modules[name] = types.ModuleType(name)
        for name, src in sorted(sources.items(), key=lambda kv: kv[0] == "m"):      # m imports the others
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


def last(rs):
    return rs[max(rs, key=lambda k: (k[0] == "index", k[1]))]      # the read that the case is about


def broken(r, params, args):
    """Does the call f(args) break a precondition of the moved result r? Then the failure is the caller's."""
    names = [p.split(":")[0].split("=")[0].strip() for p in params.split(",") if p.strip()]
    try:
        given = eval(f"(lambda {', '.join(names)}: locals())({args})", {})
    except Exception:
        return False
    return not all(looser.asked(p, given) for p in r.preconditions)


def declared(need):
    n = 0
    for mode, cases in (("true", TRUE), ("wrong", WRONG), ("excused", EXCUSED), ("never", NEVER)):
        for what, more, params, body, args, *cls in cases:
            src = f"{HEAD}{more}def f({params}):\n {body}\n"
            failed = fails({"m": src, "lib": LIB}, f"f({args})")
            need(failed == (mode != "true"), what, "fails in CPython" if failed else "does not fail in CPython, so it shows nothing")
            rs, _ = plans({"m": src}, "m:f", STUBS)
            need(rs, what, "no obligation")
            r = last(rs)
            classes = {c for c, _ in r.assumptions}
            if mode in ("true", "wrong"):
                need(r.status == "proved", what, r)
                need(cls[0] in classes, what, "is proved, and does not list the claim that it rests on:", classes)
                need(assume.grade(r.assumptions) != "none", what, "a result that rests on a claim has the grade none")
                bare, _ = plans({"m": src}, "m:f", STUBS, use=())
                need(last(bare).status != "proved" or "guess" in {c for c, _ in last(bare).assumptions}, what, "is proved the same with the declarations switched off")
            elif mode == "excused":
                need(r.status != "proved" or cls[0] in classes, what, f"proved without the claim: {r}")
            else:                                  # moved (milestone D): only a condition that this very call breaks
                need(r.status != "proved" and (r.status != "moved" or broken(r, params, args)), what, f"still {r.status}: {r}")
            n += 1
    # a key that a declaration names rests on the declaration alone, also after operators on values of unknown type
    src = f"{HEAD}from typing import TypedDict\nclass TD(TypedDict):\n    k: int\ndef f(d: TD, p):\n p.x + p.y\n lib.unknown()\n return d['k']\n"
    r = last(plans({"m": src}, "m:f", STUBS)[0])
    need(r.status == "proved" and {c for c, _ in r.assumptions} == {"declared"}, "a typed map's key rests on more than its declaration", r)
    # the grades: a class that nobody listed is never taken for a declaration
    need(assume.grade(()) == "none" and assume.grade([("stub", "")]) == "declared" and assume.grade([("stub", ""), ("guess", "")]) == "guessed", "the grades")
    need(assume.grade([("something new", "")]) == "guessed" and assume.grade([("suggested", "")]) == "guessed", "an unknown class is a declaration")
    need(assume.written([("stub", ""), ("declared", "")]) and not assume.written([("stub", ""), ("self", "")]) and not assume.written(()), "written")
    # the guards on the library's version
    for text, want in (("sys.version_info >= (3, 15)", True), ("sys.version_info >= (3, 16)", False), ("sys.version_info < (3, 15)", False),
                       ("sys.version_info >= (3,)", True), ("sys.platform == 'win32'", None), ("sys.version_info >= (3, 99) or sys.platform == 'x'", None),
                       ("sys.version_info >= (3, 99) and sys.platform == 'x'", False), ("not sys.version_info >= (3, 99)", True)):
        need(D.guard(ast.parse(text, mode="eval").body) is want, "the guard", text, "is not", want)
        n += 1
    return n + 3


# ---- module-level maps that nothing changes
MAPS = "from hide import unknown\nD = {'a': (1, 2), 'b': 3}\nE = {1: 'x', 2: 'y'}\nD2 = {'a': [1, 2]}\n"
HIDE = {"hide": "def unknown(): pass\n"}
OTHERS = {"other": "import m\ndef wipe(): m.D.clear()\n", "other2": "def wipe():\n    from m import D\n    D.clear()\n"}
KEPT = [  # (what, more module text, the body): proved, resting on `closed` and `name` only
    ("a literal key", "", "return D['a']"),
    ("a key after unknown code", "", "unknown()\n return D['a']"),
    ("an int key", "", "unknown()\n return E[2]"),
    ("a map that another function reads", "def g(k): return D['b'], D.get(k), k in D, len(D), sorted(D), [v for v in D.values()]\n", "g('a')\n return D['a']"),
]
CHANGED = [  # (what, more module text, the body): it fails in CPython, and is not proved
    ("a key that is not there", "", "return D['zz']"),
    ("a key deleted in another function", "def wipe(): del D['a']\n", ""),
    ("a map that is cleared", "def wipe(): D.clear()\n", ""),
    ("a key that is popped", "def wipe(): D.pop('a')\n", ""),
    ("a map given to a function", "def drop(d): d.clear()\ndef wipe(): drop(D)\n", ""),
    ("a map under another name", "F = D\ndef wipe(): F.clear()\n", ""),
    ("a name bound again by global", "def wipe():\n    global D\n    D = {}\n", ""),
    ("a name bound twice", "D = {}\n", "return D['a']"),
    ("a map changed from another module", "import other\nwipe = other.wipe\n", ""),
    ("a map imported by another module", "import other2\nwipe = other2.wipe\n", ""),
    ("a map reached through globals()", "def wipe(): globals()['D'].clear()\n", ""),
    ("a map changed in a comprehension", "def wipe(): [D.pop(k) for k in list(D)]\n", ""),
    ("a map as a default argument", "def wipe(d=D): d.clear()\n", ""),
    ("a map changed in a lambda", "wipe = lambda: D.clear()\n", ""),
    ("a map changed by a method", "class W:\n    def go(self): D.clear()\ndef wipe(): W().go()\n", ""),
    ("a map kept in a container", "BOX = [D]\ndef wipe(): BOX[0].clear()\n", ""),
    ("a map that a function returns", "def give(): return D\ndef wipe(): give().clear()\n", ""),
    ("a map changed by exec", "def wipe(): exec('D.clear()')\n", ""),
    ("a map changed by eval", "def wipe(): eval('D.clear()')\n", ""),
    ("a map changed by |=", "def wipe():\n    global D\n    D |= {}\n    D.clear()\n", ""),
    ("a map changed after setdefault", "def wipe(): D.setdefault('q', 1); D.pop('a')\n", ""),
    ("a name that an import binds", "import os as D\n", "return D['a']"),
    ("a name that a loop binds", "for D in [{}]: pass\n", "return D['a']"),
    ("a name that a match binds", "match 1:\n    case D: pass\n", "return D['a']"),
    ("a value of the map that is changed", "def wipe(): D2['a'].clear()\n", "wipe()\n return D2['a'][0]"),
]
REACHED = [  # it fails in CPython; the text of the project does not show how the map is reached: only `closed` covers it
    ("a map reached through vars() of the module", "import sys\ndef wipe(): vars(sys.modules[__name__])['D'].clear()\n", ""),
    ("a map reached by getattr", "import sys\ndef wipe(): getattr(sys.modules[__name__], 'D').clear()\n", ""),
]


def frozen(need):
    n = 0
    for mode, cases in (("kept", KEPT), ("changed", CHANGED), ("reached", REACHED)):
        for what, more, body in cases:
            src = f"{MAPS}{more}def f():\n {body or 'wipe()' + chr(10) + ' return D[' + repr('a') + ']'}\n"
            sources = {"m": src, **HIDE, **{k: v for k, v in OTHERS.items() if f"import {k}\n" in more}}
            failed = fails(sources, "f()")
            need(failed == (mode != "kept"), what, "fails in CPython" if failed else "does not fail in CPython, so it shows nothing")
            rs, _ = plans(sources, "m:f")
            need(rs, what, "no obligation")
            r = last(rs)
            classes = {c for c, _ in r.assumptions}
            if mode == "kept":
                need(r.status == "proved" and classes == {"closed", "name"}, what, r)
                need(assume.grade(r.assumptions) == "declared", what, "the grade")
            elif mode == "changed":
                need(r.status not in ("proved", "moved"), what, f"still {r.status}: {r}")
            else:
                need(r.status != "proved" or "closed" in classes, what, f"proved without the assumption: {r}")
            n += 1
    # a store by a text key in a value of unknown type has no obligation only under a guess, which is listed
    rs, _ = plans({"m": "def f(p):\n p['k'] = 1\n"}, "m:f")
    r = last(rs)
    need(r.status == "none" and assume.grade(r.assumptions) == "guessed", "a store by a text key", r)
    # a site that has no obligation because of what the class or the module shows lists that, too
    src = "class Box:\n    def __init__(self):\n        self.d = {'k': 1}\n        self.s = 'a%s'\n    def m(self):\n        self.d['q'] = 1\n    def fmt(self):\n        return self.s % 3\nG = {'a': 1}\ndef g():\n    G['b'] = 2\n"
    for unit, want in (("m:Box.m", {"self", "closed"}), ("m:Box.fmt", {"self", "closed"}), ("m:g", {"name"})):
        r = last(plans({"m": src}, unit)[0])
        need(r.status == "none" and {c for c, _ in r.assumptions} == want and "assumes" in r.record({}), "a site without an obligation does not list what that rests on", unit, r)
    return n + 4


# ---- the steps of a proof on demand, through AnTT
STEPS = '''
def plain(xs: list, i: int):
    if 0 <= i < len(xs): return xs[i]
def const(): return (1, 2)[1]
def two(xs: list, n: int):
    i, j = 0, n
    if n != len(xs): return
    while i < n:
        j -= 1
        xs[j]
        i += 1
def late(xs: list):
    j = len(xs)
    while j > 0:
        xs[j]
        j -= 1
def zero():
    i = 0
    while i < 3:
        7 // i
        i += 1
def hint(xs: list):
    i, j, k = 0, 0, len(xs)
    while i + j < len(xs):
        k -= 1
        xs[k]
        if k % 2: i += 1
        else: j += 1
def lie(xs: list):
    i, j, k = 0, 0, len(xs) + 1
    while i + j < len(xs):
        k -= 1
        xs[k]
        if k % 2: i += 1
        else: j += 1
def typed(ts):
    for t in ts:
        t[1]
def stuck(d):
    return d['k'][1]
def lost(xs: list, g, i: int):
    g(xs)
    return xs[i]
'''
FACT = ["i + j + k <= len(xs)", "len(xs) <= i + j + k"]
FAIL = {"late": "late([1, 2])", "zero": "zero()", "lie": "lie([1, 2])", "lost": "lost([1], len, 3)"}


def on_demand(need, low):
    """Skipped, and said so, where there is no AnTT."""
    a = looser.antt(low)
    import os
    if not os.path.exists(a.antt):
        on_demand.seen = "SKIPPED: no AnTT"
        return 0
    tree, lines, n = ast.parse(STEPS), STEPS.split("\n"), 0
    m = loose.Module(tree)
    node = {f.name: f for f in tree.body}
    env = {}
    exec(STEPS, env)
    for name, call in FAIL.items():
        try:
            eval(call, env)
        except ERRORS:
            continue
        need(False, name, "does not fail in CPython, so it shows nothing")

    def run(name, **steps):
        rs, _, planner, yes = loose.results(m, node[name], name, lines, a, "Demand", **steps)
        for r in rs.values():
            need(r.status not in ("proved", "moved") or r.settled and r.theorems and set(r.theorems) <= set(yes) and any(x[2] and x[0] != "search" for x in r.attempts),
                 name, "a result without AnTT's yes, or without the step that settled it", r)
        return last(rs)
    hints = lambda facts=(), types=(): lambda ob: [{"kind": "invariant", "text": t} for t in facts] + [{"kind": "type", "param": p, "type": t} for p, t in types]
    pair = {"kind": "tuple", "items": [{"kind": "int"}, {"kind": "int"}]}
    for name, steps, status, settled in (
            ("late", {}, "unknown", ""), ("zero", {}, "unknown", ""),          # a fact that a turn keeps, and that does not hold before the loop
            ("const", {}, "proved", "trivial"), ("plain", {}, "proved", "omega"), ("two", {}, "proved", "template"),
            ("hint", {}, "unknown", ""), ("hint", {"suggestions": hints(FACT)}, "proved", "suggestion"),
            ("lie", {"suggestions": hints(FACT)}, "unknown", ""),                      # the suggested fact does not hold before the loop
            ("late", {"suggestions": hints(["j < len(xs)", "j + 1 <= len(xs)"])}, "unknown", ""),
            ("hint", {"suggestions": hints(["i + j + k <= len(xs) +", "import os", "k < len(xs) < "])}, "unknown", ""),      # texts that are no formulas
            ("typed", {}, "unknown", ""), ("typed", {"suggestions": hints(types=[("ts", {"kind": "list", "item": pair})])}, "proved", "suggestion"),
            ("typed", {"suggestions": hints(types=[("ts", {"kind": "a house"})])}, "unknown", ""),
            # a site where no goal could be stated without the type
            ("stuck", {}, "unknown", ""), ("stuck", {"suggestions": hints(types=[("d", {"kind": "map", "item": pair})])}, "proved", "suggestion")):
        r = run(name, **steps)
        need(r.status == status and r.settled == settled, name, sorted(steps), "is", r.status, "by", r.settled or "nothing", "and not", status, "by", settled or "nothing", r)
        if name in ("typed", "stuck") and status == "proved":
            need("suggested" in {c for c, _ in r.assumptions} and assume.grade(r.assumptions) == "guessed", "a suggested type is an assumption, and a guessed one", r)
        n += 1
    with faults.patched((demand, "OFF", {"template"})):
        need(run("two").status == "unknown", "two is proved without the templates, so the step shows nothing")
    # loop facts of another function, from the bank
    bank = borrow.Bank()
    bank.learn("donor", FACT)
    near = lambda unit: ["donor"]
    for name, status, settled in (("hint", "proved", "borrowed"), ("lie", "unknown", "")):
        r = run(name, bank=bank, similar=near)
        need(r.status == status and r.settled == settled, name, "with a borrowed loop fact is", r.status, "by", r.settled, r)
        n += 1
    # a proof of another function: the same goal under other names. The helper is switched off for the second, as when
    # it runs out of budget
    bank = borrow.Bank()
    src = "def a(xs: list, i: int):\n    if 0 <= i < len(xs): return xs[i]\ndef b(g, ys: list, k: int):\n    if 0 <= k < len(ys): return ys[k]\n"
    t2 = ast.parse(src)
    m2 = loose.Module(t2)
    rs, _, _, _ = loose.results(m2, t2.body[0], "a", src.split("\n"), a, "Demand", bank=bank)
    need(last(rs).status == "proved" and bank.goals, "the donor is not proved, or not in the bank", rs)
    with faults.patched((P, "proof", lambda run, goal: None), (P.Planner, "move", lambda self, goal: None)):
        rs, _, _, yes = loose.results(m2, t2.body[1], "b", src.split("\n"), a, "Demand")
        need(last(rs).status == "unknown", "b is proved without the helper and without the bank")
        rs, _, _, yes = loose.results(m2, t2.body[1], "b", src.split("\n"), a, "Demand", bank=bank)
    r = last(rs)
    need(r.status == "proved" and r.settled == "borrowed" and set(r.theorems) <= set(yes) and ("borrowed", True) in {(x[0], x[2]) for x in r.attempts}, "a borrowed proof", r)
    need(bank.searches and bank.found, "the bank does not count its searches")
    # a forged donor: the same goal, from too few hypotheses. Only AnTT stands between it and a result
    rs, check, _, _ = loose.results(m, node["lost"], "lost", lines, a, "Demand")
    key = max(check.sites, key=lambda k: (k[0] == "index", k[1]))
    need(last(rs).status == "unknown" and check.sites[key].goals, "lost is not unknown", rs)
    forged = borrow.Bank()
    for g in check.sites[key].goals:
        forged.goals[borrow.goal_text(g.formulas)[1]] = [()]
    rs, _, _, _ = loose.results(m, node["lost"], "lost", lines, a, "Demand", bank=forged)
    r = last(rs)
    need(forged.found, "the forged donor was not found, so it shows nothing")
    need(r.status == "unknown" and ("borrowed", False) in {(x[0], x[2]) for x in r.attempts}, "a forged donor gives a result", r)
    # the file of suggestions: read, never called; a missing or broken file gives no candidates
    import json
    import tempfile
    with tempfile.TemporaryDirectory(dir=os.path.join(os.path.dirname(looser.HERE), "scratch")) as folder:
        path = os.path.join(folder, "suggestions.json")
        need(demand.suggest({"unit": "hint", "line": 1}, path) == [], "a missing file gives candidates")
        demand.suggest.files.clear()
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"hint": [{"kind": "invariant", "text": FACT[0]}, {"kind": "invariant", "text": FACT[1], "line": 26}, {"kind": "invariant", "text": "k < 0", "line": 99}]}, f)
        got = demand.suggest({"unit": "hint", "line": 26, "kind": "index"}, path)
        need([c["text"] for c in got] == FACT and demand.suggest({"unit": "other", "line": 26}, path) == [], "the file of suggestions is read wrongly", got)
        r = run("hint", suggestions=lambda ob: demand.suggest(ob, path))
        need(r.status == "proved" and r.settled == "suggestion", "a suggestion from the file", r)
        demand.suggest.files.clear()
    on_demand.seen = f"{n + 7} cases of the steps"
    return n + 7


on_demand.seen = ""


def texts(need):
    """Loop facts as text: what is written is read back the same, and nothing else is read."""
    names = {"i": K.atom("z", 1), "j": K.atom("z", 2), "xs": K.atom("n", 3)}
    value = lambda name, size: names.get(name) if (name == "xs") == size else None
    n = 0
    for text in ("i < len(xs)", "0 <= i", "i + j == len(xs)", "i + 1 <= j", "2 * i <= len(xs) - 1", "0 <= i < j <= len(xs)", "i - j >= 3"):
        got = formulas.parse(text, value)
        need(got, "not read:", text)
        back = [formulas.show(f, {names["i"].parts[0][0]: "i", names["j"].parts[0][0]: "j", names["xs"].parts[0][0]: "len(xs)"}) for f in got]
        again = [g for t in back for g in formulas.parse(t, value)]
        need(None not in back and again == got, text, "is read back as", back)
        n += 1
    for text in ("", "i <", "i < q", "i < len(i)", "len(j) > 0", "i * j < 3", "i < 3 or j < 3", "__import__('os')", "i < xs", "i // 2 < 3", "i < 1.5", "i if j else 0 < 3"):
        need(not formulas.parse(text, value), "read as a formula:", text)
        n += 1
    return n


# ---- the budgets: over one, a result is "not tried", never "unknown"
BIG = "def big():\n    t = (1, 2)\n" + "".join(f"    if t[0] > {i}: t = (t[1], t[0])\n" for i in range(12)) + "    return (1, 2)\ndef f():\n    return big()[1]\n"


def budgets(need):
    rs, run = plans({"m": BIG}, "m:f")
    need(last(rs).status == "proved", "the callee's interface is not used", rs)
    for what, change in (("the budget of an interface", (K, "FACE_STEPS", 5)), ("the budget of an interface tree", (K, "TREE", 5))):
        with faults.patched(change):
            rs, run = plans({"m": BIG}, "m:f")
        r = last(rs)
        need(r.status == "not tried" and r.reason.startswith(P.NOT_TRIED), what, "is passed, and the result is", r.status, r.reason)
        need("reason" in r.record({}), what, "the record of a result that was not tried has no reason")
    with faults.patched((K, "STEPS", 5)):                         # the function itself is over the checker's budget
        tree = ast.parse(BIG)
        run = K.check(loose.function(loose.Module(tree), tree.body[0], "big"), lang.PYTHON)
    need(getattr(run, "too_large", False) and not run.sites, "a function over the budget has results")
    need(demand.missing(run)[0] == "not tried", "over the checker's budget is reported as", demand.missing(run))
    rs, run = plans({"m": BIG}, "m:big")
    need(demand.missing(run)[0] == "unknown", "a site without a result in a run that finished")
    # the budget of one check is its own: a callee's interface, worked out in the middle, does not give the caller more
    from shared.linear import Meter
    old, Meter.left = Meter.left, 7
    try:
        K.check(loose.function(loose.Module(ast.parse(BIG)), ast.parse(BIG).body[0], "big"), lang.PYTHON)
        need(Meter.left == 7, "a check leaves another budget behind than it found", Meter.left)
    finally:
        Meter.left = old
    return 7


# ---- random programs with declarations, against CPython
TYPED_HELPERS = """
import lib
GD = {'a': 1, 'b': (1, 2)}
def tup(a) -> tuple[int, int]: return (a, a)
def opt(a) -> tuple[int, int] | None: return (a, a) if a > 0 else None
"""
# Milestone D: functions that ask something of their callers (an index in range, a divisor, a key of a map) and whose
# parameters and results are declared. q_drop and q_swap change what they were given before they read it.
BORDER = """
def q_at(ws: list[int], k: int) -> int: return ws[k]
def q_div(a: int, b: int) -> int: return a // b
def q_key(m: dict) -> int: return m['a']
def q_look(m: dict, key: str): return m[key]
def q_first(t: tuple[int, int]) -> int: return t[0]
def q_size(v: int | None) -> int:
    if v is None: return 0
    return v
def q_len(t: tuple[int, int] | None) -> int: return 0 if t is None else t[1]
def q_next(ws: list[int], k: int) -> int: return q_at(ws, k + 1)
def q_mid(m: dict) -> int: return q_key(m)
def q_drop(m: dict, key: str):
    m.pop(key, None)
    return m[key]
def q_swap(ws: list[int], k: int) -> int:
    ws.pop()
    return ws[k]
def q_down(ws: list[int], k: int) -> int:
    if k > 0: return q_down(ws, k - 2)
    return ws[k]
def q_two(a: int) -> tuple[int, int]: return (a, a)
"""
SEEN = {}


class Typed(looser.Programs):
    """As looser.Programs for a project, with calls of a library that has a stub, declared functions of the program
    itself, annotated parameters, and a module-level map. In some programs a claim is wrong on purpose (the library
    or a function gives something else than is declared), and in some the map is changed somewhere."""

    def __init__(self, r):
        super().__init__(r, True)
        self.wrong = r.choice(["", "", "", "stub", "declared"])
        self.changed = r.random() < .3

    def make(self):
        src = super().make()
        head = TYPED_HELPERS + BORDER              # first, so that these functions stand on the same lines in every program
        if self.wrong == "declared":
            head = head.replace("return (a, a)\n", "return (a,)\n", 1)
        if self.changed:
            head += self.r.choice(["def gd(): GD.pop('a', None)\n", "def gd(): GD.clear()\n", "def gd():\n    global GD\n    GD = {}\n", "GE = GD\ndef gd(): GE.clear()\n"])
        else:
            head += "def gd(): return len(GD), GD.get('zz'), 'a' in GD\n"
        src = src.replace("(i1, i2, xs, ys, o):", "(i1: int, i2: int, xs: list[int], ys: list[int], o):")
        return head + src

    def library(self):
        return LIB.replace("def pair(): return (1, 2)", "def pair(): return (1,)").replace("return (1, 2) if x else None", "return (1,) if x else None") if self.wrong == "stub" else LIB

    def stmt(self, depth, loop):
        r, pad = self.r, " " * depth
        if r.random() > .45:
            return super().stmt(depth, loop)
        c = r.choice(["0", "1", "-1", "2"])
        if r.random() < .4:                        # a call that is charged with what the callee asks
            i, xs, key = r.choice(self.ints), r.choice(self.lists), r.choice(["'a'", "'a'", "'k'", "'zz'"])
            lost = r.choice(["", "", "", f"{pad}m.pop('a')\n", f"{pad}m.clear()\n", f"{pad}shrink_kept()\n", f"{pad}keep(m)\n{pad}shrink_kept()\n", f"{pad}del m['a']\n", f"{pad}m['a'] = 3\n", f"{pad}o.touch()\n"])
            return r.choice([
                lambda: f"{pad}q_at({xs}, {self.int(1)})",
                lambda: f"{pad}if 0 <= {i} < len({xs}): q_at({xs}, {i})",
                lambda: f"{pad}if {xs}: q_at({xs}, {r.choice(['0', '-1', '1'])})",
                lambda: f"{pad}q_at([1, 2, 3], {r.choice(['0', '2', '3', '-3', '-4', i])})",
                lambda: f"{pad}q_div({self.int(1)}, {r.choice(['1', '2', '0', i, self.int(1)])})",
                lambda: f"{pad}if {i}: q_div(7, {i})",
                lambda: f"{pad}m = {{'a': 1, 'k': 2}}\n{lost}{pad}q_key(m)",
                lambda: f"{pad}m = {{}}\n{pad}m[{key}] = 1\n{lost}{pad}q_look(m, {r.choice([key, key, repr('a')])})",
                lambda: f"{pad}m = {{'a': 1}}\n{pad}if {key} in m: q_look(m, {r.choice([key, key, repr('a'), repr('k')])})",
                lambda: f"{pad}q_mid({r.choice([repr({'a': 1}), repr({'a': 1}), '{}', repr({'k': 1})])})",
                lambda: f"{pad}q_drop({{'a': 1}}, 'a')",
                lambda: f"{pad}q_swap([1, 2], {r.choice(['0', '1', '-1'])})",
                lambda: f"{pad}q_next({xs}, {self.int(1)})",
                lambda: f"{pad}if 0 <= {i} < len({xs}) - 1: q_next({xs}, {i})",
                lambda: f"{pad}q_down([1, 2, 3, 4, 5, 6, 7, 8, 9], {r.choice(['0', '-1', '2', '6', '8', '9', i])})",
                lambda: f"{pad}q_first({r.choice(['tup(' + i + ')', 'opt(' + i + ')', 'lib.pair()', '(1, 2)', 'lib.maybe(' + i + ')', 'q_two(' + i + ')', '()', xs, 'lib.many()'])})",
                lambda: f"{pad}r = opt({i})\n{pad}if r is not None: q_first(r)",
                lambda: f"{pad}q_size({r.choice(['None', i, '3', 'lib.maybe(1)', 'q_size(' + i + ')', 'len(' + xs + ')', xs])})",
                lambda: f"{pad}q_len({r.choice(['opt(' + i + ')', 'None', 'tup(1)', 'lib.maybe(' + i + ')', '(1, 2)', i])})",
                lambda: f"{pad}q_two({r.choice([i, '1', 'None', xs])})[{c}]",
            ])()
        between = r.choice(["", "", f"{pad}shrink_kept()\n", f"{pad}o.touch()\n", f"{pad}gd()\n"])
        return r.choice([
            lambda: f"{pad}lib.pair()[{c}]",
            lambda: f"{pad}zs = lib.pair()\n{between}{pad}zs[{c}]",
            lambda: f"{pad}r = lib.maybe({self.int(1)})\n{between}{pad}if r is not None: r[{c}]",
            lambda: f"{pad}r = lib.maybe({self.int(1)})\n{pad}if r: r[{c}]",
            lambda: f"{pad}r = lib.maybe({self.int(1)})\n{pad}r[{c}]",
            lambda: f"{pad}r = opt({self.int(1)})\n{pad}if r is None: return\n{between}{pad}r[{c}]",
            lambda: f"{pad}r = opt({self.int(1)})\n{pad}r[{c}]",
            lambda: f"{pad}lib.get({r.choice(['1', repr('a'), 'i1', 'xs'])})[{c}]",
            lambda: f"{pad}lib.old()[0]",
            lambda: f"{pad}lib.many()[{c}]",
            lambda: f"{pad}lib.span()[{c}]",
            lambda: f"{pad}tup({self.int(1)})[{c}]",
            lambda: f"{pad}gd()",
            lambda: f"{between}{pad}GD[{r.choice([repr('a'), repr('a'), repr('b'), repr('zz')])}]",
            lambda: f"{between}{pad}GD['b'][{c}]",
            lambda: f"{pad}lib.Rec().size[{c}]",
            lambda: f"{pad}lib.Rec().two()[{c}]",
            lambda: f"{pad}xs[{r.choice(self.ints)}] // {r.choice(['1', '2', self.int(1)])}",
        ])()


class Bordered(looser.Watched):
    """The watched program, where each call of a function of BORDER reports an argument that is not of its declared
    type, and each return of a function with a declared result reports a value that is not of it."""

    def __init__(self):
        self.inside = []

    def place(self, n):
        return n.lineno, n.col_offset, n.end_lineno, n.end_col_offset

    def visit_FunctionDef(self, n):
        watched = n.returns is not None and (n.name.startswith("q_") or n.name in ("tup", "opt"))
        self.inside.append(n.name if watched else None)
        end = ast.Expr(self.call("_ret", ast.Constant(("type", self.place(n) + ("end",))), ast.Constant(None), ast.Constant(n.name)))
        n = self.generic_visit(n)
        if self.inside.pop():
            n.body.append(end)
        return n

    def visit_Return(self, n):
        if self.inside and self.inside[-1]:
            value = self.visit(n.value) if n.value is not None else ast.Constant(None)
            return ast.Return(self.call("_ret", ast.Constant(("type", self.place(n))), value, ast.Constant(self.inside[-1])))
        return self.generic_visit(n)

    def visit_Continue(self, n):
        """A `continue` passes the count of turns at the end of a loop's body: so it counts here, or a `while` whose
        test stays true would never end. A run that is cut short is the start of a real run."""
        return [ast.If(self.call("tick"), [ast.Return(None)], []), n]

    def visit_Call(self, n):
        at = self.place(n)
        n = self.generic_visit(n)
        if isinstance(n.func, ast.Name) and n.func.id.startswith("q_") and not n.keywords:
            return self.call("_call", ast.Constant(at), ast.Constant(n.func.id), n.func, *n.args)
        return n


def conforms(v, a):
    """Is the value of the declared type, as far as the annotations of TYPED_HELPERS and BORDER go?"""
    if isinstance(a, ast.Constant) and a.value is None:
        return v is None
    if isinstance(a, ast.BinOp):
        return conforms(v, a.left) or conforms(v, a.right)
    if isinstance(a, ast.Name):
        return {"int": type(v) in (int, bool), "str": type(v) is str, "dict": type(v) is dict, "list": type(v) is list, "tuple": type(v) is tuple}[a.id]
    kind, inner = a.value.id, a.slice
    if kind == "list":
        return type(v) is list and all(conforms(x, inner) for x in v)
    return type(v) is tuple and len(v) == len(inner.elts) and all(map(conforms, v, inner.elts))


DECLARED = {n.name: ([(p.arg, p.annotation) for p in n.args.args], n.returns) for n in ast.parse(TYPED_HELPERS + BORDER).body if isinstance(n, ast.FunctionDef)}


class Log(set):
    """The sites that failed in a run, each with the calls of BORDER's functions that the run was inside of."""

    def __init__(self, stack):
        super().__init__()
        self.stack, self.where = stack, {}

    def add(self, key):
        super().add(key)
        self.where.setdefault(key, []).append(tuple(self.stack))


def typed_programs(need, r, size):
    """No site that the checker would prove may fail in a run in which its assumptions hold: with declarations, with
    the map that nothing changes, and with the loop templates. A proof that rests on a claim is excused only in a
    program whose claim of that class is wrong on purpose.

    The same across calls (milestone D). A site of a callee that is moved to its callers may fail only in a run
    whose call was not proved to meet the requirement: the call's own site is unknown, or it moved the requirement
    on and its caller in turn did not meet it. An argument or a returned value that is not of its declared type is
    a failure of the type obligation there. And no result of a callee rests on a parameter's declaration as
    `checked` in a program where a run gives that parameter something else."""
    SEEN.clear()
    SEEN.update({"sites": 0, "proved": 0, "on a claim": 0, "on the map": 0, "by a template": 0, "runs": 0, "failures": 0, "excused": 0, "excused by a wrong claim": 0,
                 "calls charged": 0, "requirements proved": 0, "moved on": 0, "argument types": 0, "of them proved": 0, "return types": 0, "returns proved": 0,
                 "checked": 0, "runs with a charged call": 0, "runs across a typed border": 0, "failures in a callee": 0, "of them moved, the caller to blame": 0,
                 "failures of a type": 0})
    once = {}                                      # the declared functions are the same text on the same lines in every program (but for
    for _ in range(size):                          # tup, when its claim is wrong on purpose): their results are worked out once
        prog = Typed(r)
        src = prog.make()
        unit = "m:K.f" if prog.method else "m:f"
        mods = project({"m": src}, STUBS)
        ledger, every = B.Ledger(mods.project), {}
        known = once.get(prog.wrong == "declared")
        if known is not None:
            mods.project.reqs.update(known[0])
        for u in [f"m:{name}" for name in DECLARED] + [unit]:
            info, node = mods.node(u)
            if known is not None and u != unit:
                every[u] = {key: copy.copy(x) for key, x in known[1][u][0].items()}, *known[1][u][1:]
            else:
                run1 = K.check(translate(mods, info, node, u.partition(":")[2]), lang.PYTHON, mods.project.context(u), {"templates": True})
                planner = P.Planner(run1)
                every[u] = {key: planner.plan(s) for key, s in run1.sites.items()}, run1, (node.lineno, node.end_lineno)
            ledger.add(u, every[u][0])
        if known is None:
            once[prog.wrong == "declared"] = ({u: mods.project.requirements(u) for u in every if u != unit},
                                              {u: ({key: copy.copy(x) for key, x in x3[0].items()}, *x3[1:]) for u, x3 in every.items() if u != unit})
        ledger.settle({u: x[0] for u, x in every.items()})
        rs, run = every[unit][:2]
        tried = not any(getattr(x[1], "too_large", False) for x in every.values())
        tree = Bordered().visit(ast.parse(src))
        code = compile(ast.fix_missing_locations(tree), "<random>", "exec")
        SEEN["sites"] += len(rs)
        for x in rs.values():
            classes = {c for c, _ in x.assumptions}
            SEEN["proved"] += x.status == "proved"
            SEEN["on a claim"] += x.status == "proved" and bool(classes & {"stub", "declared"})
            SEEN["on the map"] += x.status == "proved" and any("the map GD" in t for _, t in x.assumptions)
            SEEN["by a template"] += x.status == "proved" and "template" in {run.origins.get(k) for k in x.facts}
            SEEN["calls charged"] += x.kind == "requires"
            SEEN["requirements proved"] += x.kind == "requires" and x.status == "proved"
            SEEN["moved on"] += x.kind == "requires" and x.status == "moved"
            SEEN["argument types"] += x.kind == "type" and x.about[0] == "argument"
            SEEN["of them proved"] += x.kind == "type" and x.about[0] == "argument" and x.status == "proved"
        for u, (ps, _, _) in every.items():
            SEEN["return types"] += sum(x.kind == "type" and x.about[0] == "return" for x in ps.values())
            SEEN["returns proved"] += sum(x.kind == "type" and x.about[0] == "return" and x.status == "proved" for x in ps.values())
            SEEN["checked"] += sum("checked" in {c for c, _ in x.assumptions} for x in ps.values())
        asking = {name for name in DECLARED if mods.project.requirements(f"m:{name}")}

        def unit_of(at):
            return next((u for u, (_, _, (a, b)) in every.items() if a <= at[0] <= b), None)

        def excused(xs):
            """The assumptions of these results that hold in no run, or not in this program: why a failure is no fault."""
            classes = {c for x in xs for c, t in x.assumptions if not (c == "closed" and t.startswith("the project shows every call"))}
            if classes & {"fixed", "alias"} or "closed" in classes and "poke(" in src:
                return "excused"
            return "excused by a wrong claim" if prog.wrong and prog.wrong in classes else ""

        def blame(u, x, stack, given, chain):
            """Does the checker say that the site of unit u with the result x cannot fail in this run? chain: the
            results that say so, from the site up to the call that was to see to it."""
            chain.append(x)
            if x.status not in ("proved", "moved"):
                return False
            for origin, c, t in x.rests if stack else ():     # a parameter's declaration that nothing checked is the caller's
                if origin[0] == "param" and (c, t) in x.assumptions:      # to keep: did the checker say that this call keeps it?
                    i = next(k for k, (name, _) in enumerate(DECLARED[u.partition(":")[2]][0]) if name == origin[1])
                    site = every[unit_of(stack[-1][0])][0].get(("type", stack[-1][0] + (f"p{i}",)))
                    if site is None or not blame(unit_of(stack[-1][0]), site, stack[:-1], given, chain):
                        return False
            if x.status == "proved":
                return True
            if not stack:                                # f itself: the harness is its caller
                return all(looser.asked(p, given) for p in x.preconditions)
            at, _ = stack[-1]
            caller = unit_of(at)
            if caller is None or not x.requires:
                return False
            for q in x.requires:
                site = next((y for (k, a), y in every[caller][0].items() if k == "requires" and a[:4] == at and y.about[2] == q.key()), None)
                if site is None or not blame(caller, site, stack[:-1], given, chain):
                    return False
            return True
        old = sys.modules.get("lib")
        try:
            for _ in range(8):
                stack, crossed = [], set()
                failed = Log(stack)
                env, Box = looser.world(failed)
                real_get = env["_get"]

                def get(key, o, i):
                    if o is None:                              # an optional that was taken for the value
                        failed.add(key)
                    return real_get(key, o, i)

                def call(at, name, fn, *args):
                    crossed.add(name)
                    for i, (_, ann) in enumerate(DECLARED[name][0][:len(args)]):
                        if ann is not None and not conforms(args[i], ann):
                            failed.add(("type", at + (f"p{i}",)))
                    stack.append((at, name))
                    try:
                        return fn(*args)
                    finally:
                        stack.pop()

                def ret(key, value, name):
                    if not conforms(value, DECLARED[name][1]):
                        failed.add(key)
                    return value
                env.update({"_get": get, "_call": call, "_ret": ret})
                sys.modules["lib"] = types.ModuleType("lib")
                exec(prog.library(), sys.modules["lib"].__dict__)
                xs = [r.randint(-3, 5) for _ in range(r.choice([0, 1, 2, 3, 6]))]
                same = r.random() < .2
                args = [r.randint(-3, 6), r.randint(-3, 6), xs, xs if same else [1] * r.randint(0, 4), Box()]
                given = {"i1": args[0], "i2": args[1], "xs": list(xs), "ys": list(args[3]), "o": looser.world(set())[1]()}
                try:
                    exec(code, env)
                    (env["K"]().f if prog.method else env["f"])(*args)
                except (ZeroDivisionError, IndexError, KeyError, ValueError, TypeError, AttributeError, OverflowError, MemoryError, UnboundLocalError, NameError, RecursionError):
                    pass
                SEEN["runs"] += 1
                SEEN["failures"] += len(failed)
                SEEN["runs with a charged call"] += bool(crossed & asking)
                SEEN["runs across a typed border"] += bool(crossed)
                for key in failed if tried else ():
                    u = unit_of(key[1])
                    x = every[u][0].get(key) if u in every else None
                    if u != unit and x is None and key[0] != "type":
                        continue                              # a function of the program that is not looked at here
                    need(x is not None, "a site without a result", key, src)
                    SEEN["failures in a callee"] += u != unit and key[0] != "type"
                    SEEN["failures of a type"] += key[0] == "type"
                    for stack_then in failed.where[key]:
                        chain = []
                        if not blame(u, x, list(stack_then), given, chain):
                            SEEN["of them moved, the caller to blame"] += u != unit and x.status == "moved"
                            continue
                        why = excused(chain)
                        if why:
                            SEEN[why] += 1
                            continue
                        need(False, x.status, "and it failed in CPython", key, [(y.kind, y.at, y.status) for y in chain], args, f"wrong: {prog.wrong or 'nothing'}", "\n" + src)
                    if key[0] == "type" and len(key[1]) == 5 and key[1][4].startswith("p"):      # nothing of the callee may count the declaration as checked
                        name, i = x.about[1], int(key[1][4][1:])
                        param = DECLARED[name.partition(":")[2]][0][i][0]
                        bad = [y for y in every[name][0].values() if any(c == "checked" and t.startswith(f"{param}: ") for c, t in y.assumptions)]
                        if bad and not excused(bad):
                            need(False, "a declaration counts as checked, and a run gives the parameter something else", key, bad[0], args, f"wrong: {prog.wrong or 'nothing'}", "\n" + src)
        finally:
            if old is None:
                sys.modules.pop("lib", None)
            else:
                sys.modules["lib"] = old
    need(size < 100 or SEEN["on a claim"] and SEEN["on the map"] and SEEN["excused by a wrong claim"], "the programs do not reach what they are for", SEEN)
    need(size < 100 or all(SEEN[k] for k in ("requirements proved", "moved on", "of them proved", "returns proved", "checked", "runs with a charged call",
                                              "runs across a typed border", "failures in a callee", "of them moved, the caller to blame", "failures of a type")),
         "the programs do not reach what milestone D is for", SEEN)
    return SEEN["runs"]

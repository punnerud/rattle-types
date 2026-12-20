"""The lock file: which edits ask for a new proof, and where."""
import json
from pyport import index as X, forward
from pyport import lock as K

MIXED = '''def low(x: int) -> int:
    # seven bits
    return x & 0x7F


def high(x: int) -> int:
    y = x >> 7
    return y


def both(x: int) -> int:
    return low(x) + high(x)


def top(x: int) -> int:
    return both(x) if x > 0 else top(x + 1)


def even(n: int) -> bool:
    return True if n == 0 else odd(n - 1)


def odd(n: int) -> bool:
    return False if n == 0 else even(n - 1)


import os
LIMIT = 3


def loose(x, k=LIMIT):  # outside the subset
    "a docstring"
    return {x: low(k)}


def above(x):
    return loose(x)


def hands_on(xs):
    return map(high, xs)


class Box:
    size = 1

    def get(self, i):
        return self.items[i]  # unknown
'''
R = lambda *pairs: lambda s: [s := s.replace(a, b) for a, b in pairs][-1]
OUTSIDE = "loose above hands_on Box.get"
LOCKS = [  # what, the edit, what must be proved again, where only the subtree's result changes
    ("nothing", lambda s: s, "", ""),
    ("comments and layout, inside the subset and outside",
     R(("# seven bits", "# 7"), ("x & 0x7F", "(x  & 127)"), ("{x: low(k)}", "{ x :\n\n  low( k ) }  # c"), ("# unknown", "")), "", ""),
    ("CRLF", R(("\n", "\r\n")), "", ""),
    ("a body, deep below", R(("0x7F", "0x3F")), "low", "both top loose above"),
    ("a body that another function only passes on", R((">> 7", ">> 8")), "high", "both top hands_on"),
    ("a body in the middle", R(("low(x) + high(x)", "high(x) + low(x)")), "both", "top"),
    ("an interface", R(("def low(x: int)", "def low(w: int)"), ("x & ", "w & ")), "low both loose", "top above"),
    ("one of a recursive pair", R(("return False if n", "return n > 9 if n")), "odd", "even"),
    ("a body outside the subset", R(("low(k)", "low(k + 1)")), "loose", "above"),
    ("an interface outside the subset", R(("k=LIMIT", "k=4")), "loose above", ""),
    ("a module-level constant, which only code outside the subset can read", R(("LIMIT = 3", "LIMIT = 4")), OUTSIDE, ""),
    ("into the subset", R(("return loose(x)", "return 1"), ("def above(x):", "def above(x: int) -> int:")), "above", ""),
    ("a builtin of the subset bound at module level", lambda s: s + "\n\nbool = 3\n", "even odd " + OUTSIDE, ""),
    ("a function bound again", lambda s: s + "\n\nlow = high\n", "low both top " + OUTSIDE, ""),
]


def lockfile(need, samples):
    old = K.make({"m.py": MIXED.encode()})
    es = old["files"]["m.py"]
    need([k for k, e in es.items() if e["kind"] == "source"] == OUTSIDE.split(), {k: e["kind"] for k, e in es.items()})
    need(all(e["result"] == "not proved" for e in es.values()), "a result is claimed")
    need(es["hands_on"]["assumes"] == ["builtin map", "outside the subset: checked as source text only"], es["hands_on"])
    n = 3
    for what, f, prove, below in LOCKS:
        text = f(MIXED)
        need(what == "nothing" or text != MIXED, what, "edited nothing")
        rows = K.compare(json.loads(json.dumps(old)), K.make({"m.py": text.encode()}))
        got = {s: {x for _, x, t, _ in rows if t == s} for s in ("prove", "below", "gone")}
        need(got["prove"] == set(prove.split()) and got["below"] == set(below.split()) and not got["gone"], what, got)
        n += 1
    for part in old["versions"]:                                  # any tool, the trusted list, Python
        other = {**old, "versions": {**old["versions"], part: "0"}}
        need(all(t == "prove" and part in why for _, _, t, why in K.compare(other, old)), part)
        n += 1
    cut = K.make({"m.py": MIXED[:MIXED.index("class Box")].encode()})
    need({t for _, x, t, _ in K.compare(old, cut) if x == "Box.get"} == {"gone"}, "a method that is gone")
    need(K.make({"m.py": b"raise SystemExit('this file was run')\n"})["files"] == {"m.py": {}}, "a file is only parsed")
    n += 2
    for name, src in samples.items():                             # the stubs change no hash of a whole module
        whole, one = X.index(forward(src)[0]), K.functions(src)
        need(all(one[f]["kind"] == "core" and (one[f]["interface"], one[f]["body"]) == (e.interface, e.body)
                 for f, e in whole.items()), name, "hashes differ with stubs")
        n += len(whole)
    return n

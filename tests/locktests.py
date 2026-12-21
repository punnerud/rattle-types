"""The lock file: which edits ask for a new proof, and where, and that no result outlives its obligation."""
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
    # the checked interface of both names low's parameter in the assumption that it rests on, so top is proved again too
    ("an interface", R(("def low(x: int)", "def low(w: int)"), ("x & ", "w & ")), "low both loose top", "above"),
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


GUARDED = '''def pick(xs: list, i: int):
    if 0 <= i < len(xs):
        return xs[i]


def half(n: int):
    return n // 2


def bits(n):
    return 1 << len(n)


def plain(n):
    return n
'''
CHANGES = [  # (what, the edit, the function whose result must go)
    ("a weaker guard", R(("i < len", "i <= len")), "pick"),
    ("no guard", R(("if 0 <= i < len(xs)", "if xs")), "pick"),
    ("half a guard", R(("0 <= i < len(xs)", "i < len(xs)")), "pick"),
    ("another index", R(("return xs[i]", "return xs[i + 1]")), "pick"),
    ("a type less", R(("xs: list", "xs")), "pick"),
    ("a divisor of 0", R(("// 2", "// 0")), "half"),
    ("an unknown divisor", R(("// 2", "// n")), "half"),
    ("one more obligation", R(("return n // 2", "return n // 2 // n")), "half"),
    ("a shift that can be negative", R(("len(n)", "len(n) - 1")), "bits"),
    ("len is another function", lambda s: s + "\n\nlen = int\n", "pick"),
]


class Prover:
    """Says yes or no to everything, to test what the lock file does with the answer."""
    build = "a test"

    def __init__(self, yes):
        self.yes, self.calls = yes, 0

    def accepted(self, module, texts, limit=None):
        self.calls += bool(texts)
        self.times = dict.fromkeys(texts, 1)
        return dict(self.times) if self.yes else {}


def results(need):
    src, yes, no = {"m.py": GUARDED.encode()}, Prover(True), Prover(False)
    old = json.loads(json.dumps(K.prove(src, yes)))
    got = {n: e["result"] for n, e in old["files"]["m.py"].items()}
    need(got == {"pick": "proved", "half": "proved", "bits": "proved", "plain": "no obligations"}, got)
    need(all(o["proof"] and len(o["proof"]) == 64 for e in old["files"]["m.py"].values() for o in e["obligations"]), "no hash of a proof")
    need(not K.stale(old, src), "a fresh lock is stale", K.stale(old, src))
    refused = K.prove(src, no)["files"]["m.py"]
    need(not any(e["result"] == "proved" or any(o["result"] in ("proved", "moved") for o in e["obligations"]) for e in refused.values()),
         "a result that the prover refused")
    need(not any(e["result"] == "proved" for e in K.make(src)["files"]["m.py"].values()), "proved without a prover")
    need(K.prove(src, no, old)["files"] == old["files"] and no.calls == 3, "an unchanged file is proved again", no.calls)
    n = 6
    for what, f, gone in CHANGES:
        new = {"m.py": f(GUARDED).encode()}
        need(new != src, what, "edited nothing")
        after = K.prove(new, Prover(False), old)["files"]["m.py"]
        need(after[gone]["result"] != "proved", what, "keeps the old result")
        # the same with every hash forged to match, so that only the obligations themselves can tell
        forged = K.make(new)
        for name, e in forged["files"]["m.py"].items():
            if name in old["files"]["m.py"]:
                e.update({k: old["files"]["m.py"][name][k] for k in ("obligations", "result")})
        need(gone in {x for _, x, _ in K.stale(forged, new)}, what, "is not seen behind forged hashes")
        need(K.prove(new, Prover(False), forged)["files"]["m.py"][gone]["result"] != "proved", what, "is taken over from a forged lock")
        n += 3
    need(old["modules"]["m.py"]["verdict"] == "proved", "one verdict for the module", old["modules"]["m.py"])
    bad = K.prove({"m.py": b"def f(a, b): return a // b[0]\n"}, yes)
    need(bad["modules"]["m.py"]["verdict"] == "not proved", "a module with an unknown", bad["modules"])
    forged = json.loads(json.dumps(old))
    forged["modules"]["m.py"]["verdict"] = "not proved"
    need(K.stale(forged, src), "a module verdict that its functions do not give")
    n += 3
    lie = json.loads(json.dumps(K.prove({"m.py": b"def f(a, b): return a // b[0]\n"}, yes)))
    e = lie["files"]["m.py"]["f"]
    need(e["result"] == "not proved", e)
    e["result"] = "proved"
    need(K.stale(lie, {"m.py": b"def f(a, b): return a // b[0]\n"}), "the word proved, over obligations that are not")
    for o in e["obligations"]:
        o["result"] = "proved"
    need(K.stale(lie, {"m.py": b"def f(a, b): return a // b[0]\n"}), "obligations said to be proved that have no proof")
    return n + 3

"""Cross-check: the functions of javaport/samples/cross.py (Python) and Cross.java, written again in C
(cport/samples/cross.c). What do the checking trees of the three languages share?

For each function:
  - its tree in each language: Python through pyport/loose.py, C through clower, Java through javaport's jlower
    (reused as it is; if its JVM tools are not there, Java is left out and the report says so);
  - `exact`: hashing.shape of the body, parameter kinds left out (javaport/crosscheck.py's rule);
  - `erased`: the same after erasing what only spells C's rules or a sugar:
        Fits, Wrap and Typed nodes (width, obligations and declared item types);
        the obligation at entry that a declared array bound is positive;
        C's division pattern `Choose(r == -1, Fits(neg(l)), truncdiv(l, r))`, taken as `truncdiv(l, r)`;
        the length convention: where the declaration says `xs[static n]` and n is never assigned, `n` is read as
        `len(xs)` and the parameter n is dropped;
        and javaport's erasures (`x op= e` against `x = x op e`, `-1` against `-(1)`).
    truncdiv against floordiv is NOT erased: they mean different things;
  - the result key (hashing.reuse_key), which holds the language and, for C, the target;
  - outputs on the same inputs: CPython against compiled C (plain -O2), and what the sanitizers and the
    evaluator say where C has undefined behaviour. An empty list cannot be passed in C under `[static n]`.

    python3 -m cport.crosscheck
"""
import dataclasses
import json
import sys

from shared import hashing
from shared import tree as T
from .cdump import Unit
from .clower import functions
from .evaluate import Run
from .harness import Case, build, run_binary
from .proposed import Fits, Wrap
from .rules import ROOT, SCRATCH, language

SAMPLES = ROOT / "cport" / "samples"
SIGS = {  # name -> (result, parameters), read off cross.c for the driver
    "sum_items": ("long", "int n, int xs[static n]"), "sum_indexed": ("long", "int n, int xs[static n]"),
    "index_of_max": ("int", "int n, int xs[static n]"), "clamp": ("int", "int x, int lo, int hi"),
    "linear_search": ("int", "int n, int xs[static n], int t"), "gcd": ("int", "int a, int b"),
    "count_positive": ("int", "int n, int xs[static n]"), "reverse_in_place": ("int", "int n, int xs[static n]"),
    "is_sorted": ("_Bool", "int n, int xs[static n]"), "dot": ("long", "int n, int xs[static n], int ys[static n]"),
    "fib": ("long", "int n"), "power_of_two": ("_Bool", "int n"), "abs_diff": ("int", "int a, int b"),
    "digit_sum": ("int", "int n"), "max3": ("int", "int a, int b, int c"),
    "lower_bound": ("int", "int n, int xs[static n], int t"), "contains": ("_Bool", "int n, int xs[static n], int t"),
    "sign": ("int", "int x"), "sum_range": ("long", "int lo, int hi"), "xor_all": ("int", "int n, int xs[static n]"),
    "d_divide": ("int", "int a, int b"), "d_remainder": ("int", "int a, int b"), "d_multiply": ("int", "int a, int b"),
    "d_shift": ("int", "int n"), "d_last": ("int", "int n, int xs[static n], int i"),
}


def c_args(args):
    """Python's arguments as the C function takes them: each list with its length before it (once, if two lists
    share it)."""
    out, seen = [], False
    for a in args:
        if isinstance(a, list):
            if not seen:
                out.append(len(a))
                seen = True
            out.append(list(a))
        else:
            out.append(a)
    return tuple(out)


def erase_c(f):
    """The C tree without what only spells C's rules: see the module docstring."""
    lengths = {}                                   # the length parameter -> the array whose declaration names it
    for op, l, r, why in f.given:
        if isinstance(l, T.Prim) and l.op == "len" and isinstance(r, T.Name):
            lengths.setdefault(r.id, l.args[0].id)
    stored = {t.id for n in T.walk(f.body) if isinstance(n, T.Assign) for t in n.targets if isinstance(t, T.Name)}
    lengths = {n: a for n, a in lengths.items() if n not in stored}

    def go(x):
        if isinstance(x, (Wrap, Fits, T.Typed)):
            return go(x.e)
        if isinstance(x, T.Name) and x.id in lengths:
            return T.Prim("len", (T.Name(lengths[x.id], "local", at=x.at),), at=x.at)
        if isinstance(x, T.Choose) and isinstance(x.c, T.Cmp) and x.c.ops == ("eq",) and isinstance(x.c.rest[0], T.Const) \
                and x.c.rest[0].v == -1 and isinstance(x.b, T.Op) and x.b.op in ("truncdiv", "truncmod"):
            return go(x.b)
        if isinstance(x, T.Loose):
            return dataclasses.replace(x, **{fl.name: go(getattr(x, fl.name)) for fl in dataclasses.fields(x) if fl.name not in ("at", "claim")})
        if isinstance(x, tuple):
            return tuple(go(y) for y in x if not (isinstance(y, T.Do) and isinstance(y.e, Fits) and y.e.kind == "index"))
        return x
    g = T.Function(f.name, tuple(p for p in f.params if p[0] not in lengths), go(f.body), False, frozenset(), {}, at=f.at)
    return g


def body_shape(f):
    g = T.Function(f.name, tuple((p[0], None, p[2]) for p in f.params), f.body, f.generator, f.shared, {}, at=f.at)
    return hashing.shape(g)


def c_trees():
    unit = Unit(SAMPLES / "cross.c", out=SCRATCH / "cross" / "cross.json")
    out = {}
    for name, _, f, why in functions(unit):
        if f is None:
            raise RuntimeError(f"{name} of the samples is refused: {why}")
        out[name] = f
    return out


def c_outputs(inputs, trees):
    """Per function and input: what plain -O2 prints, what the sanitizer build says, what the evaluator says."""
    work = SCRATCH / "cross"
    cases = []
    src = (SAMPLES / "cross.c").read_text()
    for name, ins in inputs.items():
        c = Case(name, SIGS[name][0], SIGS[name][1], "", [c_args(a) for a in ins])
        cases.append(c)
    cases[0].source = lambda: src                 # the whole sample file stands for the first case's text
    for c in cases[1:]:
        c.source = lambda: ""
    stubs = build(work, cases)
    san, _ = run_binary(work / "san", range(len(stubs)))
    ok = [k for k, v in san.items() if v[0] == "ok"]
    plain, _ = run_binary(work / "plain", ok)
    out = {c.name: [] for c in cases}
    for k, (c, i) in enumerate(stubs):
        ev = Run(trees[c.name], trees)
        got = ev.call(c.flat(c.inputs[i]))
        s = san[k]
        if s[0] == "ok":
            value = s[1].split(" ;")[0]
            shown = value if plain.get(k) == s else f"san {value} / plain {plain.get(k)}"
            model = "ok" if got[0] == "ok" and str(int(got[1])) == value else f"MODEL DIFFERS: {got}"
        else:
            shown = "!" + (s[1] if s[0] == "trap" else s[0])
            model = "ok" if got[0] == "err" and "!" + got[1] == shown else f"MODEL DIFFERS: {got}"
        out[c.name].append((shown, model))
    return out


def main():
    from javaport import crosscheck as J
    from pyport import lang as pylang
    py, ct = J.python_trees(), c_trees()
    try:
        ja = J.java_trees()
        java_lang = __import__("javaport.rules", fromlist=["language"]).language("java", "21")
    except Exception as e:                           # the JVM tools of javaport are not built here
        ja, java_lang = None, f"{type(e).__name__}: {e}"[:200]
    pyo = J.python_outputs()
    co = c_outputs(J.INPUTS, ct)
    langs = {"python": pylang.PYTHON, "c": language()}
    rows, model_bad = [], 0
    for name in J.INPUTS:
        exact = {"python": body_shape(py[name]), "c": body_shape(ct[name])}
        erased = {"python": body_shape(J.erase(py[name])), "c": body_shape(J.erase(erase_c(ct[name])))}
        keys = {k: hashing.reuse_key(f, {}, langs[k]) for k, f in (("python", py[name]), ("c", ct[name]))}
        pouts = ["%s" % (int(v) if k == "ok" else "!" + v) for k, v in pyo[name]]
        couts = [s for s, _ in co[name]]
        model_bad += sum(1 for _, m in co[name] if m != "ok")
        row = {"function": name, "group": "different" if name.startswith("d_") else "same",
               "py=c exact": exact["python"] == exact["c"], "py=c erased": erased["python"] == erased["c"],
               "result keys differ": keys["python"] != keys["c"],
               "outputs py": pouts, "outputs c": couts,
               "outputs equal where C is defined": all(a == b for a, b in zip(pouts, couts) if not b.startswith("!")),
               "inputs where C is undefined": sum(1 for b in couts if b.startswith("!")),
               "evaluator = compiled C": all(m == "ok" for _, m in co[name])}
        if ja is not None:
            row["java=c erased"] = body_shape(J.erase(ja[name])) == erased["c"]
            row["java=c exact"] = body_shape(ja[name]) == exact["c"]
            row["result keys differ"] = len({keys["python"], keys["c"], hashing.reuse_key(ja[name], {}, java_lang)}) == 3
        rows.append(row)
    same = [r for r in rows if r["group"] == "same"]
    summary = {"functions": len(rows), "same group": len(same),
               "py=c exact (same group)": sum(r["py=c exact"] for r in same),
               "py=c erased (same group)": sum(r["py=c erased"] for r in same),
               "java=c erased (same group)": sum(r.get("java=c erased", False) for r in same) if ja is not None else "java not available: " + str(java_lang),
               "java=c exact (same group)": sum(r.get("java=c exact", False) for r in same) if ja is not None else None,
               "py=c erased (different group)": sum(r["py=c erased"] for r in rows if r["group"] == "different"),
               "java=c erased (different group)": sum(r.get("java=c erased", False) for r in rows if r["group"] == "different") if ja is not None else None,
               "result keys all differ": sum(r["result keys differ"] for r in rows),
               "outputs equal where C is defined (same group)": sum(r["outputs equal where C is defined"] for r in same),
               "inputs": sum(len(r["outputs c"]) for r in rows),
               "inputs where C is undefined": sum(r["inputs where C is undefined"] for r in rows),
               "inputs where the evaluator and compiled C disagree": model_bad}
    json.dump({"summary": summary, "rows": rows}, sys.stdout, indent=1)
    print()
    sys.exit(1 if model_bad else 0)


if __name__ == "__main__":
    main()

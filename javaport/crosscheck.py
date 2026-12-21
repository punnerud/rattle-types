"""Cross-check samples (task step 7): javaport/samples/cross.py, Cross.java and cross.kt hold the same functions.

For each function:
  - its checking tree in each language: Python through pyport/loose.py, Java through jlower, Kotlin through klower;
  - `exact`: hashing.shape of the body (locals numbered by first use, parameter kinds left out, since a Java array may be
    null and a Python list may not: that difference is in the interface, not the body);
  - `erased`: the same after erasing what only spells the width or Python's sugar: Wrap nodes, `x op= e` against
    `x = x op e` on a name, and `-1` against `-(1)`. Division nodes are NOT erased: truncdiv and floordiv mean
    different things;
  - the result key (hashing.reuse_key), which holds the language: equal trees in two languages never share a result;
  - outputs on the same inputs in CPython and in the JVM (Java and Kotlin), which must agree for the first group and
    differ for the d_ group.

    python3 -m javaport.crosscheck
"""
import ast
import dataclasses
import importlib.util
import json
import sys

from pyport import lang as pylang, loose
from shared import hashing
from shared import tree as T
from .harness import JVM, KLIB, compile_kotlin
from .jvm_run import CLASSES, HERE, SCRATCH, TMP, dump_java, env, jdk21
from .proposed import Wrap
from .rules import language

SAMPLES = HERE / "samples"
B = 2**31
INPUTS = {
    "sum_items": [([1, 2, 3],), ([],), ([-5, 7, B - 1, B - 1],)],
    "sum_indexed": [([1, 2, 3],), ([],), ([-5, 7, B - 1, B - 1],)],
    "index_of_max": [([3, 9, 2, 9],), ([5],), ([-1, -7],)],
    "clamp": [(5, 0, 3), (-2, 0, 3), (2, 0, 3)],
    "linear_search": [([4, 5, 6], 6), ([4, 5, 6], 7), ([], 1)],
    "gcd": [(12, 18), (-12, 18), (12, -18), (7, 0), (0, 5)],
    "count_positive": [([1, -1, 0, 5],), ([],)],
    "reverse_in_place": [([1, 2, 3],), ([],), ([1, 2],)],
    "is_sorted": [([1, 2, 2, 5],), ([3, 1],), ([],)],
    "dot": [([1, 2, 3], [4, 5, 6]), ([B - 1, B - 1], [B - 1, 2])],
    "fib": [(0,), (1,), (10,), (50,)],
    "power_of_two": [(0,), (1,), (64,), (96,), (-8,)],
    "abs_diff": [(3, 10), (10, 3), (-5, 5)],
    "digit_sum": [(0,), (12345,), (-12,)],
    "max3": [(1, 2, 3), (3, 2, 1), (-1, -5, -3)],
    "lower_bound": [([1, 3, 5, 7], 4), ([1, 3, 5, 7], 0), ([1, 3, 5, 7], 9), ([], 1)],
    "contains": [([1, 2], 2), ([1, 2], 3)],
    "sign": [(5,), (-5,), (0,)],
    "sum_range": [(0, 10), (-5, 5), (5, 0)],
    "xor_all": [([1, 2, 4],), ([7, 7],)],
    "d_divide": [(7, 2), (-7, 2), (7, -2)],
    "d_remainder": [(7, 3), (-7, 3), (7, -3)],
    "d_multiply": [(3, 4), (65536, 65536), (B - 1, 2)],
    "d_shift": [(3,), (31,), (33,)],
    "d_last": [([1, 2, 3], 0), ([1, 2, 3], -1)],
}


def erase(x):
    """The tree without what only spells the width or a sugar: see the module docstring."""
    if isinstance(x, Wrap):
        return erase(x.e)
    if isinstance(x, T.Aug) and isinstance(x.target, T.Name):
        return T.Assign((erase(x.target),), T.Op(x.op, erase(x.target), erase(x.e), at=x.at), at=x.at)
    if isinstance(x, T.Un) and x.op == "neg" and isinstance(x.e, T.Const) and type(x.e.v) is int:
        return T.Const(-x.e.v, at=x.at)
    if isinstance(x, T.Loose):
        return dataclasses.replace(x, **{f.name: erase(getattr(x, f.name)) for f in dataclasses.fields(x) if f.name != "at"})
    if isinstance(x, tuple):
        return tuple(erase(y) for y in x)
    return x


def body_shape(f):
    g = dataclasses.replace(f, params=tuple((p[0], None, p[2]) for p in f.params), constants={})
    return hashing.shape(g)


def python_trees():
    src = (SAMPLES / "cross.py").read_text()
    tree = ast.parse(src)
    m = loose.Module(tree)
    return {n.name: loose.function(m, n, n.name) for n in tree.body if isinstance(n, ast.FunctionDef)}


def java_trees():
    from .jlower import functions
    _, recs = dump_java([SAMPLES / "Cross.java"])
    r = next(iter(recs))
    return {name.split(".")[-1]: f for name, _, f, _ in functions(r["tree"])}


def kotlin_trees():
    from .klower import kotlin_functions
    from .ktdump import dump
    _, recs = dump([SAMPLES / "cross.kt"])
    return {name.split(".")[-1]: f for name, f, _ in kotlin_functions(recs[0]["tree"])}


def python_outputs():
    spec = importlib.util.spec_from_file_location("cross_samples", SAMPLES / "cross.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)                       # our own sample file, not a corpus
    out = {}
    for name, ins in INPUTS.items():
        res = []
        for args in ins:
            args = [list(a) if isinstance(a, list) else a for a in args]
            try:
                v = getattr(mod, name)(*args)
                res.append(("ok", v))
            except Exception as e:
                res.append(("err", type(e).__name__))
        out[name] = res
    return out


def jvm_outputs():
    import subprocess
    jout = CLASSES / "cross-java"
    subprocess.run(["taskpolicy", "-b", f"{jdk21()}/bin/javac", f"-J-Djava.io.tmpdir={TMP}", "-J-XX:ActiveProcessorCount=2",
                    "-d", str(jout), str(SAMPLES / "Cross.java")], check=True, env=env(jdk21()))
    kout = CLASSES / "cross-kt"
    compile_kotlin(SAMPLES / "cross.kt", kout)
    jvm = JVM([jout, kout, KLIB / "kotlin-stdlib.jar"])
    out = {"java": {}, "kotlin": {}}
    try:
        for name, ins in INPUTS.items():
            for lang, cls in (("java", "Cross"), ("kotlin", "CrossKt")):
                out[lang][name] = [jvm.call(cls, name, [list(a) if isinstance(a, list) else a for a in args]) for args in ins]
    finally:
        jvm.close()
    return out


def show(r):
    return ["%s" % (v if k == "ok" else "!" + k) for k, v in r]


def main():
    py, ja, kt = python_trees(), java_trees(), kotlin_trees()
    pyo = python_outputs()
    jo = jvm_outputs()
    langs = {"python": pylang.PYTHON, "java": language("java", "21"), "kotlin": language("kotlin", "2.5")}
    rows = []
    for name in INPUTS:
        fs = {"python": py[name], "java": ja[name], "kotlin": kt[name]}
        exact = {k: body_shape(f) for k, f in fs.items()}
        erased = {k: body_shape(erase(f)) for k, f in fs.items()}
        keys = {k: hashing.reuse_key(f, {}, langs[k]) for k, f in fs.items()}
        outs = {"python": show(pyo[name]), "java": show(jo["java"][name]), "kotlin": show(jo["kotlin"][name])}
        rows.append({
            "function": name, "group": "different" if name.startswith("d_") else "same",
            "py=java exact": exact["python"] == exact["java"], "py=java erased": erased["python"] == erased["java"],
            "java=kotlin exact": exact["java"] == exact["kotlin"], "py=kotlin erased": erased["python"] == erased["kotlin"],
            "result keys all differ": len(set(keys.values())) == 3,
            "outputs py=java": outs["python"] == outs["java"], "outputs java=kotlin": outs["java"] == outs["kotlin"],
            "outputs": outs})
    json.dump(rows, sys.stdout, indent=1)
    print()


if __name__ == "__main__":
    main()
